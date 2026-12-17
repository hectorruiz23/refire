"""RF-34: medición local del habla con audio sintético y transcripción controlada."""
from __future__ import annotations

import array
import contextlib
import io
import json
import math
import os
import tempfile
import threading
import unittest
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import support

import app
from lib import coach, speech, store


RATE = 16000
TONE_HZ = 220
TONE_AMP = 12000
WINDOW_S = speech.WINDOW_MS / 1000.0


def wav_bytes(segments, rate=RATE) -> bytes:
    """WAV mono 16 kHz con tramos sintéticos ('tone'|'silence', segundos)."""
    samples = array.array("h")
    for kind, seconds in segments:
        count = int(round(rate * seconds))
        if kind == "silence":
            samples.extend([0] * count)
        else:
            samples.extend(
                int(TONE_AMP * math.sin(2 * math.pi * TONE_HZ * i / rate))
                for i in range(count)
            )
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return buffer.getvalue()


def empty_wav(rate=RATE) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"")
    return buffer.getvalue()


def audio_files(root: Path) -> set[str]:
    return {
        str(path.relative_to(root))
        for path in Path(root).rglob("*")
        if path.is_file() and path.suffix.lower() in (
            ".wav", ".webm", ".ogg", ".mp3", ".m4a", ".opus"
        )
    }


class _QuietHandler(app.Handler):
    def log_message(self, fmt, *args):
        pass


@contextlib.contextmanager
def in_process_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


class AnalyzerTests(unittest.TestCase):
    def test_criterion_1_two_segments_and_known_pause(self):
        audio = wav_bytes([("tone", 0.5), ("silence", 1.0), ("tone", 0.5)])

        result = speech.analyze(audio, "one two three four", turn_id=7)

        self.assertTrue(result["valid"])
        self.assertEqual(result["quality"], "ok")
        self.assertEqual(result["turn_id"], 7)
        self.assertEqual(result["algorithm_version"], speech.ALGORITHM_VERSION)
        self.assertEqual(result["pause_count"], 1)
        self.assertAlmostEqual(result["pause_duration_s"], 1.0, delta=WINDOW_S)
        self.assertAlmostEqual(result["pause_durations_s"][0], 1.0, delta=WINDOW_S)
        self.assertEqual(result["segment_count"], 2)
        self.assertAlmostEqual(result["mean_segment_duration_s"], 0.5, delta=WINDOW_S)
        self.assertAlmostEqual(result["speech_duration_s"], 1.0, delta=2 * WINDOW_S)
        self.assertAlmostEqual(result["useful_duration_s"], 2.0, delta=2 * WINDOW_S)
        self.assertEqual(result["word_count"], 4)
        self.assertAlmostEqual(
            result["words_per_minute"],
            result["word_count"] / result["useful_duration_s"] * 60,
            delta=0.01,
        )
        self.assertAlmostEqual(
            result["articulation_rate"],
            result["word_count"] / result["speech_duration_s"] * 60,
            delta=0.01,
        )
        self.assertEqual(
            result["denominators_s"],
            {
                "words_per_minute": result["useful_duration_s"],
                "articulation_rate": result["speech_duration_s"],
            },
        )

    def test_criterion_2_margins_and_button_wait_do_not_change_internal_pauses(self):
        unscripted = wav_bytes(
            [("tone", 0.5), ("silence", 1.0), ("tone", 0.5)]
        )
        padded = wav_bytes([
            ("silence", 0.73), ("tone", 0.5), ("silence", 1.0),
            ("tone", 0.5), ("silence", 1.37),
        ])
        base = speech.analyze(unscripted, "one two three four")
        with_margins = speech.analyze(padded, "one two three four")

        self.assertGreater(with_margins["total_duration_s"], base["total_duration_s"])
        for key in (
            "pause_count", "pause_durations_s", "pause_duration_s",
            "useful_duration_s", "speech_duration_s", "segment_count",
            "mean_segment_duration_s", "words_per_minute", "articulation_rate",
        ):
            self.assertEqual(with_margins[key], base[key], key)

        # La espera entre botones (marcas de tiempo del turno/Sam) no entra en la
        # medición: el mismo audio en turnos con relojes distintos da lo mismo.
        with tempfile.TemporaryDirectory(prefix="speech-turns-") as tmp:
            root = Path(tmp)
            (root / "learner.wav").write_bytes(unscripted)
            first = speech.measure_turns([{
                "number": 1, "role": "user", "text": "one two three four",
                "wav": "learner.wav", "created_at": 1000, "ms": 100,
            }], base_dir=root)[0]
            second = speech.measure_turns([{
                "number": 9, "role": "user", "text": "one two three four",
                "wav": "learner.wav", "created_at": 999999, "ms": 90000,
            }], base_dir=root)[0]
        for key in (
            "pause_count", "pause_durations_s", "useful_duration_s",
            "speech_duration_s", "words_per_minute", "articulation_rate",
        ):
            self.assertEqual(first[key], second[key], key)

    def test_criterion_3_invalid_samples_are_marked_without_zero_division(self):
        voice = wav_bytes([("tone", 0.8)])

        silence = speech.analyze(wav_bytes([("silence", 1.0)]), "hello world")
        self.assertFalse(silence["valid"])
        self.assertEqual(silence["quality"], "silence")
        self.assertEqual(silence["useful_duration_s"], 0.0)
        self.assertEqual(silence["speech_duration_s"], 0.0)
        self.assertIsNone(silence["words_per_minute"])
        self.assertIsNone(silence["articulation_rate"])

        truncated = speech.analyze(voice[: len(voice) // 2], "hello world")
        self.assertFalse(truncated["valid"])
        self.assertEqual(truncated["quality"], "truncated")
        self.assertIsNone(truncated["words_per_minute"])
        self.assertIsNone(truncated["articulation_rate"])

        empty_text = speech.analyze(voice, "   ")
        self.assertFalse(empty_text["valid"])
        self.assertEqual(empty_text["quality"], "empty_text")
        self.assertEqual(empty_text["word_count"], 0)
        self.assertIsNone(empty_text["words_per_minute"])
        self.assertIsNone(empty_text["articulation_rate"])
        self.assertGreater(empty_text["useful_duration_s"], 0.0)

        zero = speech.analyze(empty_wav(), "hello")
        self.assertFalse(zero["valid"])
        self.assertEqual(zero["quality"], "zero_duration")
        self.assertEqual(zero["total_duration_s"], 0.0)
        self.assertIsNone(zero["words_per_minute"])
        self.assertIsNone(zero["articulation_rate"])

        short = speech.analyze(wav_bytes([("tone", 0.1)]), "hi")
        self.assertFalse(short["valid"])
        self.assertEqual(short["quality"], "insufficient")

        unreadable = speech.analyze(b"not an audio file", "hello")
        self.assertFalse(unreadable["valid"])
        self.assertEqual(unreadable["quality"], "unreadable")
        self.assertIsNone(unreadable["words_per_minute"])

    def test_criterion_4_assistant_and_written_turns_create_no_measurement(self):
        with tempfile.TemporaryDirectory(prefix="speech-turns-") as tmp:
            root = Path(tmp)
            (root / "sam.wav").write_bytes(wav_bytes([("tone", 0.5)]))
            (root / "learner.wav").write_bytes(
                wav_bytes([("tone", 0.5), ("silence", 1.0), ("tone", 0.5)])
            )
            before = {path.name for path in root.iterdir()}
            turns = [
                {"number": 1, "role": "assistant", "text": "How are you?",
                 "wav": "sam.wav"},
                {"number": 2, "role": "user", "text": "I am fine thank you"},
                {"number": 3, "role": "user", "text": "one two three four",
                 "wav": "learner.wav"},
            ]

            results = speech.measure_turns(turns, base_dir=root)

            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["turn_id"], 3)
            self.assertTrue(results[0]["valid"])
            self.assertEqual(results[0]["pause_count"], 1)
            after = {path.name for path in root.iterdir()}
            self.assertEqual(after, before)
            self.assertFalse(list(root.glob("*.16k.wav")))

    def test_no_audio_files_are_left_after_normalization(self):
        with tempfile.TemporaryDirectory(prefix="speech-path-") as tmp:
            root = Path(tmp)
            source = root / "turn.wav"
            source.write_bytes(wav_bytes([("tone", 0.5), ("silence", 1.0),
                                          ("tone", 0.5)]))
            before = audio_files(root)

            result = speech.analyze(source, "one two three four")

            self.assertTrue(result["valid"])
            self.assertEqual(audio_files(root), before)
            self.assertEqual(audio_files(root), {"turn.wav"})


class StorageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="speech-store-")
        self.data = Path(self._tmp.name) / "data"
        self.data.mkdir()
        self._saved = os.environ.get("REFIRE_DATA")
        os.environ["REFIRE_DATA"] = str(self.data)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("REFIRE_DATA", None)
        else:
            os.environ["REFIRE_DATA"] = self._saved
        self._tmp.cleanup()

    def _measurement(self):
        audio = wav_bytes([("tone", 0.5), ("silence", 1.0), ("tone", 0.5)])
        return speech.analyze(audio, "one two three four")

    def test_only_learner_recorded_turns_are_stored_without_audio(self):
        measurement = self._measurement()
        turns = [
            {"author": "assistant", "content": "How are you?", "speech": measurement},
            {"author": "user", "content": "I am fine thank you"},
            {"author": "user", "content": "one two three four", "speech": measurement},
        ]
        with store.open_studio() as db:
            db.save_session({"id": "sesion-voz", "title": "Voz", "turns": turns})

            stored = db.get_session("sesion-voz")
            rows = db.list_speech_measurements("sesion-voz")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["position"], 2)
            self.assertEqual(rows[0]["turn_id"], 2)
            self.assertEqual(rows[0]["algorithm_version"], speech.ALGORITHM_VERSION)
            self.assertEqual(rows[0]["quality"], "ok")
            self.assertTrue(rows[0]["valid"])
            self.assertNotIn("speech", stored["turns"][0])
            self.assertNotIn("speech", stored["turns"][1])
            self.assertEqual(stored["turns"][2]["speech"]["turn_id"], 2)
            self.assertEqual(stored["turns"][2]["speech"]["pause_count"], 1)
            self.assertNotIn("audio", json.dumps(rows[0]["metrics"]))
            self.assertNotIn("wav", json.dumps(rows[0]["metrics"]))
            self.assertEqual(audio_files(self.data), set())

            with self.assertRaises(store.InvalidRecord):
                db.save_speech_measurement("sesion-voz", 0, measurement)

    def test_editing_accepted_text_keeps_pauses_and_updates_rate(self):
        measurement = self._measurement()
        session = {
            "id": "sesion-texto",
            "title": "Texto",
            "turns": [
                {"author": "assistant", "content": "Tell me."},
                {"author": "user", "content": "one two three four",
                 "speech": measurement},
            ],
        }
        with store.open_studio() as db:
            db.save_session(session)
            first = db.get_speech_measurement("sesion-texto", 1)
            edited = {
                "id": "sesion-texto",
                "title": "Texto",
                "turns": [
                    {"author": "assistant", "content": "Tell me."},
                    {"author": "user", "content": "one two three four five six"},
                ],
            }
            db.save_session(edited)
            second = db.get_speech_measurement("sesion-texto", 1)

        self.assertEqual(first["metrics"]["pause_durations_s"],
                         second["metrics"]["pause_durations_s"])
        self.assertEqual(first["metrics"]["speech_duration_s"],
                         second["metrics"]["speech_duration_s"])
        self.assertEqual(second["metrics"]["word_count"], 6)
        self.assertAlmostEqual(
            second["metrics"]["words_per_minute"],
            6 / second["metrics"]["useful_duration_s"] * 60,
            delta=0.01,
        )
        self.assertGreater(second["metrics"]["words_per_minute"],
                           first["metrics"]["words_per_minute"])


class ReceiveListenTests(unittest.TestCase):
    def setUp(self):
        self.env = support.TestEnv("agent-drills.json").__enter__()
        self.addCleanup(self.env.__exit__, None, None, None)
        self.stt = mock.Mock()
        self.stt.transcribe.return_value = "one two three four"
        self.tts = mock.Mock()
        self._providers = mock.patch.object(
            coach, "providers", return_value=(self.stt, None, self.tts)
        )
        self._providers.start()
        self.addCleanup(self._providers.stop)
        self._server = in_process_server()
        self.base = self._server.__enter__()
        self.addCleanup(self._server.__exit__, None, None, None)

    def _listen(self, audio: bytes):
        return support.http(
            "POST", self.base + "/api/coach/listen", body=audio,
            headers={"Content-Type": "audio/wav", "X-Refire": "studio"},
        )

    def test_listen_returns_transcript_and_measurement_without_new_audio(self):
        audio = wav_bytes([("tone", 0.5), ("silence", 1.0), ("tone", 0.5)])
        before = audio_files(self.env.data)

        status, raw, _headers = self._listen(audio)

        self.assertEqual(status, 200, raw[:300])
        body = json.loads(raw.decode("utf-8"))
        self.assertTrue(body["ok"])
        self.assertEqual(body["text"], "one two three four")
        self.assertTrue(body["speech"]["valid"])
        self.assertEqual(body["speech"]["pause_count"], 1)
        self.assertAlmostEqual(body["speech"]["pause_duration_s"], 1.0,
                               delta=WINDOW_S)
        self.assertEqual(audio_files(self.env.data), before)

    def test_measurement_failure_keeps_voice_exchange_available(self):
        audio = wav_bytes([("tone", 0.5), ("silence", 1.0), ("tone", 0.5)])
        with mock.patch.object(speech, "analyze", side_effect=RuntimeError("roto")):
            status, raw, _headers = self._listen(audio)

        self.assertEqual(status, 200, raw[:300])
        body = json.loads(raw.decode("utf-8"))
        self.assertTrue(body["ok"])
        self.assertEqual(body["text"], "one two three four")
        self.assertNotIn("speech", body)


if __name__ == "__main__":
    unittest.main()
