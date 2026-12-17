"""RF-37: repetir la evaluación oral y comparar resultados por dimensión.

Los criterios se prueban contra el almacén y el manejador reales con datos
temporales, sin red ni modelo: el evaluador se sustituye por un doble. La
prueba HTTP usa el fixture local ``agent-oral-reference.json``.
"""
from __future__ import annotations

import copy
import os
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import oral_reference, planner, store

STUDIO_JS = Path(support.APP) / "static" / "studio.js"

RESPONSE = (
    "I led a small project and we delivered it on time. "
    "I would plan earlier next time."
)
UNSEEN_RESPONSE = (
    "At short notice I changed the plan and we delivered the result on time. "
    "Next time I would check the risks sooner."
)
TASKS = ["interview", "narration", "explanation", "negotiation", "debate"]


def evaluator_for(levels=None, *, task_levels=None, fluency_level=None,
                  default="B2"):
    levels = levels or {}
    def evaluate(payload):
        samples = payload["samples"]
        dimensions = []
        acoustic = [
            sample for sample in samples
            if sample.get("spoken") and sample.get("audio_measured")
        ]
        for key in oral_reference.DIMENSIONS:
            if key == "fluency":
                level = fluency_level
                if level and acoustic:
                    judgments = [{
                        "statement": "Fluidez medida localmente.",
                        "level": level,
                        "task_id": sample["task_id"],
                        "quote": sample["response"][:25],
                    } for sample in acoustic]
                else:
                    level = None
                    judgments = []
                dimensions.append({
                    "dimension": key, "level": level, "judgments": judgments,
                })
                continue
            level = levels.get(key, default)
            judgments = []
            if level:
                for sample in samples:
                    sample_level = (task_levels or {}).get(
                        (key, sample["task_id"]), level
                    )
                    if not sample_level:
                        continue
                    judgments.append({
                        "statement": "Indicador observable de %s." % key,
                        "level": sample_level,
                        "task_id": sample["task_id"],
                        "quote": sample["response"][:25],
                    })
            dimensions.append({
                "dimension": key, "level": level, "judgments": judgments,
            })
        return {
            "version": 1,
            "rubric_version": oral_reference.RUBRIC_VERSION,
            "dimensions": dimensions,
            "feedback": [],
            "next": "Practica la precisión con una muestra nueva.",
            "summary": "Lectura orientativa de las muestras.",
        }
    return evaluate


def add_speech_measurement(db, session_id, text=RESPONSE, turn=0):
    now = 1_700_000_000_000
    db.save_state({"sessions": [{
        "id": session_id, "title": "Entrevista", "kind": "Entrevista",
        "goal": "Prueba", "status": "closed",
        "created_at": now, "updated_at": now,
        "turns": [{"author": "user", "content": text, "created_at": now}],
    }]})
    db.save_speech_measurement(
        session_id, turn,
        {"algorithm_version": 1, "quality": "ok", "valid": True,
         "total_duration_s": 6.0, "useful_duration_s": 6.0,
         "speech_duration_s": 5.0, "pause_count": 1,
         "pause_durations_s": [1.0], "segment_count": 2,
         "mean_segment_duration_s": 2.5},
        content=text,
    )


def complete_base(db, *, skip_others=False, spoken=False, aids=False,
                  levels=None, fluency_level=None, session_id=None,
                  evaluator=None):
    doc = oral_reference.handle(db, {"action": "start", "new": True})
    evaluation_id = doc["id"]
    if skip_others:
        for key in TASKS[1:]:
            doc = oral_reference.handle(
                db, {"action": "skip", "evaluation_id": evaluation_id, "task_id": key}
            )
    submit = evaluator or evaluator_for(levels, fluency_level=fluency_level)
    keys = ["interview"] if skip_others else TASKS
    for key in keys:
        payload = {
            "action": "submit", "evaluation_id": evaluation_id, "task_id": key,
            "response": RESPONSE, "spoken": spoken, "aids": aids,
        }
        if spoken and session_id:
            payload["session_id"] = session_id
            payload["turn"] = 0
        doc = oral_reference.handle(db, payload, evaluator=submit)
    return doc


class RepeatComparisonUnitTests(unittest.TestCase):
    def test_criterion_1_compatible_evaluations_compare_and_identify_unseen(self):
        with TestEnv(agent_fixture=None):
            with store.open_studio() as db:
                base = complete_base(db)
                base_id = base["id"]
                self.assertEqual(base["status"], "completed")
                invitation = base["invitation"]
                self.assertTrue(invitation["available"])
                self.assertFalse(invitation["automatic"])
                self.assertFalse(invitation["interrupts_conversation"])
                self.assertEqual(invitation["when"], "student_choice")
                self.assertIn("interview", [item["key"] for item in invitation["functions"]])

                repeated = oral_reference.handle(
                    db, {"action": "repeat", "task_id": "interview"}
                )
                repeat_id = repeated["id"]
                self.assertNotEqual(repeat_id, base_id)
                self.assertEqual(repeated["status"], "in_progress")
                self.assertEqual([task["key"] for task in repeated["tasks"]],
                                 ["interview", "interview_unseen"])
                comparable, unseen = repeated["tasks"]
                self.assertFalse(comparable["unseen"])
                self.assertEqual(comparable["variant"], "comparable")
                self.assertTrue(comparable["comparable"])
                self.assertTrue(unseen["unseen"])
                self.assertEqual(unseen["variant"], "unseen")
                self.assertEqual(unseen["function"], "interview")
                for task in (comparable, unseen):
                    self.assertEqual(task["function"], "interview")
                    self.assertEqual(task["difficulty"],
                                     oral_reference.DIFFICULTY)
                    self.assertEqual(task["rubric_version"],
                                     oral_reference.RUBRIC_VERSION)
                    self.assertEqual(task["modality_family"], "spoken")
                self.assertNotEqual(comparable["prompt_id"], unseen["prompt_id"])

                # La referencia anterior se conserva intacta.
                preserved = db.get_oral_evaluation(base_id)
                self.assertEqual(preserved["status"], "completed")
                self.assertEqual(len(preserved["tasks"]), 5)
                self.assertEqual(preserved["assessment"]["dimensions"][0]["cefr_level"],
                                 "B2")

                repeated = oral_reference.handle(db, {
                    "action": "submit", "evaluation_id": repeat_id,
                    "task_id": "interview", "response": RESPONSE,
                    "spoken": False, "aids": False,
                }, evaluator=evaluator_for(default="C1"))
                repeated = oral_reference.handle(db, {
                    "action": "submit", "evaluation_id": repeat_id,
                    "task_id": "interview_unseen", "response": UNSEEN_RESPONSE,
                    "spoken": False, "aids": False,
                }, evaluator=evaluator_for(default="C1"))
                self.assertEqual(repeated["status"], "completed")

                comparison = repeated["comparison"]
                self.assertTrue(comparison["available"])
                self.assertTrue(comparison["comparable"])
                self.assertEqual(comparison["status"], "progress")
                self.assertEqual(comparison["previous"]["id"], base_id)
                self.assertEqual(comparison["current"]["id"], repeat_id)
                self.assertTrue(comparison["orientative"])
                self.assertIn("orientativ", comparison["orientation_note"].lower())
                self.assertIsNotNone(comparison["unseen_task"])
                self.assertTrue(comparison["unseen_task"]["unseen"])
                self.assertEqual(comparison["unseen_task"]["key"], "interview_unseen")
                self.assertFalse(comparison["comparable_task"]["unseen"])
                self.assertEqual(comparison["unseen_task"]["sample"]["sample_id"],
                                 comparison["unseen_task"]["sample_id"])
                self.assertEqual(len(comparison["unseen_tasks"]), 1)
                self.assertEqual(repeated["unseen_tasks"][0]["key"], "interview_unseen")

                for key in ("repertoire", "precision", "interaction", "coherence"):
                    dim = comparison["by_dimension"][key]
                    self.assertEqual(dim["status"], "progress")
                    self.assertEqual(dim["delta"], 1)
                    roles = {item["role"] for item in dim["aligned_evidence"]}
                    self.assertIn("previous", roles)
                    self.assertIn("current_comparable", roles)
                    self.assertIn("current_unseen", roles)
                    for evidence in dim["aligned_evidence"]:
                        self.assertTrue(evidence["sample_id"])
                        self.assertTrue(evidence["href"].startswith("#progress?"))
                        self.assertIn("oral_eval=", evidence["href"])
                    quotes = [item["quote"] for item in dim["quotes"]]
                    self.assertTrue(any(RESPONSE[:20] in quote for quote in quotes))
                    self.assertTrue(any(UNSEEN_RESPONSE[:20] in quote for quote in quotes))

                # Acceso a ambas evidencias en el historial fechado y con su rúbrica.
                self.assertEqual(len(repeated["history"]), 2)
                for entry in repeated["history"]:
                    self.assertTrue(entry["date"])
                    self.assertEqual(entry["rubric_version"],
                                     oral_reference.RUBRIC_VERSION)
                    self.assertEqual(entry["rubric_id"], oral_reference.RUBRIC_ID)
                by_id = {entry["id"]: entry for entry in repeated["history"]}
                self.assertEqual(len(by_id[base_id]["samples"]), 5)
                self.assertEqual(len(by_id[repeat_id]["samples"]), 2)
                self.assertEqual(repeated["reference"]["id"], base_id)
                self.assertTrue(by_id[repeat_id]["is_current"])

                objective = repeated["next_objective"]
                self.assertTrue(objective["actionable"])
                self.assertTrue(objective["evidence_refs"])
                self.assertEqual(objective["practice"]["opens_existing"], True)
                self.assertEqual(objective["href"], "#practice")

                # El mismo documento viaja en el estado del estudio.
                from lib import studio
                state_doc = studio.state_payload(db)["oral_reference"]
                self.assertTrue(state_doc["comparison"]["available"])
                self.assertEqual(state_doc["history_count"], 2)

    def test_criterion_2_rubric_or_activity_change_warns_without_delta(self):
        with TestEnv(agent_fixture=None):
            with store.open_studio() as db:
                base = complete_base(db, skip_others=True)
                base_id = base["id"]

                # Cambio de versión de rúbrica en la evaluación nueva.
                repeated = oral_reference.handle(
                    db, {"action": "repeat", "task_id": "interview"}
                )
                repeat_id = repeated["id"]
                repeated = oral_reference.handle(db, {
                    "action": "submit", "evaluation_id": repeat_id,
                    "task_id": "interview", "response": RESPONSE,
                    "spoken": False, "aids": False,
                }, evaluator=evaluator_for(default="C1"))
                repeated = oral_reference.handle(db, {
                    "action": "submit", "evaluation_id": repeat_id,
                    "task_id": "interview_unseen", "response": UNSEEN_RESPONSE,
                    "spoken": False, "aids": False,
                }, evaluator=evaluator_for(default="C1"))
                stored = db.get_oral_evaluation(repeat_id)
                stored["rubric_version"] = "rf-35.0"
                stored["assessment"]["rubric_version"] = "rf-35.0"
                for task in stored["tasks"]:
                    task["rubric_version"] = "rf-35.0"
                db.save_oral_evaluation(stored)
                doc = oral_reference.payload(db, repeat_id)
                comparison = doc["comparison"]
                self.assertFalse(comparison["comparable"])
                self.assertEqual(comparison["status"], "not_comparable")
                self.assertIn("rubric_changed", comparison["limitation_codes"])
                self.assertIn("rúbrica", comparison["warning"].lower())
                for dim in comparison["dimensions"]:
                    self.assertEqual(dim["status"], "not_comparable")
                    self.assertIsNone(dim["delta"])
                self.assertIn("rf-36.1", comparison["previous"]["rubric_version"])
                self.assertIn("rf-35.0", comparison["current"]["rubric_version"])
                self.assertEqual(db.get_oral_evaluation(base_id)["rubric_version"],
                                 oral_reference.RUBRIC_VERSION)

                # Cambio de tipo de actividad (otra función para la misma tarea).
                other = oral_reference.handle(
                    db, {"action": "repeat", "task_id": "interview",
                         "reference_evaluation_id": base_id, "new": True}
                )
                other_id = other["id"]
                stored = db.get_oral_evaluation(other_id)
                stored["function"] = "narration"
                stored["task_type"] = "narration"
                for task in stored["tasks"]:
                    task["function"] = "narration"
                    task["task_type"] = "narration"
                db.save_oral_evaluation(stored)
                doc = oral_reference.payload(db, other_id)
                comparison = doc["comparison"]
                self.assertFalse(comparison["comparable"])
                self.assertEqual(comparison["status"], "not_comparable")
                self.assertIn("activity_type_changed",
                              comparison["limitation_codes"])
                self.assertIn("actividad", comparison["warning"].lower())
                for dim in comparison["dimensions"]:
                    self.assertIsNone(dim["delta"])

    def test_criterion_3_partial_no_audio_and_evaluator_failure_keep_history(self):
        with TestEnv(agent_fixture=None):
            with store.open_studio() as db:
                # Referencia oral hablada con medición acústica válida.
                session_id = "sesion-rf37-audio"
                add_speech_measurement(db, session_id)
                base = complete_base(
                    db, skip_others=True, spoken=True, session_id=session_id,
                    fluency_level="B2",
                )
                base_id = base["id"]
                base_fluency = base["by_dimension"]["fluency"]
                self.assertEqual(base_fluency["cefr_level"], "B2")
                self.assertTrue(base_fluency["sample"]["audio_measured"])

                # La prueba nueva no trae medición acústica: la fluidez no se compara.
                repeated = oral_reference.handle(
                    db, {"action": "repeat", "task_id": "interview"}
                )
                repeat_id = repeated["id"]
                repeated = oral_reference.handle(db, {
                    "action": "submit", "evaluation_id": repeat_id,
                    "task_id": "interview", "response": RESPONSE,
                    "spoken": True, "aids": False,
                }, evaluator=evaluator_for(default="C1"))
                repeated = oral_reference.handle(db, {
                    "action": "submit", "evaluation_id": repeat_id,
                    "task_id": "interview_unseen", "response": UNSEEN_RESPONSE,
                    "spoken": True, "aids": False,
                }, evaluator=evaluator_for(default="C1"))
                comparison = repeated["comparison"]
                fluency = comparison["by_dimension"]["fluency"]
                self.assertIn(fluency["status"],
                              ("not_comparable", "insufficient_evidence"))
                self.assertIsNone(fluency["delta"])
                self.assertIn("audio_missing", fluency["limitation_codes"])
                self.assertIn("sin medición acústica",
                              fluency["explanation"].lower())
                by_id = {entry["id"]: entry for entry in repeated["history"]}
                previous = by_id[base_id]
                self.assertEqual(previous["status"], "completed")
                self.assertTrue(previous["samples"][0]["audio_measured"])
                self.assertEqual(previous["dimensions"][2]["cefr_level"], "B2")
                self.assertTrue(previous["date"])
                self.assertEqual(previous["rubric_version"],
                                 oral_reference.RUBRIC_VERSION)

                # Referencia parcial: una evaluación en curso no invalida el
                # historial previo ni rompe la lectura de la comparación.
                partial = oral_reference.handle(db, {"action": "start", "new": True})
                partial_id = partial["id"]
                partial = oral_reference.handle(db, {
                    "action": "submit", "evaluation_id": partial_id,
                    "task_id": "interview", "response": RESPONSE,
                    "spoken": False, "aids": False,
                }, evaluator=evaluator_for())
                self.assertEqual(partial["status"], "in_progress")
                self.assertIn(base_id,
                              [entry["id"] for entry in partial["history"]])
                self.assertIsNotNone(partial["reference"])
                self.assertEqual(partial["reference"]["status"], "completed")
                self.assertTrue(partial["comparison"]["available"])

        # Modelo que no responde: la repetición falla pero el historial sigue usable.
        had_key = "OPENCODE_GO_API_KEY" in os.environ
        saved_key = os.environ.get("OPENCODE_GO_API_KEY")
        os.environ["OPENCODE_GO_API_KEY"] = ""
        try:
            with TestEnv(agent_fixture=None):
                with store.open_studio() as db:
                    base = complete_base(db, skip_others=True)
                    base_id = base["id"]
                    repeated = oral_reference.handle(
                        db, {"action": "repeat", "task_id": "interview"}
                    )
                    repeat_id = repeated["id"]
                    with self.assertRaises(oral_reference.OralReferenceError) as failure:
                        oral_reference.handle(db, {
                            "action": "submit", "evaluation_id": repeat_id,
                            "task_id": "interview", "response": RESPONSE,
                            "spoken": False, "aids": False,
                        })
                    self.assertEqual(failure.exception.code, "evaluator_failed")
                    failed_doc = (failure.exception.extra or {}).get("oral_reference")
                    self.assertIsNotNone(failed_doc)
                    self.assertEqual(failed_doc["status"], "failed")
                    self.assertEqual(failed_doc["error_code"], "evaluator_failed")
                    history = {entry["id"]: entry for entry in failed_doc["history"]}
                    self.assertIn(base_id, history)
                    self.assertEqual(history[base_id]["status"], "completed")
                    self.assertEqual(history[base_id]["samples"][0]["text"], RESPONSE)
                    self.assertEqual(failed_doc["reference"]["id"], base_id)
                    # Las muestras se guardan antes de llamar al evaluador.
                    self.assertEqual(
                        failed_doc["tasks"][0]["sample"]["text"], RESPONSE
                    )
                    after = oral_reference.payload(db, repeat_id)
                    self.assertEqual(after["status"], "failed")
                    self.assertIn(base_id,
                                  [entry["id"] for entry in after["history"]])
        finally:
            if had_key:
                os.environ["OPENCODE_GO_API_KEY"] = saved_key
            else:
                os.environ.pop("OPENCODE_GO_API_KEY", None)

    def test_criterion_4_objective_opens_existing_practice_and_defer_preserves_state(self):
        with TestEnv(agent_fixture=None):
            with store.open_studio() as db:
                base = complete_base(db, skip_others=True)
                objective = base["next_objective"]
                self.assertIsNotNone(objective)
                self.assertTrue(objective["actionable"])
                self.assertTrue(objective["opens_existing_practice"])
                self.assertEqual(objective["practice"]["opens_existing"], True)
                self.assertEqual(objective["href"], "#practice")
                self.assertTrue(objective["evidence_refs"])
                for ref in objective["evidence_refs"]:
                    self.assertEqual(ref["source"], "oral_reference")
                    self.assertTrue(ref["sample_id"])
                    self.assertTrue(ref["quote"])
                    self.assertTrue(ref["href"].startswith("#progress?"))
                catalog = planner.load_catalog()
                index = objective["scene_index"]
                self.assertIsInstance(index, int)
                self.assertGreaterEqual(index, 0)
                self.assertLess(index, len(catalog))
                self.assertEqual(objective["scene_title"],
                                 catalog[index]["title"])
                self.assertEqual(objective["practice"]["kind"], "scene")

                repeated = oral_reference.handle(
                    db, {"action": "repeat", "task_id": "interview"}
                )
                repeat_id = repeated["id"]
                before = len(db.list_oral_evaluations())
                deferred = oral_reference.handle(db, {"action": "defer"})
                self.assertTrue(deferred["deferred"])
                self.assertTrue(deferred["invitation"]["deferred"])
                self.assertEqual(deferred["status"], "in_progress")
                self.assertNotEqual(deferred["status"], "completed")
                self.assertEqual(len(db.list_oral_evaluations()), before)
                stored = db.get_oral_evaluation(repeat_id)
                self.assertEqual(stored["status"], "in_progress")
                self.assertTrue(deferred["free_practice"]["available"])
                self.assertEqual(deferred["free_practice"]["href"], "#practice")
                self.assertEqual(deferred["invitation"]["links"]["home"], "#home")
                self.assertEqual(deferred["invitation"]["links"]["practice"],
                                 "#practice")

                # La interfaz ofrece la invitación y las acciones explícitas sin modal.
                js = STUDIO_JS.read_text(encoding="utf-8")
                for anchor in (
                    "oral-repeat", "oral-defer", "oral-practice",
                    "oral-comparison", "oral-unseen-task", "oral-history",
                    "oral-repeat-invitation", "begin(catalog[index])",
                    "data-interrupts=\"false\"",
                    "Los resultados históricos están fechados y conservan la versión de su rúbrica.",
                ):
                    self.assertIn(anchor, js)


class OralReferenceRepeatApiTests(unittest.TestCase):
    def test_repeat_and_comparison_over_http_with_fixture(self):
        with TestEnv(agent_fixture="agent-oral-reference.json") as env:
            with run_server(env) as base:
                def post(payload):
                    status, raw, _ = http(
                        "POST", base + "/api/studio/oral-reference",
                        payload=payload,
                    )
                    return status, json_of(raw)

                status, doc = post({"action": "start"})
                self.assertEqual(status, 200)
                for key in TASKS:
                    status, doc = post({
                        "action": "submit", "task_id": key,
                        "response": RESPONSE, "spoken": False, "aids": False,
                    })
                    self.assertEqual(status, 200, doc)
                self.assertEqual(doc["status"], "completed")
                self.assertTrue(doc["invitation"]["available"])
                base_id = doc["id"]

                status, doc = post({"action": "repeat", "task_id": "interview"})
                self.assertEqual(status, 200, doc)
                repeat_id = doc["id"]
                self.assertNotEqual(repeat_id, base_id)
                self.assertEqual([task["key"] for task in doc["tasks"]],
                                 ["interview", "interview_unseen"])
                for key in ("interview", "interview_unseen"):
                    status, doc = post({
                        "action": "submit",
                        "task_id": key,
                        "response": RESPONSE if key == "interview" else UNSEEN_RESPONSE,
                        "spoken": False, "aids": False,
                    })
                    self.assertEqual(status, 200, doc)

                status, raw, _ = http("GET", base + "/api/studio/oral-reference")
                self.assertEqual(status, 200)
                doc = json_of(raw)
                self.assertTrue(doc["comparison"]["available"])
                self.assertTrue(doc["comparison"]["comparable"])
                self.assertEqual(doc["comparison"]["unseen_task"]["key"],
                                 "interview_unseen")
                self.assertEqual(len(doc["history"]), 2)
                self.assertEqual(doc["reference"]["id"], base_id)
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200)
                state = json_of(raw)
                self.assertTrue(state["oral_reference"]["comparison"]["available"])
                self.assertEqual(state["oral_reference"]["history_count"], 2)
                status, raw, _ = http("GET", base + "/api/studio/progress")
                self.assertEqual(status, 200)
                self.assertTrue(json_of(raw)["oral_reference"]["comparison"]["available"])

                status, doc = post({"action": "repeat", "task_id": "interview",
                                    "new": True})
                self.assertEqual(status, 200)
                self.assertEqual(doc["status"], "in_progress")
                status, deferred = post({"action": "defer"})
                self.assertEqual(status, 200)
                self.assertTrue(deferred["deferred"])
                self.assertEqual(deferred["status"], "in_progress")


if __name__ == "__main__":
    unittest.main()
