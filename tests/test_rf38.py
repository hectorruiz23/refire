"""RF-38: comparar voces y tiempos de respuesta.

Los criterios se prueban con reloj, micrófono y reproductor simulados (módulo
de navegador ejecutado con Node), con motores falsos sin red y contra el
servidor real con datos temporales. El registro de diagnóstico se comprueba
como lista cerrada: sin audio, texto del alumno ni credenciales.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import support
from support import TestEnv, http, json_of, run_server

from lib import coach, voice_compare, voice_diagnostics, voice_metrics

ROOT = Path(support.APP)
STUDIO_JS = ROOT / "static" / "studio.js"
STUDIO_HTML = ROOT / "static" / "studio.html"
VOICE_JS = ROOT / "static" / "voice-latency.js"
GUIDE = ROOT / "docs" / "voice-listening-guide.md"
CONTRACT = ROOT / "docs" / "voice-latency.md"
CLI = ROOT / "scripts" / "voice_compare.py"
NODE = shutil.which("node")


def clean_voice_env(env: TestEnv):
    """Aísla la configuración de voz del equipo que ejecuta los tests."""
    updates = {
        "REFIRE_VOICEKIT": str(env.tmp / "no-voicekit.toml"),
        "REFIRE_VOICE_MODEL": str(env.tmp / "no-modelo.onnx"),
        "REFIRE_KOKORO_MODEL": "",
        "REFIRE_KOKORO_VOICES": "",
        "REFIRE_TTS_ENGINE": "",
    }
    return mock.patch.dict(os.environ, updates)


def node_eval(script: str):
    result = subprocess.run(
        [NODE, "-e", script], capture_output=True, text=True, timeout=20,
        cwd=str(ROOT),
    )
    if result.returncode != 0:
        raise AssertionError("node falló: %s\n%s" % (result.stderr, result.stdout))
    return json.loads(result.stdout.strip().splitlines()[-1])


def studio_js_source() -> str:
    return STUDIO_JS.read_text(encoding="utf-8")


class BrowserLatencyCriterionTests(unittest.TestCase):
    """Criterio 1: reloj, micrófono y reproductor simulados."""

    @unittest.skipUnless(NODE, "node no está disponible para ejecutar el módulo del navegador")
    def test_criterion_1_each_interval_matches_known_sequence(self):
        script = r"""
const lib = require('./static/voice-latency.js');
let now = 0;
const clock = () => now;
function turn(editGap) {
  const trace = lib.createTrace(clock);
  now = 1000; trace.mark('record_end');          // termina la grabación
  now = 1600; trace.mark('stt_start');           // sube el audio
  now = 1800; trace.mark('stt_done');            // transcripción lista
  now = 1800 + editGap; trace.mark('llm_start'); // el alumno envía
  now = 2900 + editGap; trace.mark('llm_done');  // respuesta del modelo
  now = 2950 + editGap; trace.mark('tts_start'); // pide voz local
  now = 3300 + editGap; trace.mark('tts_done');  // WAV listo
  now = 3420 + editGap; trace.mark('play_start');// suena
  return trace.finish({engine: 'piper', modelMs: 950, source: 'real'});
}
console.log(JSON.stringify({withoutEdit: turn(0), edited: turn(5000)}));
"""
        data = node_eval(script)
        for label in ("withoutEdit", "edited"):
            record = data[label]
            self.assertEqual(record["stages_ms"], {
                "transcription": 800.0, "generation": 1100.0,
                "synthesis": 400.0, "playback_wait": 120.0,
            }, label)
            self.assertEqual(record["technical_wait_ms"], 2420.0, label)
            self.assertEqual(record["model_ms"], 950.0, label)
        self.assertEqual(data["withoutEdit"]["manual_edit_ms"], 0.0)
        self.assertEqual(data["edited"]["manual_edit_ms"], 5000.0)
        self.assertEqual(data["withoutEdit"]["total_wall_ms"], 2420.0)
        self.assertEqual(data["edited"]["total_wall_ms"], 7420.0)
        # Editar no infla la espera técnica: solo cambia el tiempo excluido.
        self.assertEqual(
            data["edited"]["technical_wait_ms"],
            data["withoutEdit"]["technical_wait_ms"],
        )

    def test_criterion_1_python_metrics_match_the_same_contract(self):
        marks = {
            "record_end": 1000, "stt_start": 1600, "stt_done": 1800,
            "llm_start": 6800, "llm_done": 7900,
            "tts_start": 7950, "tts_done": 8300, "play_start": 8420,
        }
        computed = voice_metrics.compute_intervals(marks)
        self.assertEqual(computed["stages_ms"], {
            "transcription": 800.0, "generation": 1100.0,
            "synthesis": 400.0, "playback_wait": 120.0,
        })
        self.assertEqual(computed["manual_edit_ms"], 5000.0)
        self.assertEqual(computed["technical_wait_ms"], 2420.0)
        self.assertEqual(computed["total_wall_ms"], 7420.0)
        self.assertIsNone(voice_metrics.compute_intervals({
            "record_end": 10, "stt_done": 5, "llm_start": 20,
            "llm_done": 30, "tts_done": 40, "play_start": 50,
        }))

    @unittest.skipUnless(NODE, "node no está disponible para ejecutar el módulo del navegador")
    def test_criterion_1_failure_keeps_partial_stages_and_records_failure(self):
        script = r"""
const lib = require('./static/voice-latency.js');
let now = 0;
const trace = lib.createTrace(() => now);
now = 100; trace.mark('record_end');
now = 500; trace.mark('stt_done');
now = 1500; trace.mark('llm_start');
now = 2500; trace.mark('llm_done');
const record = trace.finishFailure('tts_unavailable', {engine: 'unknown'});
console.log(JSON.stringify(record));
"""
        record = node_eval(script)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["failure"], "tts_unavailable")
        self.assertEqual(record["stages_ms"], {"transcription": 400.0, "generation": 1000.0})
        self.assertEqual(record["technical_wait_ms"], 1400.0)
        self.assertNotIn("text", record)
        self.assertNotIn("audio", record)

    def test_criterion_1_studio_instruments_before_playback_and_keeps_model_ms(self):
        source = studio_js_source()
        html = STUDIO_HTML.read_text(encoding="utf-8")
        self.assertIn('<script src="voice-latency.js"></script>', html)
        self.assertLess(html.index("voice-latency.js"), html.index("studio.js"))
        for marker in ("record_end", "stt_done", "llm_start", "llm_done",
                       "tts_done", "play_start", "manual_edit_ms"):
            self.assertIn(marker, VOICE_JS.read_text(encoding="utf-8"), marker)
        # La marca de envío se toma al pulsar Enviar, después de la revisión
        # manual; el hueco queda fuera de technical_wait_ms.
        self.assertIn("trace.mark('record_end')", source)
        self.assertIn("trace.mark('stt_done')", source)
        self.assertIn("trace.mark('llm_start')", source)
        self.assertIn("trace.mark('llm_done')", source)
        self.assertIn("trace.mark('tts_done')", source)
        self.assertIn("trace.mark('play_start')", source)
        self.assertIn("edición manual", source)
        self.assertIn("Espera técnica", source)
        # El tiempo actual del modelo conserva su etiqueta y no se suma a las fases.
        self.assertIn(" s de modelo", source)
        self.assertIn("model_ms", source)
        self.assertIn("/api/studio/diagnostics", source)


class VoiceAvailabilityCriterionTests(unittest.TestCase):
    """Criterio 2: Kokoro ausente, Piper usable, sin descargas y modo escrito."""

    def test_criterion_2_kokoro_absent_is_unavailable_and_piper_remains_selected(self):
        engines = {
            "piper": {"name": "piper", "available": True, "status": "available",
                      "reason": None, "default": True, "downloads": False},
            "kokoro": {"name": "kokoro", "available": False, "status": "unavailable",
                       "reason": "kokoro_not_installed", "default": False,
                       "downloads": False},
        }
        status = voice_compare.voice_status(engines)
        self.assertEqual(status["default"], "piper")
        self.assertEqual(status["selected"], "piper")
        self.assertTrue(status["piper_available"])
        self.assertFalse(status["kokoro_available"])
        self.assertFalse(status["engines"]["kokoro"]["available"])
        self.assertTrue(status["local_voice_available"])
        self.assertFalse(status["downloads"])
        self.assertIn("kokoro", status["pending_engines"])
        self.assertNotIn("piper", status["pending_engines"])

    def test_criterion_2_no_install_or_download_when_probing(self):
        with mock.patch.object(voice_compare, "_find_spec", return_value=False):
            engines = voice_compare.detect_engines()
        self.assertFalse(engines["kokoro"]["available"])
        self.assertEqual(engines["kokoro"]["reason"], "kokoro_not_installed")
        for name in ("piper", "kokoro"):
            self.assertFalse(engines[name]["downloads"])
            self.assertFalse(engines[name]["install_on_demand"])
        source = (ROOT / "lib" / "voice_compare.py").read_text(encoding="utf-8")
        for forbidden in ("pip install", "urlopen", "urllib.request", "requests.get",
                          "huggingface", "wget", "curl "):
            self.assertNotIn(forbidden, source, forbidden)

    def test_criterion_2_explicit_kokoro_choice_falls_back_to_piper(self):
        engines = {
            "piper": {"available": True, "reason": None, "default": True},
            "kokoro": {"available": False, "reason": "kokoro_not_installed", "default": False},
        }
        with mock.patch.dict(os.environ, {"REFIRE_TTS_ENGINE": "kokoro"}):
            status = voice_compare.voice_status(engines)
        self.assertEqual(status["selected"], "piper")
        self.assertEqual(status["fallback_reason"], "kokoro_unavailable")
        self.assertFalse(status["explicit_choice"])

    def test_criterion_2_without_local_voice_written_mode_still_available(self):
        engines = {
            "piper": {"available": False, "reason": "piper_not_installed", "default": True},
            "kokoro": {"available": False, "reason": "kokoro_not_installed", "default": False},
        }
        status = voice_compare.voice_status(engines)
        self.assertFalse(status["local_voice_available"])
        self.assertTrue(status["written_fallback"])
        self.assertEqual(status["selected"], "piper")
        self.assertIn("Sin voz local se conserva el modo escrito", studio_js_source())

        # El texto de Sam sigue funcionando aunque la voz local falle con 503.
        with mock.patch.object(coach, "providers", side_effect=RuntimeError("sin voz")), \
                mock.patch.object(coach, "generate", return_value="Noted."):
            with self.assertRaises(coach.Problem) as error:
                coach.handle("voice", {"text": "Hello"})
            self.assertEqual(error.exception.status, 503)
            self.assertEqual(
                coach.handle("reply", {"lines": ["Hi", "Hello"],
                                       "role": "You are a friendly interviewer."})["text"],
                "Noted.",
            )
        self.assertIn('<textarea id="draft"', studio_js_source())

    def test_criterion_2_http_reports_kokoro_absent_without_times(self):
        with TestEnv(agent_fixture=None) as env:
            with clean_voice_env(env):
                with run_server(env) as base:
                    status, raw, _headers = http("GET", base + "/api/studio/voice")
        self.assertEqual(status, 200, raw[:300])
        body = json_of(raw)
        self.assertTrue(body["ok"])
        voice = body["voice"]
        self.assertEqual(voice["default"], "piper")
        self.assertEqual(voice["selected"], "piper")
        self.assertFalse(voice["engines"]["kokoro"]["available"])
        self.assertEqual(voice["engines"]["kokoro"]["status"], "unavailable")
        self.assertFalse(voice["downloads"])
        self.assertTrue(voice["written_fallback"])
        self.assertIsNone(body["comparison"])
        self.assertEqual(body["guide"]["path"], "docs/voice-listening-guide.md")


class VoiceComparisonCriterionTests(unittest.TestCase):
    """Criterio 3: comparación real/simulada y motores pendientes sin tiempos."""

    def test_criterion_3_simulated_comparison_is_labeled_and_missing_engine_is_pending(self):
        report = voice_compare.run_comparison(source="simulated", repeats=1)
        self.assertEqual(report["source"], "simulated")
        self.assertTrue(report["simulated"])
        self.assertFalse(report["real_measurements_available"])
        self.assertIn("short", [p["id"] for p in report["phrases"]])
        self.assertEqual(
            sorted(p["category"] for p in report["phrases"]),
            ["long", "numbers", "question", "short"],
        )
        piper = report["engines"]["piper"]
        self.assertEqual(piper["status"], "measured")
        self.assertEqual(piper["source"], "simulated")
        self.assertEqual(piper["cold"]["samples"], 4)
        self.assertEqual(piper["cold"]["median_ms"], 102.5)
        self.assertEqual(piper["cold"]["p95_ms"], 125.0)
        self.assertEqual(piper["cold"]["failures"], 0)
        self.assertEqual(piper["warm"]["samples"], 4)
        self.assertEqual(piper["warm"]["median_ms"], 77.5)
        self.assertEqual(piper["warm"]["p95_ms"], 100.0)

        kokoro = report["engines"]["kokoro"]
        self.assertEqual(kokoro["status"], "pending")
        self.assertTrue(kokoro["pending"])
        self.assertFalse(kokoro["available"])
        for key in ("median_ms", "p95_ms", "load_ms"):
            self.assertIsNone(kokoro[key], key)
            if key in kokoro["cold"]:
                self.assertIsNone(kokoro["cold"][key])
            if key in kokoro["warm"]:
                self.assertIsNone(kokoro["warm"][key])
        self.assertEqual(kokoro["samples"], 0)
        self.assertEqual(kokoro["failures"], 0)
        self.assertIn("kokoro", report["pending_engines"])
        self.assertTrue(any("simulados" in warning for warning in report["warnings"]))
        self.assertTrue(any("kokoro" in warning for warning in report["warnings"]))
        self.assertEqual(report["default_engine"], "piper")
        self.assertEqual(report["selected_engine"], "piper")

    def test_criterion_3_real_report_separates_cold_warm_and_failures(self):
        clock = voice_compare.SimulatedClock()
        durations = [100, 200, 300, 400, 50, 60, 70, 80]

        def load():
            clock.advance(200)
            calls = {"index": 0}

            def speak(_text):
                value = durations[calls["index"]]
                calls["index"] += 1
                clock.advance(value)
                return b"wav"

            return speak

        adapters = {
            "piper": {"available": True, "reason": None, "load": load},
            "kokoro": {"available": False, "reason": "kokoro_unavailable"},
        }
        report = voice_compare.run_comparison(
            source="real", adapters=adapters, repeats=1, clock=clock
        )
        self.assertEqual(report["source"], "real")
        self.assertFalse(report["simulated"])
        self.assertTrue(report["real_measurements_available"])
        self.assertFalse(report["real_comparison_ready"])
        piper = report["engines"]["piper"]
        self.assertEqual(piper["device"], "cpu")
        self.assertEqual(piper["load_ms"], 200.0)
        self.assertEqual(piper["cold"]["samples"], 4)
        self.assertEqual(piper["cold"]["median_ms"], 250.0)
        self.assertEqual(piper["cold"]["p95_ms"], 400.0)
        self.assertEqual(piper["cold"]["failures"], 0)
        self.assertEqual(piper["warm"]["samples"], 4)
        self.assertEqual(piper["warm"]["median_ms"], 65.0)
        self.assertEqual(piper["warm"]["p95_ms"], 80.0)
        self.assertEqual(piper["failures"], 0)
        self.assertEqual(report["engines"]["kokoro"]["status"], "pending")

    def test_criterion_3_statistics_include_samples_median_p95_and_failures(self):
        summary = voice_metrics.summarize_durations([10, 20, 30, 40], failures=1)
        self.assertEqual(summary, {
            "samples": 4, "attempts": 5, "failures": 1,
            "median_ms": 25.0, "p95_ms": 40.0,
        })
        empty = voice_metrics.summarize_durations([], failures=2)
        self.assertEqual(empty["samples"], 0)
        self.assertEqual(empty["failures"], 2)
        self.assertIsNone(empty["median_ms"])
        self.assertIsNone(empty["p95_ms"])

    def test_criterion_3_failed_calls_are_counted_without_fake_times(self):
        clock = voice_compare.SimulatedClock()

        def load():
            clock.advance(50)
            state = {"calls": 0}

            def speak(_text):
                state["calls"] += 1
                if state["calls"] == 2:
                    raise RuntimeError("voz rota")
                clock.advance(30)
                return b"wav"

            return speak

        report = voice_compare.run_comparison(
            source="real",
            adapters={
                "piper": {"available": True, "load": load},
                "kokoro": {"available": False, "reason": "kokoro_unavailable"},
            },
            repeats=0, clock=clock,
        )
        piper = report["engines"]["piper"]
        self.assertEqual(piper["cold"]["samples"], 3)
        self.assertEqual(piper["cold"]["failures"], 1)
        self.assertEqual(piper["cold"]["median_ms"], 30.0)
        self.assertEqual(piper["cold"]["p95_ms"], 30.0)
        self.assertEqual(piper["failures"], 1)
        self.assertEqual(piper["attempts"], 4)

    def test_criterion_3_comparison_file_and_latency_sources_stay_separate(self):
        report = voice_compare.run_comparison(source="simulated", repeats=0)
        with TestEnv(agent_fixture=None) as env:
            voice_compare.save_report(report)
            real_payload = {
                "source": "real", "engine": "piper",
                "stages_ms": {"transcription": 100, "generation": 200,
                              "synthesis": 50, "playback_wait": 50},
            }
            simulated_payload = {
                "source": "simulated", "engine": "piper",
                "stages_ms": {"transcription": 900, "generation": 900,
                              "synthesis": 900, "playback_wait": 900},
            }
            with run_server(env) as base:
                for payload in (real_payload, simulated_payload):
                    status, raw, _headers = http(
                        "POST", base + "/api/studio/diagnostics", payload=payload
                    )
                    self.assertEqual(status, 200, raw[:300])
                status, raw, _headers = http("GET", base + "/api/studio/voice")
                self.assertEqual(status, 200, raw[:300])
                body = json_of(raw)
                self.assertEqual(body["comparison"]["source"], "simulated")
                self.assertTrue(body["comparison"]["simulated"])
                summary = body["latency"]
                self.assertEqual(summary["sources"]["real"]["samples"], 1)
                self.assertEqual(summary["sources"]["real"]["median_ms"], 400.0)
                self.assertEqual(summary["sources"]["simulated"]["samples"], 1)
                self.assertEqual(summary["sources"]["simulated"]["median_ms"], 3600.0)
                self.assertNotIn(
                    2000.0, [summary["median_ms"], summary["p95_ms"]]
                )

    def test_criterion_3_cli_simulated_marks_pending_and_never_fakes_missing_engine(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "--simulated", "--no-write", "--json"],
            capture_output=True, text=True, timeout=30, cwd=str(ROOT),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["source"], "simulated")
        self.assertEqual(report["engines"]["kokoro"]["status"], "pending")
        self.assertIsNone(report["engines"]["kokoro"]["median_ms"])
        self.assertIsNone(report["engines"]["kokoro"]["p95_ms"])
        listed = subprocess.run(
            [sys.executable, str(CLI), "--list-phrases"],
            capture_output=True, text=True, timeout=30, cwd=str(ROOT),
        )
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(
            sorted(p["category"] for p in json.loads(listed.stdout)),
            ["long", "numbers", "question", "short"],
        )


class DiagnosticsCriterionTests(unittest.TestCase):
    """Criterio 4: registro sin audio, texto del alumno ni credenciales."""

    SECRETS = {
        "text": "Mi frase privada del alumno",
        "transcript": "transcripción privada distinta",
        "audio": "UklGRiQAAABXQVZFZm10IBAAAAAB",
        "audio_b64": "QUJDREVGR0g=",
        "api_key": "clave-ficticia-123",
        "token": "token-secreto-456",
        "authorization": "credencial-ficticia-789",
        "credentials": "usuario:clave",
        "password": "contrasena-xyz",
        "prompt": "prompt privado",
    }

    def test_criterion_4_sanitize_uses_closed_allowlist(self):
        payload = {
            "source": "real", "engine": "piper", "cold": False,
            "stages_ms": {"transcription": 500, "generation": 700,
                          "synthesis": 200, "playback_wait": 100,
                          "text": "no entra", "audio": "no entra"},
            "manual_edit_ms": 3000,
            "model_ms": 650,
            "technical_wait_ms": 999999,
            **self.SECRETS,
        }
        record = voice_diagnostics.sanitize_record(payload)
        serialized = json.dumps(record, ensure_ascii=False)
        for key in self.SECRETS:
            self.assertNotIn(key, record)
            self.assertNotIn('"%s"' % key, serialized)
            self.assertNotIn(self.SECRETS[key], serialized)
        self.assertEqual(set(record), {
            "schema_version", "recorded_at", "source", "origin", "engine",
            "cold", "status", "failure", "stages_ms", "manual_edit_ms",
            "technical_wait_ms", "total_wall_ms", "manual_edit_excluded",
            "model_ms",
        })
        self.assertEqual(record["technical_wait_ms"], 1500.0)
        self.assertEqual(record["total_wall_ms"], 4500.0)
        self.assertEqual(record["manual_edit_ms"], 3000.0)
        self.assertEqual(record["model_ms"], 650.0)
        self.assertTrue(record["manual_edit_excluded"])
        self.assertEqual(set(record["stages_ms"]), set(voice_metrics.STAGES))

    def test_criterion_4_http_diagnostic_log_has_no_audio_text_or_credentials(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                payload = {
                    "engine": "piper", "source": "real",
                    "stages_ms": {"transcription": 500, "generation": 700,
                                  "synthesis": 200, "playback_wait": 100},
                    "manual_edit_ms": 4000, "model_ms": 650,
                    **self.SECRETS,
                }
                status, raw, _headers = http(
                    "POST", base + "/api/studio/diagnostics", payload=payload
                )
                self.assertEqual(status, 200, raw[:300])
                body = json_of(raw)
                self.assertEqual(body["record"]["technical_wait_ms"], 1500.0)
                self.assertEqual(body["summary"]["samples"], 1)
                self.assertEqual(body["summary"]["median_ms"], 1500.0)
                self.assertEqual(body["summary"]["p95_ms"], 1500.0)
                self.assertEqual(body["summary"]["failures"], 0)
                status, raw, _headers = http("GET", base + "/api/studio/diagnostics")
                self.assertEqual(status, 200, raw[:300])
                listed = json_of(raw)
                self.assertEqual(len(listed["records"]), 1)
                self.assertEqual(listed["summary"]["samples"], 1)
            log_path = env.data / "voice-diagnostics.jsonl"
            self.assertTrue(log_path.is_file())
            logged = log_path.read_text(encoding="utf-8")
            response_text = raw.decode("utf-8")
            for value in self.SECRETS.values():
                self.assertNotIn(value, logged)
                self.assertNotIn(value, response_text)
            for key in self.SECRETS:
                self.assertNotIn('"%s"' % key, logged)
            line = json.loads(logged.splitlines()[0])
            self.assertEqual(line["technical_wait_ms"], 1500.0)
            self.assertEqual(line["total_wall_ms"], 5500.0)
            for forbidden in ("audio", "text", "transcript", "api_key",
                              "token", "credential", "prompt", "audio_b64"):
                self.assertNotIn(forbidden, line)

    def test_criterion_4_invalid_diagnostics_uses_project_error_shape(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                status, raw, _headers = http(
                    "POST", base + "/api/studio/diagnostics",
                    payload={"text": "solo texto privado"},
                )
        self.assertEqual(status, 422, raw[:300])
        body = json_of(raw)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"], "invalid_diagnostics")
        self.assertIn("detail", body)
        self.assertNotIn("solo texto privado", raw.decode("utf-8"))

    def test_criterion_4_manual_procedure_and_contract_documents_are_reproducible(self):
        self.assertTrue(GUIDE.is_file())
        guide = GUIDE.read_text(encoding="utf-8")
        for term in ("Inteligibilidad", "Entonación", "Fatiga",
                     "python3 scripts/voice_compare.py",
                     "en frío", "motor preparado", "pendiente"):
            self.assertIn(term, guide, term)
        self.assertTrue(CONTRACT.is_file())
        contract = CONTRACT.read_text(encoding="utf-8")
        for term in ("record_end", "stt_done", "llm_start", "llm_done",
                     "tts_done", "play_start", "manual_edit_ms",
                     "technical_wait_ms", "median_ms", "p95_ms", "failures",
                     "simulated", "pending"):
            self.assertIn(term, contract, term)
        # La interfaz muestra el estado, la guía y la separación real/simulada.
        source = studio_js_source()
        for label in ("Voz y tiempos de respuesta", "no disponible", "sin descargas",
                      "pendiente", "datos simulados", "Guía de escucha manual reproducible",
                      "Inteligibilidad", "Entonación", "Fatiga", "percentil 95",
                      "muestras", "fallos", "modo escrito"):
            self.assertIn(label, source, label)


if __name__ == "__main__":
    unittest.main()
