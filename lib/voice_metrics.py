"""Estadísticas comunes para latencias de voz (RF-38).

Un solo sitio para el percentil, la mediana y el reparto por fases: lo usan el
registro de diagnóstico del navegador y la comparación local de motores. Todo
es biblioteca estándar y no toca ni red ni audio.
"""
from __future__ import annotations

import math
import statistics

# Fases del flujo de voz. ``manual_edit`` queda fuera de la espera técnica.
STAGES = ("transcription", "generation", "synthesis", "playback_wait")
EXCLUDED_STAGES = ("manual_edit",)
MARK_NAMES = (
    "record_end",
    "stt_start",
    "stt_done",
    "llm_start",
    "llm_done",
    "tts_start",
    "tts_done",
    "play_start",
)


def number(value):
    """Número finito y no negativo, o ``None``. Los booleanos no son números."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        if math.isfinite(result) and result >= 0:
            return result
    return None


def percentile(values, pct: float):
    """Percentil por rango más cercano (``ceil(pct/100 * n)``).

    Con ``values`` vacío devuelve ``None``. El criterio es determinista y se
    documenta en ``docs/voice-latency.md``.
    """
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    if pct <= 0:
        return ordered[0]
    if pct >= 100:
        return ordered[-1]
    rank = max(1, int(math.ceil((pct / 100.0) * len(ordered))))
    return ordered[rank - 1]


def summarize_durations(values, failures: int = 0) -> dict:
    """Muestra, mediana, percentil 95 y fallos de una lista de duraciones (ms)."""
    clean = [float(value) for value in values if number(value) is not None]
    failures = int(failures or 0)
    return {
        "samples": len(clean),
        "attempts": len(clean) + failures,
        "failures": failures,
        "median_ms": round(statistics.median(clean), 3) if clean else None,
        "p95_ms": round(percentile(clean, 95), 3) if clean else None,
    }


def compute_intervals(marks: dict) -> dict | None:
    """Reparte los marcas de una vuelta en las cuatro fases de la espera.

    Secuencia válida, con marcas monotónicas::

        record_end -> stt_done -> (edición manual, excluida) -> llm_start
                   -> llm_done -> tts_done -> play_start

    ``transcription`` va de ``record_end`` a ``stt_done``; ``generation`` de
    ``llm_start`` a ``llm_done``; ``synthesis`` de ``llm_done`` a ``tts_done``;
    ``playback_wait`` de ``tts_done`` a ``play_start``. El hueco
    ``llm_start - stt_done`` es ``manual_edit_ms`` y no suma en
    ``technical_wait_ms``. Las marcas intermedias opcionales (``stt_start``,
    ``tts_start``) se aceptan pero no cambian el reparto.
    """
    if not isinstance(marks, dict):
        return None
    clean = {}
    for name in MARK_NAMES:
        if name in marks:
            value = number(marks[name])
            if value is None:
                return None
            clean[name] = value
    required = ("record_end", "stt_done", "llm_start", "llm_done",
                "tts_done", "play_start")
    if any(name not in clean for name in required):
        return None
    order = ("record_end", "stt_done", "llm_start", "llm_done",
             "tts_done", "play_start")
    for before, after in zip(order, order[1:]):
        if clean[after] < clean[before]:
            return None
    stages = {
        "transcription": clean["stt_done"] - clean["record_end"],
        "generation": clean["llm_done"] - clean["llm_start"],
        "synthesis": clean["tts_done"] - clean["llm_done"],
        "playback_wait": clean["play_start"] - clean["tts_done"],
    }
    manual = clean["llm_start"] - clean["stt_done"]
    technical = sum(stages.values())
    return {
        "stages_ms": {key: round(value, 3) for key, value in stages.items()},
        "technical_wait_ms": round(technical, 3),
        "manual_edit_ms": round(manual, 3),
        "total_wall_ms": round(clean["play_start"] - clean["record_end"], 3),
        "excluded_stages": list(EXCLUDED_STAGES),
    }
