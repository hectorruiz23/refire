"""RF-26: explicar la evolución con ejemplos, límites y fuentes comparables."""
from __future__ import annotations

import json
import time
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import progress, speech, store

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

BASE = 1_700_000_000_000
DAY = 86_400_000


def item(turn, quote, category="error", pattern="prepositions", phrase=None, **extra):
    data = {
        "turn": turn,
        "turn_id": turn,
        "quote": quote,
        "said": quote,
        "category": category,
        "type": category,
        "kind": category,
        "pattern": pattern,
        "better": "Natural: " + quote,
        "why": "Explicación breve.",
    }
    if phrase is not None:
        data["phrase"] = phrase
    data.update(extra)
    return data


def review(review_id, session_id, dialogue, items, created_at=BASE, **extra):
    data = {
        "id": review_id,
        "session_id": session_id,
        "status": "done",
        "title": "Revisión " + review_id,
        "kind": "Trabajo",
        "goal": "Practicar una reunión",
        "model": "deepseek-v4.1-flash",
        "turns_count": len(dialogue) // 2,
        "aids": 0,
        "strength": "Mantuviste el hilo.",
        "focus": "Concretar el siguiente paso.",
        "next": "Pide una fecha.",
        "items": items,
        "dialogue": dialogue,
        "created_at": created_at,
        "updated_at": created_at,
    }
    data.update(extra)
    return data


def session(session_id, lines, created_at=BASE, title=None, speech_turns=None):
    turns = []
    for index, line in enumerate(lines):
        turn = {
            "author": "user" if index % 2 else "assistant",
            "content": line,
            "created_at": created_at + index * 1000,
        }
        if speech_turns and index in speech_turns:
            turn["speech"] = speech_turns[index]
        turns.append(turn)
    return {
        "id": session_id,
        "title": title or ("Sesión " + session_id),
        "kind": "Trabajo",
        "goal": "Practicar una reunión",
        "role": "",
        "tutor": False,
        "target": "",
        "hint": "",
        "draft": "",
        "aids": 0,
        "status": "closed",
        "created_at": created_at,
        "updated_at": created_at + len(lines) * 1000,
        "turns": turns,
    }


def measurement(useful=2.0, spoken=1.0):
    return {
        "algorithm_version": 1,
        "quality": "ok",
        "valid": True,
        "total_duration_s": useful,
        "useful_duration_s": useful,
        "speech_duration_s": spoken,
        "pause_count": 1,
        "pause_duration_s": 1.0,
        "pause_durations_s": [1.0],
        "segment_count": 2,
        "mean_segment_duration_s": 0.5,
    }


def seed(base, state):
    status, raw, _ = http("POST", base + "/api/studio/state", payload={"state": state})
    assert status == 200, raw
    return json_of(raw)


def get_progress(base, query=""):
    status, raw, _ = http("GET", base + "/api/studio/progress" + query)
    assert status == 200, raw
    return json_of(raw)


class ProgressUnitTests(unittest.TestCase):
    def test_empty_history_guides_to_first_sample_and_single_session_has_no_trend(self):
        empty = progress.build([], [])
        self.assertTrue(empty["empty"])
        self.assertTrue(empty["history_empty"])
        self.assertIn("primera muestra", empty["message"])
        first = empty["first_sample"]
        self.assertIsNotNone(first)
        self.assertIn("primera muestra", first["title"])
        self.assertEqual(first["href"], "#practice")
        for dim in empty["dimensions"]:
            self.assertTrue(dim["insufficient_data"])
            self.assertEqual(dim["status"], "empty")
            self.assertTrue(dim["limits"])

        lines = ["Let's audit the plan.", "I will reach out tomorrow."]
        s = session("s1", lines)
        r = review("r1", "s1", lines, [
            item(1, "reach out", phrase="reach out"),
        ])
        evidence = [{
            "id": "ev1", "card_id": "c1", "phrase": "reach out",
            "kind": "spontaneous", "occurred_at": BASE + 1000,
            "session_id": "s1", "turn": 1, "task_type": "Trabajo",
            "max_clue": 0, "origin": "observed", "status": "confirmed",
            "quote": "I will reach out tomorrow.",
        }]
        one = progress.build([r], [s], evidence=evidence)
        self.assertFalse(one["empty"])
        self.assertIsNotNone(one["examples"])
        self.assertTrue(one["examples"])
        precision = one["precision"]
        self.assertEqual(precision["count"], 1)
        self.assertTrue(precision["examples"])
        self.assertTrue(precision["qualitative"]["available"])
        self.assertTrue(precision["qualitative"]["separate"])
        self.assertFalse(precision["trend"]["available"])
        self.assertEqual(precision["trend"]["direction"], "unknown")
        self.assertIn("sin tendencia", precision["message"])
        self.assertTrue(precision["comparison"]["insufficient_evidence"])
        self.assertTrue(one["repertoire"]["examples"])
        self.assertTrue(one["interaction"]["examples"])
        self.assertEqual(one["sessions"], 1)


class ProgressApiTests(unittest.TestCase):
    def test_criterion_1_api_empty_and_one_session(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                empty = get_progress(base)
                self.assertTrue(empty["empty"])
                self.assertIn("primera muestra", empty["message"])
                self.assertTrue(empty["first_sample"]["steps"])

                lines = ["Hi, tell me about work.", "I will reach out tomorrow."]
                payload = seed(base, {
                    "cards": [{
                        "id": "c-reach", "phrase": "reach out", "cue": "Contactar",
                        "level": 0, "uses": 0, "due": BASE + DAY,
                        "created_at": BASE, "updated_at": BASE,
                    }],
                    "sessions": [session("s1", lines)],
                    "history": [review("r1", "s1", lines, [
                        item(1, "reach out", pattern="prepositions", phrase="reach out"),
                    ])],
                })
                # El estado ya trae la lectura de progreso sin tocar load_state().
                self.assertIn("progress", payload)
                doc = get_progress(base)
                self.assertEqual(doc["sessions"], 1)
                self.assertTrue(doc["examples"])
                for key in ("repertoire", "precision", "interaction", "coherence", "fluency"):
                    dim = doc[key]
                    self.assertIn("period", dim)
                    self.assertIn("modality", dim)
                    self.assertIn("sessions", dim)
                    self.assertIn("limits", dim)
                    self.assertFalse(dim["trend"]["available"])
                    self.assertEqual(dim["trend"]["direction"], "unknown")
                self.assertEqual(doc["precision"]["count"], 1)
                self.assertTrue(doc["precision"]["examples"])

    def test_criterion_2_different_lengths_expose_count_denominator_and_ignore_interlocutor(self):
        s1_lines = ["Tell me about the launch.", "We shipped the launch yesterday."]
        s2_lines = [
            "How did the client react?",
            "The client asked for one more review and we agreed to send a plan.",
        ]
        s1 = session("s1", s1_lines, created_at=BASE)
        s2 = session("s2", s2_lines, created_at=BASE + DAY)
        r1 = review("r1", "s1", s1_lines, [
            item(1, "shipped the launch", pattern="word-choice"),
        ], created_at=BASE + 5000)
        r2 = review("r2", "s2", s2_lines, [
            item(1, "asked for one more", pattern="prepositions"),
            item(1, "we agreed to send", pattern="verb-form"),
        ], created_at=BASE + DAY + 5000)
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"sessions": [s1, s2], "history": [r1, r2]})
                first = get_progress(base)
                precision = first["precision"]
                learner_words = (
                    speech.word_count(s1_lines[1]) + speech.word_count(s2_lines[1])
                )
                self.assertEqual(precision["count"], 3)
                self.assertEqual(precision["denominator"], learner_words)
                self.assertEqual(precision["denominator_unit"], "learner_words")
                self.assertAlmostEqual(
                    precision["rate"], 3 / learner_words * 100, places=4
                )
                self.assertTrue(precision["comparison"]["sufficient"])
                self.assertIsNotNone(precision["recent"]["denominator"])
                self.assertIsNotNone(precision["previous"]["denominator"])
                interaction = first["interaction"]
                self.assertEqual(interaction["learner_words"], learner_words)
                self.assertEqual(interaction["count"], 2)
                self.assertEqual(interaction["denominator"], 2)

                # Añadir muchas palabras del interlocutor no cambia la tasa del alumno.
                changed = dict(s2)
                changed["turns"] = [dict(turn) for turn in s2["turns"]]
                changed["turns"][0]["content"] = (
                    "How did the client react? " + "interlocutor " * 80
                )
                seed(base, {"sessions": [changed]})
                second = get_progress(base)
                self.assertEqual(second["precision"]["count"], 3)
                self.assertEqual(second["precision"]["denominator"], learner_words)
                self.assertAlmostEqual(
                    second["precision"]["rate"], precision["rate"], places=6
                )
                self.assertEqual(
                    second["interaction"]["learner_words"], learner_words
                )
                self.assertEqual(second["interaction"]["rate"], interaction["rate"])

    def test_criterion_3_written_is_not_acoustic_and_discard_updates_dimensions(self):
        lines = [
            "How was the meeting?",
            "We should reach out before Friday.",
            "Anything else?",
            "We need to discuss the timeline.",
        ]
        state = {
            "sessions": [session("written-1", lines)],
            "history": [review("rw", "written-1", lines, [
                item(1, "reach out", pattern="discourse", phrase="reach out"),
                item(3, "discuss the timeline", pattern="prepositions"),
            ])],
        }
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, state)
                before = get_progress(base)
                fluency = before["fluency"]
                self.assertFalse(fluency["audio_available"])
                self.assertTrue(fluency["abstain"])
                self.assertTrue(fluency["insufficient_data"])
                self.assertEqual(fluency["acoustic_samples"], 0)
                self.assertEqual(fluency["samples"], [])
                self.assertIsNone(fluency["rate"])
                self.assertIsNone(fluency["words_per_minute"])
                self.assertIsNone(fluency["articulation_rate"])
                self.assertIsNone(fluency["score"])
                self.assertIn("Sin muestra acústica", fluency["message"])
                self.assertNotIn("written-1", fluency["session_ids"])
                self.assertEqual(before["precision"]["count"], 2)
                self.assertEqual(before["coherence"]["count"], 1)
                self.assertEqual(before["repertoire"]["count"], 1)

                # Retirar la cita de «reach out» actualiza las dimensiones afectadas.
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200, raw)
                observations = json_of(raw)["state"]["history"][0]["observations"]
                target = next(obs for obs in observations
                              if obs["original"] == "reach out")
                status, raw, _ = http(
                    "POST", base + "/api/studio/observation",
                    payload={"id": target["id"], "action": "discard"},
                )
                self.assertEqual(status, 200, raw)
                after = get_progress(base)
                self.assertEqual(after["precision"]["count"], 1)
                self.assertEqual(after["coherence"]["count"], 0)
                self.assertEqual(after["repertoire"]["count"], 0)
                self.assertEqual(after["excluded"]["discarded"], 1)
                self.assertNotIn(
                    target["id"],
                    {ex.get("evidence_id") for ex in after["precision"]["examples"]},
                )
                # Fluidez sigue sin muestra acústica tras retirar una cita de texto.
                self.assertTrue(after["fluency"]["abstain"])
                self.assertEqual(after["fluency"]["acoustic_samples"], 0)

    def test_criterion_4_filters_modality_period_and_frontend_roundtrip(self):
        now = int(time.time() * 1000)
        lines_spoken = ["Good morning.", "I will reach out today."]
        lines_written = ["Hello.", "We should review the plan."]
        spoken = session("spoken-1", lines_spoken, created_at=now - DAY,
                         speech_turns={1: measurement()})
        written_old = session("written-old", lines_written, created_at=now - 60 * DAY)
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {
                    "sessions": [spoken, written_old],
                    "history": [
                        review("r-spoken", "spoken-1", lines_spoken, [
                            item(1, "reach out", pattern="prepositions"),
                        ], created_at=now - DAY + 5000),
                        review("r-written", "written-old", lines_written, [
                            item(1, "review the plan", pattern="prepositions"),
                        ], created_at=now - 60 * DAY + 5000),
                    ],
                })
                all_doc = get_progress(base)
                self.assertEqual(all_doc["filters"]["modality"], "all")
                self.assertEqual(set(all_doc["session_ids"]),
                                 {"spoken-1", "written-old"})
                # Solo audio válido en la dimensión de fluidez.
                self.assertEqual(all_doc["fluency"]["acoustic_sample_count"], 1)
                self.assertEqual(all_doc["fluency"]["session_ids"], ["spoken-1"])
                self.assertFalse(all_doc["fluency"]["abstain"])
                self.assertIsNotNone(all_doc["fluency"]["words_per_minute"])
                self.assertEqual(
                    all_doc["fluency"]["denominators_s"]["words_per_minute"],
                    all_doc["fluency"]["useful_duration_s"],
                )

                spoken_doc = get_progress(base, "?modality=spoken")
                self.assertEqual(spoken_doc["session_ids"], ["spoken-1"])
                self.assertEqual(spoken_doc["precision"]["count"], 1)
                written_doc = get_progress(base, "?modality=written")
                self.assertEqual(written_doc["session_ids"], ["written-old"])
                self.assertTrue(written_doc["fluency"]["abstain"])
                self.assertEqual(written_doc["fluency"]["acoustic_samples"], 0)
                recent_doc = get_progress(base, "?period=30d")
                self.assertEqual(recent_doc["session_ids"], ["spoken-1"])
                self.assertEqual(recent_doc["period"]["key"], "30d")
                # El alias de evolución y los endpoints de estado comparten contrato.
                status, raw, _ = http("GET", base + "/api/studio/evolution?period=30d")
                self.assertEqual(status, 200, raw)
                self.assertEqual(json_of(raw)["progress"]["session_ids"], ["spoken-1"])
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200, raw)
                self.assertIn("progress", json_of(raw))
                status, raw, _ = http("GET", base + "/api/studio/evidence")
                self.assertEqual(status, 200, raw)
                self.assertIn("progress", json_of(raw))
                status, raw, _ = http("GET", base + "/api/studio/progress?period=0")
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "invalid_query")
                status, raw, _ = http("GET", base + "/api/studio/progress?modality=inventada")
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "invalid_query")

        source = STUDIO_JS.read_text(encoding="utf-8")
        for text in (
            "/api/studio/progress", "Repertorio", "Precisión", "Interacción",
            "Coherencia", "Fluidez", "Periodo", "Modalidad", "Datos insuficientes",
            "Sin muestra acústica", "Abrir evidencia", "Volver al periodo seleccionado",
            "progressFilterHash", "progressSummary()", "params.get('period')",
            "params.get('evidence')", "query.set('back'", "progress: payload.progress",
            "payload.progress && typeof payload.progress === 'object'",
        ):
            self.assertIn(text, source)
        progress_start = source.index("function progress()")
        progress_end = source.index("function settings()")
        self.assertIn("progressSummary()", source[progress_start:progress_end])
        self.assertIn("recurring-back", source[progress_start:progress_end])
        css = STUDIO_CSS.read_text(encoding="utf-8")
        for selector in (
            ".progress-summary", ".progress-dimensions", ".progress-dim",
            ".progress-filter-panel", ".progress-evidence-detail", ".progress-abstain",
        ):
            self.assertIn(selector, css)


if __name__ == "__main__":
    unittest.main()
