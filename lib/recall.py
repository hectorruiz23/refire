"""Recuperación de vocabulario con pistas graduadas (RF-29).

La situación se presenta sin la expresión objetivo; las pistas avanzan por
significado, primera palabra (si la expresión tiene más de una palabra) y la
solución completa con un ejemplo. El resultado separa comunicación eficaz y
recuperación literal y reutiliza el calendario de Mi inglés: 1, 3, 7, 14 y 30
días al acertar y 10 minutos al fallar. No modifica el calendario clásico de
``lib/srs.py``.
"""
from __future__ import annotations

import re

from . import evidence, text

DAY_MS = 86_400_000
FAILED_DELAY_MS = 10 * 60 * 1000
INTERVAL_DAYS = (1, 3, 7, 14, 30)
MAX_CLUE = 3

HINT_MEANING = 1
HINT_FIRST_WORD = 2
HINT_SOLUTION = 3

_HINT_LABELS = {
    HINT_MEANING: ("meaning", "Pista de significado"),
    HINT_FIRST_WORD: ("first_word", "Primera palabra"),
    HINT_SOLUTION: ("solution", "Solución completa con ejemplo"),
}

# Respuestas que no intentan comunicar la idea; no cuentan como formulación.
_GIVE_UP = {
    "i do not know", "i dont know", "i have no idea", "no idea", "idk",
    "no se", "no lo se", "ni idea", "pass", "skip",
}


def now_ms() -> int:
    return int(__import__("time").time() * 1000)


def is_single_word(phrase) -> bool:
    """True si la expresión es una sola palabra (también con guion o apóstrofo)."""
    if not isinstance(phrase, str):
        return False
    words = re.findall(r"[A-Za-zÀ-ÿ0-9]+(?:[-'][A-Za-zÀ-ÿ0-9]+)*", phrase.strip())
    return len(words) == 1


def _redact_phrase(situation: str, candidate: str) -> str:
    """Sustituye una expresión completa por un hueco, respetando palabras enteras."""
    tokens = re.findall(r"[A-Za-z0-9']+", candidate or "")
    if not tokens:
        return situation
    pattern = r"(?i)(?<![A-Za-z0-9])" + r"[\W_]+".join(
        re.escape(token) for token in tokens
    ) + r"(?![A-Za-z0-9])"
    return re.sub(pattern, "…", situation)


def safe_situation(card) -> str:
    """Situación visible sin la expresión objetivo ni sus alternativas."""
    cue = card.get("cue") if isinstance(card, dict) else ""
    situation = cue.strip() if isinstance(cue, str) else ""
    if not situation:
        return "Piensa en una situación cotidiana en la que quieras usar una expresión en inglés."
    for candidate in [card.get("phrase", "")] + list(card.get("alternatives") or []):
        if isinstance(candidate, str) and candidate.strip():
            if evidence.contains_phrase(candidate, situation):
                situation = _redact_phrase(situation, candidate)
    situation = re.sub(r"\s+", " ", situation).strip()
    if not situation or situation in ("…", "… ."):
        return "Piensa en una situación cotidiana en la que quieras usar una expresión en inglés."
    return situation


def _example_for(card) -> str:
    """Ejemplo breve y determinista cuando la tarjeta no trae uno propio."""
    custom = card.get("example") if isinstance(card, dict) else None
    if isinstance(custom, str) and custom.strip():
        return custom.strip()
    phrase = str(card.get("phrase") or "").strip()
    if is_single_word(phrase):
        return "Example: The word «%s» fits this situation." % phrase
    if not phrase:
        return ""
    return "Example: We need to %s before we make a decision." % phrase


def _hint_levels(card) -> list[int]:
    levels = [HINT_MEANING]
    if not is_single_word(card.get("phrase", "")):
        levels.append(HINT_FIRST_WORD)
    levels.append(HINT_SOLUTION)
    return levels


def hint_plan(card) -> list[dict]:
    """Metadatos de las pistas disponibles sin revelar su contenido."""
    return [
        {"level": level, "kind": _HINT_LABELS[level][0], "label": _HINT_LABELS[level][1]}
        for level in _hint_levels(card)
    ]


def reveal_hint(card, level: int) -> dict:
    """Devuelve la pista concreta del nivel pedido (o de la solución si se pide
    la primera palabra de una expresión de una sola palabra)."""
    level = int(level or 0)
    single = is_single_word(card.get("phrase", ""))
    if single and level == HINT_FIRST_WORD:
        level = HINT_SOLUTION
    level = max(HINT_MEANING, min(HINT_SOLUTION, level))
    kind, label = _HINT_LABELS[level]
    situation = safe_situation(card)
    if level == HINT_MEANING:
        return {
            "level": level,
            "kind": kind,
            "label": label,
            "text": "Piensa en la idea de esta situación: «%s». Busca una expresión en inglés que la transmita." % situation,
        }
    if level == HINT_FIRST_WORD:
        phrase = str(card.get("phrase") or "").strip()
        first = re.findall(r"[A-Za-zÀ-ÿ0-9']+", phrase)
        first_word = first[0] if first else phrase
        return {
            "level": level,
            "kind": kind,
            "label": label,
            "text": "La expresión empieza por «%s…»." % first_word,
            "first_word": first_word,
        }
    phrase = str(card.get("phrase") or "").strip()
    example = _example_for(card)
    return {
        "level": level,
        "kind": kind,
        "label": label,
        "text": "Solución: «%s». %s" % (phrase, example),
        "phrase": phrase,
        "solution": phrase,
        "example": example,
    }


def next_hint_level(card, current_level: int) -> int | None:
    current_level = max(0, int(current_level or 0))
    for level in _hint_levels(card):
        if level > current_level:
            return level
    return None


def normalize_level(card, level) -> int:
    """Nivel efectivo de pista: omite la primera palabra en expresiones de una palabra."""
    level = max(0, min(MAX_CLUE, int(level or 0)))
    if is_single_word(card.get("phrase", "")) and level == HINT_FIRST_WORD:
        return HINT_SOLUTION
    return level


def presentation(card, attempt=None, *, include_solution=False) -> dict:
    """Tarjeta de recuperación sin la expresión objetivo en la presentación inicial."""
    doc = {
        "card_id": card.get("id"),
        "situation": safe_situation(card),
        "single_word": is_single_word(card.get("phrase", "")),
        "hints": hint_plan(card),
        "hint_levels": _hint_levels(card),
        "attempt": attempt,
        "current_hint": None,
        "solution": None,
    }
    if isinstance(attempt, dict):
        level = normalize_level(card, attempt.get("max_clue", 0))
        if level > 0:
            doc["current_hint"] = reveal_hint(card, level)
        if include_solution or attempt.get("status") == "answered" or level >= HINT_SOLUTION:
            phrase = str(card.get("phrase") or "").strip()
            doc["solution"] = {"phrase": phrase, "example": _example_for(card)}
    return doc


def _plausible_communication(answer: str) -> bool:
    """Heurística local: una formulación en inglés de varias palabras se guarda
    como comunicación eficaz potencial; el alumno confirma o corrige con su
    autoevaluación. Nunca se usa para atribuir la expresión literal."""
    normalized = text.normalize(answer)
    if not normalized or normalized in _GIVE_UP:
        return False
    tokens = normalized.split()
    if len(tokens) < 2:
        return False
    return any(any(ch.isalpha() for ch in token) for token in tokens)


def evaluate_answer(card, answer, max_clue: int = 0, first_answer=None) -> dict:
    """Compara la respuesta con la expresión objetivo y sus alternativas."""
    raw = answer if isinstance(answer, str) else ""
    phrase = str(card.get("phrase") or "")
    literal = evidence.contains_phrase(phrase, raw)
    matched = None
    for alternative in card.get("alternatives") or []:
        if isinstance(alternative, str) and evidence.contains_phrase(alternative, raw):
            matched = alternative
            break
    communication = bool(literal or matched or _plausible_communication(raw))
    return {
        "answer": raw.strip(),
        "literal": bool(literal),
        "alternative": bool(matched),
        "communication": communication,
        "matched_text": matched,
        "max_clue": int(max_clue or 0),
        "first_answer": first_answer if isinstance(first_answer, str) else None,
    }


def normalize_self_assessment(value) -> dict | None:
    """Normaliza la autoevaluación a ``{communication, retrieval}`` con booleanos o nulos."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        key = value.strip().casefold().replace("-", "_").replace(" ", "_")
        if key in ("remembered", "recognized", "recognised", "yes", "si", "sí",
                   "logrado", "lo_recorde", "lo_recordé", "bien"):
            return {"communication": None, "retrieval": True}
        if key in ("review", "needs_review", "not_remembered", "no", "repasar",
                   "necesito_repasar", "mal"):
            return {"communication": None, "retrieval": False}
        if key in ("communicated", "effective", "achieved", "comunica"):
            return {"communication": True, "retrieval": None}
        if key in ("not_communicated", "ineffective", "no_comunica"):
            return {"communication": False, "retrieval": None}
        raise ValueError("La autoevaluación no es válida.")
    if isinstance(value, dict):
        out = {"communication": None, "retrieval": None}
        for key in ("communication", "communicated", "effective", "effective_communication"):
            if key in value and isinstance(value[key], bool):
                out["communication"] = value[key]
        for key in ("retrieval", "literal", "remembered", "recognized", "recognised"):
            if key in value and isinstance(value[key], bool):
                out["retrieval"] = value[key]
        if out["communication"] is None and out["retrieval"] is None:
            raise ValueError("La autoevaluación no es válida.")
        return out
    raise ValueError("La autoevaluación no es válida.")


def merge_self_assessment(current, incoming) -> dict | None:
    if incoming is None:
        return current
    base = dict(current) if isinstance(current, dict) else {}
    for key in ("communication", "retrieval"):
        if incoming.get(key) is not None:
            base[key] = incoming[key]
    return base or None


def schedule(card, ok: bool, now: int) -> dict:
    """Calendario vigente del estudio, idéntico al ``grade`` de studio.js."""
    level_before = int(card.get("level") or 0)
    now = int(now)
    if ok:
        level_after = level_before + 1
        index = min(len(INTERVAL_DAYS) - 1, max(0, level_after - 1))
        days = INTERVAL_DAYS[index]
        delay = days * DAY_MS
        return {
            "ok": True,
            "level_before": level_before,
            "level_after": level_after,
            "interval_days": days,
            "delay_ms": delay,
            "due_before": card.get("due"),
            "due_after": now + delay,
        }
    return {
        "ok": False,
        "level_before": level_before,
        "level_after": 0,
        "interval_days": None,
        "delay_ms": FAILED_DELAY_MS,
        "due_before": card.get("due"),
        "due_after": now + FAILED_DELAY_MS,
    }


def plan_outcome(card, *, attempt_id: str, first_answer: str, answer: str,
                 max_clue: int, now: int, self_assessment=None) -> dict:
    """Decide evidencia, resultado y cambio de vencimiento de un intento finalizado."""
    solution_shown = int(max_clue or 0) >= HINT_SOLUTION
    hinted = int(max_clue or 0) > 0
    first = first_answer if isinstance(first_answer, str) and first_answer.strip() else answer
    first_eval = evaluate_answer(card, first, max_clue, first)
    final_eval = evaluate_answer(card, answer, max_clue, first)
    literal = bool(final_eval["literal"])
    matched_text = final_eval["matched_text"] or first_eval["matched_text"]
    alternative = bool(matched_text)
    communication = bool(final_eval["communication"] or first_eval["communication"])
    self_assessment = normalize_self_assessment(self_assessment) if self_assessment else None
    self_retrieval = (
        self_assessment.get("retrieval")
        if isinstance(self_assessment, dict) else None
    )
    ok = bool(
        literal
        and not hinted
        and not solution_shown
        and self_retrieval is not False
    )

    if hinted:
        kind = "assisted"
    else:
        kind = "recognition"
    if solution_shown:
        origin = "solution_shown"
    elif hinted:
        origin = "clue"
    elif literal:
        origin = "recall_card"
    elif matched_text:
        configured = {
            str(item).strip().casefold()
            for item in (card.get("alternatives") or [])
            if isinstance(item, str) and item.strip()
        }
        origin = (
            "valid_alternative"
            if str(matched_text).strip().casefold() in configured
            else "formulation"
        )
    elif communication:
        origin = "formulation"
    else:
        origin = "declared"

    if literal:
        outcome = "recognized"
    elif alternative or communication:
        outcome = "achieved"
    else:
        outcome = "not_recognized"

    changes = schedule(card, ok, now)
    evidence_id = evidence.evidence_id("recall", card.get("id"), attempt_id)
    note = ""
    if isinstance(self_assessment, dict):
        parts = []
        if self_assessment.get("communication") is not None:
            parts.append("comunicación %s" % ("sí" if self_assessment["communication"] else "no"))
        if self_assessment.get("retrieval") is not None:
            parts.append("recuperación %s" % ("sí" if self_assessment["retrieval"] else "no"))
        if parts:
            note = "Autoevaluación: " + ", ".join(parts) + "."
    evidence_record = {
        "id": evidence_id,
        "card_id": card.get("id"),
        "phrase": card.get("phrase", ""),
        "kind": kind,
        "occurred_at": int(now),
        "session_id": None,
        "turn": None,
        "task_type": "Repaso",
        "max_clue": int(max_clue or 0),
        "origin": origin,
        "status": "confirmed",
        "quote": (first or "").strip(),
        "note": note,
        "outcome": outcome,
        "matched_text": matched_text,
        "used_expression": bool(literal),
    }
    return {
        "ok": ok,
        "literal": literal,
        "alternative": alternative,
        "communication": communication,
        "matched_text": matched_text,
        "kind": kind,
        "origin": origin,
        "outcome": outcome,
        "max_clue": int(max_clue or 0),
        "first_answer": (first or "").strip(),
        "answer": (answer or "").strip(),
        "level_before": changes["level_before"],
        "level_after": changes["level_after"],
        "due_before": changes["due_before"],
        "due_after": changes["due_after"],
        "interval_days": changes["interval_days"],
        "delay_ms": changes["delay_ms"],
        "self_assessment": self_assessment,
        "evidence": evidence_record,
        "evaluation": final_eval,
    }
