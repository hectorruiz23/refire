"""Explicar mi evolución con ejemplos (RF-26).

La consulta se recalcula en cada lectura a partir de las sesiones cerradas, las
revisiones ``done``, sus observaciones vigentes, las evidencias de ``Mi inglés``
y las mediciones locales del habla. No guarda estado propio ni inventa notas:
cada dimensión separa el conteo observado de la lectura cualitativa de Sam,
indica el periodo, la modalidad y el número de sesiones, y declara sus límites.

Reglas duras del cálculo:
- Solo cuentan los turnos del alumno; el texto del interlocutor no suma al
  numerador ni al denominador de ninguna tasa.
- Las ventanas se comparan con el mismo número de sesiones y la misma modalidad.
- Si falta muestra, la dimensión queda marcada como insuficiente y no se calcula
  tendencia.
- La fluidez solo usa mediciones acústicas válidas de turnos grabados del
  alumno. Una práctica escrita no es muestra acústica y sin audio no se puntúa.
- Los recuentos no se traducen a porcentajes del C1 ni infieren pronunciación.
"""
from __future__ import annotations

import hashlib
import math
import re
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

from . import evidence as evidence_module
from . import observations, recurrence, speech

DIMENSIONS = (
    ("repertoire", "Repertorio",
     "Expresiones con evidencia confirmada y frases observadas en tus revisiones."),
    ("precision", "Precisión",
     "Errores confirmados con cita válida frente a las palabras de tus turnos."),
    ("interaction", "Interacción",
     "Tus turnos, palabras y preguntas; nunca el texto del interlocutor."),
    ("coherence", "Coherencia",
     "Observaciones de patrón discursivo y marcadores observados en tus turnos."),
    ("fluency", "Fluidez",
     "Ritmo y pausas medidos en tu audio local; sin audio no hay puntuación."),
)
DIMENSION_KEYS = tuple(key for key, _label, _description in DIMENSIONS)
DIMENSION_LABELS = {key: label for key, label, _description in DIMENSIONS}

DEFAULT_WINDOW = 3
DEFAULT_MIN_SAMPLE = 1
DEFAULT_PERIOD = "all"
WINDOW_UNIT = "sessions"

MODALITIES = ("all", "spoken", "written", "mixed")
MODALITY_LABELS = {
    "all": "Todas",
    "spoken": "Oral",
    "written": "Escrita",
    "mixed": "Mixta",
}
_MODALITY_ALIASES = {
    "all": "all", "todas": "all", "todos": "all", "any": "all", "": "all",
    "spoken": "spoken", "oral": "spoken", "hablada": "spoken",
    "hablado": "spoken", "speech": "spoken", "voz": "spoken", "audio": "spoken",
    "written": "written", "escrita": "written", "escrito": "written",
    "text": "written", "texto": "written",
    "mixed": "mixed", "mixta": "mixed", "mixto": "mixed",
}

_PERIOD_ALIASES = {
    "": "all", "all": "all", "todo": "all", "todos": "all", "todas": "all",
    "historial": "all", "total": "all",
    "week": 7, "semana": 7, "7d": 7,
    "month": 30, "mes": 30, "30d": 30,
    "quarter": 90, "trimestre": 90, "90d": 90,
    "year": 365, "año": 365, "ano": 365, "365d": 365,
}
_DAYS_RE = re.compile(r"^(\d+)(?:d|d[ií]as?|days?)?$", re.I)
_DAY_MS = 86_400_000

# Marcadores discursivos léxicos observables. Es una lista cerrada y explícita:
# el límite de la dimensión avisa de que no es una nota de coherencia.
_COHERENCE_MARKERS = (
    "as a result", "for example", "for instance", "in addition",
    "on the other hand", "in contrast", "in my opinion", "first of all",
    "because", "although", "though", "however", "therefore", "whereas",
    "meanwhile", "finally", "firstly", "secondly", "also", "but", "because of",
    "so", "then", "while", "and",
)
_MARKER_RE = re.compile(
    r"\b(?:" + "|".join(
        re.escape(marker) for marker in sorted(_COHERENCE_MARKERS, key=len, reverse=True)
    ) + r")\b",
    re.I,
)

_LIMITS_COMMON = (
    "Solo se comparan ventanas del mismo número de sesiones y la misma modalidad.",
    "Los recuentos no se traducen a porcentajes del C1 ni certifican tu nivel.",
)
_LIMITS = {
    "repertoire": (
        "Solo incluye expresiones guardadas en Mi inglés con evidencia confirmada "
        "y frases anotadas en revisiones vigentes; no mide vocabulario no guardado.",
        "Las evidencias pendientes, descartadas y las citas retiradas quedan fuera.",
    ),
    "precision": (
        "Solo errores confirmados con cita válida y decisión abierta o aceptada; "
        "las sugerencias, transcripciones dudosas y citas descartadas quedan fuera.",
        "El denominador son palabras de tus turnos; el texto del interlocutor no cuenta.",
        "No mide errores que Sam no marcó ni constituye una nota oficial.",
    ),
    "interaction": (
        "Cuenta solo tus turnos; excluye por completo los turnos del interlocutor.",
        "Las preguntas se detectan por el signo ?; no evalúa calidad pragmática.",
    ),
    "coherence": (
        "Combina observaciones de patrón discursivo y marcadores léxicos observados; "
        "no es una nota de organización ni evalúa el contenido.",
        "La lectura cualitativa de Sam se muestra aparte del recuento observado.",
    ),
    "fluency": (
        "Solo turnos grabados del alumno con medición acústica local válida; una "
        "práctica escrita o un audio inválido no es muestra acústica.",
        "Sin audio no se puntúa la fluidez; no se infiere pronunciación del texto.",
        "Palabras por minuto y tasa de articulación usan denominadores explícitos "
        "(duración útil y duración de habla).",
    ),
}
_DIMENSION_LIMITS_TEXT = {
    key: " ".join(notes) for key, notes in _LIMITS.items()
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


def _local_day(moment):
    if isinstance(moment, bool) or not isinstance(moment, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(moment / 1000).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def _time_value(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)) or value < 0:
        return None
    return int(value)


def _example_id(dimension, *parts):
    raw = "progress:" + dimension + ":" + ":".join(
        "" if part is None else str(part) for part in parts
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _parse_period(period=None, *, now=None, from_date=None, to_date=None):
    """Normaliza el filtro de periodo a límites en milisegundos."""
    if now is None:
        now = int(time.time() * 1000)

    def parse_date(value, end_of_day=False):
        if isinstance(value, bool) or value is None:
            raise ValueError("fecha inválida")
        if isinstance(value, (int, float)):
            number = int(value)
            if number < 0:
                raise ValueError("la fecha no puede ser negativa")
            if number < 10_000_000_000:  # segundos -> milisegundos
                number *= 1000
            return number
        raw = str(value).strip()
        if not raw:
            raise ValueError("fecha vacía")
        if raw.isdigit():
            return parse_date(int(raw), end_of_day)
        candidate = raw.replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(candidate)
        except ValueError as exc:
            raise ValueError("fecha inválida: %s" % value) from exc
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        if end_of_day and len(raw) <= 10:
            moment = moment + timedelta(days=1) - timedelta(milliseconds=1)
        return int(moment.timestamp() * 1000)

    from_ms = None
    to_ms = None
    key = "all"
    days = None
    raw = period
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        raw = str(int(raw))
    text = str(raw).strip() if raw is not None else ""
    if text and ".." in text:
        start, _sep, end = text.partition("..")
        from_ms = parse_date(start)
        to_ms = parse_date(end, end_of_day=True) if end else None
        key = "custom"
    elif text:
        lowered = text.casefold()
        if lowered in _PERIOD_ALIASES:
            mapped = _PERIOD_ALIASES[lowered]
            if mapped == "all":
                key = "all"
            else:
                days = int(mapped)
                key = "%dd" % days
                from_ms = int(now) - days * _DAY_MS
                to_ms = int(now)
        else:
            match = _DAYS_RE.match(lowered)
            if not match:
                raise ValueError("periodo desconocido: %s" % text)
            days = int(match.group(1))
            if days < 1 or days > 3650:
                raise ValueError("el periodo debe estar entre 1 y 3650 días")
            key = "%dd" % days
            from_ms = int(now) - days * _DAY_MS
            to_ms = int(now)
    if from_date is not None and str(from_date).strip() != "":
        from_ms = parse_date(from_date)
        if key == "all":
            key = "custom"
    if to_date is not None and str(to_date).strip() != "":
        to_ms = parse_date(to_date, end_of_day=True)
        if key == "all":
            key = "custom"
    if from_ms is not None and to_ms is not None and from_ms > to_ms:
        raise ValueError("el inicio del periodo es posterior al final")
    if key == "all":
        label = "Todo el historial"
    elif key == "custom":
        label = "Periodo seleccionado"
    else:
        label = "%d días" % days
    return {
        "key": key,
        "label": label,
        "days": days,
        "from_ms": from_ms,
        "to_ms": to_ms,
        "from": _local_day(from_ms) if from_ms is not None else None,
        "to": _local_day(to_ms) if to_ms is not None else None,
    }


def _parse_modality(value):
    if value is None:
        return "all"
    if not isinstance(value, str):
        raise ValueError("modalidad desconocida")
    key = value.strip().casefold().replace("-", "_")
    if key not in _MODALITY_ALIASES:
        raise ValueError("modalidad desconocida: %s" % value)
    return _MODALITY_ALIASES[key]


def _parse_int(value, label, *, default):
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError("%s debe ser un entero positivo" % label)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("%s debe ser un entero positivo" % label) from exc
    if number < 1 or number > 5000:
        raise ValueError("%s debe estar entre 1 y 5000" % label)
    return number


def _in_period(moment, period):
    if period["from_ms"] is None and period["to_ms"] is None:
        return True
    if moment is None:
        return False
    if period["from_ms"] is not None and moment < period["from_ms"]:
        return False
    if period["to_ms"] is not None and moment > period["to_ms"]:
        return False
    return True


def _modality_matches(modality, requested):
    if requested == "all":
        return True
    if requested == "spoken":
        return modality in ("spoken", "mixed")
    if requested == "written":
        return modality == "written"
    if requested == "mixed":
        return modality == "mixed"
    return False


def _turns(session):
    """Normaliza turnos (o líneas) sin mirar nada fuera del alumno y Sam."""
    if not isinstance(session, dict):
        return []
    raw_turns = session.get("turns")
    rows = []
    if isinstance(raw_turns, list) and raw_turns:
        for index, raw in enumerate(raw_turns):
            if isinstance(raw, dict):
                author = raw.get("author") or raw.get("role")
                if author not in ("assistant", "user"):
                    author = "assistant" if index % 2 == 0 else "user"
                content = raw.get("content", raw.get("text", ""))
                if not isinstance(content, str):
                    content = str(content)
                rows.append({
                    "position": index,
                    "author": author,
                    "content": content,
                    "created_at": raw.get("created_at"),
                    "speech": raw.get("speech") if isinstance(raw.get("speech"), dict)
                    else None,
                })
            else:
                content = raw if isinstance(raw, str) else str(raw)
                rows.append({
                    "position": index,
                    "author": "assistant" if index % 2 == 0 else "user",
                    "content": content,
                    "created_at": None,
                    "speech": None,
                })
        return rows
    lines = session.get("lines")
    if isinstance(lines, list):
        for index, line in enumerate(lines):
            rows.append({
                "position": index,
                "author": "assistant" if index % 2 == 0 else "user",
                "content": line if isinstance(line, str) else str(line),
                "created_at": None,
                "speech": None,
            })
    return rows


def _valid_speech(raw):
    if not isinstance(raw, dict):
        return False
    flag = raw.get("valid")
    if not (flag is True or flag == 1):
        return False
    quality = raw.get("quality")
    if quality not in (None, "ok"):
        return False
    useful = _number(raw.get("useful_duration_s"))
    spoken = _number(raw.get("speech_duration_s"))
    if useful <= 0 or spoken <= 0:
        return False
    return True


def _speech_sample(context, turn_index, turn, raw):
    content = turn.get("content", "")
    words = _integer(raw.get("word_count"), speech.word_count(content))
    useful = round(_number(raw.get("useful_duration_s")), 3)
    spoken = round(_number(raw.get("speech_duration_s")), 3)
    wpm = _number(raw.get("words_per_minute"), None)
    if wpm is None and useful > 0:
        wpm = round(words / useful * 60.0, 2)
    articulation = _number(raw.get("articulation_rate"), None)
    if articulation is None and spoken > 0:
        articulation = round(words / spoken * 60.0, 2)
    moment = turn.get("created_at")
    if _time_value(moment) is None:
        moment = context.get("date_ms")
    return {
        "id": _example_id("fluency", context["id"], turn_index),
        "evidence_id": _example_id("fluency", context["id"], turn_index),
        "dimension": "fluency",
        "source": "speech_measurement",
        "session_id": context["id"],
        "session_title": context.get("title", ""),
        "turn": turn_index,
        "quote": content,
        "occurred_at": moment,
        "date": _local_day(moment),
        "word_count": words,
        "useful_duration_s": useful,
        "speech_duration_s": spoken,
        "pause_count": _integer(raw.get("pause_count")),
        "pause_duration_s": round(_number(raw.get("pause_duration_s")), 3),
        "segment_count": _integer(raw.get("segment_count")),
        "mean_segment_duration_s": (
            round(_number(raw.get("mean_segment_duration_s")), 3)
            if raw.get("mean_segment_duration_s") is not None else None
        ),
        "words_per_minute": wpm,
        "articulation_rate": articulation,
        "quality": raw.get("quality", "ok"),
        "algorithm_version": raw.get("algorithm_version"),
        "denominators_s": {
            "words_per_minute": useful,
            "articulation_rate": spoken,
        },
    }


def _session_moment(session, review=None):
    if isinstance(session, dict):
        for key in ("created_at", "updated_at"):
            value = _time_value(session.get(key))
            if value is not None:
                return value
    if isinstance(review, dict):
        for key in ("created_at", "updated_at"):
            value = _time_value(review.get(key))
            if value is not None:
                return value
    return 0


def _review_time(review):
    for key in ("updated_at", "created_at"):
        value = _time_value(review.get(key))
        if value is not None:
            return value
    return 0


def _pattern_of(item):
    if not isinstance(item, dict):
        return None
    for key in ("pattern", "language_pattern", "error_pattern"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _text_of(item, *keys):
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _occurred_at(review, session, turn, item):
    if isinstance(item, dict):
        direct = _time_value(item.get("occurred_at"))
        if direct is not None:
            return direct
    if isinstance(session, dict) and isinstance(turn, int):
        turns = _turns(session)
        if 0 <= turn < len(turns):
            direct = _time_value(turns[turn].get("created_at"))
            if direct is not None:
                return direct
    return _session_moment(session, review)


def _review_dialogue_turns(review):
    dialogue = review.get("dialogue")
    if not isinstance(dialogue, list):
        return []
    rows = []
    for index, line in enumerate(dialogue):
        content = line if isinstance(line, str) else str(line)
        rows.append({
            "position": index,
            "author": "assistant" if index % 2 == 0 else "user",
            "content": content,
            "created_at": None,
            "speech": None,
        })
    return rows


def _collect_contexts(reviews, sessions):
    """Construye contextos por sesión cerrada con revisiones y turnos normalizados."""
    sessions_by_id = OrderedDict()
    for raw in sessions or []:
        if not isinstance(raw, dict):
            continue
        session_id = raw.get("id")
        if not isinstance(session_id, str) or not session_id:
            continue
        if raw.get("status") == "open":
            continue
        sessions_by_id[session_id] = raw

    done_reviews = [
        review for review in (reviews or [])
        if isinstance(review, dict) and review.get("status") in (None, "done")
    ]
    reviews_by_session = {}
    for review in done_reviews:
        session_id = review.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            session_id = "review:" + str(review.get("id") or "")
        reviews_by_session.setdefault(session_id, []).append(review)

    # Revisiones cuyo id de sesión no estuviera en la lista: se reconstruye el
    # contexto desde el diálogo de la revisión para no perder la evidencia.
    for session_id, rows in reviews_by_session.items():
        if session_id not in sessions_by_id:
            latest = sorted(rows, key=lambda row: (_review_time(row), str(row.get("id") or "")),
                            reverse=True)[0]
            sessions_by_id[session_id] = {
                "id": session_id,
                "title": latest.get("title", ""),
                "kind": latest.get("kind", ""),
                "goal": latest.get("goal", ""),
                "status": "closed",
                "created_at": latest.get("created_at"),
                "updated_at": latest.get("updated_at"),
                "turns": _review_dialogue_turns(latest),
                "synthetic_from_review": True,
            }

    contexts = []
    for session_id, session in sessions_by_id.items():
        turns = _turns(session)
        learner_turns = []
        speech_samples = []
        invalid_speech = []
        markers = []
        recorded = 0
        for index, turn in enumerate(turns):
            if turn["author"] != "user":
                continue
            content = turn["content"]
            moment = turn.get("created_at")
            if _time_value(moment) is None:
                moment = _session_moment(session)
            learner_turns.append({
                "turn": index,
                "content": content,
                "created_at": moment,
                "date": _local_day(moment),
            })
            raw_speech = turn.get("speech")
            if isinstance(raw_speech, dict):
                recorded += 1
                if _valid_speech(raw_speech):
                    speech_samples.append(_speech_sample(
                        {"id": session_id, "title": session.get("title", ""),
                         "date_ms": _session_moment(session)},
                        index, turn, raw_speech,
                    ))
                else:
                    invalid_speech.append({
                        "turn": index,
                        "quality": raw_speech.get("quality", "unreadable"),
                    })
            for match in _MARKER_RE.finditer(content):
                markers.append({
                    "marker": " ".join(match.group(0).lower().split()),
                    "turn": index,
                    "content": content,
                    "created_at": moment,
                })
        learner_words = sum(speech.word_count(turn["content"]) for turn in learner_turns)
        questions = sum(1 for turn in learner_turns if "?" in turn["content"])
        if recorded:
            modality = "spoken" if recorded == len(learner_turns) else "mixed"
        elif learner_turns:
            modality = "written"
        else:
            modality = "unknown"
        rows = sorted(
            reviews_by_session.get(session_id, []),
            key=lambda row: (_review_time(row), str(row.get("id") or "")),
            reverse=True,
        )
        context = {
            "id": session_id,
            "title": session.get("title", ""),
            "kind": session.get("kind", ""),
            "goal": session.get("goal", ""),
            "status": session.get("status", "closed"),
            "date_ms": _session_moment(session, rows[0] if rows else None),
            "date": None,
            "turns": turns,
            "learner_turns": learner_turns,
            "learner_words": learner_words,
            "questions": questions,
            "modality": modality,
            "speech_samples": speech_samples,
            "invalid_speech": invalid_speech,
            "markers": markers,
            "marker_count": len(markers),
            "reviews": rows,
            "observations": [],
            "evidence": [],
        }
        context["date"] = _local_day(context["date_ms"])
        context["observations"] = _collect_observations(context)
        contexts.append(context)
    return contexts


def _collect_observations(context):
    """Observaciones únicas (última revisión gana) con cita y patrón resueltos."""
    entries = []
    seen = set()
    reviews = sorted(
        context.get("reviews") or [],
        key=lambda row: (_review_time(row), str(row.get("id") or "")),
        reverse=True,
    )
    for review in reviews:
        raw_items = review.get("items")
        if not isinstance(raw_items, list):
            continue
        for index, raw in enumerate(raw_items):
            item = raw if isinstance(raw, dict) else {}
            decorated = observations.decorate_item(review, raw, index)
            category = observations.category_of(raw)
            pattern = recurrence.classify_pattern(_pattern_of(item))
            turn = decorated.get("citation", {}).get("turn")
            signature = (
                turn,
                (decorated.get("original") or "").casefold(),
                category,
                pattern["key"],
            )
            if signature in seen:
                continue
            seen.add(signature)
            occurred = _occurred_at(review, context, turn, item)
            entries.append({
                "review_id": review.get("id"),
                "session_id": context["id"],
                "session_title": context.get("title", ""),
                "index": index,
                "raw": item,
                "observation": decorated,
                "category": category,
                "pattern": pattern,
                "turn": turn,
                "occurred_at": occurred,
                "date": _local_day(occurred),
                "quote": decorated.get("original") or "",
                "better": _text_of(item, "better", "alternative", "reformulation"),
                "why": _text_of(item, "why", "explanation", "reason"),
                "phrase": item.get("phrase") if isinstance(item.get("phrase"), str) else "",
            })
    return entries


def _excluded_counts(contexts):
    excluded = {
        "discarded": 0,
        "recognition_error": 0,
        "ambiguous": 0,
        "invalid": 0,
        "needs_review": 0,
        "transcription": 0,
        "other": 0,
    }
    for context in contexts:
        for entry in context.get("observations") or []:
            obs = entry["observation"]
            decision = obs.get("decision")
            status = obs.get("status")
            if decision == "discarded":
                excluded["discarded"] += 1
                continue
            if decision == "asr_error":
                excluded["recognition_error"] += 1
                continue
            if status in ("ambiguous", "invalid", "needs_review"):
                excluded[status] += 1
                continue
            if not obs.get("included"):
                excluded["invalid"] += 1
                continue
            category = entry.get("category")
            if category == "transcription":
                excluded["transcription"] += 1
            elif category not in ("error", "optional"):
                excluded["other"] += 1
    return excluded


def _observation_example(entry, dimension):
    obs = entry["observation"]
    return {
        "id": obs.get("id"),
        "evidence_id": obs.get("id"),
        "observation_id": obs.get("id"),
        "dimension": dimension,
        "source": "observation",
        "review_id": entry.get("review_id"),
        "session_id": entry.get("session_id"),
        "session_title": entry.get("session_title", ""),
        "turn": entry.get("turn"),
        "quote": entry.get("quote", ""),
        "original": entry.get("quote", ""),
        "better": entry.get("better", ""),
        "why": entry.get("why", ""),
        "phrase": entry.get("phrase") or None,
        "category": entry.get("category", ""),
        "pattern": entry["pattern"].get("pattern") or "",
        "pattern_key": entry["pattern"].get("key"),
        "family": entry["pattern"].get("family"),
        "date": entry.get("date"),
        "occurred_at": entry.get("occurred_at"),
        "decision": obs.get("decision"),
        "status": obs.get("status"),
        "citation": obs.get("citation"),
    }


def _evidence_example(record, context):
    moment = _time_value(record.get("occurred_at"))
    item = {
        "id": record.get("id"),
        "evidence_id": record.get("id"),
        "observation_id": record.get("id"),
        "dimension": "repertoire",
        "source": "recovery_evidence",
        "card_id": record.get("card_id"),
        "phrase": record.get("phrase", ""),
        "expression": record.get("phrase", ""),
        "kind": record.get("kind"),
        "origin": record.get("origin"),
        "status": record.get("status"),
        "task_type": record.get("task_type", ""),
        "max_clue": record.get("max_clue", 0),
        "session_id": record.get("session_id") or (context or {}).get("id"),
        "session_title": (context or {}).get("title", ""),
        "turn": record.get("turn"),
        "quote": record.get("quote", ""),
        "better": record.get("phrase", ""),
        "why": record.get("note", ""),
        "outcome": record.get("outcome"),
        "date": _local_day(moment),
        "occurred_at": moment,
    }
    return item


def _context_has_repertoire(context):
    for record in context.get("evidence") or []:
        if record.get("status") == "confirmed" and (
            isinstance(record.get("phrase"), str) and record["phrase"].strip()
        ):
            return True
    for entry in context.get("observations") or []:
        if entry["observation"].get("included") and entry["category"] != "transcription":
            if entry.get("phrase") and entry["phrase"].strip():
                return True
    return False


def _context_has_speech(context):
    return bool(context.get("speech_samples"))


def _context_has_review(context):
    return bool(context.get("reviews"))


def _context_has_learner_turns(context):
    return bool(context.get("learner_turns")) and context.get("learner_words", 0) > 0


def _split_contexts(contexts, window, min_sample):
    ordered = sorted(
        contexts,
        key=lambda row: (row.get("date_ms") or 0, str(row.get("id") or "")),
    )
    requested = max(1, int(window or DEFAULT_WINDOW))
    threshold = max(1, int(min_sample or DEFAULT_MIN_SAMPLE))
    total = len(ordered)
    if total >= 2:
        size = max(1, min(requested, total // 2))
        recent = ordered[-size:]
        previous = ordered[-2 * size:-size]
    elif total == 1:
        size = 1
        recent = ordered[:1]
        previous = []
    else:
        size = 0
        recent = []
        previous = []
    return ordered, recent, previous, size, threshold


def _metric_repertoire(contexts, extra_evidence=()):
    confirmed = []
    pending = 0
    dismissed = 0
    counts = {kind: 0 for kind in ("recognition", "assisted", "recall", "spontaneous")}
    phrases = {}
    examples = []
    for context in contexts:
        for record in context.get("evidence") or []:
            status = record.get("status", "confirmed")
            if status == "confirmed":
                confirmed.append(record)
                kind = record.get("kind")
                if kind in counts:
                    counts[kind] += 1
                phrase = record.get("phrase")
                if isinstance(phrase, str) and phrase.strip():
                    key = evidence_module.phrase_key(phrase) or phrase.strip().casefold()
                    phrases.setdefault(key, phrase.strip())
                examples.append(_evidence_example(record, context))
            elif status == "pending":
                pending += 1
            elif status == "dismissed":
                dismissed += 1
        for entry in context.get("observations") or []:
            obs = entry["observation"]
            if not obs.get("included") or entry["category"] == "transcription":
                continue
            phrase = entry.get("phrase")
            if isinstance(phrase, str) and phrase.strip():
                key = evidence_module.phrase_key(phrase) or phrase.strip().casefold()
                phrases.setdefault(key, phrase.strip())
                examples.append(_observation_example(entry, "repertoire"))
    for record in extra_evidence:
        status = record.get("status", "confirmed")
        if status == "confirmed":
            confirmed.append(record)
            kind = record.get("kind")
            if kind in counts:
                counts[kind] += 1
            phrase = record.get("phrase")
            if isinstance(phrase, str) and phrase.strip():
                key = evidence_module.phrase_key(phrase) or phrase.strip().casefold()
                phrases.setdefault(key, phrase.strip())
            examples.append(_evidence_example(record, None))
        elif status == "pending":
            pending += 1
        elif status == "dismissed":
            dismissed += 1
    examples.sort(key=lambda row: (row.get("occurred_at") or 0, str(row.get("id") or "")),
                  reverse=True)
    sessions = len(contexts)
    count = len(phrases)
    denominator = sessions
    rate = round(count / denominator, 6) if denominator > 0 else None
    return {
        "count": count,
        "numerator": count,
        "denominator": denominator,
        "denominator_unit": "sessions",
        "denominator_label": "sesiones",
        "rate": rate,
        "rate_unit": "expressions_per_session",
        "rate_label": "expresiones por sesión",
        "formula": "expresiones distintas / sesiones",
        "count_label": "expresiones distintas",
        "occurrences": len(confirmed),
        "evidence_count": len(confirmed),
        "confirmed": len(confirmed),
        "pending_evidence": pending,
        "dismissed_evidence": dismissed,
        "evidence_by_kind": counts,
        "by_kind": dict(counts),
        "distinct": count,
        "phrases": sorted(phrases.values(), key=lambda value: value.casefold()),
        "sessions": sessions,
        "reviews": sum(len(context.get("reviews") or []) for context in contexts),
        "examples": examples[:6],
        "has_data": bool(phrases or confirmed),
    }


def _metric_precision(contexts):
    errors = []
    suggestions = []
    by_pattern = {}
    for context in contexts:
        for entry in context.get("observations") or []:
            obs = entry["observation"]
            if not obs.get("included"):
                continue
            if entry.get("category") == "error":
                errors.append(entry)
                key = entry["pattern"].get("key")
                by_pattern[key] = by_pattern.get(key, 0) + 1
            elif entry.get("category") == "optional":
                suggestions.append(entry)
    learner_words = sum(context.get("learner_words", 0) for context in contexts)
    learner_turns = sum(len(context.get("learner_turns") or []) for context in contexts)
    count = len(errors)
    denominator = learner_words
    rate = round(count / denominator * 100.0, 6) if denominator > 0 else None
    examples = sorted(
        (_observation_example(entry, "precision") for entry in errors),
        key=lambda row: (row.get("occurred_at") or 0, str(row.get("id") or "")),
        reverse=True,
    )
    suggestion_examples = sorted(
        (_observation_example(entry, "precision") for entry in suggestions),
        key=lambda row: (row.get("occurred_at") or 0, str(row.get("id") or "")),
        reverse=True,
    )
    return {
        "count": count,
        "numerator": count,
        "denominator": denominator,
        "denominator_unit": "learner_words",
        "denominator_label": "palabras del alumno",
        "rate": rate,
        "rate_unit": "errors_per_100_learner_words",
        "rate_label": "errores por 100 palabras del alumno",
        "per": 100,
        "formula": "errores confirmados / palabras del alumno × 100",
        "count_label": "errores confirmados",
        "errors": count,
        "error_count": count,
        "suggestions": len(suggestions),
        "suggestion_count": len(suggestions),
        "by_pattern": by_pattern,
        "learner_words": learner_words,
        "learner_turns": learner_turns,
        "sessions": len(contexts),
        "reviews": sum(len(context.get("reviews") or []) for context in contexts),
        "examples": examples[:6],
        "suggestion_examples": suggestion_examples[:4],
        "has_data": bool(contexts) and denominator > 0,
    }


def _metric_interaction(contexts):
    learner_turns = sum(len(context.get("learner_turns") or []) for context in contexts)
    learner_words = sum(context.get("learner_words", 0) for context in contexts)
    questions = sum(context.get("questions", 0) for context in contexts)
    sessions = len(contexts)
    rate = round(learner_turns / sessions, 6) if sessions > 0 else None
    words_per_session = round(learner_words / sessions, 6) if sessions > 0 else None
    words_per_turn = round(learner_words / learner_turns, 6) if learner_turns > 0 else None
    question_rate = round(questions / learner_turns, 6) if learner_turns > 0 else None
    examples = []
    for context in contexts:
        for turn in context.get("learner_turns") or []:
            examples.append({
                "id": _example_id("interaction", context["id"], turn["turn"]),
                "evidence_id": _example_id("interaction", context["id"], turn["turn"]),
                "dimension": "interaction",
                "source": "session_turn",
                "session_id": context["id"],
                "session_title": context.get("title", ""),
                "turn": turn["turn"],
                "quote": turn["content"],
                "original": turn["content"],
                "date": turn.get("date"),
                "occurred_at": turn.get("created_at"),
                "author": "user",
            })
    examples.sort(key=lambda row: (row.get("occurred_at") or 0, str(row.get("session_id") or ""),
                                   row.get("turn") or 0), reverse=True)
    return {
        "count": learner_turns,
        "numerator": learner_turns,
        "denominator": sessions,
        "denominator_unit": "sessions",
        "denominator_label": "sesiones",
        "rate": rate,
        "rate_unit": "learner_turns_per_session",
        "rate_label": "turnos del alumno por sesión",
        "formula": "turnos del alumno / sesiones",
        "count_label": "turnos del alumno",
        "learner_turns": learner_turns,
        "learner_words": learner_words,
        "questions": questions,
        "words_per_session": words_per_session,
        "words_per_turn": words_per_turn,
        "question_rate": question_rate,
        "denominators": {
            "learner_turns_per_session": sessions,
            "words_per_session": sessions,
            "words_per_turn": learner_turns,
            "question_rate": learner_turns,
        },
        "metrics": [
            {"key": "learner_turns", "count": learner_turns, "denominator": sessions,
             "denominator_unit": "sessions", "rate": rate,
             "rate_unit": "learner_turns_per_session"},
            {"key": "learner_words", "count": learner_words, "denominator": sessions,
             "denominator_unit": "sessions", "rate": words_per_session,
             "rate_unit": "learner_words_per_session"},
            {"key": "words_per_turn", "count": learner_words, "denominator": learner_turns,
             "denominator_unit": "learner_turns", "rate": words_per_turn,
             "rate_unit": "words_per_learner_turn"},
            {"key": "questions", "count": questions, "denominator": learner_turns,
             "denominator_unit": "learner_turns", "rate": question_rate,
             "rate_unit": "questions_per_learner_turn"},
        ],
        "sessions": sessions,
        "reviews": sum(len(context.get("reviews") or []) for context in contexts),
        "examples": examples[:6],
        "has_data": learner_turns > 0,
    }


def _metric_coherence(contexts):
    discourse = []
    marker_examples = []
    marker_count = 0
    for context in contexts:
        for entry in context.get("observations") or []:
            obs = entry["observation"]
            if not obs.get("included") or entry.get("category") == "transcription":
                continue
            pattern = entry.get("pattern") or {}
            raw_pattern = str(pattern.get("pattern") or pattern.get("key") or "").casefold()
            if pattern.get("family") == "discourse" or any(
                token in raw_pattern for token in ("discourse", "coher", "cohes", "organiz")
            ):
                discourse.append(entry)
        for marker in context.get("markers") or []:
            marker_count += 1
            marker_examples.append({
                "id": _example_id("coherence", context["id"], marker["turn"], marker["marker"]),
                "evidence_id": _example_id("coherence", context["id"], marker["turn"],
                                           marker["marker"]),
                "dimension": "coherence",
                "source": "coherence_marker",
                "session_id": context["id"],
                "session_title": context.get("title", ""),
                "turn": marker["turn"],
                "quote": marker["content"],
                "original": marker["content"],
                "marker": marker["marker"],
                "date": _local_day(marker.get("created_at")),
                "occurred_at": marker.get("created_at"),
            })
    learner_words = sum(context.get("learner_words", 0) for context in contexts)
    count = len(discourse)
    denominator = learner_words
    rate = round(count / denominator * 100.0, 6) if denominator > 0 else None
    marker_rate = round(marker_count / denominator * 100.0, 6) if denominator > 0 else None
    observation_examples = sorted(
        (_observation_example(entry, "coherence") for entry in discourse),
        key=lambda row: (row.get("occurred_at") or 0, str(row.get("id") or "")),
        reverse=True,
    )
    marker_examples.sort(key=lambda row: (row.get("occurred_at") or 0,
                                          str(row.get("session_id") or ""),
                                          row.get("turn") or 0), reverse=True)
    examples = observation_examples[:4] + marker_examples[:4]
    return {
        "count": count,
        "numerator": count,
        "denominator": denominator,
        "denominator_unit": "learner_words",
        "denominator_label": "palabras del alumno",
        "rate": rate,
        "rate_unit": "discourse_observations_per_100_learner_words",
        "rate_label": "observaciones discursivas por 100 palabras del alumno",
        "per": 100,
        "formula": "observaciones discursivas / palabras del alumno × 100",
        "count_label": "observaciones discursivas",
        "discourse_observations": count,
        "marker_count": marker_count,
        "markers": marker_count,
        "marker_rate": marker_rate,
        "marker_rate_unit": "markers_per_100_learner_words",
        "marker_denominator": denominator,
        "marker_formula": "marcadores discursivos / palabras del alumno × 100",
        "learner_words": learner_words,
        "learner_turns": sum(len(context.get("learner_turns") or []) for context in contexts),
        "sessions": len(contexts),
        "reviews": sum(len(context.get("reviews") or []) for context in contexts),
        "examples": examples[:6],
        "has_data": bool(contexts) and denominator > 0,
    }


def _metric_fluency(contexts):
    samples = []
    for context in contexts:
        samples.extend(context.get("speech_samples") or [])
    samples.sort(key=lambda row: (row.get("occurred_at") or 0,
                                  str(row.get("session_id") or ""),
                                  row.get("turn") or 0))
    word_count = sum(_integer(sample.get("word_count")) for sample in samples)
    useful = round(sum(_number(sample.get("useful_duration_s")) for sample in samples), 3)
    spoken = round(sum(_number(sample.get("speech_duration_s")) for sample in samples), 3)
    pause_count = sum(_integer(sample.get("pause_count")) for sample in samples)
    pause_duration = round(sum(_number(sample.get("pause_duration_s")) for sample in samples), 3)
    segment_count = sum(_integer(sample.get("segment_count")) for sample in samples)
    mean_segment = (
        round(sum(_number(sample.get("mean_segment_duration_s")) for sample in samples
                  if sample.get("mean_segment_duration_s") is not None)
              / max(1, len(samples)), 3)
        if samples else None
    )
    session_ids = sorted({sample["session_id"] for sample in samples})
    acoustic_samples = len(samples)
    has_data = acoustic_samples > 0
    words_per_minute = None
    articulation_rate = None
    if has_data and useful > 0:
        words_per_minute = round(word_count / useful * 60.0, 2)
    if has_data and spoken > 0:
        articulation_rate = round(word_count / spoken * 60.0, 2)
    versions = sorted({
        sample.get("algorithm_version") for sample in samples
        if sample.get("algorithm_version") is not None
    })
    result = {
        "count": word_count if has_data else 0,
        "numerator": word_count if has_data else 0,
        "denominator": useful if has_data else None,
        "denominator_unit": "s_useful",
        "denominator_label": "segundos útiles de habla",
        "rate": words_per_minute if has_data else None,
        "rate_unit": "words_per_minute",
        "rate_label": "palabras por minuto",
        "formula": "palabras / duración útil × 60",
        "count_label": "palabras en muestra acústica",
        "word_count": word_count if has_data else 0,
        "useful_duration_s": useful if has_data else 0.0,
        "speech_duration_s": spoken if has_data else 0.0,
        "words_per_minute": words_per_minute if has_data else None,
        "articulation_rate": articulation_rate if has_data else None,
        "articulation_denominator_s": spoken if has_data else 0.0,
        "articulation_rate_unit": "words_per_minute_articulation",
        "pause_count": pause_count if has_data else 0,
        "pause_duration_s": pause_duration if has_data else 0.0,
        "segment_count": segment_count if has_data else 0,
        "mean_segment_duration_s": mean_segment if has_data else None,
        "denominators_s": {
            "words_per_minute": useful if has_data else 0.0,
            "articulation_rate": spoken if has_data else 0.0,
        },
        "acoustic_samples": acoustic_samples,
        "acoustic_sample_count": acoustic_samples,
        "sample_count": acoustic_samples,
        "sessions": len(session_ids),
        "session_ids": session_ids,
        "samples": samples[:100],
        "examples": samples[:6],
        "has_data": has_data,
        "audio_available": has_data,
        "abstain": not has_data,
        "score": None,
        "m8b": {
            "source": "speech_measurements",
            "available": has_data,
            "required": False,
            "algorithm_versions": versions,
        },
    }
    if not has_data:
        result["message"] = (
            "Datos insuficientes. Sin muestra acústica: no se puntúa la fluidez "
            "sin audio. Una práctica escrita no cuenta como muestra acústica."
        )
        result["status"] = "insufficient_data"
    else:
        result["message"] = (
            "Muestra acústica válida de %d turno(s) grabado(s) en %d sesión(es)."
            % (acoustic_samples, len(session_ids))
        )
    return result


def _qualitative(contexts):
    items = []
    seen = set()
    ordered = sorted(
        contexts,
        key=lambda row: (row.get("date_ms") or 0, str(row.get("id") or "")),
        reverse=True,
    )
    for context in ordered:
        for review in context.get("reviews") or []:
            review_id = review.get("id")
            if review_id in seen:
                continue
            seen.add(review_id)
            strength = review.get("strength") if isinstance(review.get("strength"), str) else ""
            focus = review.get("focus") if isinstance(review.get("focus"), str) else ""
            nxt = review.get("next") if isinstance(review.get("next"), str) else ""
            if not (strength.strip() or focus.strip() or nxt.strip()):
                continue
            items.append({
                "review_id": review_id,
                "session_id": context.get("id"),
                "session_title": context.get("title", ""),
                "date": context.get("date"),
                "strength": strength.strip(),
                "focus": focus.strip(),
                "next": nxt.strip(),
            })
            if len(items) >= 3:
                break
        if len(items) >= 3:
            break
    examples = []
    for item in items:
        parts = [part for part in (item["strength"], item["focus"], item["next"]) if part]
        if parts:
            examples.append(" · ".join(parts))
    return {
        "available": bool(items),
        "separate": True,
        "counts_as_observed": False,
        "label": "Lectura cualitativa de Sam",
        "note": (
            "Resumen de las revisiones; no se suma al conteo observado ni es una "
            "puntuación."
        ) if items else "Sin lectura cualitativa de revisiones en esta muestra.",
        "items": items,
        "examples": examples,
    }


def _window_view(contexts, metrics, label):
    dates = [context.get("date") for context in contexts if context.get("date")]
    view = dict(metrics)
    view.update({
        "label": label,
        "sessions": len(contexts),
        "session_count": len(contexts),
        "session_ids": [context["id"] for context in contexts],
        "reviews": sum(len(context.get("reviews") or []) for context in contexts),
        "from": min(dates) if dates else None,
        "to": max(dates) if dates else None,
        "sample_size": len(contexts),
    })
    return view


def _build_dimension(key, description, filtered_contexts, relevant_contexts, metric_fn,
                     *, window, min_sample, period_info, modality_key,
                     overall_kwargs=None, window_kwargs=None):
    overall_kwargs = dict(overall_kwargs or {})
    window_kwargs = dict(window_kwargs or {})
    overall = metric_fn(relevant_contexts, **overall_kwargs)
    ordered, recent_contexts, previous_contexts, size, threshold = _split_contexts(
        relevant_contexts, window, min_sample
    )
    recent_metrics = metric_fn(recent_contexts, **window_kwargs)
    previous_metrics = metric_fn(previous_contexts, **window_kwargs)
    recent_view = _window_view(recent_contexts, recent_metrics, "reciente")
    previous_view = _window_view(previous_contexts, previous_metrics, "anterior")
    recent_rate = recent_metrics.get("rate")
    previous_rate = previous_metrics.get("rate")
    sufficient = (
        len(recent_contexts) >= threshold
        and len(previous_contexts) >= threshold
        and bool(recent_metrics.get("has_data"))
        and bool(previous_metrics.get("has_data"))
        and recent_rate is not None
        and previous_rate is not None
    )
    if sufficient:
        delta = round(recent_rate - previous_rate, 6)
        if delta > 0:
            direction = "up"
            trend_label = "La tasa sube"
        elif delta < 0:
            direction = "down"
            trend_label = "La tasa baja"
        else:
            direction = "stable"
            trend_label = "Sin cambio en la tasa"
        trend_message = (
            "Comparación de ventanas equivalentes de %d sesión(es): %s."
            % (size, trend_label.lower())
        )
        comparison_message = (
            "Ventanas equivalentes de %d sesiones: muestra reciente de %d y anterior de %d."
            % (size, len(recent_contexts), len(previous_contexts))
        )
    else:
        delta = None
        direction = "unknown"
        trend_label = "Sin tendencia"
        if len(relevant_contexts) <= 1:
            trend_message = (
                "Con una sesión hay ejemplos, sin tendencia inventada."
                if relevant_contexts else
                "Datos insuficientes: falta muestra para calcular una tendencia."
            )
        else:
            trend_message = (
                "Datos insuficientes para comparar ventanas equivalentes: "
                "cada ventana necesita al menos %d sesión(es) con muestra; "
                "hay %d recientes y %d anteriores."
                % (threshold, len(recent_contexts), len(previous_contexts))
            )
        comparison_message = trend_message
    comparison = {
        "unit": WINDOW_UNIT,
        "requested_window": max(1, int(window or DEFAULT_WINDOW)),
        "window_sessions": size,
        "min_sample": threshold,
        "sufficient": sufficient,
        "insufficient_evidence": not sufficient,
        "message": comparison_message,
        "recent": recent_view,
        "previous": previous_view,
        "sample_size": {
            "recent": len(recent_contexts),
            "previous": len(previous_contexts),
            "min": threshold,
            "unit": WINDOW_UNIT,
        },
        "total_sessions": len(relevant_contexts),
    }
    trend = {
        "available": sufficient,
        "direction": direction,
        "delta": delta,
        "label": trend_label,
        "message": trend_message,
        "recent": recent_rate,
        "previous": previous_rate,
    }
    dimension = dict(overall)
    has_data = bool(overall.get("has_data"))
    if not has_data:
        insufficient_data = True
        status = "empty" if not filtered_contexts else "insufficient_data"
        message = overall.get("message") or (
            "Datos insuficientes: falta muestra para %s en este periodo."
            % DIMENSION_LABELS[key].lower()
        )
        if key == "fluency":
            message = overall.get("message") or (
                "Datos insuficientes. Sin muestra acústica: no se puntúa la fluidez sin audio."
            )
    elif len(relevant_contexts) == 1:
        insufficient_data = False
        status = "single_session"
        message = "Una sola sesión: hay ejemplos, sin tendencia inventada."
    elif not sufficient:
        insufficient_data = False
        status = "insufficient_data"
        message = trend_message
    else:
        insufficient_data = False
        status = "ok"
        message = comparison_message
    modalities = sorted({
        context.get("modality") for context in relevant_contexts
        if context.get("modality") and context.get("modality") != "unknown"
    })
    qualitative = _qualitative(relevant_contexts)
    dimension.update({
        "key": key,
        "label": DIMENSION_LABELS[key],
        "description": description,
        "period": {
            "key": period_info["key"],
            "label": period_info["label"],
            "from": period_info["from"],
            "to": period_info["to"],
        },
        "modality": modality_key,
        "modality_label": MODALITY_LABELS[modality_key],
        "modalities_present": modalities,
        "sessions": overall.get("sessions", len(relevant_contexts)),
        "session_count": overall.get("sessions", len(relevant_contexts)),
        "session_ids": [context["id"] for context in relevant_contexts],
        "considered_sessions": len(filtered_contexts),
        "reviews": overall.get(
            "reviews", sum(len(context.get("reviews") or []) for context in relevant_contexts)
        ),
        "sample_size": comparison["sample_size"],
        "comparison": comparison,
        "window": comparison,
        "windows": {"recent": recent_view, "previous": previous_view},
        "recent": recent_view,
        "previous": previous_view,
        "trend": trend,
        "insufficient_data": insufficient_data,
        "insufficient_evidence": not sufficient,
        "sufficient": sufficient,
        "status": status,
        "message": message,
        "qualitative": qualitative,
        "observed": {
            "count": overall.get("count"),
            "numerator": overall.get("numerator"),
            "denominator": overall.get("denominator"),
            "denominator_unit": overall.get("denominator_unit"),
            "rate": overall.get("rate"),
            "rate_unit": overall.get("rate_unit"),
            "sessions": overall.get("sessions", len(relevant_contexts)),
            "reviews": overall.get("reviews", 0),
            "examples": overall.get("examples", []),
            "separate_from_qualitative": True,
        },
        "qualitative_reading": qualitative,
        "limits": _DIMENSION_LIMITS_TEXT[key],
        "limit_notes": list(_LIMITS[key] + _LIMITS_COMMON),
        "limitations": _DIMENSION_LIMITS_TEXT[key],
    })
    if key == "fluency":
        dimension["considered_sessions"] = len(filtered_contexts)
        dimension["excluded_written_sessions"] = max(
            0, len(filtered_contexts) - len(relevant_contexts)
        )
    return dimension


def _global_comparison(contexts, window, min_sample):
    ordered, recent, previous, size, threshold = _split_contexts(
        contexts, window, min_sample
    )
    dates_recent = [row.get("date") for row in recent if row.get("date")]
    dates_previous = [row.get("date") for row in previous if row.get("date")]

    def describe(rows, dates):
        return {
            "sessions": len(rows),
            "session_ids": [row["id"] for row in rows],
            "reviews": sum(len(row.get("reviews") or []) for row in rows),
            "from": min(dates) if dates else None,
            "to": max(dates) if dates else None,
            "sample_size": len(rows),
        }
    sufficient = len(recent) >= threshold and len(previous) >= threshold
    return {
        "unit": WINDOW_UNIT,
        "requested_window": max(1, int(window or DEFAULT_WINDOW)),
        "window_sessions": size,
        "min_sample": threshold,
        "sufficient": sufficient,
        "insufficient_evidence": not sufficient,
        "recent": describe(recent, dates_recent),
        "previous": describe(previous, dates_previous),
        "sample_size": {
            "recent": len(recent),
            "previous": len(previous),
            "min": threshold,
            "unit": WINDOW_UNIT,
        },
        "total_sessions": len(ordered),
    }


def build(reviews, sessions, cards=None, evidence=None, *, period=None, modality=None,
          window=DEFAULT_WINDOW, min_sample=DEFAULT_MIN_SAMPLE, now=None,
          from_date=None, to_date=None) -> dict:
    """Construye la consulta completa de evolución del alumno (RF-26)."""
    period_info = _parse_period(period, now=now, from_date=from_date, to_date=to_date)
    modality_key = _parse_modality(modality)
    window_value = _parse_int(window, "window", default=DEFAULT_WINDOW)
    min_value = _parse_int(min_sample, "min_sample", default=DEFAULT_MIN_SAMPLE)

    contexts = _collect_contexts(reviews, sessions)

    evidence_records = []
    for record in evidence or []:
        if isinstance(record, dict):
            evidence_records.append(dict(record))
    by_session = {}
    standalone_evidence = []
    for record in evidence_records:
        session_id = record.get("session_id")
        if isinstance(session_id, str) and session_id:
            by_session.setdefault(session_id, []).append(record)
        else:
            standalone_evidence.append(record)
    for context in contexts:
        context["evidence"] = by_session.get(context["id"], [])

    filtered_contexts = [
        context for context in contexts
        if _in_period(context.get("date_ms"), period_info)
        and _modality_matches(context.get("modality"), modality_key)
    ]
    filtered_standalone = [
        record for record in standalone_evidence
        if _in_period(_time_value(record.get("occurred_at")), period_info)
        and modality_key == "all"
    ]
    # Las evidencias sueltas sin sesión solo entran al repertorio general (no a
    # ventanas ni a muestras acústicas).
    extra_evidence = filtered_standalone

    repertoire_contexts = [
        context for context in filtered_contexts if _context_has_repertoire(context)
    ]
    precision_contexts = [
        context for context in filtered_contexts if _context_has_review(context)
    ]
    interaction_contexts = [
        context for context in filtered_contexts if _context_has_learner_turns(context)
    ]
    coherence_contexts = [
        context for context in filtered_contexts if _context_has_learner_turns(context)
    ]
    fluency_contexts = [
        context for context in filtered_contexts if _context_has_speech(context)
    ]

    dimension_inputs = {
        "repertoire": (repertoire_contexts, _metric_repertoire,
                       {"extra_evidence": extra_evidence}, {}),
        "precision": (precision_contexts, _metric_precision, None, None),
        "interaction": (interaction_contexts, _metric_interaction, None, None),
        "coherence": (coherence_contexts, _metric_coherence, None, None),
        "fluency": (fluency_contexts, _metric_fluency, None, None),
    }
    dimensions = []
    by_dimension = {}
    for key, label, description in DIMENSIONS:
        relevant, metric_fn, overall_kwargs, window_kwargs = dimension_inputs[key]
        dim = _build_dimension(
            key, description, filtered_contexts, relevant, metric_fn,
            window=window_value, min_sample=min_value,
            period_info=period_info, modality_key=modality_key,
            overall_kwargs=overall_kwargs, window_kwargs=window_kwargs,
        )
        dimensions.append(dim)
        by_dimension[key] = dim

    total_sessions = len(filtered_contexts)
    has_done_reviews = any(
        isinstance(review, dict) and review.get("status") in (None, "done")
        for review in (reviews or [])
    )
    history_empty = not contexts and not evidence_records and not has_done_reviews
    filtered_empty = total_sessions == 0 and not filtered_standalone
    excluded = _excluded_counts(filtered_contexts)
    invalid_speech = {}
    for context in filtered_contexts:
        for item in context.get("invalid_speech") or []:
            quality = item.get("quality", "unreadable")
            invalid_speech[quality] = invalid_speech.get(quality, 0) + 1
    qualitative = _qualitative(filtered_contexts)
    all_examples = []
    for dim in dimensions:
        for example in dim.get("examples") or []:
            if len(all_examples) >= 8:
                break
            item = dict(example)
            item.setdefault("dimension", dim["key"])
            all_examples.append(item)
        if len(all_examples) >= 8:
            break
    fluency = by_dimension["fluency"]
    total_reviews = sum(len(context.get("reviews") or []) for context in filtered_contexts)
    first_sample = None
    next_step = None
    message = ""
    if history_empty:
        message = (
            "Todavía no hay sesiones cerradas. Empieza una práctica para obtener tu "
            "primera muestra; cuando tengas dos sesiones comparables verás la evolución."
        )
        next_step = message
        first_sample = {
            "needed": True,
            "title": "Cómo obtener tu primera muestra",
            "message": message,
            "href": "#practice",
            "label": "Empezar una práctica",
            "steps": [
                "Habla con Sam o elige una práctica y termínala para guardar una sesión cerrada.",
                "Sam devolverá una revisión con ejemplos; acepta o descarta sus citas para afinar el conteo.",
                "Cuando tengas dos sesiones de la misma modalidad, Progreso comparará ventanas equivalentes.",
            ],
        }
    elif filtered_empty:
        message = (
            "No hay sesiones en este periodo o modalidad. Cambia el periodo o la "
            "modalidad para comparar ventanas equivalentes."
        )
        next_step = message
    elif total_sessions == 1:
        message = (
            "Ya tienes una sesión: hay ejemplos, sin tendencia inventada. "
            "Termina otra sesión comparable para comparar ventanas."
        )
        next_step = message
    else:
        message = (
            "Se comparan ventanas equivalentes de sesiones de la misma modalidad; "
            "cada dimensión indica su muestra y sus límites."
        )

    max_period_evidence = None
    totals = {
        "sessions": total_sessions,
        "reviews": total_reviews,
        "evidence": sum(len(context.get("evidence") or []) for context in filtered_contexts)
        + len(filtered_standalone),
        "acoustic_samples": fluency.get("acoustic_sample_count", 0),
        "acoustic_sessions": fluency.get("sessions", 0),
        "learner_turns": sum(len(context.get("learner_turns") or [])
                             for context in filtered_contexts),
        "learner_words": sum(context.get("learner_words", 0)
                             for context in filtered_contexts),
        "dimensions": len(dimensions),
    }
    payload = {
        "dimensions": dimensions,
        "by_dimension": by_dimension,
        "dimension_by_key": by_dimension,
        "repertoire": by_dimension["repertoire"],
        "precision": by_dimension["precision"],
        "interaction": by_dimension["interaction"],
        "coherence": by_dimension["coherence"],
        "fluency": by_dimension["fluency"],
        "period": {
            "key": period_info["key"],
            "label": period_info["label"],
            "days": period_info["days"],
            "from": period_info["from"],
            "to": period_info["to"],
        },
        "modality": modality_key,
        "modality_label": MODALITY_LABELS[modality_key],
        "filters": {
            "period": period_info["key"],
            "modality": modality_key,
            "window": window_value,
            "min_sample": min_value,
            "from": period_info["from"],
            "to": period_info["to"],
        },
        "window": window_value,
        "min_sample": min_value,
        "sessions": total_sessions,
        "session_count": total_sessions,
        "session_ids": [context["id"] for context in filtered_contexts],
        "reviews": total_reviews,
        "review_count": total_reviews,
        "evidence_count": totals["evidence"],
        "totals": totals,
        "counts": totals,
        "empty": filtered_empty,
        "history_empty": history_empty,
        "insufficient_data": all(dim.get("insufficient_data") for dim in dimensions),
        "status": (
            "empty" if filtered_empty else
            "insufficient" if all(dim.get("insufficient_data") for dim in dimensions) else
            "single_session" if total_sessions == 1 else "ok"
        ),
        "message": message,
        "next_step": next_step,
        "first_sample": first_sample,
        "how_to_start": first_sample,
        "examples": all_examples,
        "qualitative": qualitative,
        "comparison": _global_comparison(filtered_contexts, window_value, min_value),
        "sample_size": _global_comparison(
            filtered_contexts, window_value, min_value
        )["sample_size"],
        "excluded": excluded,
        "invalid_speech": invalid_speech,
        "limits": " ".join(_LIMITS_COMMON),
        "limit_notes": list(_LIMITS_COMMON),
        "sources": {
            "sessions": "closed sessions",
            "reviews": "done reviews and current observations",
            "evidence": "Mi inglés recovery evidence",
            "speech": "speech_measurements (M8B) when available",
            "cards": len(cards or []),
        },
        "m8b": fluency.get("m8b"),
        "fluency_m8b": fluency.get("m8b"),
    }
    return payload
