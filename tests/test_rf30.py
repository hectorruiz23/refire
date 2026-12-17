"""RF-30: reformular, explicar sin palabras y responder rápido.

Las tres actividades guiadas de Practicar se prueban contra el servidor real
con datos ficticios, reloj fijo y sin red ni modelo. La evaluación es local,
cada intento deja una observación y el segundo intento queda vinculado.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import planner, practice

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

NOW = 1_700_000_000_000


def get_practice(base, query=""):
    status, raw, _ = http("GET", base + "/api/studio/practice" + query)
    assert status == 200, raw
    return json_of(raw)


def post_practice(base, payload):
    status, raw, _ = http("POST", base + "/api/studio/practice", payload=payload)
    return status, json_of(raw) if raw else None


def start_activity(base, activity, *, task=None, now=NOW, fresh=False):
    query = "?activity=" + activity + "&now=%d" % now
    if task:
        query += "&task=" + task
    if fresh:
        query += "&new=1"
    doc = get_practice(base, query)
    assert doc["session"], doc
    return doc["session"]


def answer(base, session_id, text, *, now=NOW, extra=None):
    payload = {"action": "answer", "session_id": session_id, "answer": text, "now": now}
    payload.update(extra or {})
    status, doc = post_practice(base, payload)
    assert status == 200, doc
    return doc


def reload_session(base, session_id):
    return get_practice(base, "?session_id=" + session_id)["session"]


class ReformulateApiTests(unittest.TestCase):
    def test_criterion_1_distinguishes_tone_from_meaning_and_links_both_attempts(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                doc = start_activity(base, "reformulate")
                self.assertEqual(doc["activity"], "reformulate")
                self.assertEqual(doc["target_register"], "casual")
                self.assertTrue(doc["brief_mode"])
                self.assertIn("spoken", doc["modes"])
                self.assertIn("written", doc["modes"])

                first = answer(
                    base, doc["id"],
                    "I see it differently, honestly. We need more testing before Friday.",
                    now=NOW + 1000,
                )
                ev1 = first["evaluation"]
                self.assertTrue(ev1["meaning_preserved"])
                self.assertFalse(ev1["meaning_changed"])
                self.assertTrue(ev1["tone_changed"])
                self.assertEqual(ev1["register"], "casual")
                self.assertTrue(ev1["ok"])
                self.assertTrue(first["observation"])
                self.assertEqual(first["session"]["attempts"][0]["attempt_number"], 1)
                self.assertTrue(first["session"]["can_retry"])
                self.assertFalse(first["session"]["can_answer"])

                retry = post_practice(base, {
                    "action": "retry", "session_id": doc["id"], "now": NOW + 2000,
                })
                self.assertEqual(retry[0], 200, retry[1])
                second_prompt = retry[1]["session"]
                self.assertEqual(second_prompt["target_register"], "formal")
                self.assertTrue(second_prompt["can_answer"])
                self.assertNotEqual(second_prompt["prompt"], doc["prompt"])

                second = answer(
                    base, doc["id"],
                    "With all due respect, I have some concerns about launching without "
                    "testing. Could we delay the launch and ensure proper testing?",
                    now=NOW + 3000,
                )
                ev2 = second["evaluation"]
                self.assertTrue(ev2["meaning_preserved"])
                self.assertFalse(ev2["meaning_changed"])
                self.assertTrue(ev2["tone_changed"])
                self.assertEqual(ev2["register"], "formal")
                self.assertTrue(ev2["ok"])
                session = second["session"]
                self.assertEqual(len(session["attempts"]), 2)
                a1, a2 = session["attempts"]
                self.assertEqual(a2["previous_attempt_id"], a1["id"])
                self.assertEqual(a1["pair_id"], session["id"])
                self.assertEqual(a2["pair_id"], session["id"])
                comparison = session["comparison"]
                self.assertTrue(comparison["tone_changed"])
                self.assertFalse(comparison["meaning_changed"])
                self.assertTrue(comparison["meaning_preserved"])
                self.assertEqual(comparison["linked_attempt_ids"], [a1["id"], a2["id"]])
                self.assertEqual(comparison["first_attempt_id"], a1["id"])
                self.assertEqual(comparison["second_attempt_id"], a2["id"])

                # Los dos intentos sobreviven a una recarga vinculados.
                reloaded = reload_session(base, doc["id"])
                self.assertEqual(len(reloaded["attempts"]), 2)
                self.assertEqual(reloaded["attempts"][1]["previous_attempt_id"],
                                 reloaded["attempts"][0]["id"])
                self.assertEqual(reloaded["comparison"]["linked_attempt_ids"],
                                 [reloaded["attempts"][0]["id"],
                                  reloaded["attempts"][1]["id"]])

                # Cambiar el tono sin cambiar la intención no es cambiar el significado.
                # Un intento formal que expresa acuerdo sí cambia el significado.
                changed = start_activity(base, "reformulate", fresh=True, now=NOW + 4000)
                answer(base, changed["id"],
                       "Honestly mate, no way — I don't think this plan works without testing.",
                       now=NOW + 5000)
                post_practice(base, {
                    "action": "retry", "session_id": changed["id"], "now": NOW + 5500,
                })
                wrong = answer(
                    base, changed["id"],
                    "With all due respect, I completely agree with the plan and there are no concerns.",
                    now=NOW + 6000,
                )
                wrong_ev = wrong["evaluation"]
                self.assertTrue(wrong_ev["tone_changed"])
                self.assertTrue(wrong_ev["meaning_changed"])
                self.assertFalse(wrong_ev["meaning_preserved"])
                self.assertFalse(wrong_ev["ok"])
                self.assertIn("significado", wrong_ev["observation"])
                self.assertTrue(wrong["session"]["comparison"]["tone_changed"])
                self.assertTrue(wrong["session"]["comparison"]["meaning_changed"])

    def test_reformulate_accepts_natural_alternatives(self):
        task = practice.get_task("reformulate", "disagree")
        casual = practice.evaluate_reformulate(
            task, 0, "I'm not convinced, to be honest — it's way too risky to rush it."
        )
        self.assertTrue(casual["meaning_preserved"])
        self.assertTrue(casual["tone_changed"])
        self.assertTrue(casual["ok"])
        formal = practice.evaluate_reformulate(
            task, 1,
            "I would suggest reconsidering the launch date; testing is essential.",
            previous_attempt={"text": "I'm not convinced, to be honest.", "evaluation": casual},
        )
        self.assertTrue(formal["meaning_preserved"])
        self.assertTrue(formal["tone_changed"])
        self.assertFalse(formal["meaning_changed"])


class ExplainApiTests(unittest.TestCase):
    def test_criterion_2_whole_word_forbidden_and_corrected_transcript_is_reevaluated(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                doc = start_activity(base, "explain")
                self.assertEqual(doc["task_id"], "mortgage")
                self.assertEqual(doc["forbidden"], ["house", "bank"])
                self.assertIn("house", doc["prompt"])
                self.assertIn("bank", doc["prompt"])

                failed = answer(
                    base, doc["id"],
                    "A bank gives you money to buy a house over many years.",
                    now=NOW + 1000,
                )
                ev = failed["evaluation"]
                self.assertFalse(ev["ok"])
                self.assertEqual(set(ev["forbidden_used"]), {"house", "bank"})
                self.assertIn("palabra completa", ev["observation"])
                attempt_id = failed["attempt"]["id"]
                self.assertFalse(failed["attempt"]["corrected"])

                # Corregir la transcripción vuelve a evaluar el mismo intento.
                status, corrected = post_practice(base, {
                    "action": "correct", "session_id": doc["id"],
                    "attempt_id": attempt_id,
                    "text": "A lender gives you a long-term loan to buy a property, "
                            "repaid with interest over many years.",
                    "now": NOW + 2000,
                })
                self.assertEqual(status, 200, corrected)
                self.assertTrue(corrected["re_evaluated"])
                self.assertTrue(corrected["attempt"]["corrected"])
                self.assertEqual(corrected["attempt"]["id"], attempt_id)
                self.assertIn("bank", corrected["attempt"]["original_text"])
                self.assertTrue(corrected["evaluation"]["ok"])
                self.assertEqual(corrected["evaluation"]["forbidden_used"], [])
                reloaded = reload_session(base, doc["id"])
                stored = next(row for row in reloaded["attempts"] if row["id"] == attempt_id)
                self.assertTrue(stored["corrected"])
                self.assertTrue(stored["evaluation"]["ok"])
                self.assertEqual(stored["evaluation"]["forbidden_used"], [])

                # «bank» como palabra prohibida no invalida «banking», una palabra más larga.
                other = start_activity(base, "explain", fresh=True, now=NOW + 3000)
                banking = answer(
                    base, other["id"],
                    "Banking institutions offer a long-term loan so you can buy a "
                    "property and repay it over many years.",
                    now=NOW + 4000,
                )
                self.assertTrue(banking["evaluation"]["ok"])
                self.assertEqual(banking["evaluation"]["forbidden_used"], [])
                self.assertIn("banking", banking["evaluation"]["whole_word_ignored"])
                self.assertIn("banking", banking["evaluation"]["observation"])

                # Una corrección que introduce la palabra prohibida también se reevalúa.
                status, to_forbidden = post_practice(base, {
                    "action": "correct", "session_id": other["id"],
                    "attempt_id": banking["attempt"]["id"],
                    "text": "A bank gives a loan to buy a property over many years.",
                    "now": NOW + 5000,
                })
                self.assertEqual(status, 200, to_forbidden)
                self.assertFalse(to_forbidden["evaluation"]["ok"])
                self.assertEqual(to_forbidden["evaluation"]["forbidden_used"], ["bank"])

                # Mayúsculas y palabras más largas se deciden por palabras completas.
                task = practice.get_task("explain", "mortgage")
                self.assertTrue(practice.evaluate_explain(
                    task, "A banker arranges a long-term loan for a property."
                )["ok"])
                upper = practice.evaluate_explain(task, "The BANK gave us a loan for a property.")
                self.assertFalse(upper["ok"])
                self.assertEqual(upper["forbidden_used"], ["bank"])


class QuickApiTests(unittest.TestCase):
    def test_criterion_3_skip_does_not_add_error_and_abandon_stops_timer_and_mic(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                doc = start_activity(base, "quick")
                self.assertEqual(doc["activity"], "quick")
                self.assertTrue(doc["prep_optional"])
                self.assertEqual(doc["prep_seconds"], 15)
                self.assertTrue(doc["brief_mode"])
                self.assertEqual(doc["questions_total"], 3)
                self.assertEqual(doc["errors"], 0)
                self.assertEqual(doc["skipped"], 0)
                first_question = doc["prompt"]
                self.assertTrue(doc["questions"][0])
                self.assertNotEqual(doc["questions"][0], doc["questions"][1])

                skipped = post_practice(base, {
                    "action": "skip", "session_id": doc["id"], "now": NOW + 1000,
                })
                self.assertEqual(skipped[0], 200, skipped[1])
                self.assertTrue(skipped[1]["skipped"])
                session = skipped[1]["session"]
                self.assertEqual(session["summary"]["skipped"], 1)
                self.assertEqual(session["summary"]["errors"], 0)
                self.assertEqual(session["errors"], 0)
                self.assertEqual(session["skipped"], 1)
                self.assertFalse(session["attempts"][-1]["evaluation"]["error"])
                self.assertTrue(session["attempts"][-1]["evaluation"]["skipped"])
                self.assertNotEqual(session["prompt"], first_question)

                # Una respuesta vacía sí es un error; saltar la siguiente no lo aumenta.
                bad = answer(base, doc["id"], "I do not know.", now=NOW + 2000)
                self.assertTrue(bad["evaluation"]["error"])
                self.assertEqual(bad["session"]["summary"]["errors"], 1)
                self.assertEqual(bad["session"]["summary"]["skipped"], 1)
                moved = post_practice(base, {
                    "action": "next", "session_id": doc["id"], "now": NOW + 2500,
                })
                self.assertEqual(moved[0], 200, moved[1])
                self.assertEqual(moved[1]["session"]["summary"]["errors"], 1)
                self.assertEqual(moved[1]["session"]["summary"]["skipped"], 1)
                skipped_last = post_practice(base, {
                    "action": "skip", "session_id": doc["id"], "now": NOW + 3000,
                })
                self.assertEqual(skipped_last[0], 200, skipped_last[1])
                done = skipped_last[1]["session"]
                self.assertEqual(done["status"], "completed")
                self.assertEqual(done["summary"]["errors"], 1)
                self.assertEqual(done["summary"]["skipped"], 2)

                # Abandonar sale sin sumar error y detiene la actividad.
                other = start_activity(base, "quick", fresh=True, now=NOW + 4000)
                ok = answer(
                    base, other["id"],
                    "Last weekend I walked in the park with my sister.",
                    now=NOW + 5000,
                )
                self.assertTrue(ok["evaluation"]["ok"])
                abandoned = post_practice(base, {
                    "action": "abandon", "session_id": other["id"], "now": NOW + 6000,
                })
                self.assertEqual(abandoned[0], 200, abandoned[1])
                self.assertTrue(abandoned[1]["abandoned"])
                self.assertEqual(abandoned[1]["session"]["status"], "abandoned")
                self.assertEqual(abandoned[1]["session"]["summary"]["errors"], 0)
                self.assertEqual(abandoned[1]["session"]["summary"]["skipped"], 0)

        source = STUDIO_JS.read_text(encoding="utf-8")
        abandon_start = source.index("case 'practice-abandon':")
        abandon_end = source.index("case 'practice-help':", abandon_start)
        abandon = source[abandon_start:abandon_end]
        for text in ("stopPracticeTimer()", "endPracticeRecording(true)", "silence()"):
            self.assertIn(text, abandon, text)
        cleanup = source[source.index("function endPracticeRecording"):source.index("function startPracticeTimer")]
        self.assertIn("clearTimeout(practiceState.timer)", cleanup)
        self.assertIn("getTracks().forEach", cleanup)
        self.assertIn("stop()", cleanup)
        stop_timer = source[source.index("function stopPracticeTimer"):source.index("function endPracticeRecording")]
        self.assertIn("clearInterval(practiceState.prepTimer)", stop_timer)
        hash_change = source[source.index("window.onhashchange"):source.index("window.onpagehide")]
        self.assertIn("endPracticeRecording(true)", hash_change)
        self.assertIn("stopPracticeTimer()", hash_change)
        page_hide = source[source.index("window.onpagehide"):source.index("", source.index("window.onpagehide")) + 500]
        self.assertIn("endPracticeRecording(true)", page_hide)
        self.assertIn("stopPracticeTimer()", page_hide)
        for text in ("practice-timer", "practice-prep-skip", "Preparación opcional"):
            self.assertIn(text, source, text)


class PlannerAndKeyboardTests(unittest.TestCase):
    def test_criterion_4_three_activities_in_planner_and_keyboard_completion(self):
        fresh = planner.build(now=NOW)
        kinds = {action["kind"] for action in fresh["candidates"]}
        for kind in practice.ACTIVITY_ORDER:
            self.assertIn(kind, kinds)
            self.assertIn("activity:" + kind, fresh["order"])
        activities = fresh["activities"]
        self.assertEqual({row["kind"] for row in activities},
                         {"reformulate", "explain", "quick"})
        for row in activities:
            self.assertTrue(row["fits"])
            self.assertTrue(row["activity_id"])
            self.assertTrue(row["task_id"])
            self.assertIn("#practice?activity=", row["practice_route"])
            self.assertTrue(row["brief_mode"])
            self.assertTrue(row["written_available"])

        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/next?now=%d" % NOW)
                self.assertEqual(status, 200, raw)
                payload = json_of(raw)
                self.assertEqual({row["kind"] for row in payload["planner"]["activities"]},
                                 {"reformulate", "explain", "quick"})

                # Reformular completada por teclado/API con respuestas simuladas.
                reformulated = start_activity(base, "reformulate", fresh=True, now=NOW + 1000)
                answer(base, reformulated["id"],
                       "Honestly, I don't think this works without testing, mate.",
                       now=NOW + 1100)
                post_practice(base, {"action": "retry", "session_id": reformulated["id"],
                                     "now": NOW + 1200})
                answer(base, reformulated["id"],
                       "With all due respect, I have some concerns about the launch plan; "
                       "could we reconsider the date?",
                       now=NOW + 1300)
                status, done = post_practice(base, {
                    "action": "complete", "session_id": reformulated["id"],
                    "now": NOW + 1400,
                })
                self.assertEqual(status, 200, done)
                self.assertEqual(done["session"]["status"], "completed")
                self.assertEqual(len(done["session"]["attempts"]), 2)

                # Explicar sin palabras completada por teclado/API.
                explained = start_activity(base, "explain", fresh=True, now=NOW + 2000)
                answer(base, explained["id"],
                       "It is a long-term loan for a property, repaid with interest.",
                       now=NOW + 2100)
                status, done = post_practice(base, {
                    "action": "complete", "session_id": explained["id"],
                    "now": NOW + 2200,
                })
                self.assertEqual(status, 200, done)
                self.assertEqual(done["session"]["status"], "completed")

                # Rápidas completada por teclado/API con respuestas simuladas y un salto.
                quick = start_activity(base, "quick", fresh=True, now=NOW + 3000)
                answer(base, quick["id"], "I visited my family and cooked dinner.",
                       now=NOW + 3100)
                post_practice(base, {"action": "next", "session_id": quick["id"],
                                     "now": NOW + 3200})
                answer(base, quick["id"], "I use a map app because it saves time.",
                       now=NOW + 3300)
                post_practice(base, {"action": "next", "session_id": quick["id"],
                                     "now": NOW + 3400})
                status, done = post_practice(base, {
                    "action": "skip", "session_id": quick["id"], "now": NOW + 3500,
                })
                self.assertEqual(status, 200, done)
                session = done["session"]
                self.assertEqual(session["status"], "completed")
                self.assertEqual(session["summary"]["errors"], 0)
                self.assertEqual(session["summary"]["skipped"], 1)
                self.assertEqual(session["summary"]["attempts"], 3)

        source = STUDIO_JS.read_text(encoding="utf-8")
        implemented = source[source.index("const implementedKinds"):source.index("function isImplementedAction")]
        for kind in ("reformulate", "explain", "quick"):
            self.assertIn("'%s'" % kind, implemented)
        for text in (
            "function practiceView()", "practiceActivityCards()", "practice-answer",
            "practice-submit", "practice-mic", "practice-listen", "practice-help",
            "practice-skip", "practice-retry", "practice-correct", "practice-abandon",
            "Enviar intento", "Enviar segundo intento", "Segundo intento",
            "Términos prohibidos", "Saltar", "Salir", "Me he quedado en blanco",
            "doc.activities", "next-start", "location.hash = '#practice?'",
        ):
            self.assertIn(text, source, text)
        keydown = source[source.index("if ($('practice-answer'))"):source.index("if ($('practice-correct-text'))")]
        self.assertIn("e.key==='Enter'", keydown)
        self.assertIn("practice-submit", keydown)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        for selector in (".practice-activity", ".practice-prompt-card",
                         ".practice-attempt", ".practice-answer-card",
                         ".practice-summary", ".planner-activities"):
            self.assertIn(selector, css, selector)
        self.assertIn("@media(max-width:720px)", css)

    def test_catalog_contains_documented_examples_and_optional_prep(self):
        activities = {row["kind"]: row for row in practice.catalog()}
        self.assertEqual(set(activities), {"reformulate", "explain", "quick"})
        reformulate = activities["reformulate"]
        self.assertEqual(reformulate["tasks"][0]["id"], "disagree")
        self.assertEqual(len(reformulate["tasks"][0]["prompts"]), 2)
        self.assertTrue(reformulate["brief_mode"])
        explain = activities["explain"]
        self.assertEqual(explain["tasks"][0]["forbidden"], ["house", "bank"])
        quick = activities["quick"]
        self.assertTrue(quick["tasks"][0]["prep_optional"])
        self.assertEqual(quick["default_task_id"], "everyday")
        self.assertIn("news", quick["task_ids"])
        self.assertTrue(any("news" in prompt.lower()
                            for task in quick["tasks"]
                            for prompt in [p["prompt"] for p in task["prompts"]]))


if __name__ == "__main__":
    unittest.main()
