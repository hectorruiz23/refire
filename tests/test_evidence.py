"""RF-24: evidencias trazables de recuperación de expresiones en Mi inglés."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import evidence, store, studio

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"


def card(phrase, cue="Pista", **extra):
    now = 1_700_000_000_000
    data = {
        "id": extra.pop("id", "card-" + phrase.replace(" ", "-")),
        "phrase": phrase,
        "cue": cue,
        "level": extra.pop("level", 0),
        "uses": extra.pop("uses", 0),
        "due": extra.pop("due", now + 86_400_000),
        "created_at": now,
        "updated_at": now,
    }
    data.update(extra)
    return data


def session(session_id, turns, **extra):
    now = 1_700_000_100_000
    rows = []
    for index, item in enumerate(turns):
        if isinstance(item, tuple):
            author, content = item
            turn = {"author": author, "content": content, "created_at": now + index * 1000}
        else:
            turn = dict(item)
            turn.setdefault("author", "assistant" if index % 2 == 0 else "user")
            turn.setdefault("created_at", now + index * 1000)
        rows.append(turn)
    data = {
        "id": session_id,
        "title": "Sesión de prueba",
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
        "updated_at": now + len(turns) * 1000,
        "turns": rows,
    }
    data.update(extra)
    return data


def seed(base, state):
    status, raw, _ = http("POST", base + "/api/studio/state", payload={"state": state})
    assert status == 200, raw
    return json_of(raw)


def get_state(base):
    status, raw, _ = http("GET", base + "/api/studio/state")
    assert status == 200, raw
    return json_of(raw)


def card_state(base, card_id):
    return next(row for row in get_state(base)["state"]["cards"] if row["id"] == card_id)


class EvidenceUnitTests(unittest.TestCase):
    def test_phrase_matching_is_word_based_and_not_substring(self):
        self.assertTrue(evidence.contains_phrase("run", "I run the team."))
        self.assertFalse(evidence.contains_phrase("run", "I am running late."))
        self.assertFalse(evidence.contains_phrase("run", "The overrun was fixed."))
        self.assertTrue(evidence.contains_phrase("reach out", "I'll reach out later."))
        self.assertFalse(evidence.contains_phrase("reach out", "I reached out later."))

    def test_clue_and_status_aliases(self):
        self.assertEqual(evidence.normalize_kind("uso asistido"), "assisted")
        self.assertEqual(evidence.normalize_kind("recuperación solicitada"), "recall")
        self.assertEqual(evidence.normalize_status("dudosa"), "pending")
        self.assertEqual(evidence.normalize_clue("pista máxima"), 3)
        self.assertEqual(evidence.normalize_clue(None), 0)

    def test_derive_only_user_turns_and_pending_echo(self):
        cards = [card("run")]
        s = session("s-echo", [
            ("assistant", "I run operations every morning."),
            ("user", "I run operations every morning."),
        ])
        derived = evidence.derive_session_evidence(s, cards)
        self.assertEqual(len(derived), 1)
        self.assertEqual(derived[0]["kind"], "spontaneous")
        self.assertEqual(derived[0]["origin"], "interlocutor")
        self.assertEqual(derived[0]["status"], "pending")

        only_sam = session("s-sam", [
            ("assistant", "We run a daily stand-up."),
            ("user", "That sounds useful."),
        ])
        self.assertEqual(evidence.derive_session_evidence(only_sam, cards), [])

    def test_legacy_card_keeps_uses_and_level_without_fabricating_evidence(self):
        with TestEnv(agent_fixture=None) as env:
            with store.open_studio() as db:
                db.save_state({"cards": [card("reach out", uses=4, level=2)]})
                payload = studio.state_payload(db)["state"]
                stored = payload["cards"][0]
                self.assertEqual(stored["evidence"], [])
                self.assertEqual(stored["summary"]["total"], 0)
                self.assertEqual(stored["summary"]["legacy"], {"uses": 4, "level": 2})
                self.assertEqual(stored["uses"], 4)
                self.assertEqual(stored["level"], 2)
                self.assertEqual(stored["due"], 1_700_086_400_000)


class EvidenceApiTests(unittest.TestCase):
    def test_criterion_1_run_does_not_match_running_or_sam(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                data = seed(base, {
                    "cards": [card("run")],
                    "sessions": [
                        session("s-run", [
                            ("assistant", "I run the team."),
                            ("user", "I am running late today."),
                            ("assistant", "No problem."),
                            ("user", "The overrun was fixed."),
                        ]),
                        session("s-sam", [
                            ("assistant", "We run a daily review."),
                            ("user", "That sounds useful."),
                        ]),
                    ],
                })
                stored = data["state"]["cards"][0]
                self.assertEqual(stored["evidence"], [])
                self.assertEqual(stored["summary"]["counts"]["spontaneous"], 0)
                self.assertEqual(stored["summary"]["total"], 0)
                doc = json_of(http("GET", base + "/api/studio/evidence")[1])
                self.assertEqual(doc["cards"][0]["evidence"], [])
                self.assertEqual(doc["recovery_profile"]["total"], 0)

    def test_criterion_2_dedup_same_turn_and_isolated_clue(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                s = session("s-clue", [
                    ("assistant", "Tell me about the launch."),
                    ("user", "We prepared the plan carefully."),
                    ("assistant", "And then?"),
                    ("user", "I run a short rehearsal before the call."),
                ], clues={"1": 2})
                seed(base, {"cards": [card("run")], "sessions": [s]})
                first = card_state(base, "card-run")
                self.assertEqual(len(first["evidence"]), 1)
                item = first["evidence"][0]
                self.assertEqual(item["kind"], "spontaneous")
                self.assertEqual(item["turn"], 3)
                self.assertEqual(item["max_clue"], 0)
                self.assertEqual(first["summary"]["counts"]["spontaneous"], 1)
                self.assertEqual(first["summary"]["counts"]["assisted"], 0)

                # Procesar de nuevo el mismo turno no añade otra evidencia.
                seed(base, {"sessions": [s]})
                status, raw, _ = http(
                    "POST", base + "/api/studio/evidence",
                    payload={"action": "process", "session_id": "s-clue"},
                )
                self.assertEqual(status, 200, raw)
                processed = json_of(raw)
                self.assertEqual(len(processed["evidence"]), 1)
                self.assertEqual(processed["duplicates"], 1)
                self.assertEqual(processed["created"], 0)
                again = card_state(base, "card-run")
                self.assertEqual(len(again["evidence"]), 1)
                self.assertEqual(again["evidence"][0]["id"], item["id"])
                self.assertEqual(again["summary"]["counts"]["spontaneous"], 1)

                # Una pista en el mismo turno sí lo marca como uso asistido.
                assisted = session("s-assisted", [
                    ("assistant", "Go ahead."),
                    ("user", "I run the meeting with two slides."),
                ], clues={"1": 2})
                seed(base, {"sessions": [assisted]})
                third = card_state(base, "card-run")
                kinds = {(row["turn"], row["kind"], row["max_clue"])
                         for row in third["evidence"] if row["session_id"] == "s-assisted"}
                self.assertEqual(kinds, {(1, "assisted", 2)})

    def test_criterion_3_valid_alternative_achieves_without_attributing_use(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                data = seed(base, {
                    "cards": [card("run", alternatives=["lead", "manage"])],
                    "sessions": [session("s-target", [
                        ("assistant", "Tell me about your work."),
                        ("user", "I lead the team every day."),
                    ], kind="Repaso", target="run", remembered=True)],
                })
                stored = data["state"]["cards"][0]
                rows = stored["evidence"]
                self.assertTrue(any(row["kind"] == "recall" for row in rows))
                alternative = [row for row in rows if row["origin"] == "valid_alternative"]
                self.assertEqual(len(alternative), 1)
                self.assertEqual(alternative[0]["kind"], "recognition")
                self.assertEqual(alternative[0]["outcome"], "achieved")
                self.assertFalse(alternative[0]["used_expression"])
                self.assertEqual(alternative[0]["matched_text"], "lead")
                # No se atribuye uso espontáneo de la expresión buscada ni error.
                self.assertEqual(stored["summary"]["counts"]["spontaneous"], 0)
                self.assertEqual(stored["summary"]["counts"]["assisted"], 0)
                self.assertEqual(stored["summary"]["pending"], 0)
                self.assertEqual(stored["summary"]["dismissed"], 0)
                self.assertEqual(stored["uses"], 0)
                self.assertEqual(stored["level"], 0)

    def test_criterion_4_edit_delete_reload_summary_and_timeline(self):
        with TestEnv(agent_fixture=None) as env:
            s = session("s-edit", [
                ("assistant", "What did you do?"),
                ("user", "I run the weekly planning session."),
            ])
            with run_server(env) as base:
                data = seed(base, {"cards": [card("run")], "sessions": [s]})
                stored = data["state"]["cards"][0]
                row = stored["evidence"][0]
                evidence_id = row["id"]
                self.assertEqual(stored["summary"]["counts"]["spontaneous"], 1)
                self.assertEqual(len(stored["evidence"]), 1)

                status, raw, _ = http(
                    "POST", base + "/api/studio/evidence",
                    payload={"action": "edit", "id": evidence_id,
                             "kind": "assisted", "max_clue": 2,
                             "note": "Corregida por el alumno."},
                )
                self.assertEqual(status, 200, raw)
                edited = json_of(raw)
                self.assertEqual(edited["evidence"]["kind"], "assisted")
                self.assertEqual(edited["evidence"]["note"], "Corregida por el alumno.")
                self.assertEqual(edited["summary"]["counts"]["spontaneous"], 0)
                self.assertEqual(edited["summary"]["counts"]["assisted"], 1)
                self.assertEqual(edited["card_evidence"][0]["kind"], "assisted")

            # Recargar/reiniciar conserva la corrección.
            with run_server(env) as base:
                reloaded = card_state(base, "card-run")
                self.assertEqual(reloaded["evidence"][0]["kind"], "assisted")
                self.assertEqual(reloaded["evidence"][0]["max_clue"], 2)
                self.assertEqual(reloaded["evidence"][0]["note"], "Corregida por el alumno.")
                self.assertEqual(reloaded["summary"]["counts"]["assisted"], 1)

                status, raw, _ = http(
                    "POST", base + "/api/studio/evidence",
                    payload={"action": "delete", "id": evidence_id},
                )
                self.assertEqual(status, 200, raw)
                deleted = json_of(raw)
                self.assertTrue(deleted["deleted"])
                self.assertEqual(deleted["summary"]["total"], 0)
                self.assertEqual(deleted["summary"]["counts"]["assisted"], 0)
                self.assertEqual(deleted["card_evidence"], [])
                after = card_state(base, "card-run")
                self.assertEqual(after["evidence"], [])
                self.assertEqual(after["summary"]["total"], 0)
                doc = json_of(http("GET", base + "/api/studio/evidence")[1])
                self.assertEqual(doc["recoveries"], [])
                self.assertEqual(doc["recovery_profile"]["total"], 0)

    def test_confirm_doubtful_match_and_invalid_errors(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                sentence = "We should run this by the client."
                data = seed(base, {
                    "cards": [card("run")],
                    "sessions": [session("s-doubt", [
                        ("assistant", sentence),
                        ("user", sentence),
                    ])],
                })
                row = data["state"]["cards"][0]["evidence"][0]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["origin"], "interlocutor")
                self.assertEqual(data["state"]["cards"][0]["summary"]["pending"], 1)
                self.assertEqual(data["state"]["cards"][0]["summary"]["total"], 0)

                status, raw, _ = http(
                    "POST", base + "/api/studio/evidence",
                    payload={"id": row["id"], "action": "confirm"},
                )
                self.assertEqual(status, 200, raw)
                confirmed = json_of(raw)
                self.assertEqual(confirmed["evidence"]["status"], "confirmed")
                self.assertEqual(confirmed["summary"]["counts"]["spontaneous"], 1)

                status, raw, _ = http(
                    "POST", base + "/api/studio/evidence",
                    payload={"action": "delete", "id": "no-existe"},
                )
                self.assertEqual(status, 404)
                self.assertEqual(json_of(raw)["error"], "evidence_not_found")
                status, raw, _ = http(
                    "POST", base + "/api/studio/evidence",
                    payload={"action": "record", "card_id": "card-run", "kind": "raro"},
                )
                self.assertEqual(status, 422)
                self.assertEqual(json_of(raw)["error"], "invalid_evidence")

    def test_studio_js_removes_substring_count_and_exposes_editable_timeline(self):
        source = STUDIO_JS.read_text(encoding="utf-8")
        self.assertNotIn("words.includes(card.phrase.toLowerCase())", source)
        self.assertNotIn("card.uses++", source)
        self.assertIn("/api/studio/evidence", source)
        self.assertIn("Cronología editable", source)
        self.assertIn("Ver turno", source)
        self.assertIn("#progress?session=", source)
        self.assertIn("evidence-edit", source)
        self.assertIn("evidence-confirm", source)
        self.assertIn("evidence-delete", source)
        self.assertIn("evidence-save", source)
        self.assertIn("Pista máxima", source)
        self.assertIn("Tipo de tarea", source)
        self.assertIn("Vencimiento:", source)
        self.assertIn("Heredado:", source)
        finish_start = source.index("function finish(")
        finish_end = source.index("function endRecording(", finish_start)
        finish_body = source[finish_start:finish_end]
        self.assertIn("toSessionState(s, 'closed'", finish_body)
        self.assertIn("remembered", finish_body)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        self.assertIn(".evidence-timeline", css)
        self.assertIn(".evidence-edit", css)


if __name__ == "__main__":
    unittest.main()
