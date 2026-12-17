"""Observaciones de las revisiones: identidad estable, citas y evidencia (RF-23).

Cada elemento de ``review['items']`` es una observación del modelo. Este módulo
calcula su id estable, resuelve la cita contra el diálogo actual, aplica las
decisiones del alumno y decide qué observaciones pueden alimentar métricas.
Los campos derivados (``citation``, ``valid``, ``included``...) no se guardan en
SQLite: solo se persisten ``id``, ``decision``, ``corrected``, ``decided_at`` y
``edited_at`` dentro del propio item de la revisión.
"""
from __future__ import annotations

import hashlib

DECISIONS = ("open", "accepted", "discarded", "asr_error")
ACTION_DECISIONS = {
    "accept": "accepted",
    "discard": "discarded",
    "undo": "open",
    "recognition_error": "asr_error",
}

_ACTION_ALIASES = {
    "accept": "accept",
    "accepted": "accept",
    "accept_observation": "accept",
    "discard": "discard",
    "discarded": "discard",
    "dismiss": "discard",
    "dismissed": "discard",
    "undo": "undo",
    "restore": "undo",
    "reopen": "undo",
    "open": "undo",
    "recognition_error": "recognition_error",
    "recognition_failure": "recognition_error",
    "asr_error": "recognition_error",
    "asr_failure": "recognition_error",
    "transcription_error": "recognition_error",
    "mark_recognition_error": "recognition_error",
    "correct": "correct",
    "correction": "correct",
    "correct_transcript": "correct",
    "edit": "correct",
}

_CATEGORY_ALIASES = {
    "error": "error",
    "mistake": "error",
    "correction": "error",
    "grammar": "error",
    "confirmed_error": "error",
    "optional": "optional",
    "improvement": "optional",
    "optional_improvement": "optional",
    "style": "optional",
    "style_alternative": "optional",
    "alternative": "optional",
    "suggestion": "optional",
    "transcription": "transcription",
    "transcription_doubt": "transcription",
    "uncertain_transcription": "transcription",
    "possible_transcription_error": "transcription",
    "transcription_issue": "transcription",
    "asr": "transcription",
    "asr_doubt": "transcription",
    "transcripcion": "transcription",
    "transcripcion_dudosa": "transcription",
}

# Campos calculados que nunca deben volver a SQLite.
_DERIVED_KEYS = (
    "original", "citation", "status", "valid", "current", "included",
    "needs_review", "previous",
)


def observation_id(review_id, index) -> str:
    """Id estable de 32 hex para la observación ``index`` de una revisión."""
    raw = "observation:%s:%s" % (review_id, index)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def original_text(item) -> str:
    if not isinstance(item, dict):
        return ""
    for key in ("quote", "said", "literal", "fragment"):
        value = item.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _text_list(value):
    if not isinstance(value, list):
        return []
    return [line if isinstance(line, str) else str(line) for line in value]


def _turn_number(raw):
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.isdigit():
            return int(stripped)
        lowered = stripped.casefold()
        for prefix in ("turn-", "turn_", "t"):
            if lowered.startswith(prefix) and lowered[len(prefix):].isdigit():
                return int(lowered[len(prefix):])
    return None


def _raw_turn(item):
    for key in ("turn", "turn_id", "turnId", "position"):
        if key in item:
            value = item.get(key)
            if value is not None:
                return value
    return None


def citation_for(review, item) -> dict:
    """Resuelve la cita del item contra el diálogo actual de la revisión."""
    dialogue = _text_list(review.get("dialogue"))
    quote = original_text(item)
    raw_turn = _raw_turn(item)
    explicit = raw_turn is not None and not isinstance(raw_turn, bool)
    result = {
        "turn": None,
        "turn_id": raw_turn,
        "legacy": not explicit,
        "resolved": False,
        "ambiguous": False,
        "valid": False,
        "reason": None,
        "previous": None,
        "content": None,
        "candidates": [],
    }
    if explicit:
        position = _turn_number(raw_turn)
        if position is None or not 0 <= position < len(dialogue):
            result["reason"] = "turn_missing"
            return result
        content = dialogue[position]
        result["turn"] = position
        result["content"] = content
        result["previous"] = dialogue[position - 1] if position > 0 else None
        if position % 2 == 0:
            result["reason"] = "assistant_turn"
            return result
        if not quote or quote not in content:
            result["reason"] = "quote_missing"
            return result
        result["resolved"] = True
        result["valid"] = True
        return result

    # Revisiones antiguas sin id de turno: se busca la cita en los turnos del
    # alumno. Una sola coincidencia es atribuible; varias son ambiguas.
    if not quote:
        result["reason"] = "quote_missing"
        return result
    matches = [
        index for index in range(1, len(dialogue), 2)
        if quote in dialogue[index]
    ]
    if len(matches) == 1:
        position = matches[0]
        result["turn"] = position
        result["content"] = dialogue[position]
        result["previous"] = dialogue[position - 1] if position > 0 else None
        result["resolved"] = True
        result["valid"] = True
        return result
    if len(matches) > 1:
        result["ambiguous"] = True
        result["reason"] = "ambiguous"
        result["candidates"] = [
            {
                "turn": position,
                "content": dialogue[position],
                "previous": dialogue[position - 1] if position > 0 else None,
            }
            for position in matches
        ]
        return result
    result["reason"] = "quote_not_found"
    return result


def normalize_action(value):
    if not isinstance(value, str):
        return None
    key = value.strip().casefold().replace("-", "_").replace(" ", "_")
    return _ACTION_ALIASES.get(key)


def decorate_item(review, item, index) -> dict:
    """Devuelve el item con id estable, decisión y cita calculada."""
    raw = item if isinstance(item, dict) else {}
    stored_id = raw.get("id")
    obs_id = (stored_id.strip() if isinstance(stored_id, str) and stored_id.strip()
              else observation_id(review.get("id"), index))
    quote = original_text(raw)
    corrected = raw.get("corrected")
    if not isinstance(corrected, str) or not corrected:
        corrected = None
    decision = raw.get("decision") if raw.get("decision") in DECISIONS else "open"
    edited_at = raw.get("edited_at")
    if isinstance(edited_at, bool) or not isinstance(edited_at, int):
        edited_at = None
    decided_at = raw.get("decided_at")
    if isinstance(decided_at, bool) or not isinstance(decided_at, int):
        decided_at = None
    needs_review = bool(
        edited_at is not None and (decided_at is None or edited_at > decided_at)
    )
    citation = citation_for(review, raw)
    if citation["ambiguous"]:
        status = "ambiguous"
        valid = False
    elif not citation["valid"]:
        status = "invalid"
        valid = False
    elif needs_review:
        status = "needs_review"
        valid = False
    else:
        status = "valid"
        valid = True
    included = valid and decision in ("open", "accepted")
    decorated = dict(raw)
    decorated.update({
        "id": obs_id,
        "original": quote,
        "corrected": corrected,
        "decision": decision,
        "needs_review": needs_review,
        "status": status,
        "valid": valid,
        "current": valid,
        "included": included,
        "citation": citation,
        "previous": citation.get("previous"),
    })
    return decorated


def decorate_review(review) -> list[dict]:
    items = review.get("items") if isinstance(review, dict) else None
    if not isinstance(items, list):
        return []
    return [
        decorate_item(review, item, index)
        for index, item in enumerate(items)
    ]


def apply_action(raw_item, action, corrected=None, now=None) -> dict:
    """Aplica una acción a un item crudo. No toca la cita original."""
    item = dict(raw_item) if isinstance(raw_item, dict) else {}
    if action == "correct":
        item["corrected"] = corrected
        item["edited_at"] = now
        item["decision"] = "open"
        item.pop("decided_at", None)
        return item
    target = ACTION_DECISIONS.get(action)
    if target is None:
        raise ValueError("acción de observación desconocida")
    item["decision"] = target
    item["decided_at"] = now
    return item


def stored_item(item) -> dict:
    """Quita campos calculados antes de persistir un item."""
    if not isinstance(item, dict):
        return item
    clean = dict(item)
    for key in _DERIVED_KEYS:
        clean.pop(key, None)
    return clean


def _category(value) -> str:
    if not isinstance(value, str):
        return "other"
    key = value.strip().casefold().replace("-", "_").replace(" ", "_")
    return _CATEGORY_ALIASES.get(key, "other")


def category_of(item) -> str:
    """Categoría normalizada de una observación (``error|optional|transcription|other``)."""
    if isinstance(item, dict):
        value = item.get("category") or item.get("type") or item.get("kind")
    else:
        value = item
    return _category(value)


def evidence(reviews) -> dict:
    """Consulta de evidencias: solo observaciones válidas y vigentes."""
    included = []
    excluded = {
        "discarded": 0,
        "recognition_error": 0,
        "ambiguous": 0,
        "invalid": 0,
        "needs_review": 0,
    }
    for review in reviews:
        if not isinstance(review, dict):
            continue
        if review.get("status") not in (None, "done"):
            continue
        for index, item in enumerate(review.get("items") or []):
            obs = decorate_item(review, item, index)
            decision = obs["decision"]
            if decision == "discarded":
                excluded["discarded"] += 1
                continue
            if decision == "asr_error":
                excluded["recognition_error"] += 1
                continue
            if obs["status"] in excluded:
                excluded[obs["status"]] += 1
                continue
            if not obs["included"]:
                excluded["invalid"] += 1
                continue
            pattern = obs.get("pattern")
            if not isinstance(pattern, str):
                pattern = None
            included.append({
                "id": obs["id"],
                "evidence_id": obs["id"],
                "review_id": review.get("id"),
                "session_id": review.get("session_id"),
                "category": obs.get("category") or obs.get("type") or obs.get("kind") or "",
                "pattern": pattern,
                "original": obs["original"],
                "quote": obs["original"],
                "corrected": obs["corrected"],
                "better": obs.get("better") or obs.get("alternative") or "",
                "why": obs.get("why") or obs.get("explanation") or "",
                "phrase": obs.get("phrase"),
                "decision": decision,
                "turn": obs["citation"].get("turn"),
                "citation": obs["citation"],
            })
    by_category = {
        "error": 0,
        "optional": 0,
        "transcription": 0,
        "other": 0,
    }
    phrases = []
    seen = set()
    for obs in included:
        by_category[_category(obs["category"])] += 1
        phrase = obs.get("phrase")
        if isinstance(phrase, str) and phrase.strip():
            normalized = phrase.strip().casefold()
            if normalized not in seen:
                seen.add(normalized)
                phrases.append(phrase.strip())
    return {
        "observations": included,
        "profile": {
            "total": len(included),
            "by_category": by_category,
            "phrases": phrases,
        },
        "excluded": excluded,
    }
