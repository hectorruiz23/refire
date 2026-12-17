"""Registro local y privado de la espera de voz (RF-38).

Guarda solo duraciones y metadatos acotados: nunca audio, texto del alumno ni
credenciales. El saneado usa una lista cerrada de campos y descarta cualquier
otro dato antes de escribir una línea en ``REFIRE_DATA/voice-diagnostics.jsonl``.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import config
from . import voice_metrics

SCHEMA_VERSION = 1
FILENAME = "voice-diagnostics.jsonl"
ALLOWED_STAGES = voice_metrics.STAGES
ALLOWED_ENGINES = ("piper", "kokoro", "browser", "browser_fallback", "unknown")
ALLOWED_SOURCES = ("real", "simulated")
ALLOWED_STATUS = ("ok", "failed")
ALLOWED_ORIGINS = ("browser", "benchmark")
FAILURE_RE = re.compile(r"^[a-z0-9_]{1,40}$")
ALLOWED_FAILURES = (
    "error", "failed", "stt_failed", "transcription_failed", "llm_failed",
    "tts_unavailable", "tts_failed", "playback_failed", "playback_blocked",
    "no_voice", "cancelled", "reply_too_long", "empty_audio",
    "speech_failed", "silent", "coach_offline", "coach_failed", "empty_answer",
    "coach_format", "invalid_dialogue", "missing_reply", "invalid_field",
    "load_failed", "all_calls_failed", "not_available", "load_unavailable",
)
RECORDED_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$")
EXCLUDES = ("audio", "student_text", "credentials", "manual_edit")
_LOCK = threading.Lock()


class DiagnosticsError(ValueError):
    """El registro de diagnóstico no trae duraciones utilizables (-> 422)."""

    code = "invalid_diagnostics"
    status = 422


def path() -> Path:
    return config.data_dir() / FILENAME


def _clean_text(value, allowed, default):
    if not isinstance(value, str):
        return default
    value = value.strip().lower()
    return value if value in allowed else default


def _clean_failure(value):
    if value is None or value == "":
        return None
    text = str(value).strip().lower()
    if FAILURE_RE.fullmatch(text) and text in ALLOWED_FAILURES:
        return text
    return "error"


def _clean_recorded_at(value):
    text = str(value or "")
    return text if RECORDED_AT_RE.fullmatch(text) else _now_iso()


def _clean_bool(value):
    return value if isinstance(value, bool) else False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _stages_from(payload: dict) -> dict:
    raw = payload.get("stages_ms")
    if raw is None:
        raw = payload.get("stages")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise DiagnosticsError("stages_ms tiene que ser un objeto")
    aliases = {
        "transcription": ("transcription", "transcripcion", "transcripción", "stt"),
        "generation": ("generation", "generacion", "generación", "llm"),
        "synthesis": ("synthesis", "sintesis", "síntesis", "tts"),
        "playback_wait": ("playback_wait", "espera_reproduccion", "playback"),
    }
    stages = {}
    for stage in ALLOWED_STAGES:
        value = None
        for key in aliases[stage]:
            for container in (raw, payload):
                if value is None:
                    candidate = container.get(key)
                    if candidate is None:
                        candidate = container.get(key + "_ms")
                    if candidate is not None:
                        value = candidate
        if value is None:
            continue
        number = voice_metrics.number(value)
        if number is None:
            raise DiagnosticsError("duración inválida en %s" % stage)
        stages[stage] = round(number, 3)
    return stages


def sanitize_record(payload: dict, *, now: str | None = None) -> dict:
    """Devuelve un registro con lista cerrada de campos, listo para guardar.

    Acepta marcas (``marks_ms``) o fases ya calculadas; ignora por completo
    texto, audio, claves y cualquier campo no permitido.
    """
    if not isinstance(payload, dict):
        raise DiagnosticsError("el registro de diagnóstico tiene que ser un objeto")

    marks = payload.get("marks_ms")
    if marks is None:
        marks = payload.get("marks")
    if isinstance(marks, dict):
        computed = voice_metrics.compute_intervals(marks)
        if computed is not None:
            payload = {**payload, **computed}

    stages = _stages_from(payload)
    if not stages:
        technical = voice_metrics.number(payload.get("technical_wait_ms"))
        if technical is None:
            raise DiagnosticsError("faltan duraciones de las fases")
        stages = {}
        technical_value = technical
    else:
        # Si están las cuatro fases, la espera técnica se recalcula aquí: así
        # una edición manual nunca se cuela en el total.
        technical_value = sum(stages.values()) if set(stages) == set(
            ALLOWED_STAGES
        ) else voice_metrics.number(payload.get("technical_wait_ms"))
        if technical_value is None:
            technical_value = sum(stages.values())
        technical_value = round(float(technical_value), 3)

    manual = voice_metrics.number(payload.get("manual_edit_ms"))
    if manual is None:
        manual = 0.0
    manual = round(float(manual), 3)

    source = _clean_text(payload.get("source", payload.get("mode")),
                         ALLOWED_SOURCES, "real")
    engine = _clean_text(payload.get("engine"), ALLOWED_ENGINES, "unknown")
    origin = _clean_text(payload.get("origin"), ALLOWED_ORIGINS, "browser")
    status = _clean_text(payload.get("status"), ALLOWED_STATUS, None)
    failure = _clean_failure(payload.get("failure"))
    if status is None:
        status = "failed" if failure else "ok"
    if status == "ok" and failure:
        status = "failed"
    if status == "failed" and failure is None:
        failure = "error"

    model_ms = voice_metrics.number(payload.get("model_ms"))
    record = {
        "schema_version": SCHEMA_VERSION,
        "recorded_at": now or _now_iso(),
        "source": source,
        "origin": origin,
        "engine": engine,
        "cold": _clean_bool(payload.get("cold")),
        "status": status,
        "failure": failure,
        "stages_ms": stages,
        "manual_edit_ms": manual,
        "technical_wait_ms": technical_value,
        "total_wall_ms": round(technical_value + manual, 3),
        "manual_edit_excluded": True,
        "model_ms": round(model_ms, 3) if model_ms is not None else None,
    }
    return record


def public_record(record: dict) -> dict:
    """Copia de lectura con los mismos campos cerrados (sin datos ajenos)."""
    if not isinstance(record, dict):
        return {}
    stages = record.get("stages_ms")
    clean_stages = {}
    if isinstance(stages, dict):
        for stage in ALLOWED_STAGES:
            value = voice_metrics.number(stages.get(stage))
            if value is not None:
                clean_stages[stage] = round(value, 3)
    manual = voice_metrics.number(record.get("manual_edit_ms")) or 0.0
    technical = voice_metrics.number(record.get("technical_wait_ms"))
    if technical is None:
        technical = sum(clean_stages.values())
    return {
        "schema_version": SCHEMA_VERSION,
        "recorded_at": _clean_recorded_at(record.get("recorded_at")),
        "source": _clean_text(record.get("source"), ALLOWED_SOURCES, "real"),
        "origin": _clean_text(record.get("origin"), ALLOWED_ORIGINS, "browser"),
        "engine": _clean_text(record.get("engine"), ALLOWED_ENGINES, "unknown"),
        "cold": _clean_bool(record.get("cold")),
        "status": _clean_text(record.get("status"), ALLOWED_STATUS, "ok"),
        "failure": _clean_failure(record.get("failure")),
        "stages_ms": clean_stages,
        "manual_edit_ms": round(manual, 3),
        "technical_wait_ms": round(float(technical), 3),
        "total_wall_ms": round(float(technical) + manual, 3),
        "manual_edit_excluded": True,
        "model_ms": (
            round(voice_metrics.number(record.get("model_ms")), 3)
            if voice_metrics.number(record.get("model_ms")) is not None else None
        ),
    }


def append(record: dict, *, target: Path | None = None) -> dict:
    """Sanea y añade una línea JSON al registro local."""
    clean = sanitize_record(record)
    destination = Path(target) if target is not None else path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(clean, ensure_ascii=False, sort_keys=True)
    with _LOCK:
        with open(destination, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    return clean


def load(target: Path | None = None, *, limit: int | None = None) -> list[dict]:
    """Lee el registro y devuelve solo registros saneados."""
    source = Path(target) if target is not None else path()
    if not source.is_file():
        return []
    rows = []
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    if limit is not None:
        lines = lines[-limit:]
    for line in lines:
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        if not isinstance(raw, dict):
            continue
        try:
            rows.append(public_record(raw))
        except Exception:  # noqa: BLE001 - una línea rota no tumba el resumen
            continue
    return rows


def _group_summary(records: list[dict]) -> dict:
    ok = [row for row in records if row.get("status") == "ok"]
    failed = [row for row in records if row.get("status") != "ok"]
    durations = [
        row["technical_wait_ms"] for row in ok
        if voice_metrics.number(row.get("technical_wait_ms")) is not None
    ]
    result = voice_metrics.summarize_durations(durations, len(failed))
    result["stages"] = {}
    for stage in ALLOWED_STAGES:
        values = [
            row["stages_ms"][stage] for row in ok
            if isinstance(row.get("stages_ms"), dict)
            and voice_metrics.number(row["stages_ms"].get(stage)) is not None
        ]
        result["stages"][stage] = voice_metrics.summarize_durations(values, 0)
    for label, group in (
        ("cold", [row for row in records if row.get("cold")]),
        ("warm", [row for row in records if not row.get("cold")]),
    ):
        group_ok = [row for row in group if row.get("status") == "ok"]
        group_failed = [row for row in group if row.get("status") != "ok"]
        values = [
            row["technical_wait_ms"] for row in group_ok
            if voice_metrics.number(row.get("technical_wait_ms")) is not None
        ]
        result[label] = voice_metrics.summarize_durations(values, len(group_failed))
    result["manual_edit_ms"] = voice_metrics.summarize_durations([
        row["manual_edit_ms"] for row in ok
        if voice_metrics.number(row.get("manual_edit_ms")) is not None
    ])
    return result


def summarize(records: list[dict]) -> dict:
    """Resumen con muestras, mediana, p95 y fallos por fuente, fase y frío/calor.

    Las mediciones reales y simuladas nunca se mezclan en una misma mediana.
    """
    rows = [public_record(row) for row in records if isinstance(row, dict)]
    real = [row for row in rows if row["source"] == "real"]
    simulated = [row for row in rows if row["source"] == "simulated"]
    sources = {}
    for name, group in (("real", real), ("simulated", simulated)):
        if group:
            sources[name] = _group_summary(group)
    # Compatibilidad cómoda para la interfaz: las cifras de cabecera salen de
    # real si existe y, si solo hay simuladas, de la fuente simulada.
    primary = sources.get("real") or sources.get("simulated") or _group_summary([])
    summary = dict(primary)
    summary["sources"] = sources
    summary["by_source"] = sources
    summary["manual_edit_excluded"] = True
    summary["mixed_sources"] = bool(real and simulated)
    summary["total_records"] = len(rows)
    return summary
