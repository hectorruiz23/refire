"""Errores recurrentes por patrón estable a partir de las observaciones (RF-25).

La consulta no guarda estado propio: se recalcula cada vez desde las revisiones
cerradas y sus decisiones. Así, descartar o deshacer una observación cambia los
recuentos sin migraciones ni copias intermedias. Cada aparición conserva el id
estable de su observación (el mismo id de evidencia de RF-23), su sesión, su
turno y su fecha.

Los patrones conocidos se normalizan al enum cerrado de ``lib.patterns`` y se
agrupan en tres familias pedagógicas (gramática, selección léxica y recursos
discursivos). Un patrón desconocido se conserva con su propio texto como clave:
nunca se funde con otro por semejanza textual ni cae al valor de reserva.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime

from . import observations, patterns

WINDOW_UNIT = "sessions"
DEFAULT_WINDOW = 3
DEFAULT_MIN_SAMPLE = 2

FAMILIES = (
    ("grammar", "Gramática", "conditionals, articles, prepositions y verb-form"),
    ("lexical", "Selección léxica", "collocations y word-choice"),
    ("discourse", "Recursos discursivos", "discourse"),
    ("other", "Otros patrones", "patrones desconocidos o sin patrón"),
)
_FAMILY_LABELS = {key: label for key, label, _detail in FAMILIES}

_PATTERN_INFO = {
    "conditionals": ("grammar", "Condicionales"),
    "articles": ("grammar", "Artículos"),
    "prepositions": ("grammar", "Preposiciones"),
    "verb-form": ("grammar", "Forma verbal"),
    "collocations": ("lexical", "Colocaciones"),
    "word-choice": ("lexical", "Elección de palabra"),
    "discourse": ("discourse", "Recursos discursivos"),
}


def classify_pattern(value) -> dict:
    """Devuelve la clave estable y la familia de un patrón.

    ``patterns.normalize`` avisa cuando el valor no pertenece al enum cerrado;
    en ese caso se conserva el texto original (sin espacios en los extremos)
    como patrón propio en vez de reutilizar el valor de reserva.
    """
    raw = value.strip() if isinstance(value, str) else ""
    if not raw:
        return {
            "key": "unspecified",
            "pattern": "",
            "label": "Sin patrón",
            "family": "other",
            "family_label": _FAMILY_LABELS["other"],
            "known": False,
            "unspecified": True,
        }
    canonical, warning = patterns.normalize(raw)
    if warning is None and canonical in _PATTERN_INFO:
        family, label = _PATTERN_INFO[canonical]
        return {
            "key": canonical,
            "pattern": canonical,
            "label": label,
            "family": family,
            "family_label": _FAMILY_LABELS[family],
            "known": True,
            "unspecified": False,
        }
    normalized = " ".join(raw.casefold().split())
    return {
        "key": "unknown:" + normalized,
        "pattern": raw,
        "label": raw,
        "family": "other",
        "family_label": _FAMILY_LABELS["other"],
        "known": False,
        "unspecified": False,
    }


def _local_day(moment):
    if not isinstance(moment, (int, float)) or isinstance(moment, bool):
        return None
    try:
        return datetime.fromtimestamp(moment / 1000).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def _time(value, default=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value)


def _session_moment(session, review):
    if isinstance(session, dict):
        for key in ("created_at", "updated_at"):
            value = session.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return int(value)
    for key in ("created_at", "updated_at"):
        value = review.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    return 0


def _session_turns(session):
    turns = session.get("turns") if isinstance(session, dict) else None
    if not isinstance(turns, list):
        return []
    rows = []
    for index, raw in enumerate(turns):
        if isinstance(raw, dict):
            content = raw.get("content", raw.get("text", ""))
            created = raw.get("created_at")
            rows.append({
                "position": raw.get("position", index),
                "author": raw.get("author") or ("assistant" if index % 2 == 0 else "user"),
                "content": content if isinstance(content, str) else str(content),
                "created_at": created,
            })
        else:
            rows.append({
                "position": index,
                "author": "assistant" if index % 2 == 0 else "user",
                "content": raw if isinstance(raw, str) else str(raw),
                "created_at": None,
            })
    return rows


def _occurred_at(review, session, turn, raw_item):
    for source in (raw_item,):
        if isinstance(source, dict):
            value = source.get("occurred_at")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return int(value)
    turns = _session_turns(session)
    if isinstance(turn, int) and 0 <= turn < len(turns):
        value = turns[turn].get("created_at")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    return _session_moment(session, review)


def _session_key(review):
    session_id = review.get("session_id")
    if isinstance(session_id, str) and session_id:
        return session_id
    return "review:" + str(review.get("id") or "")


def _review_time(review):
    for key in ("updated_at", "created_at"):
        value = review.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    return 0


def _item_pattern(raw):
    if not isinstance(raw, dict):
        return None
    for key in ("pattern", "language_pattern", "error_pattern"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _text(item, *keys):
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, str):
            return value
    return ""


def _citation_turn_content(obs, session):
    citation = obs.get("citation") or {}
    content = citation.get("content")
    if isinstance(content, str):
        return content
    turn = citation.get("turn")
    turns = _session_turns(session)
    if isinstance(turn, int) and 0 <= turn < len(turns):
        return turns[turn].get("content", "")
    return ""


def collect_occurrences(reviews, sessions) -> dict:
    """Recorre revisiones cerradas y separa errores de sugerencias válidas."""
    sessions_by_id = {
        row.get("id"): row for row in (sessions or [])
        if isinstance(row, dict) and row.get("id")
    }
    ordered = sorted(
        (review for review in (reviews or [])
         if isinstance(review, dict) and review.get("status") in (None, "done")),
        key=lambda review: (_review_time(review), str(review.get("id") or "")),
        reverse=True,
    )
    excluded = {
        "discarded": 0,
        "recognition_error": 0,
        "ambiguous": 0,
        "invalid": 0,
        "needs_review": 0,
        "transcription": 0,
        "other": 0,
    }
    seen_ids = set()
    seen_signatures = set()
    duplicates = 0
    errors = []
    suggestions = []
    session_rows = OrderedDict()
    review_count = 0

    for review in ordered:
        review_count += 1
        session_id = _session_key(review)
        session = sessions_by_id.get(review.get("session_id")) or {}
        moment = _session_moment(session, review)
        if session_id not in session_rows:
            session_rows[session_id] = {
                "session_id": session_id,
                "session_title": session.get("title", ""),
                "occurred_at": moment,
                "date": _local_day(moment),
                "review_ids": [],
            }
        if review.get("id") not in session_rows[session_id]["review_ids"]:
            session_rows[session_id]["review_ids"].append(review.get("id"))

        raw_items = review.get("items")
        if not isinstance(raw_items, list):
            continue
        for index, raw in enumerate(raw_items):
            obs = observations.decorate_item(review, raw, index)
            decision = obs["decision"]
            if decision == "discarded":
                excluded["discarded"] += 1
                continue
            if decision == "asr_error":
                excluded["recognition_error"] += 1
                continue
            if obs["status"] in ("ambiguous", "invalid", "needs_review"):
                excluded[obs["status"]] += 1
                continue
            if not obs["included"]:
                excluded["invalid"] += 1
                continue
            category = observations.category_of(raw)
            if category == "transcription":
                excluded["transcription"] += 1
                continue
            if category not in ("error", "optional"):
                excluded["other"] += 1
                continue
            item = raw if isinstance(raw, dict) else {}
            info = classify_pattern(_item_pattern(item))
            citation = obs["citation"]
            turn = citation.get("turn")
            quote = obs["original"]
            signature = (
                session_id,
                turn,
                quote.casefold(),
                info["key"],
                category,
                obs["id"],
            )
            if obs["id"] in seen_ids:
                duplicates += 1
                continue
            # Repetir el mismo informe o reintentar una revisión con otro id no
            # suma una aparición nueva si la sesión, el turno y la cita coinciden.
            retry_signature = signature[:5]
            if retry_signature in seen_signatures:
                duplicates += 1
                continue
            seen_ids.add(obs["id"])
            seen_signatures.add(retry_signature)
            occurred_at = _occurred_at(review, session, turn, item)
            session_moment = _session_moment(session, review)
            turn_content = _citation_turn_content(obs, session)
            occurrence = {
                "id": obs["id"],
                "evidence_id": obs["id"],
                "observation_id": obs["id"],
                "review_id": review.get("id"),
                "session_id": review.get("session_id") or session_id,
                "session_title": session.get("title", ""),
                "session_date": _local_day(session_moment),
                "turn": turn,
                "turn_content": turn_content,
                "quote": quote,
                "original": quote,
                "said": quote,
                "corrected": obs.get("corrected"),
                "better": _text(item, "better", "alternative", "reformulation"),
                "why": _text(item, "why", "explanation", "reason"),
                "phrase": item.get("phrase") if isinstance(item.get("phrase"), str) else None,
                "category": category,
                "decision": decision,
                "observation_status": obs["status"],
                "pattern_key": info["key"],
                "pattern": info["pattern"],
                "pattern_label": info["label"],
                "pattern_known": info["known"],
                "family": info["family"],
                "family_label": info["family_label"],
                "occurred_at": occurred_at,
                "date": _local_day(occurred_at),
                "reviewed_at": _review_time(review),
                "citation": citation,
                "previous": citation.get("previous"),
            }
            if category == "error":
                errors.append(occurrence)
            else:
                suggestions.append(occurrence)

    session_rows = sorted(
        session_rows.values(),
        key=lambda row: (row.get("occurred_at") or 0, row.get("session_id") or ""),
        reverse=True,
    )
    return {
        "errors": errors,
        "suggestions": suggestions,
        "sessions": session_rows,
        "excluded": excluded,
        "duplicates_ignored": duplicates,
        "review_count": review_count,
    }


def _windows(session_rows, window, min_sample):
    requested = max(1, int(window or DEFAULT_WINDOW))
    threshold = max(1, int(min_sample or DEFAULT_MIN_SAMPLE))
    total = len(session_rows)
    if total >= 2:
        size = min(requested, total // 2)
        recent = session_rows[:size]
        previous = session_rows[size:size * 2]
    elif total == 1:
        size = 1
        recent = session_rows[:1]
        previous = []
    else:
        size = 0
        recent = []
        previous = []
    recent_ids = {row["session_id"] for row in recent}
    previous_ids = {row["session_id"] for row in previous}
    recent_reviews = sum(len(row.get("review_ids") or []) for row in recent)
    previous_reviews = sum(len(row.get("review_ids") or []) for row in previous)
    sufficient = len(recent) >= threshold and len(previous) >= threshold

    def describe(rows, count):
        dates = [row.get("date") for row in rows if row.get("date")]
        return {
            "sessions": len(rows),
            "reviews": count,
            "from": min(dates) if dates else None,
            "to": max(dates) if dates else None,
            "session_ids": [row["session_id"] for row in rows],
        }

    if sufficient:
        message = (
            "Ventanas equivalentes de %d sesiones: muestra reciente de %d y anterior de %d."
            % (size, len(recent), len(previous))
        )
    else:
        message = (
            "Falta evidencia: cada ventana necesita al menos %d sesiones con revisión; "
            "hay %d recientes y %d anteriores." % (threshold, len(recent), len(previous))
        )
    comparison = {
        "unit": WINDOW_UNIT,
        "requested_window": requested,
        "window_sessions": size,
        "min_sample": threshold,
        "sufficient": sufficient,
        "insufficient_evidence": not sufficient,
        "message": message,
        "recent": describe(recent, recent_reviews),
        "previous": describe(previous, previous_reviews),
        "sample_size": {
            "recent": len(recent),
            "previous": len(previous),
            "min": threshold,
            "unit": WINDOW_UNIT,
        },
        "total_sessions": total,
    }
    return comparison, recent_ids, previous_ids


def _group_occurrences(occurrences, comparison, recent_ids, previous_ids):
    groups = OrderedDict()
    for occurrence in occurrences:
        key = occurrence["pattern_key"]
        if key not in groups:
            groups[key] = {
                "key": key,
                "pattern": occurrence["pattern"],
                "label": occurrence["pattern_label"] or occurrence["pattern"] or "Sin patrón",
                "family": occurrence["family"],
                "family_label": occurrence["family_label"],
                "known": occurrence["pattern_known"],
                "items": [],
            }
        groups[key]["items"].append(occurrence)

    result = []
    sufficient = comparison["sufficient"]
    for group in groups.values():
        items = sorted(
            group["items"],
            key=lambda row: (
                row.get("occurred_at") or 0,
                row.get("session_id") or "",
                row.get("turn") if isinstance(row.get("turn"), int) else -1,
                row.get("evidence_id") or "",
            ),
            reverse=True,
        )
        session_keys = {row.get("session_id") or row.get("review_id") for row in items}
        days = {row.get("date") for row in items if row.get("date")}
        recent_items = [row for row in items if row.get("session_id") in recent_ids]
        previous_items = [row for row in items if row.get("session_id") in previous_ids]
        recent_sessions = {
            row.get("session_id") or row.get("review_id") for row in recent_items
        }
        previous_sessions = {
            row.get("session_id") or row.get("review_id") for row in previous_items
        }
        if not sufficient:
            status = "insufficient_evidence"
            trend = "unknown"
            status_label = "Falta evidencia"
        elif recent_items and previous_items:
            status = "recurring"
            trend = ("more" if len(recent_items) > len(previous_items)
                     else "fewer" if len(recent_items) < len(previous_items)
                     else "stable")
            status_label = "Se repite"
        elif previous_items and not recent_items:
            status = "fading"
            trend = "disappeared"
            status_label = "Ha dejado de aparecer"
        elif recent_items and not previous_items:
            status = "new"
            trend = "new"
            status_label = "Aparece ahora"
        else:
            status = "absent"
            trend = "absent"
            status_label = "Sin apariciones recientes"

        by_session = OrderedDict()
        for occurrence in items:
            session_id = occurrence.get("session_id") or occurrence.get("review_id")
            if session_id not in by_session:
                by_session[session_id] = {
                    "session_id": occurrence.get("session_id"),
                    "session_title": occurrence.get("session_title", ""),
                    "date": occurrence.get("session_date") or occurrence.get("date"),
                    "occurred_at": occurrence.get("occurred_at") or 0,
                    "items": [],
                }
            by_session[session_id]["items"].append(occurrence)
        session_blocks = []
        for block in sorted(
            by_session.values(),
            key=lambda row: (row.get("occurred_at") or 0, row.get("session_id") or ""),
            reverse=True,
        ):
            block_items = block["items"]
            block["occurrences"] = len(block_items)
            block["evidence_ids"] = [row["evidence_id"] for row in block_items]
            session_blocks.append(block)

        result.append({
            **group,
            "occurrences": len(items),
            "count": len(items),
            "sessions": len(session_keys),
            "session_count": len(session_keys),
            "days": len(days),
            "day_count": len(days),
            "is_recurring": len(session_keys) >= 2,
            "repeated": len(session_keys) >= 2,
            "status": status,
            "trend": trend,
            "status_label": status_label,
            "insufficient_evidence": not sufficient,
            "message": comparison["message"],
            "recent_occurrences": len(recent_items),
            "previous_occurrences": len(previous_items),
            "recent_sessions": len(recent_sessions),
            "previous_sessions": len(previous_sessions),
            "sample_size": {
                "recent": len(recent_sessions),
                "previous": len(previous_sessions),
                "min": comparison["min_sample"],
                "unit": WINDOW_UNIT,
            },
            "examples": items[:3],
            "by_session": session_blocks,
            "evidence_ids": [row["evidence_id"] for row in items],
            "items": items,
        })
    result.sort(key=lambda group: (
        -group["occurrences"],
        -group["sessions"],
        group["key"],
    ))
    return result


def build(reviews, sessions, *, window=DEFAULT_WINDOW, min_sample=DEFAULT_MIN_SAMPLE,
          family=None, pattern=None, status=None) -> dict:
    """Construye la consulta completa de errores recurrentes y sugerencias."""
    collected = collect_occurrences(reviews, sessions)
    comparison, recent_ids, previous_ids = _windows(
        collected["sessions"], window, min_sample
    )
    error_groups = _group_occurrences(
        collected["errors"], comparison, recent_ids, previous_ids
    )
    suggestion_groups = _group_occurrences(
        collected["suggestions"], comparison, recent_ids, previous_ids
    )

    requested_family = family.strip().casefold() if isinstance(family, str) and family.strip() else None
    if requested_family in ("all", "todas", "todos"):
        requested_family = None
    known_families = {key for key, _label, _detail in FAMILIES}
    if requested_family is not None and requested_family not in known_families:
        raise ValueError("familia desconocida: %s" % family)

    requested_pattern = pattern.strip().casefold() if isinstance(pattern, str) and pattern.strip() else None
    requested_status = status.strip().casefold() if isinstance(status, str) and status.strip() else None
    if requested_status in ("all", "todas", "todos"):
        requested_status = None

    def matches(group):
        if requested_family is not None and group["family"] != requested_family:
            return False
        if requested_pattern is not None:
            candidates = {
                group["key"].casefold(),
                str(group["pattern"] or "").casefold(),
                str(group["label"] or "").casefold(),
            }
            if requested_pattern not in candidates:
                return False
        if requested_status is not None and group["status"] != requested_status:
            return False
        return True

    error_groups = [group for group in error_groups if matches(group)]
    suggestion_groups = [group for group in suggestion_groups if matches(group)]

    family_rows = []
    by_family = {}
    for key, label, detail in FAMILIES:
        groups = [group for group in error_groups if group["family"] == key]
        occurrences = sum(group["occurrences"] for group in groups)
        family_rows.append({
            "key": key,
            "label": label,
            "detail": detail,
            "patterns": [group["key"] for group in groups],
            "occurrences": occurrences,
            "groups": len(groups),
        })
        by_family[key] = [group["key"] for group in groups]

    total_errors = sum(group["occurrences"] for group in error_groups)
    total_suggestions = sum(group["occurrences"] for group in suggestion_groups)
    error_sessions = {
        row.get("session_id") or row.get("review_id")
        for group in error_groups for row in group["items"]
    }
    error_days = {
        row.get("date") for group in error_groups for row in group["items"] if row.get("date")
    }
    totals = {
        "errors": total_errors,
        "occurrences": total_errors,
        "suggestions": total_suggestions,
        "sessions": len(collected["sessions"]),
        "error_sessions": len(error_sessions),
        "days": len(error_days),
        "groups": len(error_groups),
        "suggestion_groups": len(suggestion_groups),
    }
    return {
        "errors": error_groups,
        "suggestions": suggestion_groups,
        "groups": error_groups,
        "patterns": error_groups,
        "families": family_rows,
        "by_family": by_family,
        "totals": totals,
        "counts": totals,
        "excluded": collected["excluded"],
        "duplicates_ignored": collected["duplicates_ignored"],
        "review_count": collected["review_count"],
        "comparison": comparison,
        "window": comparison,
        "sample_size": comparison["sample_size"],
        "insufficient_evidence": comparison["insufficient_evidence"],
        "evidence_gap": comparison["insufficient_evidence"],
        "message": comparison["message"],
        "unit": WINDOW_UNIT,
        "filters": {
            "family": requested_family,
            "pattern": requested_pattern,
            "status": requested_status,
        },
    }
