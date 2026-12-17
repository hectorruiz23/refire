"""Evidencias trazables de recuperación de expresiones (RF-24).

Cada evidencia enlaza una tarjeta de Mi inglés con una fecha, una sesión, un turno,
el tipo de tarea, la pista máxima y su origen. Separa reconocimiento declarado,
uso asistido, recuperación solicitada y uso espontáneo observado. El emparejamiento
trabaja por palabras completas (nunca por subcadena) y solo mira turnos del alumno.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from . import text

KINDS = ("recognition", "assisted", "recall", "spontaneous")
STATUSES = ("confirmed", "pending", "dismissed")

_KIND_ALIASES = {
    "recognition": "recognition",
    "recognized": "recognition",
    "declared": "recognition",
    "declaracion": "recognition",
    "reconocimiento": "recognition",
    "reconocimiento_declarado": "recognition",
    "reconocimiento declarado": "recognition",
    "reconocimiento_declarado": "recognition",
    "reconocimiento declarado": "recognition",
    "assisted": "assisted",
    "assistance": "assisted",
    "help": "assisted",
    "helped": "assisted",
    "ayuda": "assisted",
    "uso_asistido": "assisted",
    "asistido": "assisted",
    "recall": "recall",
    "retrieval": "recall",
    "requested": "recall",
    "recuperacion": "recall",
    "recuperacion_solicitada": "recall",
    "recuperación_solicitada": "recall",
    "recuperación": "recall",
    "solicitada": "recall",
    "spontaneous": "spontaneous",
    "spontaneous_use": "spontaneous",
    "observed": "spontaneous",
    "espontaneo": "spontaneous",
    "uso_espontaneo": "spontaneous",
    "uso_espontaneo_observado": "spontaneous",
    "uso_espontáneo": "spontaneous",
    "uso_espontáneo_observado": "spontaneous",
    "espontáneo": "spontaneous",
}

_STATUS_ALIASES = {
    "confirmed": "confirmed",
    "confirm": "confirmed",
    "confirmada": "confirmed",
    "confirmado": "confirmed",
    "ok": "confirmed",
    "valid": "confirmed",
    "pending": "pending",
    "por_confirmar": "pending",
    "needs_confirmation": "pending",
    "doubtful": "pending",
    "dudosa": "pending",
    "dudoso": "pending",
    "unconfirmed": "pending",
    "dismissed": "dismissed",
    "discarded": "dismissed",
    "rejected": "dismissed",
    "descartada": "dismissed",
    "descartado": "dismissed",
}

_CLUE_ALIASES = {
    "none": 0,
    "no": 0,
    "sin_pista": 0,
    "ninguna": 0,
    "cue": 1,
    "context": 1,
    "contexto": 1,
    "pista": 1,
    "help": 2,
    "ayuda": 2,
    "hint": 2,
    "pista_media": 2,
    "answer": 3,
    "respuesta": 3,
    "max": 3,
    "maxima": 3,
    "pista_maxima": 3,
}
_CLUE_ALIASES["máxima"] = 3
_CLUE_ALIASES["pista_máxima"] = 3


def normalize_kind(value) -> str | None:
    if not isinstance(value, str):
        return None
    key = value.strip().casefold().replace("-", "_").replace(" ", "_")
    return _KIND_ALIASES.get(key)


def normalize_status(value, default="confirmed") -> str | None:
    if value is None:
        return default
    if not isinstance(value, str):
        return None
    key = value.strip().casefold().replace("-", "_").replace(" ", "_")
    return _STATUS_ALIASES.get(key)


def normalize_clue(value) -> int | None:
    """Normaliza la pista máxima a un entero no negativo (0 = sin pista)."""
    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            return None
        number = int(value)
        return number if 0 <= number <= 9 else None
    if isinstance(value, str):
        stripped = value.strip().casefold().replace("-", "_").replace(" ", "_")
        if stripped.isdigit():
            return int(stripped) if 0 <= int(stripped) <= 9 else None
        if stripped in _CLUE_ALIASES:
            return _CLUE_ALIASES[stripped]
    return None


def parse_time(value, default=None):
    """Convierte una fecha (ms, ISO o texto numérico) a milisegundos enteros."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError("La fecha debe ser un entero en milisegundos o una fecha ISO.")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("La fecha debe ser un entero en milisegundos o una fecha ISO.")
        number = int(value)
        if number < 0:
            raise ValueError("La fecha no puede ser negativa.")
        return number
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            number = int(stripped)
            if number < 0:
                raise ValueError("La fecha no puede ser negativa.")
            return number
        candidate = stripped.replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(candidate)
        except ValueError as exc:
            raise ValueError("La fecha debe ser un entero en milisegundos o una fecha ISO.") from exc
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return int(moment.timestamp() * 1000)
    raise ValueError("La fecha debe ser un entero en milisegundos o una fecha ISO.")


def contains_phrase(phrase, content) -> bool:
    """True solo si la frase aparece como palabras completas, no como subcadena.

    ``run`` no coincide con ``running`` ni con ``overrun``; ``I'll`` coincide con
    ``I will`` gracias a la normalización de contracciones.
    """
    if not isinstance(phrase, str) or not isinstance(content, str):
        return False
    needle = text.tokens(phrase)
    if not needle:
        return False
    return text.contains(phrase, content)


def phrase_key(value) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(text.tokens(value))


def find_card(cards, phrase_or_id):
    """Busca una tarjeta por id o por expresión normalizada."""
    if not isinstance(phrase_or_id, str) or not phrase_or_id.strip():
        return None
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        if card.get("id") == phrase_or_id:
            return card
    key = phrase_key(phrase_or_id)
    if not key:
        return None
    for card in cards or []:
        if isinstance(card, dict) and phrase_key(card.get("phrase", "")) == key:
            return card
    return None


def evidence_id(*parts) -> str:
    """Id determinista de 32 hex para deduplicar evidencias derivadas."""
    raw = "evidence:" + ":".join("" if part is None else str(part) for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _session_turns(session):
    turns = session.get("turns")
    if isinstance(turns, list) and turns:
        result = []
        for index, raw in enumerate(turns):
            if isinstance(raw, dict):
                author = raw.get("author")
                if author not in ("assistant", "user"):
                    author = "assistant" if index % 2 == 0 else "user"
                content = raw.get("content", raw.get("text", ""))
                if not isinstance(content, str):
                    content = str(content)
                result.append({
                    "position": raw.get("position", index),
                    "author": author,
                    "content": content,
                    "created_at": raw.get("created_at"),
                    "clue": raw.get("clue", raw.get("max_clue", raw.get("clue_level"))),
                })
        return result
    lines = session.get("lines")
    if isinstance(lines, list):
        return [
            {
                "position": index,
                "author": "assistant" if index % 2 == 0 else "user",
                "content": line if isinstance(line, str) else str(line),
                "created_at": None,
                "clue": None,
            }
            for index, line in enumerate(lines)
        ]
    return []


def _clue_map(session, turns):
    source = None
    for key in ("clues", "turn_clues", "clue_levels", "max_clues"):
        if key in session:
            source = session.get(key)
            if source is not None:
                break
    mapping = {}
    if isinstance(source, dict):
        for raw_key, raw_value in source.items():
            try:
                index = int(str(raw_key).strip())
            except (TypeError, ValueError):
                continue
            level = normalize_clue(raw_value)
            if index >= 0 and level is not None:
                mapping[index] = level
    elif isinstance(source, list):
        for index, raw_value in enumerate(source):
            level = normalize_clue(raw_value)
            if level is not None:
                mapping[index] = level
    for index, turn in enumerate(turns):
        from_turn = normalize_clue(turn.get("clue"))
        if from_turn is not None:
            mapping[index] = max(mapping.get(index, 0), from_turn)
    return mapping


def _alternatives(card, extra=None):
    values = []
    sources = []
    if isinstance(card, dict):
        for key in ("alternatives", "synonyms", "valid_alternatives"):
            sources.append(card.get(key))
    sources.append(extra)
    for source in sources:
        if isinstance(source, str):
            source = [part.strip() for part in source.split(",")]
        if isinstance(source, list):
            for item in source:
                if isinstance(item, str) and item.strip():
                    values.append(item.strip())
    return values


def _matches_alternative(alternatives, content):
    for alternative in alternatives:
        if contains_phrase(alternative, content):
            return alternative
    return None


def _base_record(card, *, key_id, kind, occurred_at, session, turn, task_type,
                 max_clue, origin, status, quote="", note="", outcome=None,
                 matched_text=None, used_expression=True):
    card_id = card.get("id") if isinstance(card, dict) else None
    phrase = card.get("phrase", "") if isinstance(card, dict) else ""
    record = {
        "id": key_id,
        "card_id": card_id,
        "phrase": phrase,
        "kind": kind,
        "occurred_at": int(occurred_at or 0),
        "session_id": session.get("id") if isinstance(session, dict) else None,
        "turn": turn,
        "task_type": task_type or "",
        "max_clue": int(max_clue or 0),
        "origin": origin or "manual",
        "status": status,
        "quote": quote or "",
        "note": note or "",
        "outcome": outcome,
        "matched_text": matched_text,
        "used_expression": bool(used_expression),
    }
    return record


def derive_session_evidence(session, cards, metadata=None) -> list[dict]:
    """Deriva evidencias de una sesión cerrada sin escribir en SQLite.

    ``metadata`` permite pasar datos que el cliente envía al cerrar (por ejemplo
    ``remembered`` y una lista de alternativas válidas para el objetivo).
    """
    if not isinstance(session, dict) or not session.get("id"):
        return []
    meta = metadata if isinstance(metadata, dict) else {}
    merged = dict(session)
    for key in ("remembered", "outcome", "alternatives", "task_type", "clues"):
        if key not in merged and key in meta:
            merged[key] = meta[key]
    turns = _session_turns(merged)
    clues = _clue_map(merged, turns)
    task_type = merged.get("task_type") or merged.get("kind") or ""
    if not isinstance(task_type, str):
        task_type = str(task_type)
    session_id = merged["id"]
    cards = [card for card in (cards or []) if isinstance(card, dict) and card.get("id")]
    by_id = {}
    for card in cards:
        by_id.setdefault(card["id"], card)
    cards = list(by_id.values())
    results = []

    target = merged.get("target") if isinstance(merged.get("target"), str) else ""
    target_card = find_card(cards, target) if target.strip() else None
    user_indices = [index for index, turn in enumerate(turns) if turn["author"] == "user"]
    session_moment = merged.get("created_at") or merged.get("updated_at") or 0

    if target_card is not None:
        recall_id = evidence_id("recall", target_card["id"], session_id)
        results.append(_base_record(
            target_card,
            key_id=recall_id,
            kind="recall",
            occurred_at=session_moment,
            session=merged,
            turn=None,
            task_type=task_type,
            max_clue=0,
            origin="session_target",
            status="confirmed",
            quote=target,
            outcome="requested",
        ))

    # Uso observado en los turnos del alumno: solo palabras completas y nunca
    # el turno del interlocutor. La pista se evalúa aislada por turno.
    for index in user_indices:
        turn = turns[index]
        content = turn["content"]
        clue = clues.get(index, 0)
        previous_assistant = None
        for back in range(index - 1, -1, -1):
            if turns[back]["author"] == "assistant":
                previous_assistant = turns[back]["content"]
                break
        moment = turn.get("created_at") or merged.get("updated_at") or session_moment
        for card in cards:
            if not contains_phrase(card.get("phrase", ""), content):
                continue
            if clue > 0:
                kind = "assisted"
                status = "confirmed"
                origin = "clue"
                max_clue = clue
            elif previous_assistant and contains_phrase(card.get("phrase", ""), previous_assistant):
                # Repetición del interlocutor: no es espontánea; queda por confirmar.
                kind = "spontaneous"
                status = "pending"
                origin = "interlocutor"
                max_clue = 0
            else:
                kind = "spontaneous"
                status = "confirmed"
                origin = "observed"
                max_clue = 0
            key_id = evidence_id("use", card["id"], session_id, index)
            results.append(_base_record(
                card,
                key_id=key_id,
                kind=kind,
                occurred_at=moment,
                session=merged,
                turn=index,
                task_type=task_type,
                max_clue=max_clue,
                origin=origin,
                status=status,
                quote=content,
                outcome="use",
            ))

    if target_card is not None:
        extra_alternatives = []
        for key in ("alternatives", "synonyms", "valid_alternatives"):
            for source in (meta.get(key), merged.get(key)):
                if isinstance(source, str):
                    source = [part.strip() for part in source.split(",")]
                if isinstance(source, list):
                    extra_alternatives.extend(source)
        alternatives = _alternatives(target_card, extra_alternatives)
        alt_match = None
        alt_turn = None
        alt_quote = ""
        for index in user_indices:
            hit = _matches_alternative(alternatives, turns[index]["content"])
            if hit:
                alt_match = hit
                alt_turn = index
                alt_quote = turns[index]["content"]
                break
        target_used = [
            index for index in user_indices
            if contains_phrase(target_card.get("phrase", ""), turns[index]["content"])
        ]
        remembered = meta.get("remembered", merged.get("remembered"))
        if not isinstance(remembered, bool):
            outcome_raw = meta.get("outcome", merged.get("outcome"))
            if isinstance(outcome_raw, str):
                outcome_key = outcome_raw.strip().casefold()
                if outcome_key in ("remembered", "recognized", "yes", "si", "sí", "logrado", "achieved"):
                    remembered = True
                elif outcome_key in ("review", "not_remembered", "needs_review", "no", "repasar"):
                    remembered = False
        last_user_turn = user_indices[-1] if user_indices else None
        recognition_moment = session_moment
        if last_user_turn is not None and turns[last_user_turn].get("created_at"):
            recognition_moment = turns[last_user_turn]["created_at"]
        if alt_match and not target_used:
            recognition_id = evidence_id("recognition", target_card["id"], session_id, "valid_alternative")
            results.append(_base_record(
                target_card,
                key_id=recognition_id,
                kind="recognition",
                occurred_at=recognition_moment,
                session=merged,
                turn=alt_turn,
                task_type=task_type,
                max_clue=clues.get(alt_turn, 0) if alt_turn is not None else 0,
                origin="valid_alternative",
                status="confirmed",
                quote=alt_quote,
                outcome="achieved",
                matched_text=alt_match,
                used_expression=False,
            ))
        elif remembered is True:
            recognition_id = evidence_id("recognition", target_card["id"], session_id, "declared")
            results.append(_base_record(
                target_card,
                key_id=recognition_id,
                kind="recognition",
                occurred_at=recognition_moment,
                session=merged,
                turn=last_user_turn,
                task_type=task_type,
                max_clue=clues.get(last_user_turn, 0) if last_user_turn is not None else 0,
                origin="declared",
                status="confirmed",
                quote=turns[last_user_turn]["content"] if last_user_turn is not None else "",
                outcome="recognized",
                used_expression=bool(target_used),
            ))
        elif remembered is False and not alt_match:
            recognition_id = evidence_id("recognition", target_card["id"], session_id, "declared")
            results.append(_base_record(
                target_card,
                key_id=recognition_id,
                kind="recognition",
                occurred_at=recognition_moment,
                session=merged,
                turn=last_user_turn,
                task_type=task_type,
                max_clue=clues.get(last_user_turn, 0) if last_user_turn is not None else 0,
                origin="declared",
                status="confirmed",
                quote=turns[last_user_turn]["content"] if last_user_turn is not None else "",
                outcome="not_recognized",
                used_expression=bool(target_used),
            ))
    return results


def summarize(records) -> dict:
    """Resumen editable por tarjeta: recuentos y pendientes, aparte de due/legacy."""
    counts = {kind: 0 for kind in KINDS}
    pending = 0
    dismissed = 0
    confirmed_records = []
    pending_records = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        status = record.get("status")
        if status == "pending":
            pending += 1
            pending_records.append(record)
        elif status == "dismissed":
            dismissed += 1
        elif status == "confirmed":
            kind = record.get("kind")
            if kind in counts:
                counts[kind] += 1
                confirmed_records.append(record)
    last = max(confirmed_records, key=lambda item: (
        item.get("occurred_at") or 0, item.get("created_at") or 0, item.get("id") or ""
    )) if confirmed_records else None
    return {
        "counts": counts,
        "by_kind": dict(counts),
        "total": len(confirmed_records),
        "confirmed": len(confirmed_records),
        "pending": pending,
        "dismissed": dismissed,
        "last_at": last.get("occurred_at") if last else None,
        "last_kind": last.get("kind") if last else None,
    }
