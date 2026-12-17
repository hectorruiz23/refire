"""RF-36: referencia oral inicial opcional, guardada y evaluada con evidencia.

Los criterios se prueban contra el servidor real con REFIRE_DATA temporal, sin
red ni modelo: el evaluador se sustituye por el fixture
``agent-oral-reference.json`` o por un doble en las pruebas unitarias.
"""
from __future__ import annotations

import copy
import json
import os
import re
import unittest
from pathlib import Path

import support
from support import FIXTURES, TestEnv, http, json_of, run_server

from lib import oral_reference, store

STUDIO_JS = Path(support.APP) / "static" / "studio.js"

RESPONSE = (
    "I led a small project and we delivered it on time. "
    "I would plan earlier next time."
)
QUOTE = "I led a small project"


def normalize(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def oral_get(base, query=""):
    status, raw, _ = http("GET", base + "/api/studio/oral-reference" + query)
    return status, json_of(raw)


def oral_post(base, payload):
    status, raw, _ = http("POST", base + "/api/studio/oral-reference", payload=payload)
    return status, json_of(raw)


def assert_visible_judgments_link_valid_samples(test, doc):
    samples = {}
    for task in doc.get("tasks") or []:
        sample = task.get("sample")
        if isinstance(sample, dict) and sample.get("text"):
            samples[sample["sample_id"]] = sample["text"]

    def check_item(item, where):
        sample = item.get("sample")
        test.assertIsInstance(sample, dict, "%s sin muestra enlazada" % where)
        test.assertTrue(item.get("valid"), "%s no está marcado válido" % where)
        test.assertIn(sample.get("sample_id"), samples, "%s cita muestra inexistente" % where)
        test.assertIn(normalize(sample.get("quote")), normalize(samples[sample["sample_id"]]),
                      "%s cita un texto que no está en la muestra" % where)
        test.assertTrue(item.get("evidence"), "%s sin evidence" % where)

    for dimension in doc.get("dimensions") or []:
        if dimension.get("cefr_level") in ("B2", "C1"):
            test.assertIsNotNone(dimension.get("sample"),
                                 "%s tiene nivel sin muestra" % dimension.get("key"))
            test.assertTrue(dimension.get("evidence"),
                            "%s tiene nivel sin evidencia" % dimension.get("key"))
        for index, judgment in enumerate(dimension.get("judgments") or []):
            check_item(judgment, "%s.judgments[%d]" % (dimension.get("key"), index))
    for index, item in enumerate(doc.get("feedback") or []):
        check_item(item, "feedback[%d]" % index)


def evaluator_for(payload, *, fluency_level=None, fluency_judgment=False,
                  only_quote=None):
    sample = payload["samples"][0]
    quote = only_quote if only_quote is not None else sample["response"][:25]
    task_id = sample["task_id"]
    dimensions = []
    for key in oral_reference.DIMENSIONS:
        if key == "fluency":
            if fluency_level in ("B2", "C1") and fluency_judgment:
                dimensions.append({
                    "dimension": key, "level": fluency_level,
                    "judgments": [{
                        "statement": "Fluidez observada en la medición local.",
                        "level": fluency_level, "task_id": task_id,
                        "quote": quote,
                    }],
                })
            else:
                dimensions.append({"dimension": key, "level": None, "judgments": []})
            continue
        dimensions.append({
            "dimension": key,
            "level": "B2",
            "judgments": [{
                "statement": "Indicador observable de %s." % key,
                "level": "B2",
                "task_id": task_id,
                "quote": quote,
            }],
        })
    return {
        "version": 1,
        "rubric_version": oral_reference.RUBRIC_VERSION,
        "dimensions": dimensions,
        "feedback": [{
            "task_id": task_id, "quote": quote,
            "statement": "Comentario posterior a la muestra.",
        }],
        "next": "Sigue practicando.",
    }


class OralReferenceUnitTests(unittest.TestCase):
    def test_task_catalog_rubric_and_objectives_are_reproducible(self):
        first = oral_reference.task_catalog()
        second = oral_reference.task_catalog()
        self.assertEqual(first, second)
        self.assertEqual(
            [task["key"] for task in first],
            ["interview", "narration", "explanation", "negotiation", "debate"],
        )
        titles = " ".join(task["title"].lower() for task in first)
        for word in ("entrevista", "narración", "explicación", "negociación", "debate"):
            self.assertIn(word, titles)
        for task in first:
            self.assertTrue(task["prompt"].strip())
            self.assertTrue(task["objective"].strip())
            self.assertEqual(task["rubric_version"], oral_reference.RUBRIC_VERSION)
            self.assertTrue(task["prompt_id"])
            self.assertEqual(len(task["prompt_hash"]), 16)
        rubric = oral_reference.rubric_document()
        self.assertEqual(rubric["version"], oral_reference.RUBRIC_VERSION)
        self.assertEqual(rubric["table"], "Table 3")
        self.assertIn("Consejo de Europa", rubric["source"])
        self.assertEqual(len(rubric["dimensions"]), 5)
        for dim in rubric["dimensions"]:
            self.assertEqual(set(dim["observable"]), {"B2", "C1"})
            self.assertTrue(dim["b2"]["descriptor"] and dim["b2"]["observable"])
            self.assertTrue(dim["c1"]["descriptor"] and dim["c1"]["observable"])
            self.assertTrue(dim["limits"])

    def test_written_leaves_fluency_unmeasured_and_spoken_uses_saved_m8b_measurement(self):
        with TestEnv(agent_fixture=None) as env:
            with store.open_studio() as db:
                started = oral_reference.handle(db, {"action": "start"})
                evaluation_id = started["id"]
                written = oral_reference.handle(
                    db,
                    {"action": "submit", "task_id": "interview", "response": RESPONSE,
                     "spoken": False, "aids": False},
                    evaluator=lambda payload: evaluator_for(payload),
                )
                self.assertEqual(written["dimensions"][2]["key"], "fluency")
                self.assertEqual(written["dimensions"][2]["status"], "unmeasured")
                self.assertIsNone(written["dimensions"][2]["cefr_level"])
                self.assertIsNone(written["dimensions"][2]["sample"])
                self.assertIsNone(written["dimensions"][2]["metrics"])
                self.assertTrue(written["dimensions"][2]["abstain"])
                self.assertTrue(written["dimensions"][0]["judgments"][0]["valid"])
                self.assertEqual(written["tasks"][0]["sample"]["speech"], None)

                # Una medición acústica guardada en speech_measurements (M8B) se
                # enlaza por session_id/turn sin volver a analizar audio.
                now = 1_700_000_000_000
                db.save_state({"sessions": [{
                    "id": "sesion-m8b", "title": "Entrevista", "kind": "Entrevista",
                    "goal": "Prueba", "status": "closed",
                    "created_at": now, "updated_at": now,
                    "turns": [{"author": "user", "content": RESPONSE,
                               "created_at": now}],
                }]})
                db.save_speech_measurement(
                    "sesion-m8b", 0,
                    {"algorithm_version": 1, "quality": "ok", "valid": True,
                     "total_duration_s": 6.0, "useful_duration_s": 6.0,
                     "speech_duration_s": 5.0, "pause_count": 1,
                     "pause_durations_s": [1.0], "segment_count": 2,
                     "mean_segment_duration_s": 2.5},
                    content=RESPONSE,
                )
                spoken = oral_reference.handle(
                    db,
                    {"action": "submit", "evaluation_id": evaluation_id,
                     "task_id": "interview", "response": RESPONSE,
                     "spoken": True, "aids": True,
                     "session_id": "sesion-m8b", "turn": 0},
                    evaluator=lambda payload: evaluator_for(
                        payload, fluency_level="B2", fluency_judgment=True
                    ),
                )
                fluency = spoken["dimensions"][2]
                self.assertEqual(fluency["key"], "fluency")
                self.assertEqual(fluency["cefr_level"], "B2")
                self.assertEqual(fluency["status"], "observed")
                self.assertTrue(fluency["sample"]["speech"]["valid"])
                metrics = fluency["metrics"]
                self.assertEqual(metrics["source"], "speech_measurements (RF-34/M8B)")
                self.assertEqual(metrics["samples"], 1)
                self.assertGreater(metrics["words_per_minute"], 0)
                self.assertFalse(metrics["blockage_inferred"])
                self.assertIsNone(metrics["c1_equivalent"])
                self.assertTrue(spoken["tasks"][0]["aids_used"])
                self.assertIn("ayuda", " ".join(fluency["confidence"]["reasons"]))

                # Un nivel de fluidez sin medición acústica en ninguna muestra
                # de la evaluación se rechaza (aquí una evaluación solo escrita).
                written_only = oral_reference.handle(
                    db, {"action": "start", "new": True}
                )
                written_id = written_only["id"]
                with self.assertRaises(oral_reference.OralReferenceError) as failure:
                    oral_reference.handle(
                        db,
                        {"action": "submit", "evaluation_id": written_id,
                         "task_id": "narration", "response": RESPONSE,
                         "spoken": False, "aids": False},
                        evaluator=lambda payload: evaluator_for(
                            payload, fluency_level="C1", fluency_judgment=True
                        ),
                    )
                self.assertEqual(failure.exception.code, "level_without_evidence")
                # El fallo conserva la muestra guardada y permite reanudar.
                failed = db.get_oral_evaluation(written_id)
                self.assertEqual(failed["status"], "failed")
                narration = next(t for t in failed["tasks"]
                                 if t["key"] == "narration")
                self.assertEqual(narration["sample"]["text"], RESPONSE)
                self.assertEqual(narration["status"], "answered")

    def test_validation_rejects_invented_quote_and_level_without_evidence(self):
        sample = {
            "id": "s1", "sample_id": "s1", "task_id": "interview",
            "task_key": "interview", "task_title": "Entrevista",
            "text": "I led a small project.", "word_count": 5,
            "spoken": False, "modality": "written", "aids": 0,
            "aids_used": False, "audio_measured": False, "speech": None,
            "created_at": 1,
        }
        samples = {"interview": sample}
        invented = {
            "rubric_version": oral_reference.RUBRIC_VERSION,
            "dimensions": [{
                "dimension": "repertoire", "level": "B2",
                "judgments": [{"statement": "x", "level": "B2",
                               "task_id": "interview",
                               "quote": "This sentence was never said."}],
            }],
        }
        with self.assertRaises(oral_reference.OralReferenceError) as failure:
            oral_reference.validate_assessment(invented, samples)
        self.assertEqual(failure.exception.code, "invalid_quote")
        no_evidence = {
            "rubric_version": oral_reference.RUBRIC_VERSION,
            "dimensions": [{"dimension": "repertoire", "level": "C1",
                            "judgments": []}],
        }
        with self.assertRaises(oral_reference.OralReferenceError) as failure:
            oral_reference.validate_assessment(no_evidence, samples)
        self.assertEqual(failure.exception.code, "level_without_evidence")
        fluency_from_text = {
            "rubric_version": oral_reference.RUBRIC_VERSION,
            "dimensions": [{
                "dimension": "fluency", "level": "B2",
                "judgments": [{"statement": "x", "level": "B2",
                               "task_id": "interview",
                               "quote": "I led a small project"}],
            }],
        }
        with self.assertRaises(oral_reference.OralReferenceError) as failure:
            oral_reference.validate_assessment(fluency_from_text, samples)
        self.assertEqual(failure.exception.code, "level_without_evidence")


class OralReferenceApiTests(unittest.TestCase):
    def test_criterion_1_start_two_restart_complete_without_duplicating(self):
        with TestEnv(agent_fixture="agent-oral-reference.json") as env:
            with run_server(env) as base:
                status, doc = oral_post(base, {"action": "start"})
                self.assertEqual(status, 200)
                evaluation_id = doc["id"]
                self.assertEqual(doc["status"], "in_progress")
                self.assertEqual(len(doc["tasks"]), 5)
                self.assertEqual(doc["missing_tasks"],
                                 ["interview", "narration", "explanation",
                                  "negotiation", "debate"])
                for key in ("interview", "narration"):
                    status, doc = oral_post(base, {
                        "action": "submit", "task_id": key,
                        "response": RESPONSE, "spoken": False, "aids": False,
                    })
                    self.assertEqual(status, 200, doc)
                self.assertEqual(doc["completed_tasks"], ["interview", "narration"])
                self.assertFalse(doc["complete"])
                self.assertTrue(doc["incomplete"])
                self.assertEqual(len(doc["missing_tasks"]), 3)

            # Reinicio real del servidor con el mismo REFIRE_DATA.
            with run_server(env) as base:
                status, doc = oral_get(base)
                self.assertEqual(status, 200)
                self.assertEqual(doc["id"], evaluation_id)
                self.assertEqual(doc["status"], "in_progress")
                self.assertEqual(doc["completed_tasks"], ["interview", "narration"])
                self.assertEqual(len(doc["missing_tasks"]), 3)
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200)
                self.assertEqual(json_of(raw)["oral_reference"]["id"], evaluation_id)
                for key in ("explanation", "negotiation", "debate"):
                    status, doc = oral_post(base, {
                        "action": "submit", "task_id": key,
                        "response": RESPONSE, "spoken": False, "aids": False,
                    })
                    self.assertEqual(status, 200, doc)
                self.assertEqual(doc["status"], "completed")
                self.assertTrue(doc["complete"])
                self.assertFalse(doc["incomplete"])
                self.assertEqual(doc["missing_tasks"], [])
                self.assertEqual(doc["completed_tasks"], [
                    "interview", "narration", "explanation", "negotiation", "debate",
                ])
                self.assertEqual(doc["evaluation_count"], 1)
                self.assertEqual(len({task["key"] for task in doc["tasks"]}), 5)
                self.assertEqual(len({task["sample"]["sample_id"]
                                      for task in doc["tasks"]}), 5)
                assert_visible_judgments_link_valid_samples(self, doc)
                status, again = oral_post(base, {"action": "start"})
                self.assertEqual(status, 200)
                self.assertEqual(again["id"], evaluation_id)
                self.assertEqual(again["evaluation_count"], 1)

    def test_criterion_2_incomplete_lists_missing_and_written_unmeasures_fluency(self):
        with TestEnv(agent_fixture="agent-oral-reference.json") as env:
            with run_server(env) as base:
                status, doc = oral_post(base, {"action": "start"})
                self.assertEqual(status, 200)
                status, doc = oral_post(base, {
                    "action": "submit", "task_id": "interview",
                    "response": RESPONSE, "spoken": False, "aids": False,
                })
                self.assertEqual(status, 200, doc)
                self.assertFalse(doc["complete"])
                self.assertTrue(doc["incomplete"])
                self.assertEqual(doc["missing_tasks"], [
                    "narration", "explanation", "negotiation", "debate",
                ])
                self.assertEqual(doc["completed_tasks"], ["interview"])
                task = next(t for t in doc["tasks"] if t["key"] == "interview")
                self.assertEqual(task["sample"]["modality"], "written")
                self.assertFalse(task["sample"]["spoken"])
                self.assertIsNone(task["sample"]["speech"])
                fluency = next(d for d in doc["dimensions"] if d["key"] == "fluency")
                self.assertIsNone(fluency["cefr_level"])
                self.assertIsNone(fluency["sample"])
                self.assertIsNone(fluency["metrics"])
                self.assertTrue(fluency["abstain"])
                self.assertEqual(fluency["status"], "unmeasured")
                self.assertEqual(fluency["confidence"]["level"], "none")
                self.assertIn("sin medir", " ".join(fluency["confidence"]["reasons"]).lower())
                for key in ("repertoire", "precision", "interaction", "coherence"):
                    dimension = next(d for d in doc["dimensions"] if d["key"] == key)
                    self.assertIsNotNone(dimension["cefr_level"])
                    self.assertIsNotNone(dimension["sample"])
                    self.assertEqual(dimension["sample"]["modality"], "written")
                for pending in (t for t in doc["tasks"] if t["status"] == "pending"):
                    self.assertIsNone(pending["sample"])
                    self.assertEqual(pending["feedback"], [])
                    self.assertEqual(pending["response"], "")

    def test_criterion_3_visible_judgments_link_valid_samples_and_bad_ones_are_rejected(self):
        with TestEnv(agent_fixture="agent-oral-reference.json") as env:
            with run_server(env) as base:
                status, doc = oral_post(base, {"action": "start"})
                evaluation_id = doc["id"]
                status, doc = oral_post(base, {
                    "action": "submit", "task_id": "interview",
                    "response": RESPONSE, "spoken": False, "aids": False,
                })
                self.assertEqual(status, 200, doc)
                assert_visible_judgments_link_valid_samples(self, doc)
                self.assertTrue(doc["dimensions"][0]["judgments"][0]["sample"]["quote"])

                invented = {
                    "version": 1,
                    "rubric_version": oral_reference.RUBRIC_VERSION,
                    "dimensions": [{
                        "dimension": "repertoire", "level": "B2",
                        "judgments": [{
                            "statement": "Cita inventada.", "level": "B2",
                            "task_id": "interview",
                            "quote": "This quote was never in the response.",
                        }],
                    }],
                    "feedback": [],
                }
                status, error = oral_post(base, {
                    "action": "assess", "evaluation_id": evaluation_id,
                    "assessment": invented,
                })
                self.assertEqual(status, 422, error)
                self.assertEqual(error["error"], "invalid_quote")

                no_evidence = {
                    "version": 1,
                    "rubric_version": oral_reference.RUBRIC_VERSION,
                    "dimensions": [{
                        "dimension": "repertoire", "level": "C1",
                        "judgments": [],
                    }],
                    "feedback": [],
                }
                status, error = oral_post(base, {
                    "action": "assess", "evaluation_id": evaluation_id,
                    "assessment": no_evidence,
                })
                self.assertEqual(status, 422, error)
                self.assertEqual(error["error"], "level_without_evidence")

                fluency_from_text = {
                    "version": 1,
                    "rubric_version": oral_reference.RUBRIC_VERSION,
                    "dimensions": [{
                        "dimension": "fluency", "level": "B2",
                        "judgments": [{
                            "statement": "Fluidez inventada desde texto.",
                            "level": "B2", "task_id": "interview",
                            "quote": QUOTE,
                        }],
                    }],
                    "feedback": [],
                }
                status, error = oral_post(base, {
                    "action": "assess", "evaluation_id": evaluation_id,
                    "assessment": fluency_from_text,
                })
                self.assertEqual(status, 422, error)
                self.assertEqual(error["error"], "level_without_evidence")

                # El rechazo no publica el juicio malo ni borra la muestra válida.
                status, after = oral_get(base)
                self.assertEqual(after["status"], "in_progress")
                self.assertEqual(after["completed_tasks"], ["interview"])
                assert_visible_judgments_link_valid_samples(self, after)
                for dimension in after["dimensions"]:
                    for judgment in dimension.get("judgments") or []:
                        self.assertNotEqual(judgment["statement"], "Cita inventada.")

    def test_criterion_4_skip_pause_resume_and_evaluator_failure_recovery(self):
        with TestEnv(agent_fixture="agent-oral-reference.json") as env:
            with run_server(env) as base:
                status, doc = oral_post(base, {"action": "start"})
                self.assertEqual(status, 200)
                status, doc = oral_post(base, {
                    "action": "submit", "task_id": "interview",
                    "response": RESPONSE, "spoken": False, "aids": False,
                })
                self.assertEqual(status, 200, doc)
                status, doc = oral_post(base, {"action": "pause"})
                self.assertEqual(status, 200)
                self.assertEqual(doc["status"], "paused")
                self.assertEqual(doc["completed_tasks"], ["interview"])
                self.assertTrue(doc["can_resume"])
                status, doc = oral_post(base, {"action": "resume"})
                self.assertEqual(status, 200)
                self.assertEqual(doc["status"], "in_progress")
                status, doc = oral_post(base, {
                    "action": "skip", "task_id": "narration",
                })
                self.assertEqual(status, 200)
                self.assertIn("narration", doc["skipped_tasks"])
                self.assertNotIn("narration", doc["missing_tasks"])
                status, doc = oral_post(base, {"action": "skip", "all": True})
                self.assertEqual(status, 200)
                self.assertEqual(doc["status"], "skipped")
                self.assertFalse(doc["complete"])
                self.assertFalse(doc["incomplete"])
                self.assertTrue(doc["free_practice"]["available"])
                self.assertEqual(doc["free_practice"]["href"], "#practice")
                self.assertEqual(doc["links"]["home"], "#home")
                self.assertEqual(doc["links"]["practice"], "#practice")
                self.assertTrue(doc["free_practice_available"])
                self.assertTrue(doc["home_available"])
                # Hoy y Practicar siguen disponibles tras omitir.
                status, raw, _ = http("GET", base + "/api/studio/next")
                self.assertEqual(status, 200)
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200)
                self.assertEqual(json_of(raw)["oral_reference"]["status"], "skipped")
                js = STUDIO_JS.read_text(encoding="utf-8")
                for anchor in ("oralReferenceSection", "oral-skip", "oral-resume",
                               "oral-pause", "oral-submit", "oral-missing",
                               "Fluidez oral sin medir"):
                    self.assertIn(anchor, js)
                self.assertIn('href="#home"', js)
                self.assertIn('href="#practice"', js)

        # Fallo del evaluador sin modelo/red y reanudación desde lo guardado.
        # Definir la variable vacía impide que el servidor cargue una clave local
        # de ~/.config/refire/env durante la prueba.
        had_key = "OPENCODE_GO_API_KEY" in os.environ
        saved_key = os.environ.get("OPENCODE_GO_API_KEY")
        os.environ["OPENCODE_GO_API_KEY"] = ""
        try:
            with TestEnv(agent_fixture=None) as env:
                with run_server(env) as base:
                    status, doc = oral_post(base, {"action": "start"})
                    self.assertEqual(status, 200)
                    evaluation_id = doc["id"]
                    status, error = oral_post(base, {
                        "action": "submit", "task_id": "interview",
                        "response": RESPONSE, "spoken": False, "aids": False,
                    })
                    self.assertEqual(status, 502, error)
                    self.assertEqual(error["error"], "evaluator_failed")
                    failed = error.get("oral_reference") or oral_get(base)[1]
                    self.assertEqual(failed["status"], "failed")
                    self.assertEqual(failed["error_code"], "evaluator_failed")
                    self.assertEqual(failed["completed_tasks"], ["interview"])
                    self.assertEqual(len(failed["missing_tasks"]), 4)
                    task = next(t for t in failed["tasks"] if t["key"] == "interview")
                    self.assertEqual(task["sample"]["text"], RESPONSE)
                    self.assertEqual(task["status"], "answered")
                    self.assertTrue(failed["can_resume"])
                    # La muestra ya está persistida antes de llamar al evaluador.
                    status, persisted = oral_get(base)
                    self.assertEqual(persisted["id"], evaluation_id)
                    self.assertEqual(persisted["tasks"][0]["sample"]["text"], RESPONSE)

                os.environ["REFIRE_AGENT_FIXTURE"] = str(
                    FIXTURES / "agent-oral-reference.json"
                )
                with run_server(env) as base:
                    status, before = oral_get(base)
                    self.assertEqual(status, 200)
                    self.assertEqual(before["status"], "failed")
                    self.assertEqual(before["tasks"][0]["sample"]["text"], RESPONSE)
                    status, resumed = oral_post(base, {"action": "resume"})
                    self.assertEqual(status, 200, resumed)
                    self.assertEqual(resumed["id"], evaluation_id)
                    self.assertEqual(resumed["evaluation_count"], 1)
                    self.assertIsNone(resumed["error_code"])
                    self.assertEqual(resumed["status"], "in_progress")
                    self.assertEqual(resumed["completed_tasks"], ["interview"])
                    self.assertEqual(resumed["evaluated_tasks"], ["interview"])
                    self.assertEqual(len(resumed["missing_tasks"]), 4)
                    self.assertEqual(resumed["tasks"][0]["sample"]["text"], RESPONSE)
                    self.assertIsNotNone(resumed["assessment"])
                    assert_visible_judgments_link_valid_samples(self, resumed)
        finally:
            if had_key:
                os.environ["OPENCODE_GO_API_KEY"] = saved_key
            else:
                os.environ.pop("OPENCODE_GO_API_KEY", None)


if __name__ == "__main__":
    unittest.main()
