"""Disponibilidad local de voces y comparación Piper/Kokoro (RF-38).

No instala motores, no descarga pesos y no usa la red. Solo detecta lo que ya
está en el equipo, mantiene Piper como voz por defecto y mide la síntesis en
CPU con las mismas frases cortas, largas, preguntas y cifras. Si un motor falta
queda pendiente, sin atribuirle tiempos.
"""
from __future__ import annotations

import importlib.util
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config
from . import talk
from . import voice_metrics

SCHEMA_VERSION = 1
DEFAULT_ENGINE = "piper"
ENGINES = ("piper", "kokoro")
REPORT_FILENAME = "voice-comparison.json"
GUIDE_PATH = "docs/voice-listening-guide.md"

# Frases propias y genéricas: mismas para ambos motores y en cuatro formas.
PHRASES = (
    {
        "id": "short",
        "category": "short",
        "label": "corta",
        "text": "Good morning, Sam.",
    },
    {
        "id": "long",
        "category": "long",
        "label": "larga",
        "text": "I would like to compare the response time before choosing a voice for our conversations.",
    },
    {
        "id": "question",
        "category": "question",
        "label": "pregunta",
        "text": "Could you repeat what you just said, please?",
    },
    {
        "id": "numbers",
        "category": "numbers",
        "label": "cifras",
        "text": "The meeting starts at 9:45 on March 17th, and it lasts 25 minutes.",
    },
)


class SimulatedClock:
    """Reloj manual en segundos para pruebas y para el modo simulado explícito.

    ``advance(ms)`` suma milisegundos porque las duraciones del informe se
    expresan en ms, pero guarda segundos para imitar ``time.perf_counter()``.
    """

    def __init__(self, start: float = 0.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, ms: float) -> float:
        self.now += float(ms) / 1000.0
        return self.now


def _find_spec(name: str) -> bool:
    """Comprueba si un módulo instalado existe sin importarlo ni descargarlo."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _tts_config() -> dict:
    """Lee la sección [tts] del TOML local si existe; nunca la crea."""
    try:
        import tomllib

        path = talk._config_path()
        if not Path(path).is_file():
            return {}
        with open(path, "rb") as handle:
            doc = tomllib.load(handle)
        section = doc.get("tts")
        return section if isinstance(section, dict) else {}
    except Exception:  # noqa: BLE001 - configuración ausente o rota = sin modelo
        return {}


def _piper_model_path() -> str:
    raw = os.environ.get("REFIRE_VOICE_MODEL", "").strip()
    if raw:
        return raw
    tts = _tts_config()
    raw = tts.get("model_path") if isinstance(tts, dict) else ""
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    fallback = config.APP / "data" / "voice" / "en_GB-alba-medium.onnx"
    return str(fallback)


def _model_exists(raw: str) -> bool:
    if not raw:
        return False
    try:
        return Path(raw).expanduser().is_file()
    except OSError:
        return False


def _probe_piper() -> dict:
    reasons = []
    voicekit = _find_spec("voicekit")
    piper_module = _find_spec("piper")
    model = _piper_model_path()
    if not voicekit and not piper_module:
        reasons.append("piper_not_installed")
    if not _model_exists(model):
        reasons.append("piper_model_missing")
    available = bool((voicekit or piper_module) and _model_exists(model))
    reason = reasons[0] if reasons else None
    return {
        "name": "piper",
        "available": available,
        "status": "available" if available else "unavailable",
        "reason": reason,
        "reasons": reasons,
        "default": True,
        "voicekit_installed": voicekit,
        "module_installed": piper_module,
        "model_configured": bool(model),
        "model_found": _model_exists(model),
        "downloads": False,
        "install_on_demand": False,
    }


def _probe_kokoro() -> dict:
    reasons = []
    module = _find_spec("kokoro_onnx") or _find_spec("kokoro")
    if not module:
        reasons.append("kokoro_not_installed")
    model = os.environ.get("REFIRE_KOKORO_MODEL", "").strip()
    voices = os.environ.get("REFIRE_KOKORO_VOICES", "").strip()
    if not model or not _model_exists(model):
        reasons.append("kokoro_model_missing")
    if not voices or not _model_exists(voices):
        reasons.append("kokoro_voices_missing")
    available = bool(module and _model_exists(model) and _model_exists(voices))
    reason = reasons[0] if reasons else None
    return {
        "name": "kokoro",
        "available": available,
        "status": "available" if available else "unavailable",
        "reason": reason,
        "reasons": reasons,
        "default": False,
        "module_installed": bool(module),
        "model_configured": bool(model),
        "voices_configured": bool(voices),
        "downloads": False,
        "install_on_demand": False,
    }


def _probe_engine(name: str) -> dict:
    if name == "piper":
        return _probe_piper()
    if name == "kokoro":
        return _probe_kokoro()
    return {
        "name": name,
        "available": False,
        "status": "unavailable",
        "reason": "unknown_engine",
        "reasons": ["unknown_engine"],
        "default": False,
        "downloads": False,
        "install_on_demand": False,
    }


def detect_engines(probe=None) -> dict:
    """Estado de cada motor sin instalar ni descargar nada."""
    probe = probe or _probe_engine
    return {name: probe(name) for name in ENGINES}


def voice_status(engines: dict | None = None) -> dict:
    """Voz seleccionada (Piper por defecto) y alternativas disponibles.

    Kokoro nunca se elige solo: hace falta configuración explícita
    (``REFIRE_TTS_ENGINE=kokoro``) y que el motor esté disponible.
    """
    engines = engines or detect_engines()
    requested = os.environ.get("REFIRE_TTS_ENGINE", "").strip().lower()
    selected = DEFAULT_ENGINE
    fallback_reason = None
    explicit = False
    if requested in ENGINES:
        if engines.get(requested, {}).get("available"):
            selected = requested
            explicit = requested != DEFAULT_ENGINE
        elif requested != DEFAULT_ENGINE:
            fallback_reason = "%s_unavailable" % requested
    piper_available = bool(engines.get("piper", {}).get("available"))
    kokoro_available = bool(engines.get("kokoro", {}).get("available"))
    pending = [name for name in ENGINES if not engines.get(name, {}).get("available")]
    return {
        "default": DEFAULT_ENGINE,
        "selected": selected,
        "requested_engine": requested or None,
        "explicit_choice": explicit,
        "fallback_reason": fallback_reason,
        "engines": engines,
        "piper_available": piper_available,
        "kokoro_available": kokoro_available,
        "local_voice_available": piper_available or kokoro_available,
        "written_fallback": True,
        "policy": "piper_default_until_real_comparison_and_explicit_choice",
        "downloads": False,
        "install_on_demand": False,
        "pending_engines": pending,
        "manual_listening_guide": GUIDE_PATH,
    }


def _piper_model_for_adapter() -> str:
    return _piper_model_path()


def _real_piper_adapter() -> dict:
    status = _probe_piper()
    if not status["available"]:
        return {"available": False, "reason": status["reason"] or "piper_unavailable"}

    def load():
        model_path = _piper_model_for_adapter()
        if _find_spec("voicekit"):
            from voicekit.config import load_config
            from voicekit.providers.tts_piper import PiperTts

            cfg = load_config(
                path=talk._config_path(),
                data_dir=config.data_dir() / "talk",
            )
            tts = PiperTts(cfg.tts_model_path)

            def speak(text):
                wav = tts.speak(text, threading.Event())
                if not wav:
                    raise RuntimeError("empty_audio")
                return wav

            return speak
        # Instalación directa de piper sin voicekit: también local y sin red.
        from piper import PiperVoice

        voice = PiperVoice.load(str(Path(model_path).expanduser()))

        def speak(text):
            import io
            import wave

            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                voice.synthesize_wav(text, wav, set_wav_format=True)
            data = buffer.getvalue()
            if not data:
                raise RuntimeError("empty_audio")
            return data

        return speak

    return {"available": True, "reason": None, "load": load}


def _real_kokoro_adapter() -> dict:
    status = _probe_kokoro()
    if not status["available"]:
        return {"available": False, "reason": status["reason"] or "kokoro_unavailable"}

    def load():
        model = os.environ.get("REFIRE_KOKORO_MODEL", "").strip()
        voices = os.environ.get("REFIRE_KOKORO_VOICES", "").strip()
        voice_name = os.environ.get("REFIRE_KOKORO_VOICE", "").strip() or "af_heart"
        try:
            from kokoro_onnx import Kokoro

            engine = Kokoro(model, voices)
        except Exception:
            from kokoro import KPipeline  # noqa: F401 - alternativa instalada

            raise RuntimeError("kokoro_provider_unavailable")
        else:
            def speak(text):
                result = engine.create(text, voice=voice_name, speed=1.0)
                if result is None:
                    raise RuntimeError("empty_audio")
                samples = result[0] if isinstance(result, tuple) else result
                if samples is None or len(samples) == 0:
                    raise RuntimeError("empty_audio")
                return result

            return speak

    return {"available": True, "reason": None, "load": load}


def real_adapters() -> dict:
    return {
        "piper": _real_piper_adapter(),
        "kokoro": _real_kokoro_adapter(),
    }


def simulated_adapters(clock: SimulatedClock, *, unavailable=("kokoro",)) -> dict:
    """Motores simulados con latencias deterministas y etiqueta de simulación.

    Sirve para probar la comparación y para capturas con datos ficticios. No
    atribuye tiempos a los motores incluidos en ``unavailable``.
    """
    unavailable = set(unavailable or ())

    def piper_adapter():
        if "piper" in unavailable:
            return {"available": False, "reason": "piper_unavailable"}

        def load():
            clock.advance(180)
            order = [70, 110, 95, 125]
            state = {"call": 0}

            def speak(text):
                index = state["call"] % len(order)
                warm = state["call"] >= len(order)
                state["call"] += 1
                duration = order[index] - (25 if warm else 0)
                clock.advance(max(12, duration))
                return b"RIFF-simulated"

            return speak

        return {"available": True, "reason": None, "load": load}

    def kokoro_adapter():
        if "kokoro" in unavailable:
            return {"available": False, "reason": "kokoro_unavailable"}

        def load():
            clock.advance(240)
            order = [60, 90, 80, 105]
            state = {"call": 0}

            def speak(text):
                index = state["call"] % len(order)
                warm = state["call"] >= len(order)
                state["call"] += 1
                duration = order[index] - (20 if warm else 0)
                clock.advance(max(10, duration))
                return b"RIFF-simulated"

            return speak

        return {"available": True, "reason": None, "load": load}

    return {"piper": piper_adapter(), "kokoro": kokoro_adapter()}


def _empty_summary():
    return {
        "samples": 0,
        "attempts": 0,
        "failures": 0,
        "median_ms": None,
        "p95_ms": None,
    }


def _pending_engine(name: str, reason, source: str, phrases) -> dict:
    by_phrase = {}
    for phrase in phrases:
        by_phrase[phrase["id"]] = {
            "category": phrase["category"],
            "text": phrase["text"],
            "status": "pending",
            "cold": _empty_summary(),
            "warm": _empty_summary(),
        }
    return {
        "engine": name,
        "status": "pending",
        "pending": True,
        "available": False,
        "reason": reason or "not_available",
        "source": source,
        "device": "cpu",
        "load_ms": None,
        "cold": {**_empty_summary(), "load_ms": None},
        "warm": _empty_summary(),
        "samples": 0,
        "attempts": 0,
        "failures": 0,
        "median_ms": None,
        "p95_ms": None,
        "by_phrase": by_phrase,
    }


def _failed_engine(name: str, reason: str, source: str, phrases) -> dict:
    result = _pending_engine(name, reason, source, phrases)
    result.update({
        "status": "failed",
        "pending": False,
        "available": True,
        "reason": reason,
        "cold": {**_empty_summary(), "attempts": 1, "failures": 1, "load_ms": None},
        "failures": 1,
        "attempts": 1,
    })
    return result


def _engine_result(name: str, adapter, source: str, phrases, repeats: int,
                   clock) -> dict:
    if not isinstance(adapter, dict) or not adapter.get("available"):
        reason = adapter.get("reason") if isinstance(adapter, dict) else "not_probed"
        return _pending_engine(name, reason or "not_available", source, phrases)

    load = adapter.get("load")
    if not callable(load):
        return _failed_engine(name, "load_unavailable", source, phrases)

    load_start = clock()
    try:
        speak = load()
    except Exception:  # noqa: BLE001 - un fallo de carga se informa sin tiempos
        return _failed_engine(name, "load_failed", source, phrases)
    if not callable(speak):
        return _failed_engine(name, "load_failed", source, phrases)
    load_ms = round(max(0.0, (clock() - load_start) * 1000.0), 3)

    per_phrase = {
        phrase["id"]: {
            "cold": [],
            "warm": [],
            "failures": 0,
            "warm_failures": 0,
        }
        for phrase in phrases
    }
    cold_values = []
    warm_values = []
    cold_failures = 0
    warm_failures = 0

    def call(phrase, bucket):
        nonlocal cold_failures, warm_failures
        started = clock()
        try:
            audio = speak(phrase["text"])
            if audio is None or (hasattr(audio, "__len__") and len(audio) == 0):
                raise RuntimeError("empty_audio")
            duration = round(max(0.0, (clock() - started) * 1000.0), 3)
        except Exception:  # noqa: BLE001 - cuenta como fallo y sigue
            if bucket == "cold":
                cold_failures += 1
            else:
                warm_failures += 1
            per_phrase[phrase["id"]]["failures"] += 1
            if bucket == "warm":
                per_phrase[phrase["id"]]["warm_failures"] += 1
            return None
        per_phrase[phrase["id"]][bucket].append(duration)
        if bucket == "cold":
            cold_values.append(duration)
        else:
            warm_values.append(duration)
        return duration

    # Pasada en frío: una frase de cada forma, recién cargado el motor.
    for phrase in phrases:
        call(phrase, "cold")
    # Pasadas con el motor preparado.
    for _ in range(max(0, int(repeats))):
        for phrase in phrases:
            call(phrase, "warm")

    cold_summary = voice_metrics.summarize_durations(cold_values, cold_failures)
    warm_summary = voice_metrics.summarize_durations(warm_values, warm_failures)
    cold_summary["load_ms"] = load_ms
    all_values = cold_values + warm_values
    total = voice_metrics.summarize_durations(
        all_values, cold_failures + warm_failures
    )
    by_phrase = {}
    for phrase in phrases:
        data = per_phrase[phrase["id"]]
        failures = data["failures"]
        warm_fail = data["warm_failures"]
        cold_fail = failures - warm_fail
        by_phrase[phrase["id"]] = {
            "category": phrase["category"],
            "text": phrase["text"],
            "status": "measured" if (data["cold"] or data["warm"]) else "failed",
            "cold": voice_metrics.summarize_durations(data["cold"], cold_fail),
            "warm": voice_metrics.summarize_durations(data["warm"], warm_fail),
        }
    status = "measured" if all_values else "failed"
    return {
        "engine": name,
        "status": status,
        "pending": False,
        "available": True,
        "reason": None if status == "measured" else "all_calls_failed",
        "source": source,
        "device": "cpu",
        "load_ms": load_ms,
        "cold": cold_summary,
        "warm": warm_summary,
        "samples": total["samples"],
        "attempts": total["attempts"],
        "failures": total["failures"],
        "median_ms": total["median_ms"],
        "p95_ms": total["p95_ms"],
        "by_phrase": by_phrase,
    }


def run_comparison(*, source: str = "real", adapters: dict | None = None,
                   repeats: int = 2, clock=None,
                   phrases=None) -> dict:
    """Mide Piper y Kokoro con las mismas frases y separa frío de preparado."""
    if source not in ("real", "simulated"):
        raise ValueError("source tiene que ser 'real' o 'simulated'")
    phrases = tuple(phrases or PHRASES)
    if source == "simulated" and adapters is None:
        simulated_clock = SimulatedClock()
        clock = simulated_clock
        adapters = simulated_adapters(simulated_clock)
    elif adapters is None:
        adapters = real_adapters()
    clock = clock or time.perf_counter
    engines = {}
    for name in ENGINES:
        adapter = adapters.get(name) if isinstance(adapters, dict) else None
        engines[name] = _engine_result(
            name, adapter, source, phrases, repeats, clock
        )
    pending = [name for name in ENGINES if engines[name]["status"] == "pending"]
    measured = [name for name in ENGINES if engines[name]["status"] == "measured"]
    warnings = []
    if source == "simulated":
        warnings.append("datos simulados: no sirven para elegir voz")
    if pending:
        warnings.append("motores pendientes: " + ", ".join(pending))
    real_ready = bool(
        source == "real"
        and all(engines[name]["status"] == "measured" for name in ENGINES)
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        ),
        "source": source,
        "mode": source,
        "simulated": source == "simulated",
        "device": "cpu",
        "units": "ms",
        "statistic": "median_p95_nearest_rank",
        "repeats": int(repeats),
        "phrases": [
            {
                "id": phrase["id"],
                "category": phrase["category"],
                "label": phrase.get("label", phrase["category"]),
                "text": phrase["text"],
            }
            for phrase in phrases
        ],
        "engines": engines,
        "pending_engines": pending,
        "measured_engines": measured,
        "default_engine": DEFAULT_ENGINE,
        "selected_engine": DEFAULT_ENGINE,
        "real_measurements_available": bool(
            source == "real" and measured
        ),
        "real_comparison_ready": real_ready,
        "pending_documented": bool(pending),
        "manual_listening_guide": GUIDE_PATH,
        "downloads": False,
        "warnings": warnings,
    }


def report_path() -> Path:
    return config.data_dir() / REPORT_FILENAME


def save_report(report: dict, target: Path | None = None) -> Path:
    destination = Path(target) if target is not None else report_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(destination.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, destination)
    return destination


def load_report(target: Path | None = None) -> dict | None:
    source = Path(target) if target is not None else report_path()
    if not source.is_file():
        return None
    try:
        doc = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None
