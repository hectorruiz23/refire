"""RF-35: comparar fluidez en situaciones similares con totales ponderados."""
from __future__ import annotations

import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import progress, speech

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

BASE = 1_700_000_000_000
DAY = 86_400_000


def measurement(useful=2.0, spoken=1.0, *, pauses=1, pause_duration=1.0,
                segments=2, mean_segment=0.5, quality="ok", valid=True,
                word_count=None):
    data = {
        "algorithm_version": 1,
        "quality": quality,
        "valid": valid,
        "total_duration_s": useful,
        "useful_duration_s": useful,
        "speech_duration_s": spoken,
        "pause_count": pauses,
        "pause_duration_s": pause_duration,
        "pause_durations_s": [pause_duration] * pauses if pauses else [],
        "segment_count": segments,
        "mean_segment_duration_s": mean_segment,
    }
    if word_count is not None:
        data["word_count"] = word_count
    return data


def silence_measurement():
    return {
        "algorithm_version": 1,
        "quality": "silence",
        "valid": False,
        "total_duration_s": 1.0,
        "useful_duration_s": 0.0,
        "speech_duration_s": 0.0,
        "pause_count": 0,
        "pause_duration_s": 0.0,
        "pause_durations_s": [],
        "segment_count": 0,
        "mean_segment_duration_s": None,
    }


def session(session_id, lines, *, kind="Trabajo", created_at=BASE,
            speech_turns=None, task_type=None):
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
    data = {
        "id": session_id,
        "title": "Sesión " + session_id,
        "kind": kind,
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
    if task_type is not None:
        data["task_type"] = task_type
    return data


def seed(base, state):
    status, raw, _ = http("POST", base + "/api/studio/state", payload={"state": state})
    assert status == 200, raw
    return json_of(raw)


def get_progress(base, query=""):
    status, raw, _ = http("GET", base + "/api/studio/progress" + query)
    assert status == 200, raw
    return json_of(raw)


class FluencyUnitTests(unittest.TestCase):
    def test_criterion_1_unequal_recordings_match_weighted_manual_calculation(self):
        first = speech.analyze(
            support.tone_wav(2.0), "one two three four", turn_id=1
        )
        second = speech.analyze(
            support.tone_wav(4.0),
            "one two three four five six seven eight nine ten",
            turn_id=1,
        )
        s1 = session("s1", ["Tell me.", "one two three four"],
                     created_at=BASE, speech_turns={1: first})
        s2 = session("s2", ["Tell me too.",
                            "one two three four five six seven eight nine ten"],
                     created_at=BASE + DAY, speech_turns={1: second})

        doc = progress.build([], [s1, s2])
        fluency = doc["fluency"]

        words = first["word_count"] + second["word_count"]
        useful = first["useful_duration_s"] + second["useful_duration_s"]
        spoken = first["speech_duration_s"] + second["speech_duration_s"]
        weighted = words / useful * 60.0
        unweighted = (
            first["words_per_minute"] + second["words_per_minute"]
        ) / 2.0
        self.assertNotAlmostEqual(weighted, unweighted, places=1)
        self.assertEqual(fluency["word_count"], words)
        self.assertAlmostEqual(fluency["useful_duration_s"], useful, places=3)
        self.assertAlmostEqual(fluency["words_per_minute"], weighted, delta=0.05)
        self.assertAlmostEqual(fluency["articulation_rate"],
                               words / spoken * 60.0, delta=0.05)
        self.assertEqual(fluency["denominator_unit"], "s_useful")
        self.assertEqual(fluency["denominators_s"]["words_per_minute"],
                         fluency["useful_duration_s"])
        self.assertEqual(fluency["speed"]["words_per_minute"],
                         fluency["words_per_minute"])
        self.assertEqual(fluency["speed"]["level"], None)
        self.assertEqual(fluency["speed"]["c1_equivalent"], None)
        self.assertTrue(fluency["speed"]["not_a_level"])
        self.assertEqual(fluency["continuity"]["blockage_inferred"], False)
        self.assertIn("pausa", fluency["continuity"]["note"].lower())
        self.assertIn("bloqueo", fluency["continuity"]["note"].lower())
        self.assertIsNotNone(fluency["continuity"]["mean_segment_duration_s"])
        self.assertIn("seconds", fluency["units"].values())
        self.assertIn("words_per_minute", fluency["units"].values())
        self.assertEqual(fluency["from"], "2023-11-14")
        self.assertEqual(fluency["to"], "2023-11-15")
        self.assertEqual(fluency["fluency_sample_size"]["turns"], 2)
        self.assertEqual(fluency["fluency_sample_size"]["sessions"], 2)
        self.assertEqual(fluency["fluency_sample_size"]["words"], words)
        self.assertEqual(fluency["fluency_sample_size"]["useful_duration_s"],
                         useful)
        self.assertIn("ponderada", fluency["uncertainty"]["note"].lower())
        self.assertTrue(fluency["uncertainty"]["limited"])
        # Agrupación por tipo de tarea y modalidad con los mismos totales.
        task_group = fluency["by_task_type"]["Trabajo"]
        self.assertAlmostEqual(task_group["words_per_minute"], weighted, delta=0.05)
        self.assertEqual(task_group["fluency_sample_size"]["turns"], 2)
        self.assertAlmostEqual(
            fluency["by_modality"]["spoken"]["words_per_minute"], weighted,
            delta=0.05,
        )
        self.assertEqual(fluency["speed"]["label"], "Velocidad")
        self.assertEqual(fluency["continuity"]["label"], "Continuidad")

        filtered = progress.build([], [s1, s2], task_type="trabajo")
        self.assertEqual(filtered["filters"]["task_type"], "trabajo")
        self.assertAlmostEqual(filtered["fluency"]["words_per_minute"],
                               weighted, delta=0.05)
        self.assertEqual(len(filtered["fluency"]["task_type_comparisons"]), 1)

    def test_ui_shows_speed_and_continuity_separately_without_c1_or_blockage(self):
        source = STUDIO_JS.read_text(encoding="utf-8")
        for text in (
            "Velocidad", "Continuidad", "Incertidumbre", "Tipo de tarea",
            "progress-fluency-split", "progress-fluency-groups",
            "progress-uncertainty", "progress-missing-acoustic",
            "progressFluencyGroups", "speechSummaryText", "turn-speech",
            "Una velocidad alta no equivale a C1",
            "Una pausa no demuestra un bloqueo",
            "progress-task-type-filters", "task_type",
        ):
            self.assertIn(text, source)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        for selector in (
            ".progress-fluency-split", ".progress-speed", ".progress-continuity",
            ".progress-uncertainty", ".progress-fluency-groups",
            ".progress-missing-acoustic", ".progress-task-type-filters",
            ".turn-speech",
        ):
            self.assertIn(selector, css)


class FluencyApiTests(unittest.TestCase):
    def test_criterion_2_written_silence_and_other_task_type_are_excluded(self):
        spoken_ok = session(
            "spoken-ok",
            ["Tell me.", "We shipped the plan today."],
            kind="Trabajo",
            speech_turns={1: measurement(useful=2.0, spoken=1.0)},
        )
        no_signal = session(
            "no-signal",
            ["Tell me again.", "Hello there."],
            kind="Trabajo",
            speech_turns={1: silence_measurement()},
        )
        written = session(
            "written",
            ["Hello.", "I wrote this answer."],
            kind="Trabajo",
        )
        other_type = session(
            "other-type",
            ["Tell me.", "I led the project last year."],
            kind="Entrevista",
            speech_turns={1: measurement(useful=4.0, spoken=2.0, pauses=0,
                                         pause_duration=0.0, segments=1,
                                         mean_segment=4.0)},
        )
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"sessions": [spoken_ok, no_signal, written, other_type]})

                selected = get_progress(
                    base, "?task_type=Trabajo&modality=spoken"
                )
                self.assertEqual(selected["filters"]["task_type"], "Trabajo")
                self.assertEqual(selected["filters"]["modality"], "spoken")
                self.assertEqual(set(selected["session_ids"]), {"spoken-ok", "no-signal"})
                self.assertNotIn("written", selected["session_ids"])
                self.assertNotIn("other-type", selected["session_ids"])
                fluency = selected["fluency"]
                self.assertEqual(fluency["acoustic_sample_count"], 1)
                self.assertEqual(fluency["session_ids"], ["spoken-ok"])
                self.assertEqual(fluency["word_count"], 5)
                self.assertAlmostEqual(fluency["useful_duration_s"], 2.0)
                self.assertNotIn("no-signal",
                                 [item["session_id"] for item in fluency["samples"]])
                self.assertEqual(selected["invalid_speech"], {"silence": 1})
                self.assertEqual(fluency["excluded"]["invalid_speech_turns"], 1)
                self.assertIn("no-signal", fluency["missing_acoustic"]["sessions"])

                # Sin filtro de modalidad, el turno escrito sigue fuera de la muestra acústica.
                by_task = get_progress(base, "?task_type=Trabajo")
                self.assertIn("written", by_task["session_ids"])
                self.assertEqual(by_task["fluency"]["session_ids"], ["spoken-ok"])
                self.assertGreaterEqual(by_task["fluency"]["excluded"]["written_turns"], 1)
                self.assertEqual(by_task["fluency"]["acoustic_sample_count"], 1)
                self.assertNotIn("other-type", by_task["session_ids"])
                self.assertEqual(
                    {row["key"] for row in by_task["task_type_options"]},
                    {"Trabajo", "Entrevista"},
                )

                only_other = get_progress(
                    base, "?task_type=Entrevista&modality=spoken"
                )
                self.assertEqual(only_other["session_ids"], ["other-type"])
                self.assertEqual(only_other["fluency"]["session_ids"], ["other-type"])
                self.assertEqual(only_other["fluency"]["word_count"], 6)

                status, raw, _ = http(
                    "GET", base + "/api/studio/fluency?task_type=Trabajo&modality=spoken"
                )
                self.assertEqual(status, 200, raw)
                body = json_of(raw)
                self.assertEqual(body["fluency"]["session_ids"], ["spoken-ok"])
                self.assertEqual(body["fluency"]["acoustic_sample_count"], 1)

    def test_criterion_3_edit_text_updates_numerator_and_undo_removes_turn(self):
        first = measurement(useful=2.0, spoken=1.0, pauses=1,
                            pause_duration=1.0, segments=2, mean_segment=0.5)
        second = measurement(useful=3.0, spoken=2.0, pauses=0,
                             pause_duration=0.0, segments=1, mean_segment=3.0)
        original = session(
            "edit-undo",
            ["First prompt.", "one two three four",
             "Second prompt.", "one two three four five six"],
            speech_turns={1: first, 3: second},
        )
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"sessions": [original]})
                before = get_progress(base)["fluency"]
                self.assertEqual(before["word_count"], 10)
                self.assertAlmostEqual(before["useful_duration_s"], 5.0)
                self.assertAlmostEqual(before["words_per_minute"], 120.0)
                self.assertEqual(before["pause_count"], 1)
                self.assertEqual(before["pause_durations_s"], [1.0])

                edited = dict(original)
                edited["turns"] = [dict(turn) for turn in original["turns"]]
                # Editar solo el texto: el sonido y sus silencios no se vuelven a medir.
                edited["turns"][1] = {
                    "author": "user",
                    "content": "one two three four five six seven eight",
                    "created_at": original["turns"][1]["created_at"],
                }
                seed(base, {"sessions": [edited]})
                after_edit = get_progress(base)["fluency"]
                self.assertEqual(after_edit["word_count"], 14)
                self.assertAlmostEqual(after_edit["useful_duration_s"], 5.0)
                self.assertAlmostEqual(after_edit["speech_duration_s"], 3.0)
                self.assertAlmostEqual(after_edit["words_per_minute"], 168.0)
                self.assertEqual(after_edit["pause_count"], 1)
                self.assertEqual(after_edit["pause_durations_s"], [1.0])
                first_sample = next(
                    sample for sample in after_edit["samples"]
                    if sample["session_id"] == "edit-undo"
                    and sample["turn"] == 1
                )
                self.assertEqual(first_sample["word_count"], 8)
                self.assertAlmostEqual(first_sample["words_per_minute"], 240.0)

                # Deshacer el último turno del alumno elimina su contribución.
                undone = dict(original)
                undone["turns"] = [dict(turn) for turn in edited["turns"][:3]]
                seed(base, {"sessions": [undone]})
                after_undo = get_progress(base)["fluency"]
                self.assertEqual(after_undo["acoustic_sample_count"], 1)
                self.assertEqual(after_undo["word_count"], 8)
                self.assertAlmostEqual(after_undo["useful_duration_s"], 2.0)
                self.assertAlmostEqual(after_undo["speech_duration_s"], 1.0)
                self.assertAlmostEqual(after_undo["words_per_minute"], 240.0)
                self.assertEqual(after_undo["pause_count"], 1)
                self.assertEqual(after_undo["pause_durations_s"], [1.0])
                self.assertEqual(len(after_undo["samples"]), 1)
                self.assertEqual(after_undo["samples"][0]["turn"], 1)

                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200, raw)
                self.assertEqual(json_of(raw)["progress"]["fluency"]["word_count"], 8)

    def test_criterion_4_old_session_without_acoustic_data_opens_and_flags_missing(self):
        legacy = session(
            "legacy",
            ["Hi, how was work?", "I practiced this before audio metrics."],
            kind="Trabajo",
            created_at=BASE,
        )
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"sessions": [legacy]})
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200, raw)
                state = json_of(raw)
                self.assertIn("progress", state)
                self.assertTrue(state["progress"]["fluency"]["abstain"])

                doc = get_progress(base)
                self.assertEqual(doc["sessions"], 1)
                self.assertFalse(doc["empty"])
                fluency = doc["fluency"]
                self.assertTrue(fluency["abstain"])
                self.assertFalse(fluency["audio_available"])
                self.assertEqual(fluency["acoustic_sample_count"], 0)
                self.assertEqual(fluency["session_ids"], [])
                self.assertIsNone(fluency["words_per_minute"])
                self.assertIn("Sin muestra acústica", fluency["message"])
                self.assertIn("Faltan datos acústicos", fluency["message"])
                missing = fluency["missing_acoustic"]
                self.assertEqual(missing["count"], 1)
                self.assertEqual(missing["sessions"], ["legacy"])
                self.assertFalse(missing["has_valid_audio"])
                self.assertIn("audio", missing["needed"].lower())
                self.assertEqual(missing["items"][0]["reason"],
                                 "missing_acoustic_data")
                self.assertEqual(doc["missing_acoustic"]["sessions"], ["legacy"])

                status, raw, _ = http("GET", base + "/api/studio/evidence")
                self.assertEqual(status, 200, raw)
                evidence = json_of(raw)
                self.assertTrue(evidence["progress"]["fluency"]["abstain"])
                self.assertEqual(evidence["fluency"]["missing_acoustic"]["sessions"],
                                 ["legacy"])
                status, raw, _ = http("GET", base + "/api/studio/fluency")
                self.assertEqual(status, 200, raw)
                self.assertTrue(json_of(raw)["fluency"]["abstain"])


if __name__ == "__main__":
    unittest.main()
