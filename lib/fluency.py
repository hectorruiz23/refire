"""Agregación de fluidez (RF-35 / M8A).

Toma muestras de turnos grabados del alumno, ya validadas por el contrato de
``lib/speech.py``, y calcula totales ponderados por palabras y tiempo. No lee
la base, no llama al modelo y no guarda estado: la agregación se recalcula en
cada lectura para que corregir el texto o deshacer un turno actualice las tasas.

Reglas:
- Las tasas se obtienen de totales (palabras / tiempo), nunca de promediar
  tasas por sesión.
- Velocidad y continuidad se presentan por separado.
- Una pausa no identifica su causa ni demuestra un bloqueo.
- La velocidad no se convierte en una calificación de nivel ni de C1.
"""
from __future__ import annotations

import math
from collections import OrderedDict

UNIT_WORDS = "words"
UNIT_SECONDS = "seconds"
UNIT_WORDS_PER_MINUTE = "words_per_minute"

# Umbral elegido para señalar que la estimación es orientativa mientras no
# exista un criterio pedagógico acordado; se documenta en Spec notes.
MIN_RELIABLE_TURNS = 2
MIN_RELIABLE_USEFUL_SECONDS = 10.0

SPEED_NOTE = (
    "Velocidad calculada con totales de palabras y tiempo. Una velocidad alta "
    "no es una calificación de nivel ni equivale a C1."
)
CONTINUITY_NOTE = (
    "Una pausa no demuestra un bloqueo ni identifica su causa; el analizador "
    "solo mide silencios internos entre tramos de voz."
)
SAMPLE_NOTE = (
    "La estimación es una media ponderada de la muestra acústica válida "
    "disponible; con pocos turnos o segundos es orientativa."
)

UNITS = {
    "word_count": UNIT_WORDS,
    "word_label": "palabras",
    "duration": UNIT_SECONDS,
    "useful_duration_s": UNIT_SECONDS,
    "speech_duration_s": UNIT_SECONDS,
    "pause_duration_s": UNIT_SECONDS,
    "mean_segment_duration_s": UNIT_SECONDS,
    "words_per_minute": UNIT_WORDS_PER_MINUTE,
    "articulation_rate": UNIT_WORDS_PER_MINUTE,
    "rate_label": "palabras/minuto",
    "duration_label": "segundos",
}


def _number(value, default=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return default
    return number


def _integer(value, default=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if not math.isfinite(float(value)) or value < 0:
        return default
    return int(value)


def _sample_ok(sample):
    if not isinstance(sample, dict):
        return False
    return (
        _integer(sample.get("word_count")) > 0
        and _number(sample.get("useful_duration_s")) > 0
        and _number(sample.get("speech_duration_s")) > 0
    )


def _dates(samples):
    dates = sorted({
        sample.get("date") for sample in samples
        if isinstance(sample.get("date"), str) and sample.get("date")
    })
    return dates, (dates[0] if dates else None), (dates[-1] if dates else None)


def _uncertainty(samples, *, useful, has_data):
    versions = sorted({
        sample.get("algorithm_version") for sample in samples
        if sample.get("algorithm_version") is not None
    })
    reasons = []
    if not has_data:
        reasons.append("no_acoustic_sample")
    else:
        if len(samples) < MIN_RELIABLE_TURNS:
            reasons.append("few_turns")
        if useful < MIN_RELIABLE_USEFUL_SECONDS:
            reasons.append("short_useful_duration")
        if len(versions) > 1:
            reasons.append("mixed_algorithm_versions")
    limited = bool(reasons)
    if not has_data:
        level = "none"
    elif limited:
        level = "limited"
    else:
        level = "moderate"
    return {
        "level": level,
        "limited": limited,
        "reliable": bool(has_data and not limited),
        "reasons": reasons,
        "algorithm_versions": versions,
        "min_turns": MIN_RELIABLE_TURNS,
        "min_useful_duration_s": MIN_RELIABLE_USEFUL_SECONDS,
        "note": (
            SAMPLE_NOTE if has_data
            else "Sin muestra acústica válida: no hay estimación que interpretar."
        ),
    }


def _totals(samples):
    """Totales ponderados y tasas con denominadores explícitos."""
    kept = [sample for sample in samples if _sample_ok(sample)]
    has_data = bool(kept)
    word_count = sum(_integer(sample.get("word_count")) for sample in kept)
    useful = round(sum(_number(sample.get("useful_duration_s")) for sample in kept), 3)
    spoken = round(sum(_number(sample.get("speech_duration_s")) for sample in kept), 3)
    total = round(sum(_number(sample.get("total_duration_s")) for sample in kept), 3)
    pause_count = sum(_integer(sample.get("pause_count")) for sample in kept)
    pause_duration = round(
        sum(_number(sample.get("pause_duration_s")) for sample in kept), 3
    )
    pause_durations = []
    for sample in kept:
        raw = sample.get("pause_durations_s")
        if isinstance(raw, (list, tuple)):
            for item in raw[:1000]:
                pause_durations.append(round(_number(item), 3))
    segment_count = sum(_integer(sample.get("segment_count")) for sample in kept)
    segment_duration = 0.0
    segment_weight = 0
    for sample in kept:
        count = _integer(sample.get("segment_count"))
        if count <= 0:
            continue
        mean = sample.get("mean_segment_duration_s")
        if isinstance(mean, bool) or not isinstance(mean, (int, float)):
            segment_duration += max(
                0.0,
                _number(sample.get("useful_duration_s"))
                - _number(sample.get("pause_duration_s")),
            )
        else:
            segment_duration += _number(mean) * count
        segment_weight += count
    mean_segment = (
        round(segment_duration / segment_weight, 3)
        if segment_weight > 0 else None
    )
    mean_pause = (
        round(pause_duration / pause_count, 3)
        if pause_count > 0 else None
    )
    speech_ratio = round(spoken / useful, 4) if has_data and useful > 0 else None
    pauses_per_minute = (
        round(pause_count / useful * 60.0, 2)
        if has_data and useful > 0 else None
    )
    words_per_minute = (
        round(word_count / useful * 60.0, 2)
        if has_data and useful > 0 else None
    )
    articulation_rate = (
        round(word_count / spoken * 60.0, 2)
        if has_data and spoken > 0 else None
    )
    dates, date_from, date_to = _dates(kept)
    session_ids = sorted({
        sample.get("session_id") for sample in kept
        if isinstance(sample.get("session_id"), str) and sample.get("session_id")
    })
    versions = sorted({
        sample.get("algorithm_version") for sample in kept
        if sample.get("algorithm_version") is not None
    })
    uncertainty = _uncertainty(kept, useful=useful, has_data=has_data)
    sample_size = {
        "turns": len(kept),
        "samples": len(kept),
        "sessions": len(session_ids),
        "words": word_count if has_data else 0,
        "useful_duration_s": useful if has_data else 0.0,
        "speech_duration_s": spoken if has_data else 0.0,
        "unit": "turns",
        "duration_unit": UNIT_SECONDS,
        "word_unit": UNIT_WORDS,
    }
    speed = {
        "label": "Velocidad",
        "unit": UNIT_WORDS_PER_MINUTE,
        "rate_label": "palabras por minuto",
        "words_per_minute": words_per_minute if has_data else None,
        "articulation_rate": articulation_rate if has_data else None,
        "word_count": word_count if has_data else 0,
        "useful_duration_s": useful if has_data else 0.0,
        "speech_duration_s": spoken if has_data else 0.0,
        "denominators_s": {
            "words_per_minute": useful if has_data else 0.0,
            "articulation_rate": spoken if has_data else 0.0,
        },
        "formula": {
            "words_per_minute": "palabras / duración útil × 60",
            "articulation_rate": "palabras / duración de habla × 60",
        },
        "level": None,
        "c1_equivalent": None,
        "not_a_level": True,
        "note": SPEED_NOTE,
    }
    continuity = {
        "label": "Continuidad",
        "unit": UNIT_SECONDS,
        "duration_unit": UNIT_SECONDS,
        "pause_count": pause_count if has_data else 0,
        "pause_duration_s": pause_duration if has_data else 0.0,
        "pause_durations_s": pause_durations[:1000] if has_data else [],
        "mean_pause_duration_s": mean_pause,
        "pauses_per_minute": pauses_per_minute,
        "segment_count": segment_count if has_data else 0,
        "mean_segment_duration_s": mean_segment if has_data else None,
        "speech_duration_s": spoken if has_data else 0.0,
        "useful_duration_s": useful if has_data else 0.0,
        "speech_ratio": speech_ratio,
        "blockage_inferred": False,
        "pause_causes": None,
        "note": CONTINUITY_NOTE,
    }
    return {
        "has_data": has_data,
        "audio_available": has_data,
        "abstain": not has_data,
        "count": word_count if has_data else 0,
        "numerator": word_count if has_data else 0,
        "denominator": useful if has_data else None,
        "denominator_unit": "s_useful",
        "denominator_label": "segundos útiles de habla",
        "rate": words_per_minute if has_data else None,
        "rate_unit": UNIT_WORDS_PER_MINUTE,
        "rate_label": "palabras por minuto",
        "formula": "palabras / duración útil × 60",
        "count_label": "palabras en muestra acústica",
        "word_count": word_count if has_data else 0,
        "useful_duration_s": useful if has_data else 0.0,
        "speech_duration_s": spoken if has_data else 0.0,
        "total_duration_s": total if has_data else 0.0,
        "words_per_minute": words_per_minute if has_data else None,
        "articulation_rate": articulation_rate if has_data else None,
        "articulation_denominator_s": spoken if has_data else 0.0,
        "articulation_rate_unit": "words_per_minute_articulation",
        "articulation_rate_label": "tasa de articulación (palabras/min)",
        "pause_count": pause_count if has_data else 0,
        "pause_duration_s": pause_duration if has_data else 0.0,
        "pause_durations_s": pause_durations[:1000] if has_data else [],
        "segment_count": segment_count if has_data else 0,
        "mean_segment_duration_s": mean_segment if has_data else None,
        "mean_pause_duration_s": mean_pause,
        "speech_ratio": speech_ratio,
        "pauses_per_minute": pauses_per_minute,
        "denominators_s": {
            "words_per_minute": useful if has_data else 0.0,
            "articulation_rate": spoken if has_data else 0.0,
        },
        "units": dict(UNITS),
        "duration": {
            "unit": UNIT_SECONDS,
            "total_duration_s": total if has_data else 0.0,
            "useful_duration_s": useful if has_data else 0.0,
            "speech_duration_s": spoken if has_data else 0.0,
            "pause_duration_s": pause_duration if has_data else 0.0,
        },
        "dates": dates,
        "from": date_from,
        "to": date_to,
        "date": date_to,
        "acoustic_samples": len(kept),
        "acoustic_sample_count": len(kept),
        "sample_count": len(kept),
        "sessions": len(session_ids),
        "session_ids": session_ids,
        "sample_size": sample_size,
        "fluency_sample_size": sample_size,
        "measurement_sample_size": sample_size,
        "algorithm_versions": versions,
        "uncertainty": uncertainty,
        "speed": speed,
        "continuity": continuity,
        "score": None,
        "level": None,
        "c1_equivalent": None,
        "not_a_level": True,
        "m8b": {
            "source": "speech_measurements",
            "available": has_data,
            "required": False,
            "algorithm_versions": versions,
        },
    }


def _group(samples, field, label_for, key_for):
    buckets = OrderedDict()
    for sample in samples:
        value = sample.get(field)
        if not isinstance(value, str) or not value.strip():
            value = ""
        key = key_for(value)
        buckets.setdefault(key, {"value": value, "samples": []})["samples"].append(sample)
    rows = []
    for key in sorted(buckets, key=lambda item: (item == "", item.casefold())):
        bucket = buckets[key]
        value = bucket["value"]
        summary = _totals(bucket["samples"])
        label = label_for(value)
        summary.update({
            "key": key,
            "label": label,
            field: value or label,
            f"{field}_key": key if field == "modality" else key.casefold(),
            "from": summary.get("from"),
            "to": summary.get("to"),
            "samples": bucket["samples"][:100],
            "examples": bucket["samples"][:6],
        })
        rows.append(summary)
    mapping = {row["key"]: row for row in rows}
    return rows, mapping


def aggregate(samples, *, include_groups=True):
    """Agrega muestras válidas y devuelve tasas ponderadas, velocidad y continuidad."""
    kept = [sample for sample in (samples or []) if _sample_ok(sample)]
    result = _totals(kept)
    if include_groups:
        task_rows, task_map = _group(
            kept, "task_type",
            lambda value: value or "Sin tipo de tarea",
            lambda value: value.strip() if value else "sin_tipo",
        )
        modality_rows, modality_map = _group(
            kept, "modality",
            lambda value: {
                "spoken": "Oral",
                "written": "Escrita",
                "mixed": "Mixta",
            }.get(value, value or "Sin modalidad"),
            lambda value: value or "unknown",
        )
        result["task_type_comparisons"] = task_rows
        result["by_task_type"] = task_map
        result["modality_comparisons"] = modality_rows
        result["by_modality"] = modality_map
        result["comparisons"] = {
            "by_task_type": task_rows,
            "by_modality": modality_rows,
        }
    return result
