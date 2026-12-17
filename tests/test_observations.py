"""RF-23: revisar, corregir, descartar y guardar observaciones de las revisiones."""
from __future__ import annotations

import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

import support
from support import TestEnv, http, json_of, run_server

from lib import observations, store, studio

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"


def item(turn, quote, category="error", better=None, phrase=None, cue=None, **extra):
    card = {
        "turn": turn,
        "turn_id": turn,
        "quote": quote,
        "said": quote,
        "category": category,
        "type": category,
        "kind": category,
        "why": "Explicación breve.",
        "explanation": "Explicación breve.",
        "better": better or ("Versión natural de " + quote),
        "alternative": better or ("Versión natural de " + quote),
    }
    if phrase is not None:
        card["phrase"] = phrase
    if cue is not None:
        card["cue"] = cue
    card.update(extra)
    return card


def review(review_id, session_id, items, title="Revisión de prueba", **extra):
    now = store.now_ms()
    data = {
        "id": review_id,
        "session_id": session_id,
        "status": "done",
        "title": title,
        "kind": "Trabajo",
        "goal": "Practicar una reunión",
        "model": "deepseek-v4.1-flash",
        "turns_count": 2,
        "aids": 0,
        "strength": "Mantuviste el tono.",
        "focus": "Concretar",
        "next": "Pide una fecha.",
        "items": items,
        "created_at": now,
        "updated_at": now,
    }
    data.update(extra)
    return data


def session(session_id, lines, title="Sesión de prueba"):
    now = store.now_ms()
    turns = []
    for index, line in enumerate(lines):
        turns.append({
            "author": "user" if index % 2 else "assistant",
            "content": line,
            "created_at": now,
        })
    return {
        "id": session_id,
        "title": title,
        "kind": "Trabajo",
        "goal": "Practicar una reunión",
        "role": "",
        "tutor": False,
        "target": "",
        "hint": "",
        "draft": "",
        "aids": 0,
        "status": "closed",
        "created_at": now,
        "updated_at": now,
        "turns": turns,
    }


def seed(state):
    with store.open_studio() as db:
        db.save_state(state)


def post(base, path, payload=None):
    return http("POST", base + path, payload=payload)


def first_observation(base, review_id):
    status, raw, _ = http("GET", base + "/api/studio/state")
    assert status == 200, raw
    for row in json_of(raw)["state"]["history"]:
        if row["id"] == review_id:
            return row["observations"][0], row
    raise AssertionError("no aparece la revisión %s" % review_id)


def evidence(base):
    status, raw, _ = http("GET", base + "/api/studio/evidence")
    assert status == 200, raw
    return json_of(raw)


class ObservationUnitTests(unittest.TestCase):
    def test_stable_id_is_deterministic_and_citation_flags_old_ambiguity(self):
        r = {
            "id": "rev-unidad",
            "dialogue": [
                "How are you?",
                "I wait for the team.",
                "And then?",
                "I wait for the team and I say <b>ready</b>.",
            ],
            "items": [
                {"said": "I wait for the team", "better": "I'll wait."},
                {"turn": 1, "quote": "I wait for the team", "category": "error",
                 "better": "I'll wait.", "why": "Futuro."},
            ],
        }
        legacy = observations.decorate_item(r, r["items"][0], 0)
        self.assertTrue(legacy["citation"]["legacy"])
        self.assertTrue(legacy["citation"]["ambiguous"])
        self.assertEqual(legacy["status"], "ambiguous")
        self.assertFalse(legacy["included"])
        self.assertEqual(legacy["citation"]["candidates"][0]["turn"], 1)
        explicit = observations.decorate_item(r, r["items"][1], 1)
        self.assertEqual(explicit["citation"]["turn"], 1)
        self.assertEqual(explicit["citation"]["previous"], "How are you?")
        self.assertTrue(explicit["included"])
        self.assertEqual(explicit["id"], observations.observation_id("rev-unidad", 1))
        self.assertEqual(legacy["id"], observations.observation_id("rev-unidad", 0))

    def test_decorate_survives_malformed_items(self):
        r = {"id": "rev-rota", "dialogue": ["Hello", "Hi"], "items": [
            {}, {"quote": 12, "turn": "no-es-turno", "category": ["raro"]},
        ]}
        views = observations.decorate_review(r)
        self.assertEqual(len(views), 2)
        for view in views:
            self.assertFalse(view["valid"])
            self.assertEqual(view["status"], "invalid")
        result = observations.evidence([r])
        self.assertEqual(result["observations"], [])
        self.assertEqual(result["excluded"]["invalid"], 2)


class ObservationApiTests(unittest.TestCase):
    def test_criterion_1_discard_reload_undo_one_observation_and_sqlite_id(self):
        lines = [
            "Tell me about your week.",
            "I works good under pressure.",
            "How did you fix it?",
            "I think it works good now.",
        ]
        items = [
            item(1, "I works good", category="error", better="I work well",
                 phrase="work well", cue="Valora un resultado."),
            item(3, "I think it works good", category="transcription",
                 better="I think it works well"),
        ]
        with TestEnv(agent_fixture=None) as env:
            seed({
                "sessions": [session("sesion-1", lines)],
                "history": [review("rev-1", "sesion-1", items)],
            })
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200, raw)
                history = json_of(raw)["state"]["history"]
                self.assertEqual(len(history), 1)
                # El contrato anterior de ``items`` sigue intacto.
                self.assertEqual(history[0]["items"], items)
                views = history[0]["observations"]
                self.assertEqual(len(views), 2)
                ids = [view["id"] for view in views]
                self.assertEqual(len(set(ids)), 2)
                for view in views:
                    self.assertEqual(len(view["id"]), 32)
                    self.assertEqual(view["decision"], "open")
                    self.assertTrue(view["included"])
                self.assertEqual(views[0]["original"], "I works good")
                self.assertEqual(views[0]["citation"]["turn"], 1)
                self.assertEqual(views[0]["citation"]["previous"],
                                 "Tell me about your week.")
                self.assertEqual(views[0]["citation"]["content"],
                                 "I works good under pressure.")
                first_id, second_id = ids

                status, raw, _ = http("GET", base + "/api/studio/evidence")
                self.assertEqual(status, 200, raw)
                doc = json_of(raw)
                self.assertEqual(doc["profile"]["total"], 2)
                self.assertEqual(doc["profile"]["by_category"]["error"], 1)
                self.assertEqual(doc["profile"]["by_category"]["transcription"], 1)
                self.assertEqual(doc["profile"]["phrases"], ["work well"])

                # Descartar la primera y comprobar persistencia en SQLite.
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": first_id, "action": "discard"})
                self.assertEqual(status, 200, raw)
                decided = json_of(raw)["observation"]
                self.assertEqual(decided["decision"], "discarded")
                self.assertFalse(decided["included"])
                with sqlite3.connect(env.data / "studio.sqlite3") as conn:
                    stored = json.loads(conn.execute(
                        "SELECT items FROM reviews WHERE id = 'rev-1'"
                    ).fetchone()[0])
                self.assertEqual(stored[0]["id"], first_id)
                self.assertEqual(stored[0]["decision"], "discarded")
                self.assertEqual(stored[0]["quote"], "I works good")

                doc = evidence(base)
                self.assertEqual(doc["profile"]["total"], 1)
                self.assertEqual([row["id"] for row in doc["observations"]],
                                 [second_id])
                self.assertEqual(doc["excluded"]["discarded"], 1)
                self.assertNotIn(first_id,
                                 [row["id"] for row in doc["observations"]])

                # Exportar conserva la decisión con su id.
                status, raw, _ = http("GET", base + "/api/studio/export")
                exported = json_of(raw)
                self.assertEqual(exported["history"][0]["items"][0]["id"], first_id)
                self.assertEqual(exported["history"][0]["items"][0]["decision"],
                                 "discarded")

            # Tras reiniciar el servidor, la decisión sigue en SQLite.
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/state")
                views = json_of(raw)["state"]["history"][0]["observations"]
                self.assertEqual(views[0]["decision"], "discarded")
                self.assertEqual(views[1]["decision"], "open")
                doc = evidence(base)
                self.assertEqual([row["id"] for row in doc["observations"]],
                                 [second_id])

                # Descartar también la segunda y deshacer solo la primera.
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": second_id, "action": "discard"})
                self.assertEqual(status, 200, raw)
                self.assertEqual(evidence(base)["profile"]["total"], 0)
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": first_id, "action": "undo"})
                self.assertEqual(status, 200, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                views = json_of(raw)["state"]["history"][0]["observations"]
                self.assertEqual([v["decision"] for v in views],
                                 ["open", "discarded"])
                doc = evidence(base)
                self.assertEqual([row["id"] for row in doc["observations"]],
                                 [first_id])
                self.assertEqual(doc["profile"]["total"], 1)

                # Marcar un fallo del reconocimiento también lo saca del perfil.
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": first_id, "action": "recognition_error"})
                self.assertEqual(status, 200, raw)
                self.assertEqual(json_of(raw)["observation"]["decision"],
                                 "asr_error")
                doc = evidence(base)
                self.assertEqual(doc["profile"]["total"], 0)
                self.assertEqual(doc["excluded"]["recognition_error"], 1)

    def test_criterion_2_correction_keeps_original_other_reviews_and_evidence(self):
        lines_a = ["Tell me about it.", "I think it works good."]
        lines_b = ["Ready?", "I works good."]
        item_a = item(1, "I think it works good", category="transcription",
                      better="I think it works well")
        item_b = item(1, "I works good", category="error",
                      better="I work well", phrase="work well", cue="Valora.")
        with TestEnv(agent_fixture=None) as env:
            seed({
                "sessions": [
                    session("sesion-a", lines_a),
                    session("sesion-b", lines_b),
                ],
                "history": [
                    review("rev-a", "sesion-a", [item_a]),
                    review("rev-b", "sesion-b", [item_b]),
                ],
            })
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/state")
                payload = json_of(raw)
                by_id = {row["id"]: row for row in payload["state"]["history"]}
                obs_a = by_id["rev-a"]["observations"][0]
                obs_b_before = by_id["rev-b"]
                version_a = by_id["rev-a"]["version"]
                version_b = by_id["rev-b"]["version"]

                status, raw, _ = post(base, "/api/studio/observation", {
                    "id": obs_a["id"], "action": "correct",
                    "corrected": "I think it works well",
                })
                self.assertEqual(status, 200, raw)
                corrected = json_of(raw)["observation"]
                self.assertEqual(corrected["original"], "I think it works good")
                self.assertEqual(corrected["quote"], "I think it works good")
                self.assertEqual(corrected["said"], "I think it works good")
                self.assertEqual(corrected["corrected"], "I think it works well")
                self.assertEqual(corrected["status"], "needs_review")
                self.assertFalse(corrected["included"])

                status, raw, _ = http("GET", base + "/api/studio/state")
                after = {row["id"]: row for row in json_of(raw)["state"]["history"]}
                self.assertEqual(after["rev-a"]["version"], version_a + 1)
                self.assertEqual(after["rev-b"]["version"], version_b)
                self.assertEqual(after["rev-b"]["items"], obs_b_before["items"])
                self.assertEqual(after["rev-b"]["observations"],
                                 obs_b_before["observations"])
                stored_a = after["rev-a"]["observations"][0]
                self.assertEqual(stored_a["quote"], "I think it works good")
                self.assertEqual(stored_a["corrected"], "I think it works well")
                # La edición invalida la cita hasta revisarla de nuevo.
                doc = evidence(base)
                self.assertEqual(doc["profile"]["total"], 1)
                self.assertNotIn(obs_a["id"],
                                 [row["id"] for row in doc["observations"]])
                self.assertEqual(doc["excluded"]["needs_review"], 1)

                # Revisarla de nuevo (aceptar) la vuelve a contar.
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": obs_a["id"], "action": "accept"})
                self.assertEqual(status, 200, raw)
                accepted = json_of(raw)["observation"]
                self.assertEqual(accepted["decision"], "accepted")
                self.assertEqual(accepted["status"], "valid")
                self.assertTrue(accepted["included"])
                self.assertEqual(accepted["original"], "I think it works good")
                self.assertEqual(accepted["corrected"], "I think it works well")
                doc = evidence(base)
                self.assertEqual(doc["profile"]["total"], 2)
                row_a = next(row for row in doc["observations"]
                             if row["id"] == obs_a["id"])
                self.assertEqual(row_a["original"], "I think it works good")
                self.assertEqual(row_a["corrected"], "I think it works well")

                # Una corrección inválida no cambia nada.
                status, raw, _ = post(base, "/api/studio/observation", {
                    "id": obs_a["id"], "action": "correct", "corrected": "   ",
                })
                self.assertEqual(status, 422)
                self.assertEqual(json_of(raw)["error"], "invalid_correction")
                status, raw, _ = http("GET", base + "/api/studio/state")
                still = {row["id"]: row for row in json_of(raw)["state"]["history"]}
                self.assertEqual(still["rev-a"]["observations"][0]["original"],
                                 "I think it works good")
                self.assertEqual(still["rev-a"]["observations"][0]["corrected"],
                                 "I think it works well")

                # Descartar deja de contar en la consulta de evidencias.
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": obs_a["id"], "action": "discard"})
                self.assertEqual(status, 200, raw)
                doc = evidence(base)
                self.assertEqual(doc["profile"]["total"], 1)
                self.assertNotIn(obs_a["id"],
                                 [row["id"] for row in doc["observations"]])
                self.assertEqual(doc["excluded"]["discarded"], 1)

                # Editar el turno de la sesión invalida la cita afectada.
                status, raw, _ = http("GET", base + "/api/studio/state")
                fresh = json_of(raw)
                session_b = next(row for row in fresh["state"]["history"]
                                 if row["id"] == "rev-b")
                # La evidencia de rev-b sigue válida antes de la edición.
                self.assertEqual(fresh["profile"] if "profile" in fresh else None, None)
                session_version = fresh["versions"]["sessions"]["sesion-b"]
                edited_session = session("sesion-b", ["Ready?", "I work well."])
                status, raw, _ = post(base, "/api/studio/state", {
                    "state": {"sessions": [edited_session]},
                    "expected_versions": {"sessions": {"sesion-b": session_version}},
                })
                self.assertEqual(status, 200, raw)
                doc = evidence(base)
                self.assertEqual(doc["profile"]["total"], 0)
                self.assertEqual(doc["excluded"]["invalid"], 1)
                self.assertEqual(doc["excluded"]["discarded"], 1)

    def test_criterion_3_save_expression_twice_no_duplicate_and_failure_keeps_suggestion(self):
        lines = ["Tell me.", "I works good under pressure."]
        item_a = item(1, "I works good", category="error", better="I work well",
                      phrase="work well", cue="Valora un resultado.")
        with TestEnv(agent_fixture=None) as env:
            seed({
                "sessions": [session("sesion-1", lines)],
                "history": [review("rev-1", "sesion-1", [item_a])],
            })
            with run_server(env) as base:
                obs, _ = first_observation(base, "rev-1")
                status, raw, _ = post(base, "/api/studio/card", {
                    "phrase": "work well", "cue": "Valora un resultado.",
                })
                self.assertEqual(status, 200, raw)
                first = json_of(raw)
                self.assertFalse(first["duplicate"])
                card_id = first["card"]["id"]
                self.assertEqual(first["card"]["phrase"], "work well")

                status, raw, _ = post(base, "/api/studio/card", {
                    "phrase": "  Work   Well ", "cue": "Otra pista",
                })
                self.assertEqual(status, 200, raw)
                second = json_of(raw)
                self.assertTrue(second["duplicate"])
                self.assertEqual(second["card"]["id"], card_id)
                self.assertEqual(second["card"]["cue"], "Valora un resultado.")
                status, raw, _ = http("GET", base + "/api/studio/state")
                state = json_of(raw)["state"]
                self.assertEqual(len(state["cards"]), 1)
                self.assertEqual(state["cards"][0]["id"], card_id)
                self.assertEqual(state["history"][0]["observations"][0]["id"],
                                 obs["id"])
                self.assertEqual(state["history"][0]["observations"][0]["decision"],
                                 "open")

                # Un fallo de escritura (petición inválida) no consume la sugerencia.
                status, raw, _ = post(base, "/api/studio/card", {
                    "phrase": "", "cue": "Pista",
                })
                self.assertEqual(status, 422)
                self.assertEqual(json_of(raw)["error"], "invalid_card")
                status, raw, _ = http("GET", base + "/api/studio/state")
                state = json_of(raw)["state"]
                self.assertEqual(len(state["cards"]), 1)
                view = state["history"][0]["observations"][0]
                self.assertEqual(view["id"], obs["id"])
                self.assertTrue(view["included"])
                self.assertTrue(view["valid"])

    def test_card_write_failure_keeps_suggestion_available(self):
        lines = ["Tell me.", "I works good under pressure."]
        item_a = item(1, "I works good", category="error", better="I work well",
                      phrase="work well", cue="Valora un resultado.")
        with TestEnv(agent_fixture=None) as env:
            seed({
                "sessions": [session("sesion-1", lines)],
                "history": [review("rev-1", "sesion-1", [item_a])],
            })
            with store.open_studio() as db:
                with patch.object(db, "ensure_card",
                                  side_effect=store.InvalidRecord("disco lleno")):
                    with self.assertRaises(store.InvalidRecord):
                        studio.add_card(db, {"phrase": "work well",
                                             "cue": "Valora un resultado."})
                state = studio.state_payload(db)["state"]
                self.assertEqual(state["cards"], [])
                suggestion = state["history"][0]["observations"][0]
                self.assertEqual(suggestion["id"],
                                 observations.observation_id("rev-1", 0))
                self.assertEqual(suggestion["decision"], "open")
                self.assertTrue(suggestion["included"])
                doc = studio.evidence_payload(db)
                self.assertEqual(doc["profile"]["total"], 1)
                self.assertEqual(doc["observations"][0]["phrase"], "work well")

    def test_criterion_4_legacy_ambiguous_long_dialogue_html_and_keyboard_contract(self):
        # Revisión antigua sin id de turno: una cita única se resuelve, una
        # repetida se marca ambigua, y un diálogo largo conserva contexto.
        legacy_lines = [
            "How was the call?",
            "I wait for the client and I say ready.",
            "And now?",
            "I wait for the client and I say <b>ready</b>.",
        ]
        legacy_review = review("rev-old", "sesion-old", [
            {"said": "I wait for the client", "better": "I'll wait for the client",
             "why": "Futuro.", "phrase": "wait for", "cue": "Espera a alguien."},
        ])
        long_lines = []
        for index in range(40):
            long_lines.append("Question %d?" % index)
            long_lines.append("Answer %d about <em>work</em>." % index)
        long_lines[-1] = "My final <i>answer</i> is ready."
        long_item = item(len(long_lines) - 1, "final <i>answer</i> is ready",
                         category="optional", better="My final answer is ready.",
                         phrase="final answer", cue="Cierra una reunión.")
        unique_quote = "I say ready."
        unique_review = review("rev-unique", "sesion-old", [
            {"said": unique_quote, "better": "I'll say ready.",
             "why": "Futuro.", "phrase": "say ready", "cue": "Responde."},
        ])
        html_quote = '<img src=x onerror="alert(1)">I works good'
        html_lines = ["Tell me.", html_quote + " under pressure."]
        html_item = item(1, html_quote, category="error", better="I work well")
        html_review = review("rev-html", "sesion-html", [html_item])

        with TestEnv(agent_fixture=None) as env:
            seed({
                "sessions": [
                    session("sesion-old", legacy_lines),
                    session("sesion-long", long_lines),
                    session("sesion-html", html_lines),
                ],
                "history": [
                    legacy_review,
                    unique_review,
                    review("rev-long", "sesion-long", [long_item]),
                    html_review,
                ],
            })
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200, raw)
                rows = {row["id"]: row for row in json_of(raw)["state"]["history"]}
                ambiguous = rows["rev-old"]["observations"][0]
                self.assertEqual(ambiguous["status"], "ambiguous")
                self.assertTrue(ambiguous["citation"]["ambiguous"])
                self.assertFalse(ambiguous["included"])
                self.assertEqual(len(ambiguous["citation"]["candidates"]), 2)
                # La lectura de items antiguos se conserva.
                self.assertEqual(rows["rev-old"]["items"][0]["said"],
                                 "I wait for the client")

                unique = rows["rev-unique"]["observations"][0]
                self.assertTrue(unique["citation"]["legacy"])
                self.assertTrue(unique["valid"])
                self.assertEqual(unique["citation"]["turn"], 1)
                self.assertEqual(unique["citation"]["previous"],
                                 "How was the call?")

                long_view = rows["rev-long"]["observations"][0]
                self.assertTrue(long_view["valid"])
                self.assertEqual(long_view["citation"]["turn"], len(long_lines) - 1)
                self.assertEqual(long_view["citation"]["previous"],
                                 long_lines[-2])
                self.assertEqual(long_view["citation"]["content"],
                                 "My final <i>answer</i> is ready.")

                html_view = rows["rev-html"]["observations"][0]
                self.assertEqual(html_view["original"], html_quote)
                self.assertEqual(rows["rev-html"]["items"][0]["quote"], html_quote)

                doc = evidence(base)
                ids = {row["id"] for row in doc["observations"]}
                self.assertNotIn(ambiguous["id"], ids)
                self.assertIn(unique["id"], ids)
                self.assertIn(long_view["id"], ids)
                self.assertEqual(doc["excluded"]["ambiguous"], 1)

                # La consulta de evidencias no rompe con respuestas mal formadas.
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": "no-existe", "action": "discard"})
                self.assertEqual(status, 404)
                self.assertEqual(json_of(raw)["error"], "observation_not_found")
                status, raw, _ = post(base, "/api/studio/observation", {})
                self.assertEqual(status, 422)
                self.assertEqual(json_of(raw)["error"], "invalid_observation")
                status, raw, _ = post(base, "/api/studio/observation",
                                      {"id": unique["id"], "action": "raro"})
                self.assertEqual(status, 422)
                self.assertEqual(json_of(raw)["error"], "invalid_observation")
                status, raw, _ = http("GET", base + "/api/studio/evidence")
                self.assertEqual(status, 200)

        source = STUDIO_JS.read_text(encoding="utf-8")
        css = STUDIO_CSS.read_text(encoding="utf-8")
        # Todos los textos del modelo se pintan con esc() dentro de la observación.
        start = source.index("function observationCard")
        end = source.index("function review(r)", start)
        card = source[start:end]
        for field in ("quote", "better", "why", "previous", "turnContent",
                      "corrected", "typeLabel", "statusText", "obsId"):
            self.assertIn("esc(%s)" % field, card, field)
        self.assertNotIn("<strong>${quote}", card)
        self.assertNotIn("<strong>${better}", card)
        dialogue_block = source[source.index("function review(r)"):
                                source.index("function library()")]
        self.assertIn("esc(line)", dialogue_block)
        self.assertIn("review-dialogue", dialogue_block)
        self.assertIn("overflow:auto", css.replace(" ", ""))
        self.assertIn(":focus-visible", css)
        # Botones reales (teclado) y campo de corrección etiquetado.
        self.assertIn("observe-accept", card)
        self.assertIn("observe-discard", card)
        self.assertIn("observe-undo", card)
        self.assertIn("observe-asr", card)
        self.assertIn("observe-correct", card)
        self.assertIn('for="correction-', card)
        self.assertIn("const button =", source)
        self.assertIn("<button data-action=", source)
        # Guardar la expresión es explícito y usa el endpoint idempotente.
        self.assertIn("/api/studio/card", source)
        self.assertIn("await fetchJson('/api/studio/card'", source)
        self.assertIn("db.cards.push(stored)", source)


if __name__ == "__main__":
    unittest.main()
