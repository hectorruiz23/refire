"""RF-29: recuperar vocabulario con pistas graduadas.

Los criterios se prueban contra el servidor real con reloj fijo, datos ficticios
y sin red ni modelo. La presentación inicial nunca incluye la expresión objetivo;
las pistas se persisten para sobrevivir a una recarga y el cierre del intento es
idempotente.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import recall, srs

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

NOW = 1_700_000_000_000
DAY = 86_400_000
MINUTE = 60_000
TARGET = "rule out the database"
CUE = "descartar la base de datos"


def card(card_id="c-rule", phrase=TARGET, cue=CUE, *, due=None, level=0,
         alternatives=None, **extra):
    data = {
        "id": card_id,
        "phrase": phrase,
        "cue": cue,
        "level": level,
        "uses": 0,
        "due": NOW if due is None else due,
        "created_at": NOW,
        "updated_at": NOW,
    }
    if alternatives:
        data["alternatives"] = list(alternatives)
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


def stored_card(base, card_id="c-rule"):
    return next(row for row in get_state(base)["state"]["cards"]
                if row["id"] == card_id)


def recall_get(base, card_id="c-rule"):
    status, raw, _ = http("GET", base + "/api/studio/recall?card_id=" + card_id)
    assert status == 200, raw
    return json_of(raw)


def recall_post(base, payload):
    status, raw, _ = http("POST", base + "/api/studio/recall", payload=payload)
    return status, json_of(raw) if raw else None


def start(base, card_id="c-rule", now=NOW, force_new=False, payload=None):
    body = {"action": "start", "card_id": card_id, "now": now}
    if force_new:
        body["force_new"] = True
    body.update(payload or {})
    status, doc = recall_post(base, body)
    assert status == 200, doc
    return doc


def answer(base, attempt_id, text, *, now=NOW, card_id="c-rule", **extra):
    body = {"action": "answer", "attempt_id": attempt_id, "card_id": card_id,
            "answer": text, "now": now}
    body.update(extra)
    return recall_post(base, body)


class RecallUnitTests(unittest.TestCase):
    def test_single_word_omits_first_word_hint_and_situation_redacts_phrase(self):
        multi = card()
        self.assertFalse(recall.is_single_word(TARGET))
        levels = [hint["level"] for hint in recall.hint_plan(multi)]
        self.assertEqual(levels, [1, 2, 3])
        solution = recall.reveal_hint(multi, 3)
        self.assertIn(TARGET, solution["text"])
        self.assertIn(TARGET, solution["example"])

        single = card("c-word", "run", "descartar una hipótesis rápido")
        self.assertTrue(recall.is_single_word("run"))
        labels = [hint["label"] for hint in recall.hint_plan(single)]
        self.assertNotIn("Primera palabra", labels)
        self.assertEqual([hint["level"] for hint in recall.hint_plan(single)], [1, 3])
        # Pedir el nivel 2 en una palabra salta a la solución, nunca muestra «run…».
        self.assertEqual(recall.normalize_level(single, 2), 3)
        self.assertEqual(recall.next_hint_level(single, 1), 3)
        leaked = recall.reveal_hint(single, 2)
        self.assertEqual(leaked["level"], 3)
        self.assertNotIn("empieza por", leaked["text"])

        situation = recall.safe_situation(card(
            phrase="rule out the database",
            cue="We should rule out the database before Friday.",
        ))
        self.assertNotIn(TARGET.lower(), situation.lower())
        self.assertFalse(recall.evidence.contains_phrase(TARGET, situation))

    def test_schedule_matches_studio_calendar_and_caps_upper_interval(self):
        card_state = {"level": 0, "due": NOW}
        expected_days = [1, 3, 7, 14, 30, 30]
        expected_due = [1, 3, 7, 14, 30, 30]
        for index, days in enumerate(expected_days):
            plan = recall.schedule(card_state, True, NOW + index * DAY)
            self.assertEqual(plan["level_after"], index + 1)
            self.assertEqual(plan["interval_days"], days)
            self.assertEqual(plan["due_after"], NOW + index * DAY + expected_due[index] * DAY)
            card_state = {"level": plan["level_after"], "due": plan["due_after"]}
        lapse = recall.schedule(card_state, False, NOW + 10 * DAY)
        self.assertEqual(lapse["level_after"], 0)
        self.assertEqual(lapse["due_after"], NOW + 10 * DAY + 10 * MINUTE)
        # El calendario clásico no cambia.
        self.assertEqual(srs.INTERVALS, {1: 1, 2: 3})

    def test_self_assessment_normalization(self):
        self.assertEqual(recall.normalize_self_assessment("lo recordé"),
                         {"communication": None, "retrieval": True})
        self.assertEqual(recall.normalize_self_assessment("necesito repasar"),
                         {"communication": None, "retrieval": False})
        self.assertEqual(
            recall.normalize_self_assessment({"communication": True, "retrieval": False}),
            {"communication": True, "retrieval": False},
        )
        with self.assertRaises(ValueError):
            recall.normalize_self_assessment("quizás")


class RecallApiTests(unittest.TestCase):
    def test_criterion_1_presentation_hides_target_accepts_literal_and_alternative_communication(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"cards": [
                    card(),
                    card("c-alt", TARGET, CUE, alternatives=["exclude the database"]),
                ]})
                doc = recall_get(base, "c-rule")
                dumped = json.dumps(doc, ensure_ascii=False).lower()
                self.assertNotIn(TARGET.lower(), dumped)
                self.assertEqual(doc["situation"], CUE)
                self.assertFalse(doc["single_word"])
                self.assertEqual([h["label"] for h in doc["hints"]],
                                 ["Pista de significado", "Primera palabra",
                                  "Solución completa con ejemplo"])
                attempt_id = doc["attempt"]["id"]

                status, result = answer(base, attempt_id, "Rule out the database.")
                self.assertEqual(status, 200, result)
                self.assertEqual(result["attempt"]["status"], "answered")
                self.assertEqual(result["attempt"]["first_answer"], "Rule out the database.")
                self.assertEqual(result["attempt"]["max_clue"], 0)
                self.assertTrue(result["result"]["ok"])
                self.assertTrue(result["result"]["literal"])
                self.assertEqual(result["result"]["kind"], "recognition")
                self.assertEqual(result["result"]["origin"], "recall_card")
                self.assertEqual(result["result"]["level_after"], 1)
                self.assertEqual(result["result"]["due_after"], NOW + DAY)
                stored = stored_card(base, "c-rule")
                self.assertEqual(stored["due"], NOW + DAY)
                self.assertEqual(stored["level"], 1)
                self.assertEqual(stored["summary"]["counts"]["spontaneous"], 0)
                self.assertEqual(stored["evidence"][0]["kind"], "recognition")
                self.assertFalse(any(row["kind"] == "spontaneous"
                                     for row in stored["evidence"]))

                # «It cannot be the database» comunica la idea, no es literal y
                # permite un segundo intento que conserva la primera respuesta.
                before = stored_card(base, "c-rule")
                doc = start(base, "c-rule", now=NOW + 1000, force_new=True)
                attempt_id = doc["attempt"]["id"]
                status, retry = answer(base, attempt_id, "It cannot be the database",
                                       now=NOW + 2000)
                self.assertEqual(status, 200, retry)
                self.assertEqual(retry["attempt"]["status"], "open")
                self.assertTrue(retry["needs_retrieval"])
                self.assertTrue(retry["evaluation"]["communication"])
                self.assertFalse(retry["evaluation"]["literal"])
                # La presentación abierta sigue sin revelar la expresión objetivo.
                self.assertNotIn(TARGET.lower(),
                                 json.dumps(retry["recall"], ensure_ascii=False).lower())
                after_open = stored_card(base, "c-rule")
                self.assertEqual(after_open["due"], before["due"])
                self.assertEqual(after_open["level"], before["level"])
                self.assertEqual(after_open["version"], before["version"])
                self.assertEqual(len(after_open["evidence"]), len(before["evidence"]))

                status, recovered = answer(base, attempt_id, TARGET, now=NOW + 3000)
                self.assertEqual(status, 200, recovered)
                self.assertEqual(recovered["attempt"]["status"], "answered")
                self.assertEqual(recovered["attempt"]["first_answer"],
                                 "It cannot be the database")
                self.assertEqual(recovered["attempt"]["final_answer"], TARGET)
                self.assertTrue(recovered["result"]["literal"])

                # Una alternativa configurada se admite sin atribuir el uso literal.
                doc = start(base, "c-alt", now=NOW + 4000)
                status, alt = answer(base, doc["attempt"]["id"],
                                     "We should exclude the database.", now=NOW + 5000,
                                     card_id="c-alt")
                self.assertEqual(status, 200, alt)
                self.assertTrue(alt["evaluation"]["alternative"])
                self.assertTrue(alt["evaluation"]["communication"])
                status, alt_done = answer(base, doc["attempt"]["id"],
                                          "We should exclude the database.",
                                          now=NOW + 6000, card_id="c-alt", finish=True)
                self.assertEqual(status, 200, alt_done)
                self.assertEqual(alt_done["attempt"]["status"], "answered")
                alt_result = alt_done["result"]
                self.assertFalse(alt_result["literal"])
                self.assertTrue(alt_result["communication"])
                self.assertEqual(alt_result["kind"], "recognition")
                self.assertEqual(alt_result["origin"], "valid_alternative")
                self.assertEqual(alt_result["outcome"], "achieved")
                self.assertEqual(alt_result["matched_text"], "exclude the database")
                self.assertEqual(alt_result["level_after"], 0)
                self.assertEqual(alt_result["due_after"], NOW + 6000 + 10 * MINUTE)
                alt_card = stored_card(base, "c-alt")
                self.assertEqual(alt_card["evidence"][0]["matched_text"],
                                 "exclude the database")
                self.assertFalse(alt_card["evidence"][0]["used_expression"])

    def test_criterion_2_hint_reload_records_assisted_and_solution_never_spontaneous(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"cards": [card()]})
                doc = recall_get(base, "c-rule")
                attempt_id = doc["attempt"]["id"]
                status, hinted = recall_post(base, {
                    "action": "hint", "attempt_id": attempt_id, "card_id": "c-rule",
                    "now": NOW + 1000,
                })
                self.assertEqual(status, 200, hinted)
                self.assertEqual(hinted["attempt"]["max_clue"], 1)
                self.assertEqual(hinted["current_hint"]["kind"], "meaning")
                self.assertNotIn(TARGET.lower(),
                                 json.dumps(hinted["recall"], ensure_ascii=False).lower())
                before = stored_card(base, "c-rule")
                # Recarga: se retoma el mismo intento con la pista pedida.
                reloaded = recall_get(base, "c-rule")
                self.assertEqual(reloaded["attempt"]["id"], attempt_id)
                self.assertEqual(reloaded["attempt"]["max_clue"], 1)
                self.assertEqual(reloaded["current_hint"]["kind"], "meaning")
                self.assertNotIn(TARGET.lower(),
                                 json.dumps(reloaded["recall"], ensure_ascii=False).lower())
                self.assertEqual(stored_card(base, "c-rule")["due"], before["due"])

                status, done = answer(base, attempt_id, TARGET, now=NOW + 2000)
                self.assertEqual(status, 200, done)
                self.assertTrue(done["result"]["kind"] == "assisted")
                self.assertEqual(done["result"]["max_clue"], 1)
                self.assertFalse(done["result"]["ok"])
                self.assertEqual(done["result"]["level_after"], 0)
                self.assertEqual(done["result"]["due_after"], NOW + 2000 + 10 * MINUTE)
                stored = stored_card(base, "c-rule")
                self.assertEqual(stored["evidence"][0]["kind"], "assisted")
                self.assertEqual(stored["evidence"][0]["max_clue"], 1)
                self.assertEqual(stored["summary"]["counts"]["assisted"], 1)
                self.assertEqual(stored["summary"]["counts"]["spontaneous"], 0)
                self.assertEqual(stored["summary"]["counts"]["recognition"], 0)

                # Mostrar la solución nunca modifica la tarjeta por sí solo y,
                # si después se responde, queda como uso asistido, no espontáneo.
                doc = start(base, "c-rule", now=NOW + 3000, force_new=True)
                attempt_id = doc["attempt"]["id"]
                for expected_level in (1, 2, 3):
                    status, hinted = recall_post(base, {
                        "action": "hint", "attempt_id": attempt_id, "card_id": "c-rule",
                        "now": NOW + 3000 + expected_level,
                    })
                    self.assertEqual(status, 200, hinted)
                    self.assertEqual(hinted["attempt"]["max_clue"], expected_level)
                self.assertEqual(hinted["current_hint"]["kind"], "solution")
                self.assertIn(TARGET, hinted["current_hint"]["text"])
                self.assertIn("Example:", hinted["current_hint"]["example"])
                unchanged = stored_card(base, "c-rule")
                self.assertEqual(unchanged["due"], stored["due"])
                self.assertEqual(unchanged["level"], stored["level"])
                self.assertEqual(len(unchanged["evidence"]), len(stored["evidence"]))
                reloaded = recall_get(base, "c-rule")
                self.assertEqual(reloaded["attempt"]["max_clue"], 3)
                self.assertEqual(reloaded["solution"]["phrase"], TARGET)
                self.assertIn(TARGET, reloaded["current_hint"]["text"])

                status, shown = answer(base, attempt_id, TARGET, now=NOW + 4000)
                self.assertEqual(status, 200, shown)
                self.assertEqual(shown["result"]["kind"], "assisted")
                self.assertEqual(shown["result"]["origin"], "solution_shown")
                self.assertEqual(shown["result"]["max_clue"], 3)
                self.assertFalse(shown["result"]["ok"])
                self.assertEqual(shown["result"]["due_after"], NOW + 4000 + 10 * MINUTE)
                stored = stored_card(base, "c-rule")
                self.assertFalse(any(row["kind"] == "spontaneous" for row in stored["evidence"]))
                self.assertFalse(any(row["origin"] == "observed" for row in stored["evidence"]))
                self.assertEqual(stored["summary"]["counts"]["spontaneous"], 0)
                self.assertEqual(stored["summary"]["counts"]["assisted"], 2)

    def test_criterion_3_double_submit_network_retry_and_reload_do_not_double_schedule(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"cards": [card()]})
                doc = recall_get(base, "c-rule")
                attempt_id = doc["attempt"]["id"]
                status, first = answer(base, attempt_id, TARGET, now=NOW + 1000)
                self.assertEqual(status, 200, first)
                self.assertFalse(first["duplicate"])
                snapshot = stored_card(base, "c-rule")
                state_before = get_state(base)["state"]
                self.assertEqual(snapshot["due"], NOW + 1000 + DAY)
                self.assertEqual(snapshot["level"], 1)
                self.assertEqual(len(snapshot["evidence"]), 1)

                # Doble envío / reintento de red con el mismo intento.
                for offset in (0, 1000, 5000):
                    status, second = answer(base, attempt_id, TARGET, now=NOW + 1000 + offset)
                    self.assertEqual(status, 200, second)
                    self.assertTrue(second["duplicate"])
                    self.assertEqual(second["attempt"]["id"], attempt_id)
                    self.assertEqual(second["attempt"]["due_after"], snapshot["due"])
                    after = stored_card(base, "c-rule")
                    self.assertEqual(after["due"], snapshot["due"])
                    self.assertEqual(after["level"], snapshot["level"])
                    self.assertEqual(after["version"], snapshot["version"])
                    self.assertEqual(len(after["evidence"]), 1)
                # Recarga: GET devuelve el resultado ya guardado sin tocar la tarjeta.
                for _ in range(2):
                    reloaded = recall_get(base, "c-rule")
                    self.assertEqual(reloaded["attempt"]["id"], attempt_id)
                    self.assertEqual(reloaded["attempt"]["status"], "answered")
                    self.assertEqual(reloaded["attempt"]["due_after"], snapshot["due"])
                    after = stored_card(base, "c-rule")
                    self.assertEqual(after["due"], snapshot["due"])
                    self.assertEqual(after["version"], snapshot["version"])
                    self.assertEqual(len(after["evidence"]), 1)
                # El intento también se puede consultar explícitamente por id.
                status, raw, _ = http("GET", base + "/api/studio/recall?card_id=c-rule&attempt_id=" + attempt_id)
                self.assertEqual(status, 200, raw)
                self.assertEqual(json_of(raw)["attempt"]["status"], "answered")
                # Persistencia en SQLite: el estado global conserva un solo cambio.
                final_state = get_state(base)["state"]
                self.assertEqual(final_state["cards"], state_before["cards"])
                self.assertEqual(len(stored_card(base, "c-rule")["evidence"]), 1)

    def test_criterion_4_fixed_clock_intervals_lapse_and_upper_bound(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"cards": [card(due=NOW)]})
                moment = NOW
                expected = [(1, 1), (2, 3), (3, 7), (4, 14), (5, 30), (6, 30)]
                for level_after, days in expected:
                    doc = start(base, "c-rule", now=moment, force_new=True)
                    status, done = answer(base, doc["attempt"]["id"], TARGET, now=moment)
                    self.assertEqual(status, 200, done)
                    self.assertTrue(done["result"]["ok"])
                    self.assertEqual(done["result"]["level_after"], level_after)
                    self.assertEqual(done["result"]["interval_days"], days)
                    self.assertEqual(done["result"]["due_after"], moment + days * DAY)
                    stored = stored_card(base, "c-rule")
                    self.assertEqual(stored["level"], level_after)
                    self.assertEqual(stored["due"], moment + days * DAY)
                    moment = moment + days * DAY

                # Olvido: un fallo sin pista reinicia nivel y vuelve a 10 minutos.
                doc = start(base, "c-rule", now=moment, force_new=True)
                status, lapse = answer(base, doc["attempt"]["id"], "I don't know",
                                       now=moment, finish=True)
                self.assertEqual(status, 200, lapse)
                self.assertFalse(lapse["result"]["ok"])
                self.assertEqual(lapse["result"]["kind"], "recognition")
                self.assertEqual(lapse["result"]["outcome"], "not_recognized")
                self.assertEqual(lapse["result"]["level_before"], 6)
                self.assertEqual(lapse["result"]["level_after"], 0)
                self.assertIsNone(lapse["result"]["interval_days"])
                self.assertEqual(lapse["result"]["due_after"], moment + 10 * MINUTE)
                stored = stored_card(base, "c-rule")
                self.assertEqual(stored["level"], 0)
                self.assertEqual(stored["due"], moment + 10 * MINUTE)

                # Tras el fallo, el siguiente acierto vuelve al primer intervalo.
                moment = moment + 10 * MINUTE
                doc = start(base, "c-rule", now=moment, force_new=True)
                status, again = answer(base, doc["attempt"]["id"], TARGET, now=moment)
                self.assertEqual(status, 200, again)
                self.assertTrue(again["result"]["ok"])
                self.assertEqual(again["result"]["level_after"], 1)
                self.assertEqual(again["result"]["due_after"], moment + DAY)

                # Si el micrófono falla, el mismo flujo acepta texto por API y la
                # interfaz conserva el cuadro de texto como alternativa.
                source = STUDIO_JS.read_text(encoding="utf-8")
                for text in ("recall-answer", "recall-mic", "Escribe tu respuesta",
                             "Si falla el micrófono puedes escribir tu respuesta"):
                    self.assertIn(text, source, text)
                css = STUDIO_CSS.read_text(encoding="utf-8")
                for selector in (".recall-situation-card", ".recall-answer-card",
                                 ".recall-result", ".recall-hint"):
                    self.assertIn(selector, css)

    def test_single_word_skips_first_word_hint_end_to_end_and_abandon_does_not_touch_card(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                single = card("c-word", "run", "descartar una hipótesis rápido")
                seed(base, {"cards": [single, card()]})
                doc = recall_get(base, "c-word")
                self.assertTrue(doc["single_word"])
                self.assertNotIn("Primera palabra", [h["label"] for h in doc["hints"]])
                self.assertNotIn("run", doc["situation"].lower().split())
                attempt_id = doc["attempt"]["id"]
                status, h1 = recall_post(base, {
                    "action": "hint", "attempt_id": attempt_id, "card_id": "c-word", "now": NOW,
                })
                self.assertEqual(status, 200, h1)
                self.assertEqual(h1["attempt"]["max_clue"], 1)
                self.assertEqual(h1["current_hint"]["kind"], "meaning")
                status, h3 = recall_post(base, {
                    "action": "hint", "attempt_id": attempt_id, "card_id": "c-word", "now": NOW + 1,
                })
                self.assertEqual(status, 200, h3)
                self.assertEqual(h3["attempt"]["max_clue"], 3)
                self.assertEqual(h3["current_hint"]["kind"], "solution")
                self.assertIn("run", h3["current_hint"]["text"])
                self.assertNotIn("empieza por", h3["current_hint"]["text"].lower())

                # Abandonar antes de responder no cambia due, nivel ni evidencias.
                before = stored_card(base, "c-word")
                status, abandoned = recall_post(base, {
                    "action": "abandon", "attempt_id": attempt_id, "card_id": "c-word",
                    "now": NOW + 2,
                })
                self.assertEqual(status, 200, abandoned)
                self.assertTrue(abandoned["abandoned"])
                after = stored_card(base, "c-word")
                self.assertEqual((after["due"], after["level"], after["version"]),
                                 (before["due"], before["level"], before["version"]))
                self.assertEqual(after["evidence"], [])
                # Abrir de nuevo crea un intento nuevo sin tocar la tarjeta.
                fresh = recall_get(base, "c-word")
                self.assertNotEqual(fresh["attempt"]["id"], attempt_id)
                self.assertEqual(fresh["attempt"]["max_clue"], 0)
                self.assertEqual(stored_card(base, "c-word")["due"], before["due"])

                # El intento abandonado no se puede responder.
                status, rejected = answer(base, attempt_id, "run", now=NOW + 3,
                                          card_id="c-word", finish=True)
                self.assertEqual(status, 422)
                self.assertEqual(rejected["error"], "invalid_recall")

    def test_self_assessment_is_saved_and_frontend_opens_recall_by_id_from_library_and_home(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"cards": [card()]})
                doc = recall_get(base, "c-rule")
                attempt_id = doc["attempt"]["id"]
                status, done = answer(base, attempt_id, TARGET, now=NOW + 1000)
                self.assertEqual(status, 200, done)
                status, assessed = recall_post(base, {
                    "action": "assess", "attempt_id": attempt_id, "card_id": "c-rule",
                    "self_assessment": {"communication": True, "retrieval": False},
                    "now": NOW + 2000,
                })
                self.assertEqual(status, 200, assessed)
                self.assertEqual(assessed["attempt"]["self_assessment"],
                                 {"communication": True, "retrieval": False})
                reloaded = recall_get(base, "c-rule")
                self.assertEqual(reloaded["attempt"]["self_assessment"],
                                 {"communication": True, "retrieval": False})
                # La autoevaluación no repite ni altera el vencimiento ya guardado.
                self.assertEqual(stored_card(base, "c-rule")["due"], NOW + 1000 + DAY)

                status, raw, _ = http("POST", base + "/api/studio/recall",
                                      payload={"action": "answer", "attempt_id": "no-existe",
                                               "answer": TARGET})
                self.assertEqual(status, 404)
                self.assertEqual(json_of(raw)["error"], "recall_not_found")
                status, raw, _ = http("POST", base + "/api/studio/recall",
                                      payload={"action": "answer", "attempt_id": attempt_id,
                                               "answer": "   ", "finish": True})
                self.assertEqual(status, 200)
                status, raw, _ = http("POST", base + "/api/studio/recall",
                                      payload={"action": "hint", "attempt_id": attempt_id,
                                               "level": 9})
                self.assertEqual(status, 200)  # ya respondido: devuelve el resultado

        source = STUDIO_JS.read_text(encoding="utf-8")
        self.assertIn("#recall?", source)
        self.assertIn("function recallView()", source)
        self.assertIn("function ensureRecall()", source)
        self.assertIn("/api/studio/recall", source)
        self.assertIn("openRecall(c.id, 'library')", source)
        self.assertIn("openRecall(db.cards[index].id, 'home')", source)
        self.assertIn("plannerActionById", source)
        start_block = source[source.index("case 'next-start':"):
                             source.index("case 'next-other':")]
        self.assertIn("openRecall(db.cards[index].id, 'home')", start_block)
        self.assertNotIn("return tutor(card.cue", start_block)
        recall_view = source[source.index("function recallView()"):
                             source.index("function endRecallRecording")]
        self.assertNotIn("c.phrase", recall_view)
        self.assertNotIn("card.phrase", recall_view)
        self.assertIn("esc(doc.situation)", recall_view)
        self.assertIn("recall-assess", source)
        self.assertIn("recall-abandon", source)
        self.assertIn('role="group" aria-label="Autoevaluación"', source)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        self.assertIn("@media(max-width:720px)", css)


if __name__ == "__main__":
    unittest.main()
