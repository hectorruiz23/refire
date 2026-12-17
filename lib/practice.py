"""Actividades guiadas de Practicar: reformular, explicar sin palabras y rápidas (RF-30).

Tres recorridos breves que reutilizan los controles comunes de voz y texto del
estudio. La evaluación es local y determinista (sin red ni modelo): cada intento
recibe una observación concreta, el segundo intento queda vinculado al primero y
las respuestas nunca se mezclan con el texto de la consigna en el historial.
"""
from __future__ import annotations

import time
import uuid

from . import evidence, text

ACTIVITY_ORDER = ("reformulate", "explain", "quick")

ACTIVITY_LABELS = {
    "reformulate": "Reformular",
    "explain": "Explicar sin palabras",
    "quick": "Rápidas",
}

ACTIVITY_DESCRIPTIONS = {
    "reformulate": "Cambia el registro sin cambiar la intención: de amigo a dirección.",
    "explain": "Explica una idea sin usar los términos prohibidos.",
    "quick": "Preguntas independientes en modo breve, con preparación opcional y salto.",
}

MAX_TEXT = 4000
MAX_ATTEMPTS = 2
DEFAULT_PREP_SECONDS = 15
MAX_PREP_SECONDS = 120

_GIVE_UP = {
    "i do not know", "i dont know", "i have no idea", "no idea", "idk",
    "pass", "skip", "no se", "no lo se", "ni idea",
}

_CASUAL_CUES = (
    "honestly", "mate", "buddy", "guys", "no way", "come on", "totally",
    "kind of", "sort of", "gonna", "wanna", "hey", "listen", "dumb",
    "crazy", "sucks", "cool", "fair enough", "not cool", "way too",
    "a mess", "nightmare", "yeah", "yep", "nope", "so basically", "i mean",
    "you know", "right", "gotta",
)

_FORMAL_CUES = (
    "with all due respect", "with respect", "respectfully", "i am afraid",
    "i would like to", "we would like to", "i would suggest", "i would recommend",
    "i recommend", "i propose", "could we", "would it be possible",
    "would you be able", "may i", "please", "i appreciate", "however",
    "therefore", "regarding", "concerning", "in my opinion", "i have concerns",
    "i am concerned", "we should consider", "i would appreciate",
    "at your convenience", "colleagues", "management", "senior management",
    "reconsider", "ensure", "i regret", "unfortunately", "as discussed",
    "looking forward", "thank you for your patience", "kind regards",
    "yours sincerely", "i am writing",
)

_REGISTER_LABELS = {
    "casual": "informal y cercano",
    "formal": "formal y profesional",
    "neutral": "neutro",
}

REFORMULATE_TASKS = (
    {
        "id": "disagree",
        "activity": "reformulate",
        "title": "Disagree with a friend and with management",
        "goal": "Expresa el mismo desacuerdo ante un amigo y ante dirección cambiando solo el registro.",
        "intent": "disagree",
        "idea": "The team plans to launch on Friday without proper testing.",
        "intent_cues": (
            "disagree", "do not agree", "not agree", "do not think", "not convinced",
            "see it differently", "have a problem with", "have concerns", "am concerned",
            "worried", "worry", "risky", "risk", "flaw", "wrong", "mistake",
            "push back", "cannot support", "can not support", "not support",
            "oppose", "object to", "uncomfortable with", "too soon", "rushing",
            "rush", "skip testing", "without testing", "need more testing",
            "need more time", "should test", "should wait", "should delay",
            "postpone", "delay the launch", "does not work", "will not work",
            "do not think this works", "do not think this will work",
            "reconsider", "reconsidering", "some concerns", "concerns about",
            "testing", "should reconsider", "needs testing", "need to test",
            "disagreement", "bad idea", "not a good idea", "not happy with",
            "not comfortable with", "we need time", "more time",
        ),
        "opposite_cues": (
            "agree", "sounds good", "great idea", "love it", "works for me",
            "perfect", "no problem", "fully support", "support the plan",
            "go ahead", "no concerns", "no concern",
        ),
        "stages": (
            {
                "register": "casual",
                "prompt": "You disagree with a team plan to launch on Friday without proper testing. Tell a friend in a casual, direct way. Keep it friendly.",
                "brief": "Primer intento: como a un amigo, en tono informal.",
            },
            {
                "register": "formal",
                "prompt": "Now express the same disagreement to senior management. Keep the same meaning, but use a formal, professional register.",
                "brief": "Segundo intento: la misma idea para dirección, en tono formal.",
            },
        ),
        "hint": "Para un amigo: «Honestly, I don't think we should...». Para dirección: «With all due respect, I have some concerns about...».",
    },
    {
        "id": "decline",
        "activity": "reformulate",
        "title": "Say no to a colleague and to a client",
        "goal": "Rechaza la misma petición como a un compañero y como a un cliente sin cambiar la intención.",
        "intent": "decline",
        "idea": "You cannot deliver the report on Friday; offer Monday instead.",
        "intent_cues": (
            "cannot", "can not", "not able", "unable", "will not be able",
            "do not think i can", "afraid not", "not possible", "have to say no",
            "decline", "can not make", "can not attend", "can not deliver",
            "can not finish", "another time", "next week", "instead",
            "alternative", "reschedule", "postpone", "later", "would not be able",
            "monday", "not on friday",
        ),
        "opposite_cues": (
            "of course", "no problem", "i can do", "will do", "happy to",
            "sure i can", "consider it done",
        ),
        "stages": (
            {
                "register": "casual",
                "prompt": "A colleague asks you to deliver the report on Friday, but you cannot. Say no in a casual, friendly way and suggest Monday instead.",
                "brief": "Primer intento: rechazo cercano a un compañero.",
            },
            {
                "register": "formal",
                "prompt": "Now tell the client you cannot deliver the report on Friday and propose Monday. Keep the same meaning in a formal, professional register.",
                "brief": "Segundo intento: el mismo rechazo al cliente, en tono formal.",
            },
        ),
        "hint": "Informal: «I can't do Friday, sorry — how about Monday?». Formal: «I'm afraid I won't be able to deliver on Friday. Could we agree on Monday instead?».",
    },
    {
        "id": "apologize",
        "activity": "reformulate",
        "title": "Apologise to a teammate and to a client",
        "goal": "Disculpa el mismo retraso a un compañero y a un cliente cambiando el tono.",
        "intent": "apologize",
        "idea": "The report is late; take responsibility and give a new date.",
        "intent_cues": (
            "sorry", "apologise", "apologize", "apology", "my apologies",
            "regret", "take responsibility", "my fault", "i should have",
            "late", "delay", "delayed", "missed", "deadline", "report",
            "oversight", "responsibility",
        ),
        "opposite_cues": (
            "not my fault", "blame", "not sorry", "nothing to apologise",
            "nothing to apologize",
        ),
        "stages": (
            {
                "register": "casual",
                "prompt": "You missed the deadline for the report. Apologise to a teammate in a casual, honest way and give a new date.",
                "brief": "Primer intento: disculpa sincera a un compañero.",
            },
            {
                "register": "formal",
                "prompt": "Now apologise to the client for the same late report and give the new date in a formal, professional register.",
                "brief": "Segundo intento: la misma disculpa al cliente, en tono formal.",
            },
        ),
        "hint": "Informal: «Sorry, I missed the deadline...». Formal: «I apologise for the delay in sending the report...».",
    },
)

EXPLAIN_TASKS = (
    {
        "id": "mortgage",
        "activity": "explain",
        "title": "Explain a mortgage",
        "goal": "Explica qué es una hipoteca sin usar «house» ni «bank».",
        "prompt": "Explain what a mortgage is without using the words «house» or «bank».",
        "brief": "Consigna oral: explica la idea en inglés y evita los términos prohibidos como palabras completas.",
        "forbidden": ("house", "bank"),
        "concept_cues": (
            "loan", "borrow", "lend", "lender", "repay", "repayment", "property",
            "home", "buy", "purchase", "interest", "deposit", "monthly", "years",
            "finance", "financial", "credit", "estate", "debt", "mortgage",
        ),
        "hint": "Es un préstamo a largo plazo para comprar una propiedad que se devuelve con intereses. Para no decir «bank», prueba «lender» o «financial institution».",
    },
    {
        "id": "inflation",
        "activity": "explain",
        "title": "Explain inflation",
        "goal": "Explica qué es la inflación sin usar «money» ni «price».",
        "prompt": "Explain what inflation is without using the words «money» or «price».",
        "brief": "Consigna oral: describe el fenómeno con tus palabras y evita los términos prohibidos.",
        "forbidden": ("money", "price"),
        "concept_cues": (
            "cost", "costs", "expensive", "buy", "purchase", "value", "currency",
            "goods", "services", "percent", "rise", "rising", "increase",
            "salary", "wages", "purchasing", "cheaper", "dearer", "cash",
            "everything", "basket", "over time",
        ),
        "hint": "Piensa en cómo suben los costes con el tiempo y en cómo baja lo que se puede comprar con la misma cantidad.",
    },
    {
        "id": "remote-work",
        "activity": "explain",
        "title": "Explain remote work",
        "goal": "Explica cómo funciona el trabajo remoto sin usar «internet» ni «office».",
        "prompt": "Explain how remote work works without using the words «internet» or «office».",
        "brief": "Consigna oral: explica cómo trabaja un equipo a distancia sin los términos prohibidos.",
        "forbidden": ("internet", "office"),
        "concept_cues": (
            "home", "online", "computer", "video", "call", "meeting", "team",
            "email", "chat", "location", "distance", "connect", "screen",
            "house", "colleagues", "flexible", "remote", "away", "tools",
        ),
        "hint": "Describe personas que trabajan desde sitios distintos y se coordinan con llamadas, mensajes y reuniones en pantalla.",
    },
)

QUICK_TASKS = (
    {
        "id": "everyday",
        "activity": "quick",
        "title": "Everyday, on the spot",
        "goal": "Responde tres preguntas independientes en pocas frases.",
        "questions": (
            "What did you do last weekend?",
            "Which app do you use most, and why?",
            "What is one small change that would improve your commute?",
        ),
        "hint": "Elige una idea concreta y responde con una frase breve. No hace falta preparar un discurso.",
    },
    {
        "id": "work",
        "activity": "quick",
        "title": "Work, on the spot",
        "goal": "Responde tres preguntas independientes sobre el trabajo en pocas frases.",
        "questions": (
            "What is the main thing you are working on this week?",
            "How do you decide what to do first when everything is urgent?",
            "What would you change about your last team meeting?",
        ),
        "hint": "Empieza por la idea principal y añade una razón o un ejemplo corto.",
    },
    {
        "id": "news",
        "activity": "quick",
        "title": "News, on the spot",
        "goal": "Resume una noticia y opina en pocas frases, sin preparación obligatoria.",
        "questions": (
            "Summarise a news story you heard recently in two sentences.",
            "What is one technology that has changed your daily life?",
            "What is one rule you would change in your city, and why?",
        ),
        "hint": "Resume qué pasó y por qué importa. Una respuesta breve y clara es suficiente.",
    },
)

_TASKS = {
    "reformulate": {task["id"]: task for task in REFORMULATE_TASKS},
    "explain": {task["id"]: task for task in EXPLAIN_TASKS},
    "quick": {task["id"]: task for task in QUICK_TASKS},
}


class PracticeError(Exception):
    """Error de validación o recurso no encontrado en las actividades guiadas."""

    code = "invalid_practice"
    status = 422

    def __init__(self, detail: str, *, code: str | None = None, status: int | None = None):
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


def now_ms() -> int:
    return int(time.time() * 1000)


def _parse_now(value) -> int:
    if value is None or value == "":
        return now_ms()
    try:
        return evidence.parse_time(value)
    except ValueError as exc:
        raise PracticeError(str(exc), code="invalid_query", status=400) from exc


def _norm_prep_seconds(value) -> int:
    if value is None or value == "":
        return DEFAULT_PREP_SECONDS
    if isinstance(value, bool):
        raise PracticeError("El tiempo de preparación debe ser un entero entre 0 y 120 segundos.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise PracticeError("El tiempo de preparación debe ser un entero entre 0 y 120 segundos.") from exc
    if number < 0 or number > MAX_PREP_SECONDS:
        raise PracticeError("El tiempo de preparación debe estar entre 0 y 120 segundos.")
    return number


def _clean_text(value, *, required=True, limit=MAX_TEXT) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise PracticeError("La respuesta debe ser texto.")
    if len(value) > limit:
        raise PracticeError("La respuesta supera el límite de %d caracteres." % limit)
    value = value.strip()
    if required and not value:
        raise PracticeError("Escribe o transcribe una respuesta antes de enviarla.")
    return value


def _any_phrase(patterns, content: str) -> bool:
    return any(evidence.contains_phrase(pattern, content) for pattern in patterns or ())


def _task_id_for(activity: str, task_id=None) -> str:
    if activity not in ACTIVITY_ORDER:
        raise PracticeError("Actividad desconocida: %s." % activity)
    tasks = _TASKS[activity]
    if task_id is None or task_id == "":
        return next(iter(tasks))
    task_id = str(task_id).strip()
    if task_id not in tasks:
        raise PracticeError("Consigna desconocida para %s: %s." % (activity, task_id))
    return task_id


def get_task(activity: str, task_id=None) -> dict:
    activity = str(activity or "").strip()
    key = _task_id_for(activity, task_id)
    return _TASKS[activity][key]


def catalog() -> list[dict]:
    """Catálogo de las tres actividades y sus consignas, sin respuestas esperadas."""
    items = []
    for activity in ACTIVITY_ORDER:
        tasks = []
        for task in _TASKS[activity].values():
            if activity == "reformulate":
                prompts = [
                    {"register": stage["register"], "prompt": stage["prompt"],
                     "brief": stage["brief"]}
                    for stage in task["stages"]
                ]
            elif activity == "explain":
                prompts = [{"prompt": task["prompt"], "brief": task["brief"]}]
            else:
                prompts = [{"prompt": question, "brief": ""} for question in task["questions"]]
            tasks.append({
                "id": task["id"],
                "title": task["title"],
                "goal": task["goal"],
                "prompts": prompts,
                "forbidden": list(task.get("forbidden") or ()),
                "prep_optional": activity == "quick",
                "default_prep_seconds": DEFAULT_PREP_SECONDS if activity == "quick" else 0,
            })
        items.append({
            "kind": activity,
            "label": ACTIVITY_LABELS[activity],
            "description": ACTIVITY_DESCRIPTIONS[activity],
            "brief_mode": True,
            "written_available": True,
            "tasks": tasks,
            "task_ids": [task["id"] for task in tasks],
            "default_task_id": tasks[0]["id"],
        })
    return items


def planner_activities() -> list[dict]:
    """Metadatos mínimos que el planificador usa para ofrecer las tres actividades."""
    return [
        {
            "kind": activity,
            "label": ACTIVITY_LABELS[activity],
            "description": ACTIVITY_DESCRIPTIONS[activity],
            "task_id": next(iter(_TASKS[activity])),
            "task_title": next(iter(_TASKS[activity].values()))["title"],
            "title": "%s: %s" % (
                ACTIVITY_LABELS[activity],
                next(iter(_TASKS[activity].values()))["title"],
            ),
            "objective": ACTIVITY_DESCRIPTIONS[activity],
        }
        for activity in ACTIVITY_ORDER
    ]


# --- evaluación local -------------------------------------------------------

def detect_register(answer: str) -> str:
    """Clasifica el registro por marcadores léxicos; empate se inclina a formal."""
    raw = answer if isinstance(answer, str) else ""
    casual = sum(1 for cue in _CASUAL_CUES if evidence.contains_phrase(cue, raw))
    formal = sum(1 for cue in _FORMAL_CUES if evidence.contains_phrase(cue, raw))
    if formal > casual:
        return "formal"
    if casual > formal:
        return "casual"
    if formal:
        return "formal"
    return "neutral"


def _preserves_intent(task: dict, answer: str) -> bool:
    if _any_phrase(task.get("intent_cues"), answer):
        return True
    if _any_phrase(task.get("opposite_cues"), answer):
        return False
    return False


def evaluate_reformulate(task: dict, position: int, answer: str, previous_attempt=None) -> dict:
    """Separa cambio de tono y cambio de significado en un intento de reformular."""
    stages = task.get("stages") or ()
    position = max(0, min(int(position or 0), len(stages) - 1))
    stage = stages[position]
    target = stage["register"]
    meaning_preserved = _preserves_intent(task, answer)
    meaning_changed = not meaning_preserved
    register = detect_register(answer)
    previous_register = None
    if isinstance(previous_attempt, dict):
        prev_eval = previous_attempt.get("evaluation") or {}
        previous_register = prev_eval.get("register") or detect_register(previous_attempt.get("text", ""))
    # En el registro informal, una frase en inglés sin marcadores formales
    # también cuenta como cambio de tono: no hace falta decir «mate» para
    # hablar como a un amigo. Para el formal sí se pide alguna fórmula formal.
    register_ok = register == target or (target == "casual" and register == "neutral")
    tone_changed = register_ok and (previous_register is None or register != previous_register)
    ok = bool(meaning_preserved and tone_changed)
    target_label = _REGISTER_LABELS.get(target, target)
    if not meaning_preserved and not tone_changed:
        observation = (
            "No se reconoce la intención original («%s») y el tono todavía no es %s. "
            "Mantén la idea y cambia la fórmula."
        ) % (task.get("intent", "intención"), target_label)
    elif not meaning_preserved and tone_changed:
        observation = (
            "Has cambiado el tono a %s, pero también cambiaste el significado: "
            "no se reconoce la intención original."
        ) % target_label
    elif meaning_preserved and not tone_changed:
        if previous_register is not None and register == previous_register:
            observation = (
                "Mantienes la intención, pero el tono sigue siendo %s. "
                "Segundo intento: cambia el registro a %s."
            ) % (_REGISTER_LABELS.get(register, register), target_label)
        else:
            observation = (
                "Mantienes la intención, pero el tono todavía no es %s. "
                "Prueba una fórmula más propia de ese registro."
            ) % target_label
    else:
        observation = (
            "Mantienes la intención y cambias el tono a %s. "
            "Observación útil: conserva la fórmula y adáptala al interlocutor."
        ) % target_label
        if previous_register is not None and previous_register != register:
            observation += " El cambio respecto al intento anterior es de tono, no de significado."
    return {
        "ok": ok,
        "error": not ok,
        "observation": observation,
        "meaning_preserved": bool(meaning_preserved),
        "meaning_changed": bool(meaning_changed),
        "tone_changed": bool(tone_changed),
        "register": register,
        "register_label": _REGISTER_LABELS.get(register, register),
        "target_register": target,
        "target_register_label": target_label,
        "previous_register": previous_register,
        "intent": task.get("intent"),
        "stage": position + 1,
    }


def _whole_word_ignored(forbidden, answer: str) -> list[str]:
    tokens = set(text.tokens(answer))
    ignored = set()
    for term in forbidden or ():
        needle = text.normalize(str(term))
        if not needle:
            continue
        for token in tokens:
            if token != needle and needle in token:
                ignored.add(token)
    return sorted(ignored)


def evaluate_explain(task: dict, answer: str) -> dict:
    """Comprueba términos prohibidos como palabras completas y coherencia mínima."""
    forbidden = list(task.get("forbidden") or ())
    raw = answer if isinstance(answer, str) else ""
    forbidden_used = [
        term for term in forbidden if evidence.contains_phrase(term, raw)
    ]
    ignored = _whole_word_ignored(forbidden, raw)
    tokens = text.tokens(raw)
    normalized = " ".join(tokens)
    concept_hit = _any_phrase(task.get("concept_cues"), raw)
    meaning_preserved = bool(
        len(tokens) >= 5 and normalized not in _GIVE_UP and (concept_hit or len(tokens) >= 10)
    )
    ok = bool(not forbidden_used and meaning_preserved)
    if forbidden_used:
        quoted = ", ".join("«%s»" % term for term in forbidden_used)
        observation = (
            "No cumple: usaste %s como palabra completa. "
            "Parafrasea con otra expresión (por ejemplo, «lender», «property» o «long-term loan»)."
        ) % quoted
        if ignored:
            observation += (
                " Las palabras más largas como %s contienen el término pero no son la palabra prohibida: "
                "la comprobación es por palabras completas."
            ) % ", ".join("«%s»" % word for word in ignored)
    elif not meaning_preserved:
        observation = (
            "Evitaste los términos prohibidos, pero la explicación es demasiado corta o no desarrolla la idea. "
            "Añade una frase que diga qué es y cómo funciona."
        )
    else:
        observation = "Bien: explicas la idea sin usar los términos prohibidos."
        if ignored:
            observation += (
                " «%s» contiene «%s» pero no es la palabra prohibida: cuenta como alternativa natural."
                % (ignored[0], next(
                    (term for term in forbidden if text.normalize(term) in ignored[0]),
                    forbidden[0] if forbidden else "",
                ))
            )
    return {
        "ok": ok,
        "error": not ok,
        "observation": observation,
        "forbidden": forbidden,
        "forbidden_used": forbidden_used,
        "whole_word_ignored": ignored,
        "meaning_preserved": bool(meaning_preserved),
        "meaning_changed": not bool(meaning_preserved),
        "word_count": len(tokens),
        "whole_words": True,
    }


def evaluate_quick(task: dict, question_index: int, answer: str) -> dict:
    """Una respuesta breve cuenta como intento válido; el fallo se marca como error."""
    tokens = text.tokens(answer)
    normalized = " ".join(tokens)
    give_up = normalized in _GIVE_UP
    ok = bool(len(tokens) >= 3 and not give_up)
    if ok:
        observation = (
            "Respuesta breve y comprensible (%d palabras). "
            "Añade una razón o un ejemplo si quieres sonar más natural."
        ) % len(tokens)
    else:
        observation = (
            "Respuesta demasiado corta o sin contenido. Responde con una frase breve; "
            "si prefieres no contestar, usa Saltar: saltar no suma error."
        )
    return {
        "ok": ok,
        "error": not ok,
        "skipped": False,
        "observation": observation,
        "word_count": len(tokens),
        "question_index": int(question_index or 0),
    }


def skip_evaluation() -> dict:
    return {
        "ok": None,
        "error": False,
        "skipped": True,
        "observation": "Pregunta saltada sin error. Se pasa a la siguiente sin penalizar.",
        "word_count": 0,
    }


# --- sesiones y persistencia -------------------------------------------------

def _attempt_id() -> str:
    return uuid.uuid4().hex


def _session_id() -> str:
    return uuid.uuid4().hex


def _safe_id(value) -> str:
    if not isinstance(value, str) or not value.strip():
        return _session_id()
    return value.strip()


def _load(store_obj, session_id: str) -> dict:
    session = store_obj.get_practice_session(session_id)
    if session is None:
        raise PracticeError("No existe la actividad indicada.", code="practice_not_found", status=404)
    return session


def _save(store_obj, session: dict, *, now: int) -> dict:
    session = dict(session)
    session["updated_at"] = now
    store_obj.save_practice_session(session)
    return _load(store_obj, session["id"])


def _positions(task: dict, activity: str) -> list:
    if activity == "reformulate":
        return list(task.get("stages") or ())
    if activity == "quick":
        return list(task.get("questions") or ())
    return [task]


def _position_count(activity: str, task: dict) -> int:
    return len(_positions(task, activity))


def _current_prompt(activity: str, task: dict, position: int) -> dict:
    if activity == "reformulate":
        stages = task.get("stages") or ()
        position = max(0, min(position, len(stages) - 1))
        stage = stages[position]
        return {
            "prompt": stage["prompt"],
            "brief": stage.get("brief", ""),
            "register": stage.get("register"),
            "stage_index": position,
            "stages_total": len(stages),
            "target_register": stage.get("register"),
        }
    if activity == "explain":
        return {
            "prompt": task["prompt"],
            "brief": task.get("brief", ""),
            "forbidden": list(task.get("forbidden") or ()),
            "stage_index": 0,
            "stages_total": 1,
        }
    questions = task.get("questions") or ()
    position = max(0, min(position, len(questions) - 1))
    return {
        "prompt": questions[position],
        "brief": "Responde en una o dos frases; si lo necesitas, usa el tiempo de preparación opcional.",
        "question_index": position,
        "questions_total": len(questions),
        "questions": list(questions),
    }


def _summary(attempts: list[dict], *, status: str, aids: int = 0) -> dict:
    answered = [item for item in attempts if not item.get("skipped")]
    skipped = [item for item in attempts if item.get("skipped")]
    errors = sum(
        1 for item in answered if (item.get("evaluation") or {}).get("error")
        or (item.get("evaluation") or {}).get("ok") is False
    )
    return {
        "attempts": len(attempts),
        "answered": len(answered),
        "skipped": len(skipped),
        "errors": errors,
        "aids": int(aids or 0),
        "status": status,
        "completed": status == "completed",
    }


def _comparison(activity: str, attempts: list[dict]):
    if activity != "reformulate":
        return None
    first = next((item for item in attempts if item.get("position") == 0 and not item.get("skipped")), None)
    second = next((item for item in attempts if item.get("position") == 1 and not item.get("skipped")), None)
    if first is None or second is None:
        return None
    e1 = first.get("evaluation") or {}
    e2 = second.get("evaluation") or {}
    meaning_preserved = bool(e1.get("meaning_preserved") and e2.get("meaning_preserved"))
    return {
        "first_attempt_id": first.get("id"),
        "second_attempt_id": second.get("id"),
        "linked_attempt_ids": [first.get("id"), second.get("id")],
        "tone_changed": bool(e1.get("register") != e2.get("register")),
        "meaning_changed": not meaning_preserved,
        "meaning_preserved": meaning_preserved,
        "first_register": e1.get("register"),
        "second_register": e2.get("register"),
    }


def document(store_obj, session: dict) -> dict:
    """Documento público de una sesión de actividad con estado derivado."""
    activity = session.get("activity")
    task = get_task(activity, session.get("task_id"))
    attempts = list(session.get("attempts") or [])
    position = int(session.get("position") or 0)
    positions = _positions(task, activity)
    if activity == "quick":
        position = max(0, min(position, len(positions)))
    else:
        position = max(0, min(position, max(0, len(positions) - 1)))
    status = session.get("status") or "open"
    attempts_here = [
        item for item in attempts
        if item.get("position") == position and not item.get("skipped")
    ]
    skipped_here = any(item.get("skipped") and item.get("position") == position for item in attempts)
    last_attempt = attempts[-1] if attempts else None
    if activity == "quick":
        current_valid = position < len(positions)
        can_answer = bool(status == "open" and current_valid and not skipped_here
                          and len(attempts_here) < MAX_ATTEMPTS)
        can_retry = bool(can_answer and len(attempts_here) > 0)
    elif activity == "explain":
        current_valid = True
        can_answer = bool(status == "open" and len(attempts_here) < MAX_ATTEMPTS)
        can_retry = bool(can_answer and len(attempts_here) > 0)
    else:
        current_valid = True
        can_answer = bool(status == "open" and len(attempts_here) < 1)
        can_retry = bool(
            status == "open" and len(attempts_here) == 1
            and position + 1 < len(positions)
        )
    prompt_info = _current_prompt(activity, task, position) if current_valid else {
        "prompt": "", "brief": "", "stage_index": position,
        "stages_total": len(positions),
    }
    if activity == "quick":
        prompt_info["prep_seconds"] = int(session.get("prep_seconds") or 0)
    summary = _summary(attempts, status=status, aids=session.get("aids") or 0)
    doc = {
        "id": session.get("id"),
        "session_id": session.get("id"),
        "activity": activity,
        "activity_label": ACTIVITY_LABELS.get(activity, activity),
        "task_id": task["id"],
        "title": task["title"],
        "goal": task["goal"],
        "status": status,
        "mode": "spoken",
        "modes": ["spoken", "written"],
        "written_available": True,
        "brief_mode": True,
        "prompt": prompt_info.get("prompt", ""),
        "brief": prompt_info.get("brief", ""),
        "position": position,
        "stage_index": prompt_info.get("stage_index", position),
        "stages_total": prompt_info.get("stages_total", 1),
        "target_register": prompt_info.get("target_register"),
        "forbidden": list(prompt_info.get("forbidden") or task.get("forbidden") or ()),
        "question_index": prompt_info.get("question_index"),
        "questions_total": prompt_info.get("questions_total"),
        "questions": prompt_info.get("questions"),
        "prep_seconds": prompt_info.get("prep_seconds", 0),
        "prep_optional": activity == "quick",
        "attempts": attempts,
        "can_answer": can_answer,
        "can_retry": can_retry,
        "last_attempt": last_attempt,
        "previous_attempt_id": last_attempt.get("id") if last_attempt else None,
        "comparison": _comparison(activity, attempts),
        "summary": summary,
        "errors": summary["errors"],
        "skipped": summary["skipped"],
        "aids": summary["aids"],
        "hint": session.get("last_hint") or None,
        "has_hint": True,
        "created_at": session.get("created_at"),
        "updated_at": session.get("updated_at"),
        "version": session.get("version"),
    }
    if activity == "quick" and current_valid:
        doc["next_available"] = position + 1 < len(positions)
    else:
        doc["next_available"] = False
    return doc


def _create_session(store_obj, activity: str, task_id=None, prep_seconds=None, now=0) -> dict:
    activity = str(activity or "").strip()
    task_key = _task_id_for(activity, task_id)
    prep = _norm_prep_seconds(prep_seconds) if activity == "quick" else 0
    session = {
        "id": _session_id(),
        "activity": activity,
        "task_id": task_key,
        "status": "open",
        "position": 0,
        "attempts": [],
        "aids": 0,
        "prep_seconds": prep,
        "last_hint": None,
        "created_at": now,
        "updated_at": now,
    }
    store_obj.save_practice_session(session)
    return _load(store_obj, session["id"])


def _find_open(store_obj, activity: str, task_id: str):
    for session in store_obj.list_practice_sessions(status="open"):
        if session.get("activity") == activity and session.get("task_id") == task_id:
            return session
    return None


def open_payload(store_obj, *, activity=None, task=None, session_id=None,
                 now=None, new=False) -> dict:
    """Lectura pública: catálogo y sesión abierta (o la indicada)."""
    moment = _parse_now(now)
    activities = catalog()
    current = None
    if session_id:
        current = document(store_obj, _load(store_obj, str(session_id)))
    elif activity:
        activity = str(activity).strip()
        task_key = _task_id_for(activity, task)
        existing = None if new else _find_open(store_obj, activity, task_key)
        if existing is None:
            # Al cambiar de recorrido, la actividad abierta anterior se abandona.
            for row in store_obj.list_practice_sessions(status="open"):
                if row.get("id") != (existing or {}).get("id"):
                    row = dict(row)
                    row["status"] = "abandoned"
                    row["abandoned_at"] = moment
                    row["updated_at"] = moment
                    store_obj.save_practice_session(row)
            session = _create_session(store_obj, activity, task_key, now=moment)
        else:
            session = existing
        current = document(store_obj, session)
    else:
        open_rows = store_obj.list_practice_sessions(status="open")
        if open_rows:
            current = document(store_obj, open_rows[0])
    recent = [document(store_obj, row) for row in store_obj.list_practice_sessions()[:5]]
    return {
        "activities": activities,
        "session": current,
        "practice": current,
        "recent": recent,
        "now": moment,
    }


def _append_reformulate_previous(session: dict, position: int):
    attempts = session.get("attempts") or []
    if position <= 0:
        return None
    for item in reversed(attempts):
        if item.get("position") == position - 1 and not item.get("skipped"):
            return item
    return None


def _append_previous_same_position(session: dict, position: int):
    for item in reversed(session.get("attempts") or []):
        if item.get("position") == position and not item.get("skipped"):
            return item
    return None


def handle(store_obj, body: dict) -> dict:
    """Acciones de escritura de las actividades guiadas."""
    if not isinstance(body, dict):
        raise PracticeError("El cuerpo debe ser un objeto JSON.")
    action = str(body.get("action") or "").strip().lower()
    if not action:
        raise PracticeError("Falta la acción de la actividad.")
    session_id = body.get("session_id") or body.get("id")
    if action == "start":
        moment = _parse_now(body.get("now"))
        activity = body.get("activity") or body.get("kind")
        if not activity:
            raise PracticeError("Falta la actividad.")
        task = body.get("task_id") or body.get("task")
        task_key = _task_id_for(str(activity), task)
        existing = None
        if not body.get("force_new") and not body.get("new"):
            existing = _find_open(store_obj, str(activity), task_key)
        if existing is not None:
            doc = document(store_obj, existing)
            return {"session": doc, "practice": doc, "attempt": None,
                    "evaluation": None, "result_ok": doc["status"] == "completed"}
        for row in store_obj.list_practice_sessions(status="open"):
            if session_id and row.get("id") == session_id:
                continue
            row = dict(row)
            row["status"] = "abandoned"
            row["abandoned_at"] = moment
            row["updated_at"] = moment
            store_obj.save_practice_session(row)
        session = _create_session(
            store_obj, str(activity), task_key,
            prep_seconds=body.get("prep_seconds"), now=moment,
        )
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": None,
                "evaluation": None, "result_ok": doc["status"] == "completed"}

    if not session_id:
        raise PracticeError("Falta el identificador de la actividad.")
    session = _load(store_obj, str(session_id))
    moment = _parse_now(body.get("now"))
    activity = session.get("activity")
    task = get_task(activity, session.get("task_id"))
    status = session.get("status") or "open"

    if action == "answer":
        if status != "open":
            raise PracticeError("La actividad ya no admite respuestas.")
        raw_answer = body.get("answer", body.get("text"))
        answer = _clean_text(raw_answer)
        position = int(session.get("position") or 0)
        positions = _positions(task, activity)
        if activity == "quick" and position >= len(positions):
            raise PracticeError("No quedan preguntas en esta actividad.")
        attempts = list(session.get("attempts") or [])
        attempts_here = [
            item for item in attempts
            if item.get("position") == position and not item.get("skipped")
        ]
        if any(item.get("skipped") and item.get("position") == position for item in attempts):
            raise PracticeError("Esa pregunta ya se saltó.")
        if activity == "reformulate":
            if len(attempts_here) >= 1:
                raise PracticeError("Usa el segundo intento para cambiar de registro.")
            previous = _append_reformulate_previous(session, position)
        else:
            if len(attempts_here) >= MAX_ATTEMPTS:
                raise PracticeError("Esta actividad ya tiene sus dos intentos.")
            previous = _append_previous_same_position(session, position)
        if activity == "reformulate":
            evaluation = evaluate_reformulate(task, position, answer, previous)
            attempt_number = position + 1
        elif activity == "explain":
            evaluation = evaluate_explain(task, answer)
            attempt_number = len(attempts_here) + 1
        else:
            evaluation = evaluate_quick(task, position, answer)
            attempt_number = len(attempts_here) + 1
        attempt = {
            "id": _attempt_id(),
            "attempt_number": attempt_number,
            "position": position,
            "text": answer,
            "original_text": answer,
            "corrected": False,
            "corrections": 0,
            "skipped": False,
            "previous_attempt_id": previous.get("id") if previous else None,
            "pair_id": session.get("id"),
            "created_at": moment,
            "evaluation": evaluation,
            "observation": evaluation.get("observation", ""),
        }
        if activity == "reformulate":
            attempt["stage_index"] = position
        if activity == "quick":
            attempt["question_index"] = position
        session = dict(session)
        session["attempts"] = attempts + [attempt]
        session["updated_at"] = moment
        store_obj.save_practice_session(session)
        session = _load(store_obj, session["id"])
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": attempt,
                "evaluation": evaluation, "result_ok": evaluation.get("ok"),
                "observation": evaluation.get("observation", "")}

    if action == "skip":
        if activity != "quick":
            raise PracticeError("Solo las actividades rápidas se pueden saltar.")
        if status != "open":
            raise PracticeError("La actividad ya no admite saltos.")
        position = int(session.get("position") or 0)
        positions = _positions(task, activity)
        if position >= len(positions):
            raise PracticeError("No queda ninguna pregunta por saltar.")
        evaluation = skip_evaluation()
        attempt = {
            "id": _attempt_id(),
            "attempt_number": 1 + len([
                item for item in session.get("attempts") or []
                if item.get("position") == position
            ]),
            "position": position,
            "question_index": position,
            "text": "",
            "original_text": "",
            "corrected": False,
            "corrections": 0,
            "skipped": True,
            "previous_attempt_id": None,
            "pair_id": session.get("id"),
            "created_at": moment,
            "evaluation": evaluation,
            "observation": evaluation.get("observation", ""),
        }
        session = dict(session)
        session["attempts"] = list(session.get("attempts") or []) + [attempt]
        session["position"] = position + 1
        if position + 1 >= len(positions):
            session["status"] = "completed"
            session["completed_at"] = moment
        session["updated_at"] = moment
        store_obj.save_practice_session(session)
        session = _load(store_obj, session["id"])
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": attempt,
                "evaluation": evaluation, "result_ok": None, "skipped": True,
                "observation": evaluation.get("observation", "")}

    if action == "retry":
        if status != "open":
            raise PracticeError("La actividad ya no admite un segundo intento.")
        position = int(session.get("position") or 0)
        if activity == "reformulate":
            positions = _positions(task, activity)
            if position + 1 >= len(positions):
                raise PracticeError("No hay un segundo registro disponible.")
            attempts_here = [
                item for item in session.get("attempts") or []
                if item.get("position") == position and not item.get("skipped")
            ]
            if not attempts_here:
                raise PracticeError("Responde al primer intento antes de probar el segundo.")
            if any(item.get("position") == position + 1 for item in session.get("attempts") or []):
                raise PracticeError("El segundo intento ya está hecho.")
            session = dict(session)
            session["position"] = position + 1
            session["updated_at"] = moment
            store_obj.save_practice_session(session)
            session = _load(store_obj, session["id"])
        else:
            attempts_here = [
                item for item in session.get("attempts") or []
                if item.get("position") == position and not item.get("skipped")
            ]
            if not attempts_here:
                raise PracticeError("Responde al primer intento antes de probar el segundo.")
            if len(attempts_here) >= MAX_ATTEMPTS:
                raise PracticeError("Esta actividad ya tiene sus dos intentos.")
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": None,
                "evaluation": None, "retry": True, "result_ok": doc["status"] == "completed"}

    if action == "next":
        if activity != "quick":
            # En las otras actividades «next» equivale a terminar.
            session = dict(session)
            if session.get("status") == "open":
                session["status"] = "completed"
                session["completed_at"] = moment
                session["updated_at"] = moment
                store_obj.save_practice_session(session)
                session = _load(store_obj, session["id"])
            doc = document(store_obj, session)
            return {"session": doc, "practice": doc, "attempt": None,
                    "evaluation": None, "result_ok": True, "completed": True}
        if status != "open":
            doc = document(store_obj, session)
            return {"session": doc, "practice": doc, "attempt": None,
                    "evaluation": None, "result_ok": doc["status"] == "completed"}
        position = int(session.get("position") or 0)
        positions = _positions(task, activity)
        attempts_here = [
            item for item in session.get("attempts") or []
            if item.get("position") == position
        ]
        if not attempts_here:
            raise PracticeError("Responde o salta la pregunta antes de avanzar.")
        session = dict(session)
        if position + 1 >= len(positions):
            session["status"] = "completed"
            session["completed_at"] = moment
        else:
            session["position"] = position + 1
        session["updated_at"] = moment
        store_obj.save_practice_session(session)
        session = _load(store_obj, session["id"])
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": None,
                "evaluation": None, "result_ok": doc["status"] == "completed",
                "completed": doc["status"] == "completed"}

    if action == "complete":
        session = dict(session)
        if session.get("status") == "open":
            session["status"] = "completed"
            session["completed_at"] = moment
            session["updated_at"] = moment
            store_obj.save_practice_session(session)
            session = _load(store_obj, session["id"])
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": None,
                "evaluation": None, "result_ok": doc["status"] == "completed",
                "completed": doc["status"] == "completed"}

    if action == "abandon":
        session = dict(session)
        if session.get("status") == "open":
            session["status"] = "abandoned"
            session["abandoned_at"] = moment
            session["updated_at"] = moment
            store_obj.save_practice_session(session)
            session = _load(store_obj, session["id"])
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": None,
                "evaluation": None, "abandoned": doc["status"] == "abandoned",
                "result_ok": doc["status"] == "completed"}

    if action in ("correct", "reevaluate", "edit"):
        attempt_id = body.get("attempt_id") or body.get("attempt")
        if not attempt_id:
            raise PracticeError("Falta el intento que quieres corregir.")
        attempts = list(session.get("attempts") or [])
        target = next((item for item in attempts if item.get("id") == attempt_id), None)
        if target is None:
            raise PracticeError("No existe el intento indicado.", code="practice_not_found", status=404)
        if target.get("skipped"):
            raise PracticeError("Un intento saltado no tiene transcripción que corregir.")
        new_text = _clean_text(body.get("text", body.get("answer")))
        target = dict(target)
        if not target.get("original_text"):
            target["original_text"] = target.get("text", "")
        target["text"] = new_text
        target["corrected"] = True
        target["corrections"] = int(target.get("corrections") or 0) + 1
        target["corrected_at"] = moment
        position = int(target.get("position") or 0)
        if activity == "reformulate":
            previous = _append_reformulate_previous(session, position)
            evaluation = evaluate_reformulate(task, position, new_text, previous)
        elif activity == "explain":
            evaluation = evaluate_explain(task, new_text)
        else:
            evaluation = evaluate_quick(task, position, new_text)
        target["evaluation"] = evaluation
        target["observation"] = evaluation.get("observation", "")
        attempts = [target if item.get("id") == attempt_id else item for item in attempts]
        session = dict(session)
        session["attempts"] = attempts
        session["updated_at"] = moment
        store_obj.save_practice_session(session)
        session = _load(store_obj, session["id"])
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "attempt": target,
                "evaluation": evaluation, "result_ok": evaluation.get("ok"),
                "re_evaluated": True, "corrected": True,
                "observation": evaluation.get("observation", "")}

    if action == "help":
        if status != "open":
            doc = document(store_obj, session)
            return {"session": doc, "practice": doc, "hint": doc.get("hint"),
                    "attempt": None, "evaluation": None}
        session = dict(session)
        hint = task.get("hint") or "Responde con una frase breve y clara."
        session["aids"] = int(session.get("aids") or 0) + 1
        session["last_hint"] = hint
        session["updated_at"] = moment
        store_obj.save_practice_session(session)
        session = _load(store_obj, session["id"])
        doc = document(store_obj, session)
        return {"session": doc, "practice": doc, "hint": hint,
                "attempt": None, "evaluation": None, "aids": session["aids"]}

    raise PracticeError("Acción desconocida: %s." % action)
