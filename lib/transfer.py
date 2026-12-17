"""Segundo intento y transferencia a partir de una revisión (RF-31).

Enlaza la revisión original con un segundo intento (misma revisión, objetivo y
contexto, con una sesión nueva para responder otra vez) y una transferencia
(misma función comunicativa en un interlocutor o situación nuevos). La
expresión objetivo se pasa al generador de escenarios, pero nunca aparece en la
ficha visible ni en la apertura del escenario generado.

La evaluación es local y determinista: separa el uso asistido del espontáneo,
acepta alternativas válidas, marca la ausencia de oportunidad y no guarda uso
espontáneo sin evidencia suficiente. Los intentos sobreviven al reinicio en
``REFIRE_DATA/studio.sqlite3`` con ids estables que enlazan revisión, sesiones
y citas.
"""
from __future__ import annotations

import hashlib
import re

from . import agent, evidence, observations, prompts, text

KINDS = ("second_attempt", "transfer")
STATUSES = ("ready", "completed", "failed", "abandoned")
MAX_TEXT = 4000
MAX_ID = 200

_KIND_ALIASES = {
    "second_attempt": "second_attempt",
    "second_attempts": "second_attempt",
    "second": "second_attempt",
    "retry_same": "second_attempt",
    "again": "second_attempt",
    "segundo_intento": "second_attempt",
    "segundo intento": "second_attempt",
    "reintento": "second_attempt",
    "transfer": "transfer",
    "transferencia": "transfer",
    "new_situation": "transfer",
    "new_context": "transfer",
    "nueva_situacion": "transfer",
    "nueva situación": "transfer",
    "nueva-situcion": "transfer",
    "propose_transfer": "transfer",
    "propuesta": "transfer",
}

_KIND_LABELS = {
    "second_attempt": "Segundo intento",
    "transfer": "Transferencia",
}

_ACTION_ALIASES = {
    "second_attempt": "second_attempt",
    "segundo_intento": "second_attempt",
    "second": "second_attempt",
    "retry_same": "second_attempt",
    "same_context": "second_attempt",
    "repeat_same": "second_attempt",
    "transfer": "transfer",
    "transferencia": "transfer",
    "new_situation": "transfer",
    "new_context": "transfer",
    "nueva_situacion": "transfer",
    "propose": "transfer",
    "propose_transfer": "transfer",
    "retry": "retry",
    "retry_generation": "retry",
    "retry_transfer": "retry",
    "retry_second_attempt": "retry",
    "regenerate": "retry",
    "reintentar": "retry",
    "create": "second_attempt",
    "propose_second_attempt": "second_attempt",
    "new_transfer": "transfer",
    "create_transfer": "transfer",
    "start": "start",
    "begin": "start",
    "open": "start",
    "empezar": "start",
    "answer": "answer",
    "respond": "answer",
    "submit": "answer",
    "record": "answer",
    "responder": "answer",
    "help": "help",
    "hint": "help",
    "pista": "help",
    "complete": "complete",
    "finish": "complete",
    "terminar": "complete",
    "abandon": "abandon",
    "salir": "abandon",
    "safe_prompt": "safe_prompt",
    "another_prompt": "safe_prompt",
    "another": "safe_prompt",
    "otra_consigna": "safe_prompt",
    "correct": "correct",
    "edit": "correct",
}

_GIVE_UP = {
    "i do not know", "i dont know", "i have no idea", "no idea", "idk",
    "pass", "skip", "no se", "no lo se", "ni idea",
}


class TransferError(Exception):
    """Error con código HTTP estable para ``app.py``."""

    code = "invalid_transfer"
    status = 422

    def __init__(self, detail: str, *, code: str | None = None,
                 status: int | None = None, extra: dict | None = None):
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status
        self.extra = extra or {}


def _now(value=None) -> int:
    if value is None or value == "":
        return int(__import__("time").time() * 1000)
    try:
        return evidence.parse_time(value)
    except ValueError as exc:
        raise TransferError(str(exc), code="invalid_query", status=400) from exc


def _text_value(value, *, limit=MAX_TEXT, required=False, label="texto") -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise TransferError("El %s debe ser texto." % label)
    value = value.strip()
    if len(value) > limit:
        raise TransferError("El %s supera el límite de %d caracteres." % (label, limit))
    if required and not value:
        raise TransferError("Falta el %s." % label)
    return value


def _identifier(value, label="id", *, required=True):
    if value is None or value == "":
        if required:
            raise TransferError("Falta el %s." % label)
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TransferError("El %s debe ser un identificador." % label)
    out = str(value).strip()
    if not out:
        if required:
            raise TransferError("Falta el %s." % label)
        return None
    if len(out) > MAX_ID:
        raise TransferError("El %s supera el límite de %d caracteres." % (label, MAX_ID))
    return out


def _stable_id(*parts) -> str:
    raw = "rf31:" + ":".join("" if part is None else str(part) for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().casefold() in ("1", "true", "yes", "si", "sí", "on")
    return False


def _boolean(value, default=None):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        key = value.strip().casefold().replace("-", "_").replace(" ", "_")
        if key in ("true", "1", "yes", "si", "sí", "ok", "hay", "con", "opportunity", "oportunidad"):
            return True
        if key in ("false", "0", "no", "none", "null", "sin", "sin_oportunidad", "no_opportunity",
                   "ausencia", "ausencia_de_oportunidad"):
            return False
    return default


def _normalize_kind(value):
    if not isinstance(value, str):
        return None
    return _KIND_ALIASES.get(value.strip().casefold())


def _normalize_action(value):
    if not isinstance(value, str):
        return None
    key = value.strip().casefold().replace("-", "_").replace(" ", "_")
    return _ACTION_ALIASES.get(key)


def _clean_alternatives(*sources) -> list[str]:
    values = []
    seen = set()
    for source in sources:
        if source is None:
            continue
        if isinstance(source, str):
            parts = re.split(r"[,;\n]", source)
        elif isinstance(source, (list, tuple)):
            parts = list(source)
        else:
            continue
        for part in parts:
            if not isinstance(part, str):
                continue
            item = " ".join(part.strip().split())
            if not item or len(item) > 200:
                continue
            key = text.normalize(item)
            if not key or key in seen:
                continue
            seen.add(key)
            values.append(item)
    return values[:20]


def _matched_expression(content, target, alternatives=()):
    """Devuelve la expresión o alternativa que aparece como palabras completas."""
    if not isinstance(content, str) or not content.strip():
        return None
    for candidate in [target, *(alternatives or ())]:
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        if evidence.contains_phrase(candidate, content):
            return candidate
        # Forma compacta: «push back» también detecta «pushback».
        needle = "".join(text.tokens(candidate))
        hay = "".join(text.tokens(content))
        if len(needle) >= 4 and needle in hay:
            return candidate
    return None


def _redact(value, target=None, alternatives=()):
    if not isinstance(value, str):
        return value
    out = value
    for candidate in [target, *(alternatives or ())]:
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        tokens = text.tokens(candidate)
        if not tokens:
            continue
        pattern = re.compile(
            r"\b" + r"[\s\-_]+".join(re.escape(token) for token in tokens) + r"\b",
            re.I,
        )
        out = pattern.sub("[expresión oculta]", out)
        compact = re.escape("".join(tokens))
        if len(compact) >= 4:
            out = re.sub(compact, "[expresión oculta]", out, flags=re.I)
    return out


# --- función comunicativa y oportunidad ------------------------------------

_CATEGORY_CUES = {
    "push_back": (
        "push back", "pushback", "disagree", "disagreement", "object", "objection",
        "oppose", "challenge", "complain", "complaint", "stand up", "resist",
        "negotiate", "protest", "question the", "not accept", "refuse",
        "desacuerdo", "discrepar", "objetar", "rechazar", "queja", "protestar",
    ),
    "decline": (
        "decline", "refuse", "say no", "turn down", "reject", "cannot accept",
        "can not accept", "rechazar", "decir no", "negarse",
    ),
    "apologize": (
        "apologize", "apologise", "apology", "sorry", "regret", "disculpa",
        "disculparse", "perdon",
    ),
    "request": (
        "request", "ask for", "change", "move", "reschedule", "book", "booking",
        "reservation", "reserve", "cancel", "refund", "extension", "deadline",
        "pedir", "solicitar", "cambiar", "reserva", "cancelar", "plazo",
    ),
    "explain": (
        "explain", "describe", "define", "how does", "how it works", "summarise",
        "summarize", "explicar", "describir", "resumir",
    ),
    "persuade": (
        "persuade", "convince", "propose", "suggest", "recommend", "sell",
        "convencer", "persuadir", "proponer", "recomendar",
    ),
}

_OPPORTUNITY_CUES = {
    "push_back": (
        "but", "however", "problem", "issue", "not", "cannot", "can not", "can't",
        "refuse", "unavailable", "full", "late", "early", "charge", "fee", "cost",
        "change", "cancel", "wrong", "mistake", "delay", "deadline", "instead",
        "offer", "suggest", "policy", "extra", "more", "why", "really", "sure",
        "does not work", "not possible", "only", "limit", "rule", "reservation",
        "booking", "move", "available", "different", "wait", "problem", "complaint",
        "full", "busy", "higher", "increase", "risky", "concern", "worry", "ask",
        "need", "want", "help", "better", "option", "solution", "alternative",
    ),
    "decline": (
        "ask", "want", "request", "could you", "can you", "would you", "invite",
        "offer", "but", "cannot", "can not", "need", "must", "instead", "not",
        "another time", "again", "favor", "favour", "help", "please",
    ),
    "apologize": (
        "late", "missed", "wrong", "mistake", "problem", "delay", "forgot",
        "failed", "sorry", "deadline", "report", "change", "error", "issue",
    ),
    "request": (
        "can you", "could you", "would you", "want", "need", "request", "change",
        "book", "reservation", "move", "ask", "instead", "possible", "help",
        "how can i", "what can i do", "policy", "problem", "issue", "available",
        "time", "date", "table", "order", "refund", "extension", "deadline",
    ),
    "explain": (
        "explain", "what is", "how does", "describe", "tell me", "why", "how",
        "what are", "summarise", "summarize",
    ),
    "persuade": (
        "want", "need", "should", "could", "would", "why", "because", "benefit",
        "cost", "change", "plan", "proposal", "decide", "choice", "option",
    ),
    "general": (
        "problem", "decision", "choose", "choice", "change", "help", "need",
        "want", "could", "would", "can", "ask", "request", "issue", "option",
    ),
}


def function_category(target=None, function=None, context=None) -> str:
    """Clasifica la función comunicativa sin exponer necesariamente la expresión."""
    combined = " ".join(str(part or "") for part in (target, function, context)).casefold()
    for category in ("push_back", "decline", "apologize", "explain", "persuade", "request"):
        cues = _CATEGORY_CUES[category]
        if any(cue in combined for cue in cues):
            return category
    return "general"


def _scene_text(scene) -> str:
    parts = []

    def walk(value):
        if isinstance(value, str):
            if value.strip():
                parts.append(value)
        elif isinstance(value, dict):
            for key, item in value.items():
                if str(key).startswith("_"):
                    continue
                if key in ("expression", "target", "alternatives", "expression_hidden"):
                    continue
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(scene)
    return " \n".join(parts)


def detect_opportunity(scene, target=None, function=None, *, explicit=None,
                       context=None) -> dict:
    """Marca si la nueva situación/opener ofrece ocasión de usar la función.

    Una situación sin ocasión (por ejemplo, una apertura de charla trivial para
    una función de desacuerdo) no permite concluir que se haya olvidado nada.
    """
    if explicit is not None:
        available = bool(explicit)
        return {
            "available": available,
            "opportunity": available,
            "has_opportunity": available,
            "no_opportunity": not available,
            "insufficient_opportunity": not available,
            "category": function_category(target, function, context),
            "reason": "explicit_opportunity" if available else "explicit_no_opportunity",
            "cues": [],
        }
    if isinstance(scene, dict) and isinstance(scene.get("opportunity"), dict):
        inner = scene["opportunity"]
        if isinstance(inner.get("available"), bool):
            return dict(inner)
    if isinstance(scene, dict) and isinstance(scene.get("opportunity"), bool):
        available = scene["opportunity"]
        return {
            "available": available, "opportunity": available,
            "has_opportunity": available, "no_opportunity": not available,
            "insufficient_opportunity": not available,
            "category": function_category(target, function, context),
            "reason": "scene_opportunity" if available else "scene_no_opportunity",
            "cues": [],
        }
    category = function_category(target, function, context)
    content = _scene_text(scene)
    normalized = text.normalize(content)
    if not normalized:
        return {
            "available": False, "opportunity": False, "has_opportunity": False,
            "no_opportunity": True, "insufficient_opportunity": True,
            "category": category, "reason": "no_scenario", "cues": [],
        }
    cues = _OPPORTUNITY_CUES.get(category, _OPPORTUNITY_CUES["general"])
    found = [cue for cue in cues if evidence.contains_phrase(cue, content)]
    # Una escena con pregunta o petición explícita suele abrir turno; para
    # funciones de conflicto exigimos además una señal de fricción/decisión.
    if category == "push_back":
        available = bool(found)
    elif category == "general":
        available = bool(found or "?" in content)
    else:
        available = bool(found)
    reason = "opportunity_available" if available else "no_opportunity_in_scene"
    return {
        "available": available,
        "opportunity": available,
        "has_opportunity": available,
        "no_opportunity": not available,
        "insufficient_opportunity": not available,
        "category": category,
        "reason": reason,
        "cues": found[:12],
    }


# --- evaluación local de un intento -----------------------------------------

def _clue_value(value) -> int:
    level = evidence.normalize_clue(value)
    return int(level or 0)


def _clue_map(session) -> dict:
    if not isinstance(session, dict):
        return {}
    source = None
    for key in ("clues", "turn_clues", "clue_levels", "max_clues"):
        if key in session and session.get(key) not in (None, ""):
            source = session.get(key)
            break
    mapping = {}
    if isinstance(source, dict):
        for raw_key, raw_value in source.items():
            try:
                index = int(str(raw_key).strip())
            except (TypeError, ValueError):
                continue
            if index >= 0:
                level = evidence.normalize_clue(raw_value)
                if level is not None:
                    mapping[index] = level
    elif isinstance(source, list):
        for index, raw_value in enumerate(source):
            level = evidence.normalize_clue(raw_value)
            if level is not None:
                mapping[index] = level
    return mapping


def _turns(session) -> list[dict]:
    if not isinstance(session, dict):
        return []
    raw_turns = session.get("turns")
    if isinstance(raw_turns, list) and raw_turns:
        out = []
        for index, raw in enumerate(raw_turns):
            if not isinstance(raw, dict):
                continue
            author = raw.get("author")
            if author not in ("assistant", "user"):
                author = "assistant" if index % 2 == 0 else "user"
            content = raw.get("content", raw.get("text", ""))
            out.append({
                "position": index,
                "author": author,
                "content": content if isinstance(content, str) else str(content or ""),
            })
        return out
    lines = session.get("lines")
    if isinstance(lines, list):
        return [
            {"position": index,
             "author": "assistant" if index % 2 == 0 else "user",
             "content": line if isinstance(line, str) else str(line or "")}
            for index, line in enumerate(lines)
        ]
    return []


def _sufficient_spontaneous(answer: str, target: str, *, opener="", context="") -> tuple[bool, str | None]:
    raw = answer if isinstance(answer, str) else ""
    stripped = raw.strip()
    if not stripped:
        return False, "empty_answer"
    normalized = text.normalize(stripped)
    if not normalized or normalized in _GIVE_UP:
        return False, "no_content"
    if opener and text.equal(opener, stripped):
        return False, "copies_opener"
    if context and text.equal(context, stripped):
        return False, "copies_context"
    words = text.tokens(stripped)
    target_words = text.tokens(target or "")
    if len(words) < len(target_words) + 1:
        return False, "too_short"
    return True, None


def _evaluate_core(target, answer, alternatives, *, hint_used=False, max_clue=0,
                   aids=0, opportunity=True, opportunity_detail=None, opener="",
                   context="", source=None) -> dict:
    raw = answer if isinstance(answer, str) else ""
    cleaned = raw.strip()
    target = target if isinstance(target, str) else ""
    alternatives = _clean_alternatives(alternatives)
    clue = max(0, int(max_clue or 0))
    hint = bool(hint_used) or clue > 0
    if not opportunity:
        evidence_kind = None
        result = {
            "ok": False,
            "achieved": False,
            "evaluated": True,
            "communicative_result": "no_opportunity",
            "result": "no_opportunity",
            "used_expression": False,
            "used_alternative": False,
            "accepted_alternative": False,
            "alternative_used": False,
            "matched_text": None,
            "spontaneous": False,
            "assisted": False,
            "hint_used": hint,
            "used_hint": hint,
            "max_clue": clue,
            "aids": int(aids or 0),
            "opportunity": False,
            "has_opportunity": False,
            "no_opportunity": True,
            "insufficient_opportunity": True,
            "forgotten": False,
            "conclusion": "no_opportunity",
            "sufficient_evidence": False,
            "evidence": None,
            "evidence_kind": evidence_kind,
            "answer": cleaned,
            "quote": cleaned,
            "source": source,
        }
        if opportunity_detail:
            result["opportunity_detail"] = opportunity_detail
        return result

    if not cleaned or text.normalize(cleaned) in _GIVE_UP:
        result = {
            "ok": False, "achieved": False, "evaluated": True,
            "communicative_result": "no_response", "result": "no_response",
            "used_expression": False, "used_alternative": False,
            "accepted_alternative": False, "alternative_used": False,
            "matched_text": None, "spontaneous": False, "assisted": False,
            "hint_used": hint, "used_hint": hint, "max_clue": clue,
            "aids": int(aids or 0), "opportunity": True, "has_opportunity": True,
            "no_opportunity": False, "insufficient_opportunity": False,
            "forgotten": False, "conclusion": "no_response",
            "sufficient_evidence": False, "evidence": None,
            "evidence_kind": None, "answer": cleaned, "quote": cleaned,
            "source": source,
        }
        if opportunity_detail:
            result["opportunity_detail"] = opportunity_detail
        return result

    literal = bool(target and evidence.contains_phrase(target, cleaned))
    matched_alt = None
    for alternative in alternatives:
        if evidence.contains_phrase(alternative, cleaned):
            matched_alt = alternative
            break
    if not literal and matched_alt is None:
        # Formas compactas / plurales sencillos («pushback»).
        matched = _matched_expression(cleaned, target, alternatives)
        if matched is not None:
            if target and text.normalize(matched) == text.normalize(target):
                literal = True
            else:
                matched_alt = matched

    if matched_alt is not None and not literal:
        result = {
            "ok": True,
            "achieved": True,
            "evaluated": True,
            "communicative_result": "achieved",
            "result": "achieved",
            "used_expression": False,
            "used_alternative": True,
            "alternative_used": True,
            "accepted_alternative": True,
            "matched_text": matched_alt,
            "spontaneous": False,
            "assisted": hint,
            "hint_used": hint,
            "used_hint": hint,
            "max_clue": clue,
            "aids": int(aids or 0),
            "opportunity": True,
            "has_opportunity": True,
            "no_opportunity": False,
            "insufficient_opportunity": False,
            "forgotten": False,
            "conclusion": "valid_alternative",
            "sufficient_evidence": True,
            "evidence": {
                "kind": "recognition",
                "status": "confirmed",
                "origin": "valid_alternative",
                "max_clue": clue,
                "outcome": "achieved",
                "used_expression": False,
                "matched_text": matched_alt,
                "quote": cleaned,
            },
            "evidence_kind": "recognition",
            "answer": cleaned,
            "quote": cleaned,
            "source": source,
        }
        if opportunity_detail:
            result["opportunity_detail"] = opportunity_detail
        return result

    if literal:
        if hint:
            level = clue if clue > 0 else 1
            result = {
                "ok": True,
                "achieved": True,
                "evaluated": True,
                "communicative_result": "achieved",
                "result": "achieved",
                "used_expression": True,
                "used_alternative": False,
                "accepted_alternative": False,
                "alternative_used": False,
                "matched_text": target,
                "spontaneous": False,
                "assisted": True,
                "hint_used": True,
                "used_hint": True,
                "max_clue": level,
                "aids": int(aids or 0),
                "opportunity": True,
                "has_opportunity": True,
                "no_opportunity": False,
                "insufficient_opportunity": False,
                "forgotten": False,
                "conclusion": "achieved_with_hint",
                "sufficient_evidence": True,
                "evidence": {
                    "kind": "assisted",
                    "status": "confirmed",
                    "origin": "clue",
                    "max_clue": level,
                    "outcome": "achieved",
                    "used_expression": True,
                    "matched_text": target,
                    "quote": cleaned,
                },
                "evidence_kind": "assisted",
                "answer": cleaned,
                "quote": cleaned,
                "source": source,
            }
            if opportunity_detail:
                result["opportunity_detail"] = opportunity_detail
            return result
        sufficient, reason = _sufficient_spontaneous(
            cleaned, target, opener=opener, context=context,
        )
        if sufficient:
            result = {
                "ok": True,
                "achieved": True,
                "evaluated": True,
                "communicative_result": "achieved",
                "result": "achieved",
                "used_expression": True,
                "used_alternative": False,
                "accepted_alternative": False,
                "alternative_used": False,
                "matched_text": target,
                "spontaneous": True,
                "assisted": False,
                "hint_used": False,
                "used_hint": False,
                "max_clue": 0,
                "aids": int(aids or 0),
                "opportunity": True,
                "has_opportunity": True,
                "no_opportunity": False,
                "insufficient_opportunity": False,
                "forgotten": False,
                "conclusion": "achieved_spontaneously",
                "sufficient_evidence": True,
                "evidence": {
                    "kind": "spontaneous",
                    "status": "confirmed",
                    "origin": "observed",
                    "max_clue": 0,
                    "outcome": "achieved",
                    "used_expression": True,
                    "matched_text": target,
                    "quote": cleaned,
                },
                "evidence_kind": "spontaneous",
                "answer": cleaned,
                "quote": cleaned,
                "source": source,
            }
            if opportunity_detail:
                result["opportunity_detail"] = opportunity_detail
            return result
        result = {
            "ok": True,
            "achieved": True,
            "evaluated": True,
            "communicative_result": "achieved",
            "result": "achieved",
            "used_expression": True,
            "used_alternative": False,
            "accepted_alternative": False,
            "alternative_used": False,
            "matched_text": target,
            "spontaneous": False,
            "assisted": False,
            "hint_used": False,
            "used_hint": False,
            "max_clue": 0,
            "aids": int(aids or 0),
            "opportunity": True,
            "has_opportunity": True,
            "no_opportunity": False,
            "insufficient_opportunity": False,
            "forgotten": False,
            "conclusion": "insufficient_evidence",
            "sufficient_evidence": False,
            "evidence": None,
            "evidence_kind": None,
            "insufficient_evidence_reason": reason,
            "answer": cleaned,
            "quote": cleaned,
            "source": source,
        }
        if opportunity_detail:
            result["opportunity_detail"] = opportunity_detail
        return result

    result = {
        "ok": False,
        "achieved": False,
        "evaluated": True,
        "communicative_result": "not_achieved",
        "result": "not_achieved",
        "used_expression": False,
        "used_alternative": False,
        "accepted_alternative": False,
        "alternative_used": False,
        "matched_text": None,
        "spontaneous": False,
        "assisted": False,
        "hint_used": hint,
        "used_hint": hint,
        "max_clue": clue,
        "aids": int(aids or 0),
        "opportunity": True,
        "has_opportunity": True,
        "no_opportunity": False,
        "insufficient_opportunity": False,
        "forgotten": False,
        "conclusion": "not_observed",
        "sufficient_evidence": False,
        "evidence": None,
        "evidence_kind": None,
        "answer": cleaned,
        "quote": cleaned,
        "source": source,
    }
    if opportunity_detail:
        result["opportunity_detail"] = opportunity_detail
    return result


def evaluate_attempt(target_or_attempt, answer=None, alternatives=None, **kwargs) -> dict:
    """Evalúa una respuesta contra la expresión objetivo y sus alternativas.

    Acepta ``evaluate_attempt(target, answer, alternatives, ...)`` o
    ``evaluate_attempt(attempt_dict, answer)``.
    """
    if isinstance(target_or_attempt, dict):
        attempt = target_or_attempt
        target = (attempt.get("_expression") or attempt.get("expression")
                  or attempt.get("target") or "")
        alts = _clean_alternatives(
            alternatives, attempt.get("_alternatives"), attempt.get("alternatives"),
        )
        card = attempt.get("card") if isinstance(attempt.get("card"), dict) else attempt
        hint_used = bool(
            attempt.get("hint_used") or attempt.get("used_hint")
            or attempt.get("assisted") or attempt.get("solution_shown")
            or int(attempt.get("max_clue") or 0) > 0
        )
        max_clue = int(attempt.get("max_clue") or 0)
        aids = int(attempt.get("aids") or 0)
        opener = kwargs.pop("opener", (attempt.get("opener") or card.get("opener") or ""))
        context = kwargs.pop("context", _scene_text(attempt.get("_scene") or card))
        explicit = kwargs.pop("explicit_opportunity", attempt.get("opportunity", None))
        if isinstance(explicit, dict):
            explicit = explicit.get("available")
        opp_detail = kwargs.pop("opportunity_detail", None)
        if opp_detail is None:
            opp_detail = detect_opportunity(
                attempt.get("_scene") or card, target=target,
                function=attempt.get("function"), explicit=_boolean(explicit),
            )
        opportunity = bool(opp_detail.get("available"))
        raw_answer = answer if answer is not None else (
            attempt.get("answer", attempt.get("quote", attempt.get("text", "")))
        )
        return _evaluate_core(
            target, raw_answer, alts, hint_used=hint_used, max_clue=max_clue,
            aids=aids, opportunity=opportunity, opportunity_detail=opp_detail,
            opener=opener, context=context, **kwargs,
        )
    target = target_or_attempt if isinstance(target_or_attempt, str) else ""
    alts = _clean_alternatives(alternatives)
    hint_used = bool(kwargs.pop("hint_used", False) or kwargs.pop("used_hint", False))
    max_clue = int(kwargs.pop("max_clue", 0) or 0)
    aids = int(kwargs.pop("aids", 0) or 0)
    explicit = kwargs.pop("explicit_opportunity", kwargs.pop("opportunity", None))
    scene = kwargs.pop("scene", kwargs.pop("context", None))
    function = kwargs.pop("function", None)
    opp_detail = kwargs.pop("opportunity_detail", None)
    if isinstance(explicit, bool):
        opp_detail = detect_opportunity(scene, target=target, function=function, explicit=explicit)
    elif opp_detail is None:
        opp_detail = detect_opportunity(scene, target=target, function=function,
                                       explicit=_boolean(explicit))
    opportunity = bool(opp_detail.get("available"))
    opener = kwargs.pop("opener", "")
    context = kwargs.pop("context", _scene_text(scene)) if not isinstance(scene, str) else scene
    source = kwargs.pop("source", None)
    return _evaluate_core(
        target, answer, alts, hint_used=hint_used, max_clue=max_clue, aids=aids,
        opportunity=opportunity, opportunity_detail=opp_detail, opener=opener,
        context=context, source=source,
    )


# Alias con el nombre usado en otros módulos del proyecto.
evaluate_answer = evaluate_attempt
evaluate_transfer_answer = evaluate_attempt
evaluate = evaluate_attempt
evaluate_response = evaluate_attempt
check_answer = evaluate_attempt


# --- detección de solución revelada y consignas seguras ---------------------

_VISIBLE_KEYS = (
    "title", "goal", "role", "opener", "hint", "situation", "prompt",
    "scenario", "description", "cue",
)


def _collect_visible(scene) -> dict:
    out = {}

    def walk(value, prefix=""):
        if isinstance(value, str):
            if value.strip():
                out[prefix or "text"] = value
        elif isinstance(value, dict):
            for key, item in value.items():
                if str(key).startswith("_") or key in (
                    "expression", "target", "alternatives", "function",
                    "communicative_function", "origin", "evidence_kind",
                ):
                    continue
                name = str(key) if not prefix else prefix + "." + str(key)
                walk(item, name)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                walk(item, "%s[%d]" % (prefix or "list", index))

    walk(scene)
    return out


def detect_solution_reveal(scene, target, alternatives=None) -> dict:
    """Detecta si la ficha visible o la apertura revelan la expresión objetivo."""
    alts = _clean_alternatives(alternatives)
    fields = _collect_visible(scene)
    revealed = []
    matches = []
    opener_reveals = False
    for name, value in fields.items():
        matched = _matched_expression(value, target, alts)
        if matched is None:
            continue
        revealed.append(name)
        matches.append({"field": name, "matched": matched})
        if name == "opener" or name.endswith(".opener") or name.startswith("opener"):
            opener_reveals = True
    return {
        "reveals": bool(revealed),
        "reveals_solution": bool(revealed),
        "opener_reveals": opener_reveals,
        "revealed_fields": sorted(set(revealed)),
        "matches": matches,
        "warning": "scenario_reveals_solution" if revealed else None,
    }


# Plantillas seguras: cambian interlocutor/situación sin nombrar la expresión.
_SAFE_TEMPLATES = {
    "push_back": (
        {
            "title": "Change a restaurant reservation",
            "situation": "You are calling a restaurant to change tomorrow's booking. They say the new time is not available and offer a much later slot.",
            "goal": "Explica por qué ese horario no te sirve y pide una alternativa razonable.",
            "role": "You play the restaurant host on the phone. You are polite but say the requested time is full and offer a later one.",
            "opener": "Good evening, thanks for calling. How can I help you tonight?",
            "hint": "Explica qué necesitas y por qué la opción que te ofrecen no te sirve.",
            "ammo": ["Tomorrow is a family dinner and the booking is for eight people.",
                     "A very late slot does not work for the group."],
            "objections": ["I'm afraid the time you want is completely full.",
                           "The only table we have left is much later."],
            "useful": ["I was hoping to...", "That doesn't really work for us because..."],
        },
        {
            "title": "Question a faulty delivery",
            "situation": "A shop delivered the wrong item and expects you to keep it and pay the full amount.",
            "goal": "Explica el problema y pide un cambio sin aceptar el primer ofrecimiento.",
            "role": "You play a shop assistant who wants to close the call quickly and avoid a refund.",
            "opener": "Hello, customer service. What can I do for you today?",
            "hint": "Di qué pasó y qué solución razonable pides.",
            "ammo": ["The order confirmation shows a different model.",
                     "The box arrived opened and the item does not match the order."],
            "objections": ["We can offer a small voucher instead.",
                           "Returns are normally only possible within three days."],
            "useful": ["I understand, but...", "What I would like is..."],
        },
        {
            "title": "Discuss a moving deadline",
            "situation": "Your manager wants to bring the release forward by two weeks without extra testing.",
            "goal": "Explica por qué el plazo no es realista y propón una alternativa.",
            "role": "You play a manager who wants to keep the new date and asks the learner to agree.",
            "opener": "Thanks for joining. Can we still ship two weeks earlier?",
            "hint": "Menciona un riesgo concreto y propón otra fecha o un alcance menor.",
            "ammo": ["The last release needed five days of testing.",
                     "Two important fixes are still waiting for review."],
            "objections": ["The client already announced the earlier date.",
                           "We can test faster if we skip the optional checks."],
            "useful": ["The problem with that is...", "Could we consider..."],
        },
    ),
    "decline": (
        {
            "title": "Say no to an extra favour",
            "situation": "A colleague asks you to take over their weekend shift at short notice.",
            "goal": "Rechaza la petición con claridad y ofrece una alternativa sin cambiar de idea.",
            "role": "You play a colleague who really needs someone to cover the weekend and keeps asking.",
            "opener": "Hi, sorry to bother you. Could you cover my weekend shift?",
            "hint": "Di que no puedes, explica brevemente por qué y ofrece otra opción.",
            "ammo": ["You already have family plans on Saturday.",
                     "You could help on Friday evening instead."],
            "objections": ["It would only be for a few hours.",
                           "There is nobody else available."],
            "useful": ["I'm afraid I can't...", "What I could do is..."],
        },
    ),
    "apologize": (
        {
            "title": "Apologise for a late report",
            "situation": "You missed the deadline for a report and need to explain it to a client.",
            "goal": "Disculpa el retraso, asume la responsabilidad y da una fecha nueva.",
            "role": "You play a client waiting for the report and asking when it will arrive.",
            "opener": "Hello, I still haven't received the report. What happened?",
            "hint": "Reconoce el retraso, explica la nueva fecha y evita excusas largas.",
            "ammo": ["The report will be ready on Monday morning.",
                     "You have already checked the final numbers."],
            "objections": ["I needed it for today's meeting.",
                           "This is the second delay this month."],
            "useful": ["I'm really sorry about...", "I take responsibility for..."],
        },
    ),
    "request": (
        {
            "title": "Change a booking",
            "situation": "You need to move a reservation to a different day and the first option does not work.",
            "goal": "Pide el cambio con claridad, explica el motivo y negocia otro horario.",
            "role": "You play a bookings clerk who checks availability and offers a different slot.",
            "opener": "Hello, bookings. How can I help you today?",
            "hint": "Explica qué necesitas y qué alternativa te vendría bien.",
            "ammo": ["You need a table for four people.",
                     "Friday evening is better than Saturday."],
            "objections": ["That time is full.",
                           "There is a later slot available."],
            "useful": ["I'd like to change...", "Would it be possible to..."],
        },
    ),
    "explain": (
        {
            "title": "Explain a process",
            "situation": "A new colleague asks how your team handles a request from start to finish.",
            "goal": "Explica el proceso con tus palabras y comprueba que se entiende.",
            "role": "You play a new colleague who asks follow-up questions about each step.",
            "opener": "Could you walk me through how a request reaches the team?",
            "hint": "Ordena los pasos y añade un ejemplo concreto.",
            "ammo": ["Requests arrive by email or chat.",
                     "One person checks the details before assigning work."],
            "objections": ["Who decides if something is urgent?",
                           "What happens if a detail is missing?"],
            "useful": ["First, we...", "After that, the next step is..."],
        },
    ),
    "persuade": (
        {
            "title": "Propose a different plan",
            "situation": "You want your team to try a different way of working next month.",
            "goal": "Propón el cambio, da una razón concreta y responde a una objeción.",
            "role": "You play a colleague who likes the current routine and worries about extra work.",
            "opener": "So, you have an idea for next month. What would you change?",
            "hint": "Di qué propones, por qué ayuda y cómo se puede probar sin riesgo.",
            "ammo": ["You could test it with one small project first.",
                     "The current handover takes two meetings every week."],
            "objections": ["Wouldn't that create more work for everyone?",
                           "We already tried something similar."],
            "useful": ["My suggestion is to...", "The main reason is..."],
        },
    ),
    "general": (
        {
            "title": "A new situation",
            "situation": "A different everyday situation where you need to respond in your own words and reach a clear result.",
            "goal": "Responde en inglés con una frase clara y concreta.",
            "role": "You play the other person in a realistic conversation and ask one natural question.",
            "opener": "Hi, thanks for taking the time. What would you like to do?",
            "hint": "Piensa en el resultado que quieres conseguir y pídelo con claridad.",
            "ammo": ["Say what you need and why it matters."],
            "objections": ["Is there another option?"],
            "useful": ["I was hoping to...", "Could we...?"],
        },
    ),
}


def safe_card(target, function=None, *, cue=None, variant=0, alternatives=()) -> dict:
    """Consigna determinista segura que no contiene la expresión ni alternativas."""
    category = function_category(target, function)
    templates = _SAFE_TEMPLATES.get(category) or _SAFE_TEMPLATES["general"]
    template = dict(templates[int(variant or 0) % len(templates)])
    cue_text = cue if isinstance(cue, str) else ""
    if cue_text.strip() and not _matched_expression(cue_text, target, alternatives):
        safe_cue = cue_text.strip()[:600]
        template["situation"] = safe_cue
        template["prompt"] = safe_cue
        template["scenario"] = safe_cue
        template.setdefault("title", "Nueva situación")
    else:
        template["prompt"] = template["situation"]
        template["scenario"] = template["situation"]
    template["brief"] = {
        "situation": template["situation"],
        "my_position": template["goal"],
        "stake": template.get("stake", "You want a clear, fair result from this conversation."),
    }
    template["safe"] = True
    # Red de seguridad: nunca devolver una plantilla que filtre la expresión.
    if detect_solution_reveal(template, target, alternatives)["reveals"]:
        template = {
            "title": "A new situation",
            "situation": "A different situation where you need to respond in your own words.",
            "goal": "Responde en inglés con una frase clara y concreta.",
            "role": "You play the other person in a realistic conversation.",
            "opener": "Hi, thanks for taking the time. What would you like to do?",
            "hint": "Piensa en el resultado que quieres conseguir y pídelo con claridad.",
            "ammo": [], "objections": [], "useful": [],
            "prompt": "A different situation where you need to respond in your own words.",
            "scenario": "A different situation where you need to respond in your own words.",
            "brief": {
                "situation": "A different situation where you need to respond in your own words.",
                "my_position": "Responde en inglés con una frase clara y concreta.",
                "stake": "You want a clear result from the conversation.",
            },
            "safe": True,
        }
    return template


safe_prompt = safe_card
detect_reveal = detect_solution_reveal
check_solution_reveal = detect_solution_reveal
reveals_solution = detect_solution_reveal
opportunity = detect_opportunity


def _normalize_scene(raw, target, alternatives, *, cue=None, function=None,
                     variant=0) -> dict:
    if not isinstance(raw, dict):
        raise TransferError("El generador no devolvió un objeto de escenario.",
                            code="generation_failed", status=502)
    brief = raw.get("brief") if isinstance(raw.get("brief"), dict) else {}
    title = first_text(raw.get("title"), raw.get("scenario"), brief.get("situation"))
    situation = first_text(
        raw.get("situation"), raw.get("prompt"), raw.get("scenario"),
        brief.get("situation"), title,
    )
    goal = first_text(raw.get("goal"), brief.get("my_position"))
    role = first_text(raw.get("role"))
    if not role:
        you = first_text(raw.get("you_play"))
        me = first_text(raw.get("i_play"))
        role = " ".join(part for part in (
            "You play %s." % you if you else "",
            "The learner plays %s." % me if me else "",
        ) if part)
    opener = first_text(raw.get("opener"))
    hint = first_text(raw.get("hint"))

    def string_list(value, limit=6):
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        out = []
        for item in value:
            if isinstance(item, str) and item.strip():
                out.append(item.strip()[:500])
            if len(out) >= limit:
                break
        return out

    ammo = string_list(raw.get("ammo"), 4)
    objections = string_list(raw.get("objections"), 3)
    useful = string_list(raw.get("useful"), 3)
    if not opener or not (situation or title):
        raise TransferError(
            "El escenario generado no trae situación y apertura válidas.",
            code="generation_failed", status=502,
        )
    generated = {
        "title": title, "situation": situation, "goal": goal, "role": role,
        "opener": opener, "hint": hint, "ammo": ammo, "objections": objections,
        "useful": useful,
        "brief": {
            "situation": situation,
            "my_position": first_text(brief.get("my_position"), goal),
            "stake": first_text(brief.get("stake")),
        },
    }
    reveal = detect_solution_reveal(generated, target, alternatives)
    revealed_fields = list(reveal["revealed_fields"])
    core_keys = ("title", "situation", "goal", "role", "opener", "hint", "brief")
    core_revealed = any(
        name == key or name.startswith(key + ".") or name == key + "[]"
        for name in revealed_fields for key in core_keys
    )
    if core_revealed or not generated["opener"] or not generated["situation"]:
        # Se ofrece otra consigna segura desde la reserva determinista.
        fallback = safe_card(target, function, cue=cue, variant=variant + 1,
                             alternatives=alternatives)
        card = fallback
    else:
        # Se filtran elementos auxiliares que sí revelaban la solución.
        clean_lists = {}
        for key in ("ammo", "objections", "useful"):
            kept = []
            for item in generated[key]:
                if _matched_expression(item, target, alternatives) is None:
                    kept.append(item)
                else:
                    revealed_fields.append("%s[]" % key)
            clean_lists[key] = kept
        brief_clean = {
            key: value for key, value in generated["brief"].items()
            if not _matched_expression(value, target, alternatives)
        }
        card = {
            "title": generated["title"],
            "situation": generated["situation"],
            "goal": generated["goal"] or "Responde en inglés en la nueva situación.",
            "role": generated["role"],
            "opener": generated["opener"],
            "hint": generated["hint"] if not _matched_expression(generated["hint"], target, alternatives) else "",
            "prompt": generated["situation"],
            "scenario": generated["situation"],
            "brief": {
                "situation": brief_clean.get("situation", generated["situation"]),
                "my_position": brief_clean.get("my_position", generated["goal"]),
                "stake": brief_clean.get("stake", ""),
            },
            "ammo": clean_lists["ammo"],
            "objections": clean_lists["objections"],
            "useful": clean_lists["useful"],
            "safe": True,
        }
        if not card["hint"]:
            card["hint"] = safe_card(
                target, function, cue=None, variant=variant, alternatives=alternatives,
            ).get("hint", "")
    revealed = bool(revealed_fields) or reveal["reveals"]
    if not revealed:
        # La seguridad se comprueba también sobre la tarjeta final.
        reveal_after = detect_solution_reveal(card, target, alternatives)
        if reveal_after["reveals"]:
            revealed = True
            revealed_fields.extend(reveal_after["revealed_fields"])
            card = safe_card(target, function, cue=cue, variant=variant + 1,
                             alternatives=alternatives)
    safe_alt = safe_card(target, function, cue=cue, variant=variant + 1,
                         alternatives=alternatives)
    opportunity = detect_opportunity(card, target=target, function=function)
    return {
        "card": card,
        "revealed_solution": bool(revealed),
        "reveals_solution": bool(revealed),
        "opener_reveals": bool(reveal["opener_reveals"] or revealed),
        "revealed_fields": sorted(set(revealed_fields)),
        "warning": "scenario_reveals_solution" if revealed else None,
        "safe_prompt": safe_alt["prompt"],
        "alternative_prompt": safe_alt["prompt"],
        "safe_card": safe_alt,
        "prompt_options": [
            {"label": "Consigna segura", "prompt": safe_alt["prompt"],
             "opener": safe_alt["opener"], "card": safe_alt},
        ],
        "opportunity": opportunity,
    }


def first_text(*values) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return " ".join(value.strip().split())[:1200]
    return ""


def generate_scene(payload: dict) -> dict:
    """Generador de escenarios de transferencia (modelo enchufado o fixture)."""
    target = payload.get("target", "")
    alternatives = payload.get("alternatives") or []
    template = prompts.load("transfer.md")
    prompt = prompts.fill(
        template,
        {
            "FUNCTION": payload.get("function") or "the same communicative function",
            "TARGET": target,
            "ALTERNATIVES": ", ".join(alternatives) or "(ninguna)",
            "CONTEXT": payload.get("context") or "the original situation",
            "CUE": payload.get("cue") or "(sin pista adicional)",
        },
    )
    try:
        raw_text = agent.call_agent(prompt)
        parsed = agent.extract_json(raw_text)
    except agent.AgentError as exc:
        raise TransferError("No se pudo generar la transferencia: %s" % str(exc)[:240],
                            code="generation_failed", status=502) from exc
    if not isinstance(parsed, dict):
        raise TransferError("El generador no devolvió un objeto de escenario.",
                            code="generation_failed", status=502)
    return parsed


default_generator = generate_scene


# --- revisión, objetivo y citas --------------------------------------------

def _resolve_review(store_obj, review_id=None, session_id=None) -> dict:
    review = None
    if review_id:
        review = store_obj.get_review(str(review_id))
        if review is None:
            raise TransferError("No existe la revisión %s." % review_id,
                                code="review_not_found", status=404)
        return review
    if session_id:
        rows = [
            row for row in store_obj.list_reviews()
            if row.get("session_id") == session_id
        ]
        rows.sort(key=lambda row: (row.get("updated_at") or 0,
                                   row.get("created_at") or 0,
                                   row.get("id") or ""), reverse=True)
        if rows:
            return rows[0]
        review = store_obj.get_review(str(session_id))
        if review is not None:
            return review
        raise TransferError("No existe una revisión para la sesión %s." % session_id,
                            code="review_not_found", status=404)
    raise TransferError("Falta el id de la revisión original.",
                        code="invalid_transfer", status=422)


def _select_item(review, target, alternatives, index=None):
    items = review.get("items") if isinstance(review.get("items"), list) else []
    if index is not None:
        try:
            position = int(index)
        except (TypeError, ValueError) as exc:
            raise TransferError("item_index debe ser un entero.") from exc
        if 0 <= position < len(items) and isinstance(items[position], dict):
            return position, items[position]
    if not items:
        return None, None
    target_key = text.normalize(target or "")
    if target_key:
        for position, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            phrase = item.get("phrase") or ""
            if text.normalize(phrase) and (
                text.normalize(phrase) == target_key
                or evidence.contains_phrase(phrase, target)
                or evidence.contains_phrase(target, phrase)
            ):
                return position, item
        for position, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            joined = " ".join(str(item.get(key) or "") for key in (
                "quote", "said", "better", "phrase", "why",
            ))
            if _matched_expression(joined, target, alternatives):
                return position, item
    for position, item in enumerate(items):
        if isinstance(item, dict) and (item.get("phrase") or "").strip():
            return position, item
    for position, item in enumerate(items):
        if isinstance(item, dict):
            return position, item
    return None, None


def _resolve_target(review, session, body=None):
    body = body if isinstance(body, dict) else {}
    items = review.get("items") if isinstance(review.get("items"), list) else []
    index = None
    for key in ("item_index", "index", "item", "attempt_index"):
        if body.get(key) is not None and body.get(key) != "":
            index = body.get(key)
            break
    explicit = first_text(
        body.get("target_expression"), body.get("expression"), body.get("target"),
        body.get("phrase"), body.get("chunk"),
    )
    if index is not None:
        _pos, selected = _select_item(review, explicit, None, index=index)
    else:
        selected = None
    if selected is None:
        _pos, selected = _select_item(review, explicit, None)
    target = explicit
    if not target and isinstance(selected, dict):
        target = first_text(selected.get("phrase"))
    if not target and isinstance(session, dict):
        target = first_text(session.get("target"))
    if not target and isinstance(selected, dict):
        target = first_text(selected.get("better"))
    if not target:
        target = first_text(review.get("focus"), review.get("next"), review.get("title"))
    target = _text_value(target, limit=500, required=True, label="expresión objetivo")
    alternatives = _clean_alternatives(
        body.get("alternatives"), body.get("valid_alternatives"),
        body.get("synonyms"),
        selected.get("alternatives") if isinstance(selected, dict) else None,
        session.get("alternatives") if isinstance(session, dict) else None,
        session.get("synonyms") if isinstance(session, dict) else None,
    )
    card = None
    try:
        card = evidence.find_card(store_obj_cards(review, body), target)
    except Exception:  # noqa: BLE001 - el objetivo puede no estar guardado
        card = None
    if isinstance(card, dict):
        alternatives = _clean_alternatives(
            card.get("alternatives"), card.get("synonyms"),
            card.get("valid_alternatives"), alternatives,
        )
    return target, alternatives, selected, index if index is not None else _pos_value(review, selected)


def store_obj_cards(review, body):
    cards = body.get("_cards") if isinstance(body, dict) else None
    return cards if isinstance(cards, list) else []


def _pos_value(review, selected):
    items = review.get("items") if isinstance(review.get("items"), list) else []
    if selected is None:
        return None
    for position, item in enumerate(items):
        if item is selected:
            return position
    return None


def _resolve_target_for_store(store_obj, review, session, body=None):
    body = dict(body or {})
    body["_cards"] = store_obj.list_cards()
    return _resolve_target(review, session, body)


def _session_clue_info(session, review, target, alternatives, item=None, index=None):
    turns = _turns(session)
    clues = _clue_map(session)
    quote = ""
    turn = None
    corrected = None
    item_quote = None
    if isinstance(item, dict):
        item_quote = first_text(item.get("quote"), item.get("said"), item.get("original"))
        corrected = first_text(item.get("corrected")) or None
        if review:
            citation = observations.citation_for(review, item)
            if isinstance(citation.get("turn"), int):
                turn = citation["turn"]
            if not item_quote:
                item_quote = first_text(citation.get("content"))
    if item_quote:
        quote = item_quote
    elif review:
        for position, raw in enumerate(review.get("items") or []):
            if not isinstance(raw, dict):
                continue
            candidate = first_text(raw.get("quote"), raw.get("said"), raw.get("original"))
            if not candidate:
                continue
            joined = " ".join(str(raw.get(key) or "") for key in (
                "quote", "said", "better", "phrase", "why",
            ))
            if _matched_expression(joined, target, alternatives):
                quote = candidate
                break
        if not quote:
            for raw in review.get("items") or []:
                if isinstance(raw, dict):
                    quote = first_text(raw.get("quote"), raw.get("said"), raw.get("original"))
                    if quote:
                        break
    if not quote:
        for row in reversed(turns):
            if row["author"] == "user" and row["content"].strip():
                quote = row["content"]
                turn = row["position"]
                break
    if turn is None:
        for row in reversed(turns):
            if row["author"] == "user" and row["content"].strip() and (
                not quote or row["content"] == quote or quote in row["content"]
            ):
                turn = row["position"]
                if not quote:
                    quote = row["content"]
                break
    if turn is None and turns:
        user_positions = [row["position"] for row in turns if row["author"] == "user"]
        if user_positions:
            turn = user_positions[-1]
            if not quote:
                quote = turns[turn]["content"]
    explicit_clue = None
    if isinstance(item, dict):
        for key in ("max_clue", "clue", "hint_level", "clue_level"):
            if item.get(key) is not None:
                level = evidence.normalize_clue(item.get(key))
                if level is not None:
                    explicit_clue = level
                    break
        if explicit_clue is None and (item.get("hint_used") or item.get("used_hint")):
            explicit_clue = 1
    if explicit_clue is not None:
        max_clue = explicit_clue
        hint_used = explicit_clue > 0
    elif clues:
        max_clue = int(clues.get(turn, 0)) if turn is not None else 0
        hint_used = max_clue > 0
    else:
        aids = int((session or {}).get("aids") or (review or {}).get("aids") or 0)
        max_clue = 1 if aids > 0 else 0
        hint_used = aids > 0
    aids = int((session or {}).get("aids") or (review or {}).get("aids") or 0)
    if max_clue > aids and max_clue > 0:
        aids = max(aids, 1)
    return {
        "quote": quote,
        "turn": turn,
        "corrected": corrected,
        "max_clue": int(max_clue),
        "aids": aids,
        "hint_used": bool(hint_used),
        "origin": "clue" if hint_used else "observed",
    }


def _original_scene(review, session):
    turns = _turns(session)
    opener = ""
    for row in turns:
        if row["author"] == "assistant" and row["content"].strip():
            opener = row["content"]
            break
    return {
        "title": (session or {}).get("title") or review.get("title") or "",
        "goal": (session or {}).get("goal") or review.get("goal") or "",
        "role": (session or {}).get("role") or "",
        "situation": first_text(review.get("goal"), (session or {}).get("goal")),
        "opener": opener,
        "hint": (session or {}).get("hint") or "",
        "turns": turns[:12],
    }


def _find_review_for_session(reviews, session_id):
    matches = [
        row for row in (reviews or [])
        if isinstance(row, dict) and row.get("session_id") == session_id
    ]
    if not matches:
        return None
    matches.sort(key=lambda row: (
        row.get("updated_at") or 0, row.get("created_at") or 0,
        row.get("id") or "",
    ), reverse=True)
    return matches[0]


def _public_attempt(store_obj, attempt, *, review=None, all_reviews=None):
    if not isinstance(attempt, dict):
        return None
    source = attempt
    out = {}
    for key, value in source.items():
        if str(key).startswith("_") or key in (
            "expression", "target", "alternatives", "function_original",
            "generated_raw", "original_quote", "raw",
        ):
            continue
        if key in ("evaluation", "evidence") and isinstance(value, dict):
            # La evaluación puede contener matched_text; se conserva porque es
            # el resultado del intento, no la ficha previa a responder.
            out[key] = dict(value)
        else:
            out[key] = value
    out["attempt_id"] = source.get("id")
    out["review_id"] = source.get("review_id")
    out["original_review_id"] = source.get("review_id")
    out["original_session_id"] = source.get("original_session_id")
    out["kind_label"] = _KIND_LABELS.get(source.get("kind"), source.get("kind"))
    out["pair_id"] = source.get("pair_id") or source.get("review_id")
    out["function"] = source.get("function") or "general"
    out["communicative_function"] = out["function"]
    if isinstance(out.get("opportunity"), dict):
        opportunity = out["opportunity"]
        out["opportunity_detail"] = dict(opportunity)
        out["opportunity"] = bool(opportunity.get("available"))
        out["has_opportunity"] = bool(opportunity.get("available"))
        out["no_opportunity"] = not bool(opportunity.get("available"))
        out["insufficient_opportunity"] = not bool(opportunity.get("available"))
    if source.get("kind") == "transfer" and source.get("status") in ("ready", "failed"):
        internal = source.get("_expression")
        alts = source.get("_alternatives") or ()
        # Mientras el alumno aún no ha respondido, toda la respuesta pública de
        # la transferencia mantiene la expresión fuera de la ficha y la apertura.
        def clean(value, key=""):
            if isinstance(value, str):
                if key in ("function", "communicative_function", "kind",
                           "kind_label", "status", "id", "review_id",
                           "original_review_id", "original_session_id",
                           "attempt_id", "session_id", "pair_id"):
                    return value
                return _redact(value, internal, alts) if internal else value
            if isinstance(value, dict):
                return {
                    k: clean(v, k) for k, v in value.items()
                    if k not in ("expression", "target", "alternatives")
                }
            if isinstance(value, list):
                return [clean(item, key) for item in value]
            return value
        out = clean(out)
        out["expression_hidden"] = True
    if source.get("kind") == "transfer":
        card = source.get("card") if isinstance(source.get("card"), dict) else {}
        for key in ("title", "goal", "role", "opener", "hint", "situation",
                    "prompt", "scenario", "brief", "ammo", "objections", "useful"):
            if key in card:
                out[key] = card[key]
        out["card"] = dict(card)
        out["visible_card"] = dict(card)
        out["transfer_id"] = source.get("id")
        out["session_ready"] = bool(source.get("session_id"))
        out["start_available"] = bool(
            source.get("status") == "ready" and not source.get("session_id")
        )
    else:
        card = source.get("card") if isinstance(source.get("card"), dict) else {}
        if card:
            out["card"] = dict(card)
            out["visible_card"] = dict(card)
        out["second_attempt_id"] = source.get("id")
    out["retry_available"] = source.get("status") == "failed"
    out["answer_available"] = bool(source.get("answer") or source.get("quote"))
    out["links"] = {
        "original_review_id": source.get("review_id"),
        "original_session_id": source.get("original_session_id"),
        "attempt_id": source.get("id"),
        "session_id": source.get("session_id"),
        "pair_id": out["pair_id"],
        "reference": {
            "review_id": source.get("review_id"),
            "session_id": source.get("original_session_id"),
        },
    }
    out["reference"] = {
        "review_id": source.get("review_id"),
        "session_id": source.get("original_session_id"),
    }
    out["source_review_id"] = source.get("review_id")
    out["original_id"] = source.get("review_id")
    if out.get("status") == "failed" and source.get("_expression"):
        out["error_detail"] = _redact(
            out.get("error_detail") or "", source.get("_expression"),
            source.get("_alternatives") or (),
        )
    return out


def _linked_review(store_obj, attempt, all_reviews=None):
    if not attempt.get("session_id"):
        return None
    if all_reviews is None:
        all_reviews = store_obj.list_reviews()
    return _find_review_for_session(all_reviews, attempt["session_id"])


def _attempt_view(store_obj, review, attempt, *, all_reviews, targetU= None,
                  alternatives=None, function=None, session_original=None):
    target = targetU if targetU is not None else attempt.get("_expression")
    alternatives = _clean_alternatives(
        alternatives, attempt.get("_alternatives"), attempt.get("alternatives"),
    )
    function = function or attempt.get("function")
    public = _public_attempt(store_obj, attempt, review=review, all_reviews=all_reviews)
    session = store_obj.get_session(attempt["session_id"]) if attempt.get("session_id") else None
    linked = _linked_review(store_obj, attempt, all_reviews)
    info = {"quote": "", "turn": None, "max_clue": 0, "aids": 0, "hint_used": False}
    card = attempt.get("card") if isinstance(attempt.get("card"), dict) else {}
    if attempt.get("kind") == "second_attempt" and session is not None:
        item = None
        index = None
        if linked is not None:
            index, item = _select_item(linked, target, alternatives)
        info = _session_clue_info(session, linked, target, alternatives, item=item, index=index)
        if not info["quote"] and session:
            turns = _turns(session)
            for row in reversed(turns):
                if row["author"] == "user" and row["content"].strip():
                    info["quote"] = row["content"]
                    info["turn"] = row["position"]
                    break
    elif attempt.get("kind") == "transfer":
        if session is not None:
            info = _session_clue_info(session, linked, target, alternatives)
        if not info["quote"] and attempt.get("quote"):
            info["quote"] = attempt.get("quote")
    # Si el intento guardó una respuesta explícita o una evaluación, mandan.
    if attempt.get("answer") or attempt.get("quote"):
        info["quote"] = attempt.get("answer", attempt.get("quote", info["quote"]))
    for key in ("max_clue", "aids", "hint_used"):
        if attempt.get(key) not in (None, 0, False) or (key == "aids" and attempt.get(key) == 0):
            if attempt.get(key) is not None:
                info[key] = attempt[key]
    if attempt.get("hint_used") and not info.get("hint_used"):
        info["hint_used"] = True
        if not info.get("max_clue"):
            info["max_clue"] = int(attempt.get("max_clue") or 1)
    if info["quote"]:
        public["quote"] = info["quote"]
        public["answer"] = info["quote"]
        public["turn"] = info.get("turn")
        public["citation"] = {
            "turn": info.get("turn"),
            "session_id": attempt.get("session_id"),
            "review_id": linked.get("id") if isinstance(linked, dict) else None,
            "content": info["quote"],
        }
    public["max_clue"] = int(info.get("max_clue") or 0)
    public["aids"] = int(info.get("aids") or 0)
    public["hint_used"] = bool(info.get("hint_used"))
    public["used_hint"] = bool(info.get("hint_used"))
    public["aid"] = {
        "used": bool(info.get("hint_used")),
        "hint_used": bool(info.get("hint_used")),
        "max_clue": int(info.get("max_clue") or 0),
        "aids": int(info.get("aids") or 0),
        "label": (
            "Pista máxima" if int(info.get("max_clue") or 0) >= 3
            else "Pista de ayuda" if int(info.get("max_clue") or 0) == 2
            else "Pista breve" if int(info.get("max_clue") or 0) == 1
            else "Con ayuda" if info.get("hint_used")
            else "Sin pista"
        ),
    }
    public["linked_review_id"] = linked.get("id") if isinstance(linked, dict) else None
    if attempt.get("result"):
        public["result"] = attempt.get("result")
        public["communicative_result"] = attempt.get("communicative_result")
        public["evaluation"] = attempt.get("result")
        for key in ("ok", "achieved", "used_expression", "used_alternative",
                    "alternative_used", "accepted_alternative", "matched_text",
                    "spontaneous", "assisted", "opportunity", "has_opportunity",
                    "no_opportunity", "insufficient_opportunity", "forgotten",
                    "conclusion", "sufficient_evidence", "evidence_kind"):
            if key in attempt:
                public[key] = attempt.get(key)
    elif info["quote"] and attempt.get("status") != "failed":
        eval_result = evaluate_attempt(
            target, info["quote"], alternatives,
            hint_used=info.get("hint_used"), max_clue=info.get("max_clue", 0),
            aids=info.get("aids", 0),
            scene=card or attempt.get("_scene") or _original_scene(review, session_original),
            function=function, opener=card.get("opener", ""),
            explicit_opportunity=(
                attempt.get("opportunity")
                if isinstance(attempt.get("opportunity"), bool) else None
            ),
        )
        public["result"] = eval_result
        public["evaluation"] = eval_result
        public["communicative_result"] = eval_result["communicative_result"]
        for key in ("ok", "achieved", "used_expression", "used_alternative",
                    "alternative_used", "accepted_alternative", "matched_text",
                    "spontaneous", "assisted", "opportunity", "has_opportunity",
                    "no_opportunity", "insufficient_opportunity", "forgotten",
                    "conclusion", "sufficient_evidence", "evidence_kind"):
            public[key] = eval_result.get(key)
    else:
        public["communicative_result"] = attempt.get("communicative_result") or "pending"
    return public


def _original_view(store_obj, review, session, target, alternatives, function):
    index, item = _select_item(review, target, alternatives)
    info = _session_clue_info(session, review, target, alternatives, item=item, index=index)
    quote = info["quote"]
    scene = _original_scene(review, session)
    # La revisión original ya era una práctica con oportunidad, salvo marca
    # explícita en contra en la sesión/revisión o si no hubo turno del alumno.
    explicit = None
    for candidate in (review, session):
        if isinstance(candidate, dict):
            for key in ("opportunity", "has_opportunity", "no_opportunity"):
                if key in candidate and candidate[key] is not None:
                    if key == "no_opportunity":
                        explicit = not _truthy(candidate[key])
                    else:
                        explicit = _boolean(candidate[key])
                    break
            if explicit is not None:
                break
    if explicit is None:
        turns = _turns(session)
        has_user = any(row["author"] == "user" and row["content"].strip() for row in turns)
        explicit = True if (has_user or quote) else detect_opportunity(
            scene, target=target, function=function,
        )["available"]
    result = evaluate_attempt(
        target, quote, alternatives,
        hint_used=info.get("hint_used"), max_clue=info.get("max_clue", 0),
        aids=info.get("aids", 0), scene=scene, function=function,
        opener=scene.get("opener", ""), explicit_opportunity=explicit,
    )
    return {
        "review_id": review.get("id"),
        "session_id": review.get("session_id"),
        "quote": quote,
        "corrected": info.get("corrected"),
        "turn": info.get("turn"),
        "max_clue": int(info.get("max_clue") or 0),
        "aids": int(info.get("aids") or 0),
        "hint_used": bool(info.get("hint_used")),
        "used_hint": bool(info.get("hint_used")),
        "aid": {
            "used": bool(info.get("hint_used")),
            "hint_used": bool(info.get("hint_used")),
            "max_clue": int(info.get("max_clue") or 0),
            "aids": int(info.get("aids") or 0),
        },
        "result": result,
        "evaluation": result,
        "communicative_result": result["communicative_result"],
        "ok": result["ok"],
        "achieved": result["achieved"],
        "used_expression": result["used_expression"],
        "used_alternative": result["used_alternative"],
        "accepted_alternative": result["accepted_alternative"],
        "alternative_used": result["alternative_used"],
        "matched_text": result["matched_text"],
        "spontaneous": result["spontaneous"],
        "assisted": result["assisted"],
        "opportunity": result["opportunity"],
        "has_opportunity": result["has_opportunity"],
        "no_opportunity": result["no_opportunity"],
        "insufficient_opportunity": result["insufficient_opportunity"],
        "forgotten": result["forgotten"],
        "conclusion": result["conclusion"],
        "sufficient_evidence": result["sufficient_evidence"],
        "evidence_kind": result["evidence_kind"],
        "item_index": index,
        "item": item if isinstance(item, dict) else None,
    }


def _comparison(original, second, transfer):
    def side(view):
        if not view:
            return None
        return {
            "id": view.get("id") or view.get("review_id"),
            "review_id": view.get("review_id"),
            "session_id": view.get("session_id"),
            "quote": view.get("quote", ""),
            "turn": view.get("turn"),
            "hint_used": bool(view.get("hint_used")),
            "max_clue": int(view.get("max_clue") or 0),
            "aids": int(view.get("aids") or 0),
            "aid": view.get("aid"),
            "communicative_result": view.get("communicative_result"),
            "used_expression": view.get("used_expression"),
            "used_alternative": view.get("used_alternative"),
            "accepted_alternative": view.get("accepted_alternative"),
            "spontaneous": view.get("spontaneous"),
            "assisted": view.get("assisted"),
            "opportunity": view.get("opportunity"),
            "no_opportunity": view.get("no_opportunity"),
            "forgotten": view.get("forgotten"),
            "conclusion": view.get("conclusion"),
            "evidence_kind": view.get("evidence_kind"),
        }

    first = side(original)
    second_side = side(second)
    transfer_side = side(transfer)
    changes = {}
    if first and second_side:
        changes = {
            "quote_changed": first["quote"] != second_side["quote"],
            "aid_changed": first["hint_used"] != second_side["hint_used"],
            "result_changed": first["communicative_result"] != second_side["communicative_result"],
            "expression_used": bool(second_side["used_expression"] and not first["used_expression"]),
            "alternative_accepted": bool(second_side["accepted_alternative"]),
            "spontaneous": bool(second_side["spontaneous"]),
            "assisted": bool(second_side["assisted"]),
        }
    return {
        "first_attempt": first,
        "second_attempt": second_side,
        "transfer": transfer_side,
        "transfer_attempt": transfer_side,
        "first": first,
        "second": second_side,
        "quotes": {
            "first": first["quote"] if first else "",
            "second": second_side["quote"] if second_side else (
                transfer_side["quote"] if transfer_side else ""
            ),
            "transfer": transfer_side["quote"] if transfer_side else "",
        },
        "aids": {
            "first": first["aid"] if first else None,
            "second": second_side["aid"] if second_side else None,
            "transfer": transfer_side["aid"] if transfer_side else None,
        },
        "communicative_results": {
            "first": first["communicative_result"] if first else None,
            "second": second_side["communicative_result"] if second_side else None,
            "transfer": transfer_side["communicative_result"] if transfer_side else None,
        },
        "quote_first": first["quote"] if first else "",
        "quote_second": second_side["quote"] if second_side else (
            transfer_side["quote"] if transfer_side else ""
        ),
        "aid_first": first["aid"] if first else None,
        "aid_second": second_side["aid"] if second_side else (
            transfer_side["aid"] if transfer_side else None
        ),
        "result_first": first["communicative_result"] if first else None,
        "result_second": second_side["communicative_result"] if second_side else (
            transfer_side["communicative_result"] if transfer_side else None
        ),
        "changes": changes,
        "side_by_side": [
            {"role": "first", "label": "Primer intento", **(first or {})},
            {"role": "second", "label": "Segundo intento", **(second_side or {})},
            {"role": "transfer", "label": "Transferencia", **(transfer_side or {})},
        ],
    }


def decorate_review(store_obj, review, attempts=None, *, all_reviews=None):
    """Añade enlaces, segundo intento, transferencia y comparación a una revisión."""
    if not isinstance(review, dict):
        return review
    review_id = review.get("id")
    session_id = review.get("session_id")
    if attempts is None:
        attempts = store_obj.list_transfer_attempts(review_id=review_id)
    if all_reviews is None:
        all_reviews = store_obj.list_reviews()
    related = [row for row in attempts if row.get("review_id") == review_id]
    related.sort(key=lambda row: (row.get("created_at") or 0, row.get("id") or ""))
    session = store_obj.get_session(session_id) if session_id else None
    first_related = next((row for row in related if row.get("review_id") == review_id), None)
    body = {}
    target = ""
    alternatives = []
    function = None
    if first_related:
        target = first_related.get("_expression") or ""
        alternatives = _clean_alternatives(first_related.get("_alternatives"))
        function = first_related.get("function")
    if not target:
        # Reconstruye objetivo/alternativas desde la revisión y su sesión.
        target = first_text(
            next((item.get("phrase") for item in review.get("items") or []
                  if isinstance(item, dict) and item.get("phrase")), ""),
            (session or {}).get("target"),
        )
    if not target:
        target = first_text(review.get("focus"), review.get("title"))
    if not target:
        target = "objective"
    target, alternatives, _selected, _index = _resolve_target_for_store(
        store_obj, review, session, {"expression": target, "alternatives": alternatives},
    )
    function = function or function_category(target, review.get("focus"), review.get("goal"))
    original = _original_view(store_obj, review, session, target, alternatives, function)
    second_rows = [row for row in related if row.get("kind") == "second_attempt"]
    transfer_rows = [row for row in related if row.get("kind") == "transfer"]
    second_public = [
        _attempt_view(store_obj, review, row, all_reviews=all_reviews,
                      targetU=target, alternatives=alternatives,
                      function=function, session_original=session)
        for row in second_rows
    ]
    transfer_public = [
        _attempt_view(store_obj, review, row, all_reviews=all_reviews,
                      targetU=target, alternatives=alternatives,
                      function=function, session_original=session)
        for row in transfer_rows
    ]
    second = second_public[-1] if second_public else None
    transfer = transfer_public[-1] if transfer_public else None
    comparison = _comparison(original, second, transfer)
    # Esta revisión también puede ser la del segundo intento o la transferencia:
    # conserva la referencia original enlazada.
    origin_attempt = None
    if session_id:
        candidates = [
            row for row in attempts
            if row.get("session_id") == session_id
        ]
        if candidates:
            candidates.sort(key=lambda row: (row.get("created_at") or 0,
                                             row.get("id") or ""))
            origin_attempt = candidates[-1]
    linked_review_ids = [review_id]
    for public_attempt in (second, transfer):
        if isinstance(public_attempt, dict) and public_attempt.get("linked_review_id"):
            if public_attempt["linked_review_id"] not in linked_review_ids:
                linked_review_ids.append(public_attempt["linked_review_id"])
    links = {
        "review_id": review_id,
        "original_review_id": review_id,
        "original_session_id": session_id,
        "second_attempt_id": second.get("id") if second else None,
        "second_attempt_session_id": second.get("session_id") if second else None,
        "second_attempt_review_id": second.get("linked_review_id") if second else None,
        "transfer_id": transfer.get("id") if transfer else None,
        "transfer_session_id": transfer.get("session_id") if transfer else None,
        "transfer_review_id": transfer.get("linked_review_id") if transfer else None,
        "linked_attempt_ids": [row.get("id") for row in related if row.get("id")],
        "linked_review_ids": linked_review_ids,
        "linked_session_ids": [sid for sid in [
            session_id,
            second.get("session_id") if second else None,
            transfer.get("session_id") if transfer else None,
        ] if sid],
        "pair_id": review_id,
    }
    if origin_attempt is not None:
        links["origin_attempt_id"] = origin_attempt.get("id")
        links["origin_kind"] = origin_attempt.get("kind")
        links["origin_review_id"] = origin_attempt.get("review_id")
        links["origin_session_id"] = origin_attempt.get("original_session_id")
        links["original_review_id"] = origin_attempt.get("review_id")
        links["original_session_id"] = origin_attempt.get("original_session_id")
        if origin_attempt.get("kind") == "second_attempt":
            links["second_attempt_id"] = origin_attempt.get("id")
            links["second_attempt_session_id"] = session_id
        elif origin_attempt.get("kind") == "transfer":
            links["transfer_id"] = origin_attempt.get("id")
            links["transfer_session_id"] = session_id
    decorated = dict(review)
    decorated["links"] = links
    decorated["transfer_links"] = links
    decorated["linked_attempt_ids"] = links["linked_attempt_ids"]
    decorated["second_attempt_id"] = links["second_attempt_id"]
    decorated["transfer_id"] = links["transfer_id"]
    decorated["attempts"] = second_public + transfer_public
    decorated["second_attempt"] = second
    decorated["second_attempts"] = second_public
    decorated["transfer"] = transfer
    decorated["transfers"] = transfer_public
    decorated["comparison"] = comparison
    decorated["original_reference"] = original
    if origin_attempt is not None:
        decorated["original_review_id"] = origin_attempt.get("review_id")
        decorated["original_session_id"] = origin_attempt.get("original_session_id")
        decorated["origin_attempt_id"] = origin_attempt.get("id")
        decorated["origin_kind"] = origin_attempt.get("kind")
    return decorated


def decorate_state(store_obj, state: dict, *, reviews=None) -> dict:
    """Decora las revisiones de ``state_payload`` y devuelve el documento raíz."""
    all_reviews = reviews if reviews is not None else store_obj.list_reviews()
    attempts = store_obj.list_transfer_attempts()
    for key in ("history", "pending"):
        rows = state.get(key)
        if not isinstance(rows, list):
            continue
        state[key] = [
            decorate_review(store_obj, review, attempts, all_reviews=all_reviews)
            if isinstance(review, dict) else review
            for review in rows
        ]
    return build_payload(store_obj, reviews=all_reviews, attempts=attempts,
                         state=state)


def public_attempt(store_obj, attempt, *, reviews=None):
    if attempt is None:
        return None
    review = store_obj.get_review(attempt["review_id"]) if attempt.get("review_id") else None
    all_reviews = reviews if reviews is not None else store_obj.list_reviews()
    if review is None:
        return _public_attempt(store_obj, attempt, review=review, all_reviews=all_reviews)
    session = store_obj.get_session(review.get("session_id")) if review.get("session_id") else None
    target = first_text(
        attempt.get("_expression"),
        next((item.get("phrase") for item in review.get("items") or []
              if isinstance(item, dict) and item.get("phrase")), ""),
        (session or {}).get("target"),
        review.get("focus"),
    )
    alternatives = _clean_alternatives(attempt.get("_alternatives"))
    if not target:
        target = "objective"
    function = attempt.get("function") or function_category(target, review.get("focus"))
    return _attempt_view(store_obj, review, attempt, all_reviews=all_reviews,
                         targetU=target, alternatives=alternatives,
                         function=function, session_original=session)


def build_payload(store_obj, *, reviews=None, attempts=None, state=None,
                  review_id=None, session_id=None, attempt_id=None) -> dict:
    if reviews is None:
        reviews = store_obj.list_reviews()
    if attempts is None:
        attempts = store_obj.list_transfer_attempts()
    source_reviews = list(reviews)
    for key in ("history", "pending"):
        if isinstance((state or {}).get(key), list):
            for review in state[key]:
                if isinstance(review, dict) and not any(
                    row.get("id") == review.get("id") for row in source_reviews
                ):
                    source_reviews.append(review)
    if review_id is None and session_id is None and attempt_id is not None:
        row = store_obj.get_transfer_attempt(str(attempt_id))
        if row is None:
            # Algunos clientes usan ?id= con el id de la revisión original.
            review_hint = store_obj.get_review(str(attempt_id))
            if review_hint is not None:
                review_id = review_hint.get("id")
                related = [
                    row for row in attempts if row.get("review_id") == review_id
                ]
                if related:
                    related.sort(key=lambda item: (
                        item.get("created_at") or 0, item.get("updated_at") or 0,
                        item.get("id") or "",
                    ))
                    attempt_id = related[-1].get("id")
                else:
                    attempt_id = None
            else:
                raise TransferError("No existe el intento vinculado %s." % attempt_id,
                                    code="transfer_not_found", status=404)
        else:
            review_id = row.get("review_id")
    selected_review = None
    if review_id is not None or session_id is not None:
        selected_review = _resolve_review(
            store_obj, review_id=review_id, session_id=session_id,
        )
        selected_review = next(
            (row for row in source_reviews if row.get("id") == selected_review.get("id")),
            selected_review,
        )
    if selected_review is not None:
        decorated = decorate_review(store_obj, selected_review, attempts,
                                    all_reviews=source_reviews)
        result = {
            "ok": True,
            "review_id": decorated.get("id"),
            "session_id": decorated.get("session_id"),
            "review": decorated,
            "reviews": [decorated],
            "links": decorated.get("links"),
            "transfer_links": decorated.get("links"),
            "attempts": decorated.get("attempts"),
            "second_attempt": decorated.get("second_attempt"),
            "second_attempts": decorated.get("second_attempts"),
            "transfer": decorated.get("transfer"),
            "transfers": decorated.get("transfers"),
            "comparison": decorated.get("comparison"),
            "original_reference": decorated.get("original_reference"),
            "linked_attempt_ids": decorated.get("linked_attempt_ids"),
        }
        if attempt_id is not None:
            target_attempt = next(
                (row for row in decorated.get("attempts") or []
                 if row.get("id") == str(attempt_id)), None,
            )
            if target_attempt is None:
                raise TransferError("No existe el intento vinculado %s." % attempt_id,
                                    code="transfer_not_found", status=404)
            result["attempt"] = target_attempt
            result["selected"] = target_attempt
            result["transfer_id"] = target_attempt.get("id")
        return result
    decorated_reviews = [
        decorate_review(store_obj, review, attempts, all_reviews=source_reviews)
        if isinstance(review, dict) else review
        for review in source_reviews
    ]
    all_public = []
    by_review = {}
    links_by_review = {}
    comparisons = {}
    for review in decorated_reviews:
        if not isinstance(review, dict):
            continue
        rid = review.get("id")
        by_review[rid] = review
        links_by_review[rid] = review.get("links")
        comparisons[rid] = review.get("comparison")
        for attempt in review.get("attempts") or []:
            if attempt and not any(row.get("id") == attempt.get("id")
                                   for row in all_public):
                all_public.append(attempt)
    transfers = [row for row in all_public if row.get("kind") == "transfer"]
    second_attempts = [row for row in all_public if row.get("kind") == "second_attempt"]
    return {
        "ok": True,
        "reviews": decorated_reviews,
        "by_review": by_review,
        "links": links_by_review,
        "review_links": links_by_review,
        "comparisons": comparisons,
        "comparison_by_review": comparisons,
        "attempts": all_public,
        "transfers": transfers,
        "second_attempts": second_attempts,
        "counts": {
            "attempts": len(all_public),
            "transfers": len(transfers),
            "second_attempts": len(second_attempts),
        },
    }


def payload(store_obj, *, review_id=None, session_id=None, attempt_id=None,
            kind=None) -> dict:
    doc = build_payload(store_obj, review_id=review_id, session_id=session_id,
                        attempt_id=attempt_id)
    if kind:
        normalized = _normalize_kind(kind)
        if normalized is None:
            raise TransferError("El tipo de intento no es válido.",
                                code="invalid_query", status=400)
        doc["attempts"] = [row for row in doc.get("attempts") or []
                           if row.get("kind") == normalized]
        doc["transfers"] = [row for row in doc["attempts"]
                            if row.get("kind") == "transfer"]
        doc["second_attempts"] = [row for row in doc["attempts"]
                                  if row.get("kind") == "second_attempt"]
        if "transfer" in doc:
            doc["transfer"] = next((row for row in doc["transfers"]), None)
        if "second_attempt" in doc:
            doc["second_attempt"] = next((row for row in doc["second_attempts"]), None)
    return doc


# --- persistencia de intentos -----------------------------------------------

def _attempt_fields(target, alternatives, function) -> dict:
    return {
        "_expression": target,
        "_alternatives": _clean_alternatives(alternatives),
        "_function": function,
        "function": function_category(target, function),
        "communicative_function": function_category(target, function),
    }


def _public_extra(store_obj, attempt, review=None, all_reviews=None) -> dict:
    public = public_attempt(store_obj, attempt) if review is not None else None
    if public is None:
        public = _public_attempt(store_obj, attempt, review=review,
                                 all_reviews=all_reviews)
    return public


def _record_answer_attempt(store_obj, review, attempt, body, now):
    target = attempt.get("_expression") or ""
    card_row = evidence.find_card(store_obj.list_cards(), target) if target else None
    alternatives = _clean_alternatives(
        attempt.get("_alternatives"), body.get("alternatives"),
        body.get("valid_alternatives"), body.get("synonyms"),
        card_row.get("alternatives") if isinstance(card_row, dict) else None,
    )
    if alternatives and not attempt.get("_alternatives"):
        attempt = dict(attempt)
        attempt["_alternatives"] = alternatives
    function = attempt.get("function") or function_category(target, review.get("focus"))
    session = store_obj.get_session(attempt["session_id"]) if attempt.get("session_id") else None
    card = attempt.get("card") if isinstance(attempt.get("card"), dict) else {}
    raw_answer = None
    for key in ("answer", "text", "response", "quote", "content"):
        if body.get(key) is not None:
            raw_answer = body.get(key)
            break
    if raw_answer is None:
        # Sin respuesta explícita se toma el último turno del alumno de la sesión.
        if session is not None:
            for row in reversed(_turns(session)):
                if row["author"] == "user" and row["content"].strip():
                    raw_answer = row["content"]
                    break
    answer = _text_value(raw_answer, required=False, label="respuesta")
    if answer and len(answer) > MAX_TEXT:
        raise TransferError("La respuesta supera el límite de %d caracteres." % MAX_TEXT)
    if not answer and attempt.get("answer") and not (
        _truthy(body.get("correct")) or _truthy(body.get("reevaluate"))
    ):
        # Doble envío o recarga del intento ya respondido: resultado original.
        current = store_obj.get_transfer_attempt(attempt["id"])
        if current is not None:
            return current, True
    # Idempotencia de doble envío: si ya estaba completed con misma respuesta.
    if attempt.get("status") == "completed" and attempt.get("answer") is not None:
        if not (_truthy(body.get("correct")) or _truthy(body.get("reevaluate"))):
            if not answer or answer == attempt.get("answer"):
                current = store_obj.get_transfer_attempt(attempt["id"])
                if current is not None:
                    return current, True
    # Pista / ayuda declarada en el intento o en la sesión.
    hint_used = bool(attempt.get("hint_used") or attempt.get("used_hint"))
    max_clue = int(attempt.get("max_clue") or 0)
    aids = int(attempt.get("aids") or 0)
    for key in ("hint_used", "used_hint", "used_aid", "used_help", "solution_shown"):
        if key in body and _truthy(body.get(key)):
            hint_used = True
    if _truthy(body.get("solution_shown")):
        hint_used = True
        max_clue = max(max_clue, 3)
    for key in ("max_clue", "clue", "hint_level", "clue_level", "hint"):
        if key in body and body.get(key) is not None:
            level = evidence.normalize_clue(body.get(key))
            if level is not None:
                max_clue = max(max_clue, level)
                if level > 0:
                    hint_used = True
    if "aids" in body and body.get("aids") is not None:
        try:
            aids = max(0, int(body.get("aids")))
        except (TypeError, ValueError) as exc:
            raise TransferError("aids debe ser un entero no negativo.") from exc
        if aids > 0:
            hint_used = True
    if session is not None:
        turns = _turns(session)
        clues = _clue_map(session)
        if clues:
            # Solo la pista del turno de la respuesta, si se puede localizar.
            quote_key = text.normalize(answer)
            found_turn = None
            for row in reversed(turns):
                if row["author"] == "user" and text.normalize(row["content"]) == quote_key:
                    found_turn = row["position"]
                    break
            if found_turn is not None and found_turn in clues:
                level = int(clues[found_turn] or 0)
                max_clue = max(max_clue, level)
                if level > 0:
                    hint_used = True
        if int(session.get("aids") or 0) > 0 and not clues:
            aids = max(aids, int(session.get("aids") or 0))
            if aids > 0:
                hint_used = True
    explicit = None
    if "no_opportunity" in body and body.get("no_opportunity") is not None:
        explicit = not _truthy(body.get("no_opportunity"))
    for key in ("opportunity", "has_opportunity", "offered_opportunity"):
        if key in body and body.get(key) is not None:
            explicit = _boolean(body.get(key))
            break
    if explicit is None and isinstance(attempt.get("opportunity"), bool):
        explicit = attempt.get("opportunity")
    scene = card or attempt.get("_scene") or _original_scene(review, session)
    opp_detail = detect_opportunity(scene, target=target, function=function,
                                    explicit=explicit)
    opportunity = bool(opp_detail.get("available"))
    opener = card.get("opener", "")
    if not opener and session is not None:
        opener = _original_scene(review, session).get("opener", "")
    context_text = _scene_text(scene)
    result = evaluate_attempt(
        target, answer, alternatives, hint_used=hint_used, max_clue=max_clue,
        aids=aids, scene=scene, function=function, opener=opener,
        context=context_text, opportunity_detail=opp_detail,
    )
    # Evidencia opcional en Mi inglés, solo si existe una tarjeta para la expresión.
    saved_evidence = None
    evidence_record = result.get("evidence")
    if evidence_record and result.get("evidence_kind") in evidence.KINDS:
        card_row = card_row or evidence.find_card(store_obj.list_cards(), target)
        if card_row is not None:
            ev_id = evidence.evidence_id("rf31", attempt["id"], result["evidence_kind"])
            existing = store_obj.get_evidence(ev_id)
            if existing is not None:
                saved_evidence = existing
            else:
                record = {
                    "id": ev_id,
                    "card_id": card_row["id"],
                    "phrase": card_row.get("phrase", target),
                    "kind": result["evidence_kind"],
                    "occurred_at": now,
                    "session_id": attempt.get("session_id") or review.get("session_id"),
                    "turn": None,
                    "task_type": "transferencia" if attempt.get("kind") == "transfer"
                    else "segundo_intento",
                    "max_clue": int(result.get("max_clue") or 0),
                    "origin": (evidence_record.get("origin") or "observed"),
                    "status": "confirmed",
                    "quote": answer,
                    "note": _KIND_LABELS.get(attempt.get("kind"), ""),
                    "outcome": result.get("communicative_result"),
                    "matched_text": result.get("matched_text"),
                    "used_expression": bool(result.get("used_expression")),
                }
                saved = store_obj.save_evidence(record, dedupe=True)
                saved_evidence = store_obj.get_evidence(saved["id"])
    updated = dict(attempt)
    updated.update({
        "status": "completed",
        "answer": answer,
        "quote": answer,
        "hint_used": bool(result.get("hint_used")),
        "used_hint": bool(result.get("hint_used")),
        "max_clue": int(result.get("max_clue") or 0),
        "aids": int(result.get("aids") or 0),
        "opportunity": bool(result.get("opportunity")),
        "no_opportunity": bool(result.get("no_opportunity")),
        "opportunity_detail": opp_detail,
        "result": result,
        "evaluation": result,
        "communicative_result": result.get("communicative_result"),
        "ok": result.get("ok"),
        "achieved": result.get("achieved"),
        "used_expression": result.get("used_expression"),
        "used_alternative": result.get("used_alternative"),
        "accepted_alternative": result.get("accepted_alternative"),
        "spontaneous": result.get("spontaneous"),
        "assisted": result.get("assisted"),
        "matched_text": result.get("matched_text"),
        "forgotten": result.get("forgotten"),
        "conclusion": result.get("conclusion"),
        "sufficient_evidence": result.get("sufficient_evidence"),
        "evidence_kind": result.get("evidence_kind"),
        "evidence": saved_evidence or evidence_record,
        "answered_at": now,
        "updated_at": now,
    })
    saved = store_obj.save_transfer_attempt(updated)
    current = store_obj.get_transfer_attempt(updated["id"])
    return current, False


def _create_session_for_attempt(store_obj, review, attempt, now, scene):
    session_id = attempt.get("session_id") or _stable_id("session", attempt["id"])
    existing = store_obj.get_session(session_id)
    if existing is not None:
        return session_id, existing
    original = store_obj.get_session(review.get("session_id")) if review.get("session_id") else None
    if attempt.get("kind") == "second_attempt":
        title = (original or {}).get("title") or review.get("title") or ""
        kind = (original or {}).get("kind") or review.get("kind") or ""
        goal = (original or {}).get("goal") or review.get("goal") or ""
        role = (original or {}).get("role") or ""
        tutor = bool((original or {}).get("tutor"))
        target = (original or {}).get("target") or attempt.get("_expression") or ""
        hint = (original or {}).get("hint") or ""
        opener = ""
        if original is not None:
            for row in _turns(original):
                if row["author"] == "assistant" and row["content"].strip():
                    opener = row["content"]
                    break
        if not opener:
            opener = (attempt.get("context") or {}).get("opener", "")
    else:
        card = scene.get("card") if isinstance(scene, dict) else {}
        title = card.get("title") or "Nueva situación"
        kind = "Transferencia"
        goal = card.get("goal") or ""
        role = card.get("role") or ""
        tutor = False
        target = attempt.get("_expression") or ""
        hint = card.get("hint") or ""
        opener = card.get("opener") or ""
    turns = []
    if opener:
        turns.append({
            "author": "assistant", "content": opener,
            "model": None, "ms": None, "created_at": now,
        })
    data = {
        "id": session_id,
        "title": title,
        "kind": kind,
        "goal": goal,
        "role": role,
        "tutor": tutor,
        "target": target,
        "hint": hint,
        "draft": "",
        "aids": 0,
        "status": "open",
        "created_at": now,
        "updated_at": now,
        "turns": turns,
    }
    store_obj.save_session(data)
    return session_id, store_obj.get_session(session_id)


def create_second_attempt(store_obj, body=None, now=None) -> dict:
    body = body if isinstance(body, dict) else {}
    moment = _now(now if now is not None else body.get("now"))
    review = _resolve_review(
        store_obj,
        review_id=body.get("review_id") or body.get("original_review_id")
        or body.get("review") or body.get("source_review_id") or body.get("id"),
        session_id=body.get("session_id") or body.get("original_session_id"),
    )
    original = store_obj.get_session(review.get("session_id")) if review.get("session_id") else None
    target, alternatives, _item, _index = _resolve_target_for_store(
        store_obj, review, original, body,
    )
    function = function_category(target, review.get("focus"), review.get("goal"))
    target_key = text.normalize(target)
    attempt_id = _identifier(
        body.get("attempt_id") or body.get("new_attempt_id") or body.get("link_id"),
        "attempt_id", required=False,
    ) or _stable_id("attempt", review["id"], "second_attempt", target_key)
    existing = store_obj.get_transfer_attempt(attempt_id)
    if existing is not None and existing.get("status") != "failed":
        public = public_attempt(store_obj, existing)
        session = (store_obj.get_session(existing["session_id"])
                   if existing.get("session_id") else None)
        return {
            "ok": True,
            "review_id": review["id"],
            "original_review_id": review["id"],
            "original_session_id": review.get("session_id"),
            "attempt": public,
            "second_attempt": public,
            "transfer_attempt": public,
            "session": session,
            "duplicate": True,
            "links": public.get("links") if public else None,
            "review": public.get("links", {}).get("original_review_id"),
        }
    context = {
        "title": (original or {}).get("title") or review.get("title") or "",
        "kind": (original or {}).get("kind") or review.get("kind") or "",
        "goal": (original or {}).get("goal") or review.get("goal") or "",
        "role": (original or {}).get("role") or "",
        "tutor": bool((original or {}).get("tutor")),
        "target": (original or {}).get("target") or target,
        "hint": (original or {}).get("hint") or "",
    }
    for row in _turns(original):
        if row["author"] == "assistant" and row["content"].strip():
            context["opener"] = row["content"]
            break
    if not context.get("opener"):
        context["opener"] = ""
    attempt = {
        "id": attempt_id,
        "review_id": review["id"],
        "original_session_id": review.get("session_id"),
        "kind": "second_attempt",
        "status": "ready",
        "session_id": None,
        "pair_id": review["id"],
        "previous_attempt_id": review["id"],
        "objective": context["goal"],
        "goal": context["goal"],
        "context": context,
        "card": {
            "title": context["title"],
            "goal": context["goal"],
            "role": context["role"],
            "opener": context["opener"],
            "hint": context["hint"],
            "situation": context["goal"],
            "prompt": context["goal"],
            "scenario": context["goal"],
        },
        "original_reference": {
            "review_id": review["id"],
            "session_id": review.get("session_id"),
        },
        "created_at": existing.get("created_at", moment) if existing else moment,
        "updated_at": moment,
        **_attempt_fields(target, alternatives, function),
    }
    session_id, session = _create_session_for_attempt(
        store_obj, review, attempt, moment, {"card": attempt["card"]},
    )
    attempt["session_id"] = session_id
    attempt["context"]["session_id"] = session_id
    if existing is not None:
        # Reintento del mismo enlace fallido/caducado: no duplica el intento.
        attempt["id"] = existing["id"]
    store_obj.save_transfer_attempt(attempt)
    current = store_obj.get_transfer_attempt(attempt["id"])
    public = public_attempt(store_obj, current)
    return {
        "ok": True,
        "review_id": review["id"],
        "original_review_id": review["id"],
        "original_session_id": review.get("session_id"),
        "attempt": public,
        "second_attempt": public,
        "transfer_attempt": public,
        "session": session,
        "duplicate": False,
        "links": public.get("links") if public else None,
    }


def propose_transfer(store_obj, body=None, generator=None, now=None) -> dict:
    body = body if isinstance(body, dict) else {}
    moment = _now(now if now is not None else body.get("now"))
    review = _resolve_review(
        store_obj,
        review_id=body.get("review_id") or body.get("original_review_id")
        or body.get("review") or body.get("source_review_id") or body.get("id"),
        session_id=body.get("session_id") or body.get("original_session_id"),
    )
    original = store_obj.get_session(review.get("session_id")) if review.get("session_id") else None
    target, alternatives, item, item_index = _resolve_target_for_store(
        store_obj, review, original, body,
    )
    function = body.get("function") or body.get("communicative_function") or review.get("focus")
    category = function_category(target, function, review.get("goal"))
    cue = first_text(
        body.get("cue"), body.get("safe_cue"),
        (item or {}).get("cue") if isinstance(item, dict) else "",
    )
    target_key = text.normalize(target)
    attempt_id = _identifier(
        body.get("attempt_id") or body.get("new_attempt_id") or body.get("link_id"),
        "attempt_id", required=False,
    ) or _stable_id("attempt", review["id"], "transfer", target_key)
    existing = store_obj.get_transfer_attempt(attempt_id)
    force_new = _truthy(body.get("force_new") or body.get("new") or body.get("regenerate"))
    if existing is not None and existing.get("status") in ("ready", "completed") and not force_new:
        public = public_attempt(store_obj, existing)
        session = (store_obj.get_session(existing["session_id"])
                   if existing.get("session_id") else None)
        return {
            "ok": True,
            "review_id": review["id"],
            "original_review_id": review["id"],
            "original_session_id": review.get("session_id"),
            "attempt": public,
            "transfer": public,
            "transfer_attempt": public,
            "second_attempt": None,
            "session": session,
            "duplicate": True,
            "links": public.get("links") if public else None,
        }
    original_quote = _original_view(
        store_obj, review, original, target, alternatives, category,
    ).get("quote", "")
    context_text = first_text(
        body.get("context"), review.get("goal"), (original or {}).get("goal"),
        review.get("title"),
    )
    generation_payload = {
        "target": target,
        "expression": target,
        "alternatives": alternatives,
        "function": category,
        "function_description": review.get("focus") or review.get("goal"),
        "goal": review.get("goal"),
        "focus": review.get("focus"),
        "context": context_text,
        "original_quote": original_quote,
        "cue": cue,
        "review_id": review["id"],
        "original_session_id": review.get("session_id"),
        "item_index": item_index,
    }
    generator_fn = generator or generate_scene
    generation_attempts = int((existing or {}).get("generation_attempts") or 0) + 1
    base = {
        "id": attempt_id,
        "review_id": review["id"],
        "original_session_id": review.get("session_id"),
        "kind": "transfer",
        "status": "ready",
        "session_id": None,
        "pair_id": review["id"],
        "previous_attempt_id": review["id"],
        "objective": _redact(
            first_text(review.get("focus"), review.get("goal")), target, alternatives,
        ),
        "function_input": _redact(first_text(function), target, alternatives),
        "context": {
            "title": (original or {}).get("title") or review.get("title") or "",
            "kind": (original or {}).get("kind") or review.get("kind") or "",
            "goal": _redact(first_text((original or {}).get("goal"),
                                      review.get("goal")), target, alternatives),
            "role": _redact(first_text((original or {}).get("role")),
                            target, alternatives),
            "session_id": review.get("session_id"),
        },
        "original_reference": {
            "review_id": review["id"],
            "session_id": review.get("session_id"),
        },
        "cue": cue,
        "generation_attempts": generation_attempts,
        "created_at": existing.get("created_at", moment) if existing else moment,
        "updated_at": moment,
        **_attempt_fields(target, alternatives, category),
    }
    try:
        raw = generator_fn(generation_payload)
        scene = _normalize_scene(
            raw, target, alternatives, cue=cue, function=category,
            variant=int(body.get("variant") or (existing or {}).get("variant") or 0),
        )
    except Exception as exc:  # noqa: BLE001 - se persiste el fallo y se puede reintentar
        detail = getattr(exc, "detail", None) or str(exc) or "fallo de generación"
        code = getattr(exc, "code", None) or "generation_failed"
        status = getattr(exc, "status", None) or 502
        if status < 500 and code not in ("invalid_query",):
            status = 502
        failed = dict(base)
        failed.update({
            "status": "failed",
            "error_code": code if code not in ("invalid_transfer", "invalid_query")
            else "generation_failed",
            "error_detail": _redact(detail, target, alternatives)[:500],
            "updated_at": moment,
        })
        store_obj.save_transfer_attempt(failed)
        current = store_obj.get_transfer_attempt(attempt_id)
        public = public_attempt(store_obj, current)
        public["error_code"] = public.get("error_code") or "generation_failed"
        links = public.get("links")
        raise TransferError(
            public.get("error_detail") or "No se pudo generar la transferencia.",
            code=public.get("error_code") or "generation_failed",
            status=502,
            extra={
                "attempt": public,
                "transfer": public,
                "transfer_attempt": public,
                "review_id": review["id"],
                "original_review_id": review["id"],
                "links": links,
                "retry_available": True,
            },
        ) from exc
    card = scene["card"]
    attempt = dict(base)
    attempt.update({
        "status": "ready",
        "card": card,
        "visible_card": card,
        "title": card.get("title"),
        "goal": card.get("goal"),
        "role": card.get("role"),
        "opener": card.get("opener"),
        "hint": card.get("hint"),
        "situation": card.get("situation"),
        "prompt": card.get("prompt"),
        "scenario": card.get("scenario"),
        "brief": card.get("brief"),
        "ammo": card.get("ammo") or [],
        "objections": card.get("objections") or [],
        "useful": card.get("useful") or [],
        "revealed_solution": bool(scene.get("revealed_solution")),
        "reveals_solution": bool(scene.get("reveals_solution")),
        "opener_reveals": bool(scene.get("opener_reveals")),
        "revealed_fields": scene.get("revealed_fields") or [],
        "warning": scene.get("warning"),
        "safe_prompt": scene.get("safe_prompt"),
        "alternative_prompt": scene.get("alternative_prompt"),
        "safe_card": scene.get("safe_card"),
        "prompt_options": scene.get("prompt_options") or [],
        "opportunity": bool((scene.get("opportunity") or {}).get("available")),
        "opportunity_detail": scene.get("opportunity") or {},
        "error_code": None,
        "error_detail": None,
        "updated_at": moment,
    })
    if _truthy(body.get("start") or body.get("begin") or body.get("open")):
        session_id, session = _create_session_for_attempt(
            store_obj, review, attempt, moment, scene,
        )
        attempt["session_id"] = session_id
    else:
        session = None
    store_obj.save_transfer_attempt(attempt)
    current = store_obj.get_transfer_attempt(attempt["id"])
    public = public_attempt(store_obj, current)
    return {
        "ok": True,
        "review_id": review["id"],
        "original_review_id": review["id"],
        "original_session_id": review.get("session_id"),
        "attempt": public,
        "transfer": public,
        "transfer_attempt": public,
        "second_attempt": None,
        "session": session,
        "duplicate": False,
        "links": public.get("links") if public else None,
    }


def _find_attempt(store_obj, body) -> dict:
    attempt_id = (body.get("attempt_id") or body.get("attempt") or body.get("link_id")
                  or body.get("transfer_id"))
    if attempt_id:
        row = store_obj.get_transfer_attempt(str(attempt_id))
        if row is None:
            raise TransferError("No existe el intento vinculado %s." % attempt_id,
                                code="transfer_not_found", status=404)
        return row
    review_id = (body.get("review_id") or body.get("original_review_id")
                 or body.get("review") or body.get("source_review_id"))
    kind = _normalize_kind(body.get("kind"))
    if review_id:
        attempts = store_obj.list_transfer_attempts(review_id=str(review_id))
        if kind:
            attempts = [row for row in attempts if row.get("kind") == kind]
        if attempts:
            attempts.sort(key=lambda row: (row.get("created_at") or 0,
                                           row.get("updated_at") or 0,
                                           row.get("id") or ""))
            return attempts[-1]
        if kind == "second_attempt":
            return None
    raise TransferError("Falta el intento o la revisión indicada.",
                        code="invalid_transfer", status=422)


def _start_attempt(store_obj, body, now) -> dict:
    attempt = _find_attempt(store_obj, body)
    if attempt is None:
        created = create_second_attempt(store_obj, body, now=now)
        return created
    review = _resolve_review(store_obj, review_id=attempt["review_id"])
    if attempt.get("kind") == "second_attempt" and attempt.get("status") == "failed":
        created = create_second_attempt(store_obj, {**body, "review_id": review["id"]},
                                        now=now)
        created["retried"] = True
        return created
    if attempt.get("status") == "failed":
        # Intento de transferencia fallido: reintentar reutiliza el mismo id.
        return propose_transfer(
            store_obj, {**body, "review_id": review["id"], "attempt_id": attempt["id"],
                        "force_new": True},
            now=now,
        )
    if attempt.get("session_id") and store_obj.get_session(attempt["session_id"]):
        session = store_obj.get_session(attempt["session_id"])
        public = public_attempt(store_obj, attempt)
        return {
            "ok": True, "review_id": review["id"],
            "original_review_id": review["id"],
            "original_session_id": review.get("session_id"),
            "attempt": public,
            "second_attempt": public if attempt.get("kind") == "second_attempt" else None,
            "transfer": public if attempt.get("kind") == "transfer" else None,
            "transfer_attempt": public,
            "session": session, "duplicate": True,
            "links": public.get("links") if public else None,
        }
    scene = {
        "card": attempt.get("card") if isinstance(attempt.get("card"), dict) else {},
    }
    session_id, session = _create_session_for_attempt(
        store_obj, review, attempt, now, scene,
    )
    updated = dict(attempt)
    updated["session_id"] = session_id
    updated["updated_at"] = now
    store_obj.save_transfer_attempt(updated)
    current = store_obj.get_transfer_attempt(attempt["id"])
    public = public_attempt(store_obj, current)
    return {
        "ok": True, "review_id": review["id"],
        "original_review_id": review["id"],
        "original_session_id": review.get("session_id"),
        "attempt": public,
        "second_attempt": public if attempt.get("kind") == "second_attempt" else None,
        "transfer": public if attempt.get("kind") == "transfer" else None,
        "transfer_attempt": public,
        "session": session, "duplicate": False,
        "links": public.get("links") if public else None,
    }


def _answer_attempt(store_obj, body, now) -> dict:
    attempt = _find_attempt(store_obj, body)
    if attempt is None:
        # Responder a un segundo intento aún no creado: se crea con su contexto.
        created = create_second_attempt(store_obj, body, now=now)
        attempt = store_obj.get_transfer_attempt(created["attempt"]["id"])
    if attempt.get("status") == "failed":
        raise TransferError("El intento falló al generarse; reinténtalo antes de responder.",
                            code="invalid_transfer", status=422)
    if attempt.get("status") == "abandoned":
        raise TransferError("El intento ya no admite respuestas.",
                            code="invalid_transfer", status=422)
    review = _resolve_review(store_obj, review_id=attempt["review_id"])
    current, duplicate = _record_answer_attempt(store_obj, review, attempt, body, now)
    public = public_attempt(store_obj, current)
    return {
        "ok": True,
        "attempt": public,
        "transfer_attempt": public,
        "transfer": public if current.get("kind") == "transfer" else None,
        "second_attempt": public if current.get("kind") == "second_attempt" else None,
        "evaluation": public.get("evaluation"),
        "result": public.get("evaluation"),
        "duplicate": duplicate,
        "links": public.get("links") if public else None,
        "review_id": current["review_id"],
        "original_review_id": current["review_id"],
        "original_session_id": current.get("original_session_id"),
    }


def _help_attempt(store_obj, body, now) -> dict:
    attempt = _find_attempt(store_obj, body)
    if attempt is None:
        created = create_second_attempt(store_obj, body, now=now)
        attempt = store_obj.get_transfer_attempt(created["attempt"]["id"])
    if attempt.get("status") == "failed":
        raise TransferError("El intento falló; reinténtalo antes de pedir una pista.",
                            code="invalid_transfer", status=422)
    level = 1
    if body.get("level") is not None or body.get("clue") is not None:
        value = body.get("level", body.get("clue"))
        normalized = evidence.normalize_clue(value)
        if normalized is None or normalized < 1:
            raise TransferError("La pista debe ser un nivel entre 1 y 3.",
                                code="invalid_transfer", status=422)
        level = normalized
    updated = dict(attempt)
    updated["aids"] = int(attempt.get("aids") or 0) + 1
    updated["max_clue"] = max(int(attempt.get("max_clue") or 0), level)
    updated["hint_used"] = True
    updated["used_hint"] = True
    updated["last_hint_level"] = level
    updated["updated_at"] = now
    store_obj.save_transfer_attempt(updated)
    current = store_obj.get_transfer_attempt(attempt["id"])
    public = public_attempt(store_obj, current)
    card = attempt.get("card") if isinstance(attempt.get("card"), dict) else {}
    hint = card.get("hint") or "Explica qué necesitas y pide una alternativa clara."
    return {
        "ok": True,
        "attempt": public,
        "transfer_attempt": public,
        "hint": hint,
        "max_clue": updated["max_clue"],
        "aids": updated["aids"],
        "links": public.get("links") if public else None,
    }


def _safe_prompt_attempt(store_obj, body, now) -> dict:
    attempt = _find_attempt(store_obj, body)
    if attempt is None:
        raise TransferError("Falta el intento vinculado.", code="invalid_transfer", status=422)
    target = attempt.get("_expression") or ""
    alternatives = _clean_alternatives(attempt.get("_alternatives"))
    function = attempt.get("function") or "general"
    review = _resolve_review(store_obj, review_id=attempt["review_id"])
    session = store_obj.get_session(review.get("session_id")) if review.get("session_id") else None
    cue = attempt.get("cue") or ""
    variant = int(attempt.get("variant") or 0) + 1
    card = safe_card(target, function, cue=cue, variant=variant,
                     alternatives=alternatives)
    updated = dict(attempt)
    updated["variant"] = variant
    updated["card"] = card
    updated["visible_card"] = card
    for key in ("title", "goal", "role", "opener", "hint", "situation", "prompt",
                "scenario", "brief", "ammo", "objections", "useful"):
        updated[key] = card.get(key)
    updated["safe_prompt"] = card.get("prompt")
    updated["alternative_prompt"] = card.get("prompt")
    updated["safe_card"] = card
    updated["revealed_solution"] = bool(attempt.get("revealed_solution"))
    updated["reveals_solution"] = bool(attempt.get("reveals_solution"))
    updated["warning"] = attempt.get("warning")
    opportunity = detect_opportunity(card, target=target, function=function)
    updated["opportunity"] = bool(opportunity.get("available"))
    updated["opportunity_detail"] = opportunity
    updated["updated_at"] = now
    store_obj.save_transfer_attempt(updated)
    current = store_obj.get_transfer_attempt(attempt["id"])
    public = public_attempt(store_obj, current)
    return {
        "ok": True,
        "attempt": public,
        "transfer": public if current.get("kind") == "transfer" else None,
        "second_attempt": public if current.get("kind") == "second_attempt" else None,
        "safe_prompt": card.get("prompt"),
        "safe_card": card,
        "card": card,
        "links": public.get("links") if public else None,
    }


def handle(store_obj, body, generator=None, now=None) -> dict:
    """Acciones de escritura de segundo intento y transferencia."""
    if not isinstance(body, dict):
        raise TransferError("El cuerpo debe ser un objeto JSON.")
    action_raw = body.get("action")
    action = _normalize_action(action_raw)
    if not action:
        if body.get("answer") is not None or body.get("text") is not None:
            action = "answer"
        elif body.get("attempt_id") is not None:
            action = "start"
        else:
            raise TransferError("Falta la acción de segundo intento o transferencia.")
    moment = _now(now if now is not None else body.get("now"))
    if action == "second_attempt":
        return create_second_attempt(store_obj, body, now=moment)
    if action == "transfer":
        return propose_transfer(store_obj, body, generator=generator, now=moment)
    if action == "retry":
        # Reintentar un fallo de generación reutiliza el mismo intento/id.
        attempt = None
        try:
            attempt = _find_attempt(store_obj, body)
        except TransferError:
            attempt = None
        if attempt is not None and attempt.get("kind") == "transfer":
            result = propose_transfer(
                store_obj,
                {**body, "review_id": attempt["review_id"],
                 "attempt_id": attempt["id"], "force_new": True},
                generator=generator, now=moment,
            )
            result["retried"] = True
            result["duplicate"] = False
            return result
        if attempt is not None and attempt.get("kind") == "second_attempt":
            result = create_second_attempt(
                store_obj,
                {**body, "review_id": attempt["review_id"],
                 "attempt_id": attempt["id"]},
                now=moment,
            )
            result["retried"] = True
            return result
        # Sin intento previo: si se pide transferencia, se propone; si no, el
        # botón histórico «reintentar» abre un segundo intento del mismo contexto.
        if body.get("review_id") or body.get("original_review_id") or body.get("review"):
            requested_kind = _normalize_kind(body.get("kind") or body.get("type"))
            if requested_kind == "transfer":
                return propose_transfer(store_obj, {**body, "force_new": True},
                                        generator=generator, now=moment)
            return create_second_attempt(store_obj, body, now=moment)
        raise TransferError("No hay ningún intento que reintentar.",
                            code="transfer_not_found", status=404)
    if action == "start":
        return _start_attempt(store_obj, body, moment)
    if action == "answer":
        return _answer_attempt(store_obj, body, moment)
    if action == "help":
        return _help_attempt(store_obj, body, moment)
    if action == "complete":
        attempt = _find_attempt(store_obj, body)
        if attempt is None:
            raise TransferError("Falta el intento vinculado.",
                                code="invalid_transfer", status=422)
        if attempt.get("status") == "failed":
            raise TransferError("El intento falló al generarse; reinténtalo antes de cerrarlo.",
                                code="invalid_transfer", status=422)
        return _answer_attempt(store_obj, {**body, "attempt_id": attempt["id"]}, moment)
    if action == "abandon":
        attempt = _find_attempt(store_obj, body)
        if attempt is None:
            raise TransferError("Falta el intento vinculado.",
                                code="invalid_transfer", status=422)
        updated = dict(attempt)
        updated["status"] = "abandoned"
        updated["abandoned_at"] = moment
        updated["updated_at"] = moment
        store_obj.save_transfer_attempt(updated)
        current = store_obj.get_transfer_attempt(attempt["id"])
        public = public_attempt(store_obj, current)
        return {"ok": True, "attempt": public, "abandoned": True,
                "links": public.get("links") if public else None}
    if action == "safe_prompt":
        return _safe_prompt_attempt(store_obj, body, moment)
    if action == "correct":
        return _answer_attempt(store_obj, {**body, "correct": True}, moment)
    raise TransferError("Acción desconocida: %s." % action_raw)
