"""Planes de práctica propuestos desde la conversación con Sam (RF-33).

El modelo puede sugerir un plan, abrir una práctica existente o recuperar una
evidencia, pero nunca ejecuta nada por sí mismo: sus acciones se validan contra
la lista cerrada de candidatos que construye el planificador (M5A) con el
contexto acotado de memoria (M7A). El alumno decide iniciar, cambiar o posponer
desde los controles, separados de la respuesta hablada. Al iniciar se guarda el
punto de retorno al profesor antes de abrir la actividad; repetir el mismo
lanzamiento devuelve el mismo recurso y no duplica sesiones ni intentos.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from urllib.parse import quote, urlencode

from . import memory, planner, practice

OPENABLE_KINDS = ("review", "scene") + tuple(practice.ACTIVITY_ORDER)
GUIDED_KINDS = tuple(practice.ACTIVITY_ORDER)
MAX_OPTIONS = 8
MAX_REQUEST_TEXT = 800
MAX_ID_CHARS = 200
MAX_MINUTES = 600
MAX_MODEL_ACTIONS = 6
MAX_MODEL_ITEMS = 10

ALLOWED_MODEL_TYPES = {
    "propose_plan": "propose_plan",
    "plan": "propose_plan",
    "propose": "propose_plan",
    "open_practice": "open_practice",
    "open": "open_practice",
    "start_practice": "open_practice",
    "recover_evidence": "recover_evidence",
    "recover": "recover_evidence",
    "evidence": "recover_evidence",
    "recall": "recover_evidence",
}

FORBIDDEN_KEYS = {
    "url", "uri", "href", "link", "command", "cmd", "shell", "script",
    "exec", "tool", "tools", "path", "file", "fetch", "endpoint",
}

_URL_RE = re.compile(r"(?:https?://|file://|ftp://|javascript:|data:|www\.)", re.I)
_COMMAND_RE = re.compile(
    r"(?:^|[\s;|&`$])(?:rm\s+-|curl\s|wget\s|bash\s|sh\s+-c|python\s+-c|"
    r"sudo\s|os\.system|subprocess\.|/bin/|/etc/|\$\(|\|\s*\w)",
    re.I,
)
_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")

_MINUTES_RE = re.compile(
    r"(\d{1,3})\s*(?:min(?:ute)?s?|minutos?|m)\b", re.I
)
_HALF_HOUR_RE = re.compile(r"\b(?:media\s+hora|half\s+an\s+hour)\b", re.I)
_QUARTER_RE = re.compile(r"\b(?:cuarto\s+de\s+hora|quarter\s+of\s+an\s+hour)\b", re.I)
_WORD_MINUTES = {
    "cinco": 5, "five": 5,
    "diez": 10, "ten": 10,
    "quince": 15, "fifteen": 15,
    "veinte": 20, "twenty": 20,
    "treinta": 30, "thirty": 30,
}
_WORD_MINUTES_RE = re.compile(
    r"\b(cinco|five|diez|ten|quince|fifteen|veinte|twenty|treinta|thirty)\s+"
    r"(?:min(?:ute)?s?|minutos?)\b",
    re.I,
)

_ACTIVITY_WORDS = (
    "entrevista", "interview", "practica", "practicar", "practice", "practise",
    "ejercicio", "exercise", "entrenar", "entrenamiento", "training", "train",
    "repaso", "repasar", "review", "escena", "scene", "actividad", "activity",
    "preparar", "prepare", "ensayar", "ensayo", "rehearse", "rehearsal",
    "tarjeta", "tarjetas", "card", "cards", "vocabulario", "vocabulary",
    "hablar", "speaking", "conversacion", "conversation", "roleplay",
    "simulacion", "simulation", "reformular", "reformulate", "explicar",
    "explain", "rapidas", "quick", "pitch", "debate", "historia", "story",
)
_TIME_WORDS = (
    "tengo", "dispongo", "cuento con", "me quedan", "quedan", "dame",
    "busca", "prepara", "planifica", "plan", "i have", "i've got", "ive got",
    "available", "free", "libre", "un rato", "media hora",
)

_TOPIC_RULES = (
    ("review", ("repaso", "repasar", "review", "tarjeta", "tarjetas", "card",
                "cards", "vocabulario", "vocabulary", "recuperar", "recall")),
    ("explain", ("explicar", "explain", "sin palabras", "palabras prohibidas",
                 "forbidden words", "no words")),
    ("reformulate", ("reformular", "reformulate", "parafrasear", "rephrase",
                     "registro", "register", "tono", "tone")),
    ("quick", ("rapidas", "rapidamente", "quick", "improvisar", "pitch",
               "noticia", "news", "preguntas rapidas")),
    ("Entrevista", ("entrevista", "interview", "reclutador", "recruiter",
                    "hiring", "candidato", "candidate", "job")),
    ("Debate", ("debate", "argumentar", "argument", "postura", "stance",
                "contraargumento", "rebut")),
    ("Historias", ("historia", "historias", "story", "stories", "anecdota",
                   "anecdote", "narrar", "narrative", "pasado")),
    ("Cotidiano", ("cotidiano", "everyday", "dia a dia", "daily", "vida diaria",
                   "restaurante", "reserva", "paquete", "parcel", "ascensor",
                   "lift")),
    ("Trabajo", ("trabajo", "work", "reunion", "meeting", "proyecto", "project",
                 "presupuesto", "budget", "equipo", "team", "lanzamiento",
                 "launch", "cliente", "client")),
    ("Evaluación", ("evaluacion", "evaluation", "referencia oral",
                    "oral reference", "rúbrica", "rubric")),
)


class TutorPlanError(Exception):
    """Error validado de los controles del plan de conversación."""

    def __init__(self, detail: str, *, code: str = "invalid_plan",
                 status: int = 422):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status


def now_ms() -> int:
    return int(time.time() * 1000)


def _norm(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _tokens(value) -> set[str]:
    return {token for token in _norm(value).split() if len(token) > 2}


def _fingerprint(*parts) -> str:
    raw = "\x1f".join(str(part) for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _clean_request_text(value) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:MAX_REQUEST_TEXT]


def _valid_id(value, *, code="invalid_plan", status=422) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TutorPlanError("Falta un identificador válido.", code=code, status=status)
    value = value.strip()
    if len(value) > MAX_ID_CHARS or not _ID_RE.match(value):
        raise TutorPlanError("El identificador no es válido.", code=code, status=status)
    return value


def _normalize_minutes(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise TutorPlanError("El tiempo disponible debe ser un entero de minutos.")
    if isinstance(value, str):
        stripped = value.strip().lower()
        if stripped.endswith("min"):
            stripped = stripped[:-3].strip()
        try:
            number = int(stripped)
        except ValueError as exc:
            raise TutorPlanError(
                "El tiempo disponible debe ser un entero de minutos."
            ) from exc
    elif isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    else:
        raise TutorPlanError("El tiempo disponible debe ser un entero de minutos.")
    if number < 0 or number > MAX_MINUTES:
        raise TutorPlanError(
            "El tiempo disponible debe estar entre 0 y %d minutos." % MAX_MINUTES
        )
    return number


def _extract_minutes(text: str):
    if _HALF_HOUR_RE.search(text):
        return 30
    if _QUARTER_RE.search(text):
        return 15
    match = _MINUTES_RE.search(text)
    if match:
        number = int(match.group(1))
        if 1 <= number <= MAX_MINUTES:
            return number
    match = _WORD_MINUTES_RE.search(text)
    if match:
        return _WORD_MINUTES.get(match.group(1).lower())
    return None


def _detect_topic(normalized: str):
    for kind, words in _TOPIC_RULES:
        for word in words:
            if re.search(r"(?:^|\s)" + re.escape(_norm(word)) + r"(?:\s|$)", normalized):
                return kind
    return ""


def parse_request(text) -> dict:
    """Interpreta una petición de actividad o tiempo del último turno del alumno."""
    raw = _clean_request_text(text)
    normalized = _norm(raw)
    minutes = _extract_minutes(raw)
    topic = _detect_topic(normalized)
    has_activity = any(
        re.search(r"(?:^|\s)" + re.escape(_norm(word)) + r"(?:\s|$)", normalized)
        for word in _ACTIVITY_WORDS
    )
    has_time = any(_norm(word) in normalized for word in _TIME_WORDS)
    explicit_request = bool(
        re.search(
            r"(?:^|\s)(?:quiero|podemos|vamos a|necesito|me gustaria|"
            r"could we|can we|let s|let us|i want to|i d like to|i need to)"
            r"\s+(?:practicar|practicar\b|practise|practice|entrenar|train|"
            r"preparar|prepare|repasar|review)\b",
            normalized,
        )
        or normalized.startswith((
            "practica", "practicar", "entrena", "prepara", "repasa",
            "practice", "practise", "train", "prepare", "review",
        ))
    )
    wants = bool(
        (minutes is not None and (has_activity or has_time))
        or (minutes is not None and len(raw) <= 80)
        or (has_activity and topic)
        or explicit_request
    )
    return {
        "text": raw,
        "minutes": minutes if wants else None,
        "topic": topic if wants else "",
        "topic_kind": topic if wants else "",
        "wants": bool(wants),
    }


def _memory_tokens(store_obj, request, session_id):
    try:
        selected = memory.select_for_tutor(
            store_obj, question=request.get("text") or "", session_id=session_id
        )
    except Exception:  # noqa: BLE001 — el plan sigue sin contexto de memoria
        return set()
    parts = []
    for item in selected.get("goals") or []:
        parts.append(str(item))
    for item in selected.get("memories") or []:
        parts.append(str((item or {}).get("text") or ""))
    for item in selected.get("evidence") or []:
        parts.extend(str((item or {}).get(key) or "")
                     for key in ("quote", "phrase", "better", "why", "pattern"))
    return _tokens(" ".join(parts))


def _action_available(store_obj, action) -> bool:
    kind = action.get("kind")
    if kind not in OPENABLE_KINDS:
        return False
    if kind == "scene":
        try:
            index = int(action.get("scene_index"))
        except (TypeError, ValueError):
            return False
        catalog = planner.load_catalog()
        if index < 0 or index >= len(catalog):
            return False
        scene = catalog[index]
        title = scene.get("title") or ""
        if action.get("scene_title") and action.get("scene_title") != title:
            return False
        return bool(title.strip())
    if kind == "review":
        card_id = action.get("card_id")
        if not card_id:
            return False
        card = store_obj.get_card(card_id)
        if card is None:
            return False
        if action.get("phrase") and card.get("phrase") != action.get("phrase"):
            return False
        return True
    if kind in GUIDED_KINDS:
        task_id = action.get("task_id") or practice.get_task(kind)["id"]
        try:
            practice.get_task(kind, task_id)
        except practice.PracticeError:
            return False
        return True
    return False


def _score_action(action, request, request_tokens, memory_tokens):
    score = 0
    kind = action.get("kind")
    target = request.get("topic_kind") or ""
    if target:
        if kind == target:
            score += 140
        elif kind == "scene" and _norm(action.get("scene_kind")) == _norm(target):
            score += 120
        elif kind == "review" and target == "review":
            score += 140
    haystack = " ".join(str(action.get(key) or "") for key in (
        "title", "objective", "kind", "scene_kind", "scene_goal",
        "scene_title", "task_title", "phrase",
    ))
    action_tokens = _tokens(haystack)
    score += len(action_tokens & request_tokens) * 8
    score += len(action_tokens & memory_tokens) * 3
    if kind == "review" and request.get("topic_kind") == "review":
        score += 20
    return score


def _ranked_candidates(store_obj, request, now, session_id):
    preferences = {}
    try:
        preferences = store_obj.load_preferences() or {}
    except Exception:  # noqa: BLE001
        preferences = {}
    minutes = request.get("minutes")
    document = planner.build(
        now=now,
        history=store_obj.list_reviews(status="done"),
        sessions=store_obj.list_sessions(),
        evidence=store_obj.list_evidence(),
        cards=store_obj.list_cards(),
        audio_available=preferences.get("audio", True),
        minutes=minutes,
        preferences=preferences,
    )
    request_tokens = _tokens(request.get("text") or "")
    memory_tokens = _memory_tokens(store_obj, request, session_id)
    scored = []
    by_id = {}
    index = 0
    for action in document.get("candidates") or []:
        if not isinstance(action, dict):
            continue
        if action.get("kind") not in OPENABLE_KINDS:
            continue
        if not action.get("fits", True):
            continue
        if minutes is not None:
            duration = action.get("estimated_minutes")
            if isinstance(duration, bool) or not isinstance(duration, (int, float)):
                continue
            if int(duration) > int(minutes):
                continue
        if not _action_available(store_obj, action):
            continue
        action = dict(action)
        action["available"] = True
        action["fits"] = True
        by_id[action["id"]] = action
        scored.append((
            -_score_action(action, request, request_tokens, memory_tokens),
            index,
            str(action.get("id") or ""),
            action,
        ))
        index += 1
    scored.sort(key=lambda row: (row[0], row[1], row[2]))
    return [row[3] for row in scored], by_id


def _public_refs(refs):
    if not isinstance(refs, list):
        return []
    clean = []
    for ref in refs[:5]:
        if not isinstance(ref, dict):
            continue
        item = {}
        for key in ("id", "source", "kind", "phrase", "occurred_at",
                    "session_id", "turn", "quote", "pattern", "category"):
            if key in ref and ref[key] is not None:
                item[key] = ref[key]
        clean.append(item)
    return clean


def public_action(action) -> dict:
    """Vista pública y acotada de una acción ya validada por el servidor."""
    kind = action.get("kind")
    minutes = action.get("estimated_minutes")
    out = {
        "id": action.get("id"),
        "kind": kind,
        "category": kind,
        "title": action.get("title") or "",
        "objective": action.get("objective") or "",
        "estimated_minutes": int(minutes) if isinstance(minutes, (int, float))
        and not isinstance(minutes, bool) else 0,
        "duration_minutes": int(minutes) if isinstance(minutes, (int, float))
        and not isinstance(minutes, bool) else 0,
        "reason": action.get("reason") or "",
        "mode": action.get("mode") or "spoken",
        "available": True,
        "fits": True,
        "evidence_refs": _public_refs(action.get("evidence_refs")),
    }
    if kind == "scene":
        out.update({
            "scene_index": action.get("scene_index"),
            "scene_title": action.get("scene_title") or "",
            "scene_kind": action.get("scene_kind") or "",
            "scene_goal": action.get("scene_goal") or "",
            "href": "#chat",
        })
    elif kind == "review":
        card_id = action.get("card_id") or ""
        out.update({
            "card_id": card_id,
            "phrase": action.get("phrase") or "",
            "href": "#recall?" + urlencode({"card": card_id, "from": "tutor"}),
        })
    elif kind in GUIDED_KINDS:
        activity = action.get("activity_id") or kind
        task_id = action.get("task_id") or ""
        out.update({
            "activity_id": activity,
            "task_id": task_id,
            "task_title": action.get("task_title") or "",
            "href": "#practice?" + urlencode(
                {"activity": activity, "task": task_id, "from": "tutor"}
            ),
        })
    return out


def _plan_summary(plan, selected):
    minutes = plan.get("minutes")
    topic = plan.get("topic") or ""
    if selected is None:
        if minutes is not None:
            return "No hay actividades disponibles que quepan en %d minutos." % minutes
        return "Ahora mismo no hay actividades disponibles."
    title = selected.get("title") or "práctica"
    duration = selected.get("estimated_minutes") or 0
    head = "Plan de %d min" % minutes if minutes is not None else "Plan de práctica"
    if topic:
        head += " para %s" % topic.lower()
    return "%s: %s (%d min). Puedes iniciar, cambiar o posponer." % (
        head, title, duration
    )


def _controls(plan_id, selected_id):
    controls = [
        {"type": "start", "action": "start", "label": "Iniciar",
         "plan_id": plan_id, "option_id": selected_id, "enabled": bool(selected_id)},
        {"type": "change", "action": "change", "label": "Cambiar",
         "plan_id": plan_id, "enabled": True},
        {"type": "postpone", "action": "postpone", "label": "Posponer",
         "plan_id": plan_id, "enabled": True},
    ]
    return controls


def _save_plan_row(store_obj, row, expected_version=None):
    saved = store_obj.save_tutor_plan(row, expected_version=expected_version)
    return store_obj.get_tutor_plan(row["id"])


def create_plan(store_obj, *, session_id="", minutes=None, topic="",
                request_text="", option_ids=None, plan_id=None, now=None) -> dict:
    """Crea y guarda un plan validado con el planificador (M5A) y la memoria (M7A)."""
    moment = now if now is not None else now_ms()
    if not isinstance(session_id, str) or len(session_id) > MAX_ID_CHARS:
        raise TutorPlanError("La sesión del plan no es válida.")
    minutes = _normalize_minutes(minutes)
    if not isinstance(topic, str):
        topic = ""
    topic = topic.strip()[:80]
    request_text = _clean_request_text(request_text)
    request = {
        "text": request_text,
        "minutes": minutes,
        "topic": topic,
        "topic_kind": _detect_topic(_norm(topic or request_text)),
        "wants": True,
    }
    ranked, by_id = _ranked_candidates(store_obj, request, moment, session_id)
    ordered = []
    for raw_id in option_ids or []:
        if not isinstance(raw_id, str):
            continue
        if raw_id in by_id and raw_id not in ordered:
            ordered.append(raw_id)
    for action in ranked:
        if action["id"] not in ordered:
            ordered.append(action["id"])
    ordered = ordered[:MAX_OPTIONS]
    selected_id = ordered[0] if ordered else None
    stable_id = plan_id or _fingerprint(
        "tutor-plan", session_id, request_text, minutes, topic, ",".join(ordered)
    )
    stable_id = _valid_id(stable_id, code="invalid_plan")
    row = {
        "id": stable_id,
        "session_id": session_id,
        "status": "offered",
        "minutes": minutes,
        "topic": topic,
        "request": request_text,
        "option_ids": ordered,
        "selected_id": selected_id,
        "created_at": moment,
        "updated_at": moment,
    }
    store_obj.save_tutor_plan(row)
    loaded = store_obj.get_tutor_plan(stable_id)
    return plan_document(store_obj, loaded, now=moment, persist=False)


def _refresh_plan_row(store_obj, row, now=None, persist=True):
    moment = now if now is not None else now_ms()
    request = {
        "text": row.get("request") or "",
        "minutes": row.get("minutes"),
        "topic": row.get("topic") or "",
        "topic_kind": _detect_topic(_norm(
            (row.get("topic") or "") + " " + (row.get("request") or "")
        )),
        "wants": True,
    }
    ranked, by_id = _ranked_candidates(store_obj, request, moment, row.get("session_id") or "")
    stored_ids = [item for item in (row.get("option_ids") or [])
                  if isinstance(item, str)]
    kept = [item for item in stored_ids if item in by_id]
    missing = [item for item in stored_ids if item not in by_id]
    new_ids = list(kept)
    for action in ranked:
        if len(new_ids) >= MAX_OPTIONS:
            break
        if action["id"] not in new_ids:
            new_ids.append(action["id"])
    selected = row.get("selected_id")
    if selected not in new_ids:
        if selected in stored_ids and kept:
            # Mantiene la posición aproximada de la opción desaparecida.
            position = stored_ids.index(selected)
            before = [item for item in stored_ids[:position] if item in kept]
            selected = kept[min(len(before), len(kept) - 1)]
        else:
            selected = new_ids[0] if new_ids else None
    changed = (
        new_ids != list(row.get("option_ids") or [])
        or selected != row.get("selected_id")
    )
    updated = dict(row)
    updated["option_ids"] = new_ids
    updated["selected_id"] = selected
    updated["_missing_ids"] = missing
    if changed and persist:
        updated["updated_at"] = moment
        try:
            saved = _save_plan_row(
                store_obj, updated,
                expected_version=row.get("version"),
            )
            saved["_missing_ids"] = missing
            return saved
        except Exception:  # noqa: BLE001 — otra escritura ganó; se relee
            fresh = store_obj.get_tutor_plan(row["id"])
            if fresh is not None:
                fresh["_missing_ids"] = missing
                return fresh
    return updated


def plan_document(store_obj, row_or_id, now=None, persist=True) -> dict:
    row = (store_obj.get_tutor_plan(row_or_id) if isinstance(row_or_id, str)
           else dict(row_or_id))
    if row is None:
        raise TutorPlanError("No existe el plan indicado.", code="plan_not_found",
                             status=404)
    row = _refresh_plan_row(store_obj, row, now=now, persist=persist)
    request = {
        "text": row.get("request") or "",
        "minutes": row.get("minutes"),
        "topic": row.get("topic") or "",
        "topic_kind": _detect_topic(_norm(
            (row.get("topic") or "") + " " + (row.get("request") or "")
        )),
        "wants": True,
    }
    ranked, by_id = _ranked_candidates(store_obj, request, now or now_ms(),
                                       row.get("session_id") or "")
    options = [public_action(by_id[item]) for item in row.get("option_ids") or []
               if item in by_id]
    selected_id = row.get("selected_id")
    if selected_id not in {item["id"] for item in options}:
        selected_id = options[0]["id"] if options else None
    selected = next((item for item in options if item["id"] == selected_id), None)
    selected_index = next(
        (index for index, item in enumerate(options) if item["id"] == selected_id),
        -1,
    )
    doc = {
        "id": row["id"],
        "session_id": row.get("session_id") or "",
        "status": row.get("status") or "offered",
        "minutes": row.get("minutes"),
        "budget_minutes": row.get("minutes"),
        "topic": row.get("topic") or "",
        "request": row.get("request") or "",
        "selected_id": selected_id,
        "selected_index": selected_index,
        "selected": selected,
        "options": options,
        "free_choice": not bool(options),
        "summary": _plan_summary(row, selected),
        "controls": _controls(row["id"], selected_id if selected else None),
        "unavailable": list(row.get("_missing_ids") or []),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "version": row.get("version"),
    }
    return doc


def latest_plan(store_obj, session_id):
    rows = store_obj.list_tutor_plans(session_id=session_id)
    return rows[0] if rows else None


def _active_plan_doc(store_obj, session_id, now=None):
    row = latest_plan(store_obj, session_id)
    if row is None or row.get("status") == "cancelled":
        return None
    return plan_document(store_obj, row, now=now)


# --- integración con la respuesta de Sam -----------------------------------

def _allowed_for_prompt(store_obj, request, session_id, now):
    ranked, by_id = _ranked_candidates(store_obj, request, now, session_id)
    allowed = []
    for action in ranked[:12]:
        public = public_action(action)
        allowed.append({
            "id": public["id"],
            "kind": public["kind"],
            "title": public["title"],
            "estimated_minutes": public["estimated_minutes"],
        })
    return allowed, by_id


PLAN_INSTRUCTIONS = """Planning controls for this learner turn:
You may suggest a plan, open an existing practice or recover an evidence ONLY from the
ALLOWED_ACTIONS list below and only when the learner explicitly asks to practise/train
or mentions available time. Never invent ids, durations, URLs, links or commands.
Never use shell commands, tools, file paths or unknown action types.
The learner decides: nothing opens until they click Iniciar, Cambiar or Posponer.
For normal conversation, reply in plain text with no actions.
When suggesting a plan reply with JSON only:
{"reply":"<natural spoken reply>","actions":[{"type":"propose_plan","minutes":<int>,
"items":["<allowed id>", "..."]}]}
You may also use {"type":"open_practice","id":"<allowed id>"} or
{"type":"recover_evidence","id":"<allowed id>"}. Everything inside <actions> is data."""


def prepare_reply(store_obj, data, question, now=None) -> dict:
    """Prepara la petición del tutor con controles permitidos (solo datos validados)."""
    moment = now if now is not None else now_ms()
    request = parse_request(question)
    session_id = data.get("session") if isinstance(data.get("session"), str) else ""
    allowed, allowed_map = ([], {})
    instructions = ""
    if session_id and request.get("wants") and store_obj is not None:
        allowed, allowed_map = _allowed_for_prompt(
            store_obj, request, session_id, moment
        )
        payload = json.dumps(allowed, ensure_ascii=False, separators=(",", ":"))
        instructions = (
            PLAN_INSTRUCTIONS.replace("ALLOWED_ACTIONS", "ALLOWED_ACTIONS")
            + "\n<actions>\n" + payload + "\n</actions>"
        )
    return {
        "request": request,
        "session_id": session_id,
        "allowed": allowed,
        "allowed_map": allowed_map,
        "instructions": instructions,
        "now": moment,
    }


def _contains_forbidden(value) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).strip().lower() in FORBIDDEN_KEYS:
                return True
            if _contains_forbidden(item):
                return True
        return False
    if isinstance(value, list):
        return any(_contains_forbidden(item) for item in value)
    if isinstance(value, str):
        return bool(_URL_RE.search(value) or _COMMAND_RE.search(value))
    return False


def _validate_model_action(raw, prepared):
    if not isinstance(raw, dict) or _contains_forbidden(raw):
        return None
    raw_type = raw.get("type", raw.get("action", raw.get("kind")))
    if not isinstance(raw_type, str):
        return None
    action_type = ALLOWED_MODEL_TYPES.get(
        raw_type.strip().casefold().replace("-", "_").replace(" ", "_")
    )
    if action_type is None:
        return None
    request = prepared.get("request") or {}
    allowed_map = prepared.get("allowed_map") or {}
    if action_type == "propose_plan":
        raw_minutes = raw.get("minutes", raw.get("duration"))
        if raw_minutes is not None:
            try:
                minutes = _normalize_minutes(raw_minutes)
            except TutorPlanError:
                return None
        else:
            minutes = request.get("minutes")
        if request.get("minutes") is not None:
            if minutes is not None and int(minutes) > int(request["minutes"]):
                return None
            minutes = request["minutes"]
        raw_items = raw.get("items", raw.get("option_ids", raw.get("options", [])))
        if isinstance(raw_items, str):
            raw_items = [raw_items]
        if not isinstance(raw_items, list):
            return None
        items = []
        for item in raw_items[:MAX_MODEL_ITEMS]:
            if isinstance(item, dict):
                item = item.get("id")
            if not isinstance(item, str) or item not in allowed_map:
                continue
            action = allowed_map[item]
            if minutes is not None:
                duration = action.get("estimated_minutes")
                if not isinstance(duration, (int, float)) or duration > minutes:
                    continue
            if item not in items:
                items.append(item)
        if not items:
            return None
        return {"type": "propose_plan", "minutes": minutes, "items": items}
    target = raw.get("id", raw.get("option_id", raw.get("practice_id")))
    if isinstance(target, dict):
        target = target.get("id")
    if not isinstance(target, str) or target not in allowed_map:
        return None
    action = allowed_map[target]
    if action_type == "open_practice" and action.get("kind") not in (
        "scene",) + GUIDED_KINDS:
        return None
    if action_type == "recover_evidence" and action.get("kind") != "review":
        return None
    return {"type": action_type, "id": target}


def parse_reply(raw, prepared) -> dict:
    """Separa respuesta hablada de acciones del modelo y descarta las inválidas."""
    text = str(raw or "")
    actions = []
    rejected = 0
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[0].strip().startswith("```"):
            stripped = "\n".join(lines[1:])
            if stripped.rstrip().endswith("```"):
                stripped = stripped.rstrip()[:-3].rstrip()
    parsed = None
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except (TypeError, ValueError):
            parsed = None
    if isinstance(parsed, dict):
        for key in ("reply", "text", "message", "spoken"):
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                text = value.strip()
                break
        else:
            text = ""
        raw_actions = parsed.get("actions", parsed.get("controls", []))
        if raw_actions is None:
            raw_actions = []
        if not isinstance(raw_actions, list):
            raw_actions = [raw_actions]
        for item in raw_actions[:MAX_MODEL_ACTIONS]:
            checked = _validate_model_action(item, prepared)
            if checked is None:
                rejected += 1
            else:
                actions.append(checked)
        if len(raw_actions) > MAX_MODEL_ACTIONS:
            rejected += len(raw_actions) - MAX_MODEL_ACTIONS
    return {"text": text, "actions": actions, "rejected": rejected}


def attach_plan(store_obj, data, prepared, model_actions, *, turn_index=0, now=None):
    """Crea o actualiza el plan validado del turno; nunca ejecuta la actividad."""
    if store_obj is None or not isinstance(prepared, dict):
        return None
    request = prepared.get("request") or {}
    session_id = prepared.get("session_id") or ""
    if not session_id:
        return None
    moment = now if now is not None else now_ms()
    if model_actions:
        propose = next(
            (item for item in model_actions if item.get("type") == "propose_plan"),
            None,
        )
        ids = []
        for item in model_actions:
            if item.get("type") == "propose_plan":
                ids.extend(item.get("items") or [])
            elif item.get("id"):
                ids.append(item["id"])
        minutes = (propose or {}).get("minutes", request.get("minutes"))
        if request.get("minutes") is not None:
            minutes = request["minutes"]
        topic = request.get("topic") or ""
        request_text = request.get("text") or ""
        plan_id = _fingerprint(
            "tutor-plan", session_id, turn_index, request_text, minutes, topic,
            ",".join(ids),
        )
        return create_plan(
            store_obj, session_id=session_id, minutes=minutes, topic=topic,
            request_text=request_text, option_ids=ids, plan_id=plan_id, now=moment,
        )
    if request.get("wants"):
        plan_id = _fingerprint(
            "tutor-plan", session_id, turn_index, request.get("text") or "",
            request.get("minutes"), request.get("topic") or "",
        )
        return create_plan(
            store_obj, session_id=session_id, minutes=request.get("minutes"),
            topic=request.get("topic") or "",
            request_text=request.get("text") or "",
            plan_id=plan_id, now=moment,
        )
    return _active_plan_doc(store_obj, session_id, now=moment)


# --- lanzamiento y retorno --------------------------------------------------

def _launch_id(plan_id, option_id):
    return _fingerprint("tutor-launch", plan_id, option_id)


def _public_launch(launch):
    target = launch.get("target") if isinstance(launch.get("target"), dict) else {}
    option = launch.get("option") if isinstance(launch.get("option"), dict) else {}
    return {
        "id": launch["id"],
        "plan_id": launch["plan_id"],
        "session_id": launch.get("session_id") or "",
        "action_id": launch["action_id"],
        "status": launch.get("status") or "opened",
        "kind": target.get("kind") or option.get("kind") or "",
        "title": option.get("title") or "",
        "href": target.get("href") or "",
        "target": target,
        "return_point": {
            "session_id": launch.get("session_id") or "",
            "plan_id": launch["plan_id"],
            "option_id": launch["action_id"],
        },
    }


def _open_target(store_obj, plan, option, launch_id, moment):
    kind = option.get("kind")
    if kind in GUIDED_KINDS:
        task_id = option.get("task_id") or practice.get_task(kind)["id"]
        try:
            practice.get_task(kind, task_id)
        except practice.PracticeError as exc:
            raise TutorPlanError("La actividad ya no está disponible.",
                                 code="activity_unavailable") from exc
        result = practice.handle(store_obj, {
            "action": "start", "activity": kind, "task_id": task_id,
            "now": moment,
        })
        session_id = (result.get("session") or {}).get("id")
        if not session_id:
            raise TutorPlanError("La actividad ya no está disponible.",
                                 code="activity_unavailable")
        href = "#practice?" + urlencode(
            {"activity": kind, "task": task_id, "from": "tutor"}
        )
        return {
            "kind": "practice", "activity": kind, "task_id": task_id,
            "session_id": session_id, "href": href,
        }
    if kind == "review":
        card_id = option.get("card_id")
        card = store_obj.get_card(card_id) if card_id else None
        if card is None:
            raise TutorPlanError("La actividad ya no está disponible.",
                                 code="activity_unavailable")
        attempt_id = launch_id
        attempt = store_obj.get_recall_attempt(attempt_id)
        if attempt is None:
            store_obj.save_recall_attempt({
                "id": attempt_id, "card_id": card_id, "status": "open",
                "max_clue": 0, "created_at": moment, "updated_at": moment,
            })
        href = "#recall?" + urlencode({"card": card_id, "from": "tutor"})
        return {
            "kind": "recall", "card_id": card_id, "attempt_id": attempt_id,
            "phrase": card.get("phrase") or "", "href": href,
        }
    if kind == "scene":
        catalog = planner.load_catalog()
        try:
            index = int(option.get("scene_index"))
        except (TypeError, ValueError) as exc:
            raise TutorPlanError("La actividad ya no está disponible.",
                                 code="activity_unavailable") from exc
        if index < 0 or index >= len(catalog):
            raise TutorPlanError("La actividad ya no está disponible.",
                                 code="activity_unavailable")
        scene = catalog[index]
        if option.get("scene_title") and scene.get("title") != option.get("scene_title"):
            raise TutorPlanError("La actividad ya no está disponible.",
                                 code="activity_unavailable")
        session_id = "tutor-" + launch_id[:24]
        existing = store_obj.get_session(session_id)
        if existing is None:
            store_obj.save_session({
                "id": session_id,
                "title": scene.get("title") or "Escena",
                "kind": scene.get("kind") or "",
                "goal": scene.get("goal") or "",
                "role": scene.get("role") or "",
                "tutor": False,
                "target": "",
                "hint": scene.get("hint") or "",
                "draft": "",
                "aids": 0,
                "status": "open",
                "created_at": moment,
                "updated_at": moment,
                "turns": [{
                    "author": "assistant",
                    "content": scene.get("opener") or "",
                    "created_at": moment,
                }],
            })
        return {
            "kind": "scene", "session_id": session_id, "scene_index": index,
            "title": scene.get("title") or "", "href": "#chat",
        }
    raise TutorPlanError("Esa acción no está permitida.", code="invalid_plan_action")


def _derive_launch(store_obj, launch):
    """Deriva el estado y el resumen legibles de la actividad abierta."""
    target = launch.get("target") if isinstance(launch.get("target"), dict) else {}
    kind = target.get("kind")
    status = launch.get("status") or "opened"
    summary = launch.get("summary") or ""
    result = launch.get("result") if isinstance(launch.get("result"), dict) else {}
    title = (launch.get("option") or {}).get("title") or ""
    if kind == "practice":
        session = store_obj.get_practice_session(target.get("session_id"))
        if session is None:
            status = "missing"
            summary = "La actividad ya no está disponible; te propongo otra."
            result = {"kind": "practice", "status": "missing"}
        else:
            doc = practice.document(store_obj, session)
            title = doc.get("title") or title
            state = doc.get("status")
            if state == "completed":
                status = "completed"
                total = doc.get("summary") or {}
                summary = (
                    "Práctica «%s» completada: %d intento(s), %d respuesta(s), "
                    "%d error(es), %d ayuda(s)."
                    % (title, total.get("attempts", 0), total.get("answered", 0),
                       total.get("errors", 0), total.get("aids", 0))
                )
                result = {"kind": "practice", "status": "completed",
                          "summary": total, "activity": doc.get("activity"),
                          "task_id": doc.get("task_id")}
            elif state == "abandoned":
                status = "cancelled"
                summary = (
                    "Práctica «%s» cancelada sin cambios en tu historial." % title
                )
                result = {"kind": "practice", "status": "abandoned",
                          "summary": doc.get("summary") or {}}
            else:
                status = "opened"
                summary = "Práctica «%s» en curso." % title
                result = {"kind": "practice", "status": "open"}
    elif kind == "recall":
        attempt = store_obj.get_recall_attempt(target.get("attempt_id"))
        card = store_obj.get_card(target.get("card_id"))
        if card is not None:
            title = "Repaso: «%s»" % (card.get("phrase") or "")
        if attempt is None:
            status = "missing"
            summary = "La actividad ya no está disponible; te propongo otra."
            result = {"kind": "recall", "status": "missing"}
        elif attempt.get("status") == "answered":
            status = "completed"
            outcome = attempt.get("outcome") or ""
            if attempt.get("literal"):
                detail = "recuperada de memoria"
            elif attempt.get("communication"):
                detail = "comunicada con otras palabras"
            else:
                detail = "sin recuperar la expresión"
            summary = (
                "Repaso «%s» terminado: %s (resultado: %s)."
                % (card.get("phrase") if card else title, detail, outcome or "—")
            )
            result = {
                "kind": "recall", "status": "answered",
                "outcome": outcome, "literal": bool(attempt.get("literal")),
                "communication": bool(attempt.get("communication")),
                "max_clue": attempt.get("max_clue", 0),
                "level_before": attempt.get("level_before"),
                "level_after": attempt.get("level_after"),
                "due_after": attempt.get("due_after"),
            }
        elif attempt.get("status") == "abandoned":
            status = "cancelled"
            summary = "Repaso cancelado sin cambios en tu historial de aciertos."
            result = {"kind": "recall", "status": "abandoned"}
        else:
            status = "opened"
            summary = "Repaso en curso."
            result = {"kind": "recall", "status": "open"}
    elif kind == "scene":
        session = store_obj.get_session(target.get("session_id"))
        if session is None:
            status = "missing"
            summary = "La actividad ya no está disponible; te propongo otra."
            result = {"kind": "scene", "status": "missing"}
        else:
            title = session.get("title") or title
            if session.get("status") == "closed":
                status = "completed"
                review = next(
                    (row for row in store_obj.list_reviews()
                     if row.get("session_id") == session.get("id")),
                    None,
                )
                if review and review.get("status") == "done":
                    summary = (
                        "Práctica «%s» completada. Revisión: %s"
                        % (title, review.get("strength") or review.get("focus") or "lista.")
                    )
                    result = {"kind": "scene", "status": "completed",
                              "review_id": review.get("id")}
                else:
                    summary = "Práctica «%s» terminada; la revisión sigue en curso." % title
                    result = {"kind": "scene", "status": "completed"}
            else:
                status = "opened"
                summary = "Práctica «%s» en curso." % title
                result = {"kind": "scene", "status": "open"}
    return status, summary, result, title


def _resume_document(store_obj, plan_doc, session_id, now=None):
    plans = store_obj.list_tutor_plans(session_id=session_id)
    plan_ids = {row["id"] for row in plans}
    if plan_doc is not None:
        plan_ids.add(plan_doc["id"])
    launches = [row for row in store_obj.list_tutor_launches(session_id=session_id)
                if row.get("plan_id") in plan_ids]
    if not launches:
        return None
    launch = launches[0]
    status, summary, result, title = _derive_launch(store_obj, launch)
    changed = (
        status != launch.get("status")
        or summary != (launch.get("summary") or "")
        or result != (launch.get("result") or {})
    )
    if changed:
        updated = dict(launch)
        updated["status"] = status
        updated["summary"] = summary
        updated["result"] = result
        updated["updated_at"] = now if now is not None else now_ms()
        try:
            store_obj.save_tutor_launch(updated)
        except Exception:  # noqa: BLE001 — el resumen se puede reconstruir al leer
            pass
    next_block = None
    controls = []
    if status in ("completed", "cancelled", "missing") and plan_doc is not None:
        options = plan_doc.get("options") or []
        current_index = next(
            (index for index, item in enumerate(options)
             if item["id"] == launch.get("action_id")),
            -1,
        )
        ordered = options[current_index + 1:] + options[:max(0, current_index + 1)]
        next_option = next(
            (item for item in ordered if item["id"] != launch.get("action_id")),
            None,
        )
        if next_option is not None:
            next_block = dict(next_option)
            controls = [{
                "type": "start", "action": "start", "label": "Siguiente bloque",
                "plan_id": plan_doc["id"], "option_id": next_option["id"],
                "enabled": True,
            }]
    return {
        "id": launch["id"],
        "plan_id": launch["plan_id"],
        "session_id": session_id,
        "action_id": launch["action_id"],
        "status": status,
        "title": title,
        "summary": summary,
        "result": result,
        "next_block": next_block,
        "controls": controls,
        "href": (launch.get("target") or {}).get("href") or "",
    }


def plan_payload(store_obj, *, session_id=None, plan_id=None, now=None) -> dict:
    """Lectura pública del plan activo y del resumen de retorno al profesor."""
    plan_doc = None
    if plan_id is not None and plan_id != "":
        plan_doc = plan_document(store_obj, _valid_id(plan_id), now=now)
        session_id = plan_doc.get("session_id") or session_id
    elif session_id is not None and session_id != "":
        session_id = str(session_id)
        if len(session_id) > MAX_ID_CHARS:
            raise TutorPlanError("La sesión no es válida.", code="invalid_query",
                                 status=400)
        plan_doc = _active_plan_doc(store_obj, session_id, now=now)
        if plan_doc is None:
            row = latest_plan(store_obj, session_id)
            if row is not None:
                plan_doc = plan_document(store_obj, row, now=now)
    else:
        raise TutorPlanError("Falta la sesión o el plan.", code="invalid_query",
                             status=400)
    resume = _resume_document(store_obj, plan_doc, session_id, now=now)
    return {
        "plan": plan_doc,
        "resume": resume,
        "controls": (plan_doc or {}).get("controls") or [],
        "session_id": session_id,
        "ok": True,
    }


def state_document(store_obj) -> dict:
    """Resumen para /api/studio/state: plan activo y vuelta a Sam si existe."""
    try:
        sessions = [
            row for row in store_obj.list_sessions(status="open")
            if row.get("tutor")
        ]
    except Exception:  # noqa: BLE001
        return {"session_id": "", "plan": None, "resume": None}
    if not sessions:
        return {"session_id": "", "plan": None, "resume": None}
    session_id = sessions[0]["id"]
    plans = store_obj.list_tutor_plans(session_id=session_id)
    if not plans:
        return {"session_id": session_id, "plan": None, "resume": None}
    try:
        payload = plan_payload(store_obj, session_id=session_id)
    except Exception:  # noqa: BLE001
        return {"session_id": session_id, "plan": None, "resume": None}
    return {
        "session_id": session_id,
        "plan": payload.get("plan"),
        "resume": payload.get("resume"),
        "controls": payload.get("controls") or [],
    }


def _reject_suspicious_body(body):
    if not isinstance(body, dict):
        raise TutorPlanError("El cuerpo debe ser un objeto JSON.",
                             code="invalid_plan_request", status=400)
    for key, value in body.items():
        if str(key).strip().lower() in FORBIDDEN_KEYS:
            raise TutorPlanError("No se permiten URLs ni comandos.",
                                 code="invalid_plan_action", status=422)
        if isinstance(value, str) and (_URL_RE.search(value)
                                       or _COMMAND_RE.search(value)):
            raise TutorPlanError("No se permiten URLs ni comandos.",
                                 code="invalid_plan_action", status=422)


def handle(store_obj, body) -> dict:
    """Despacha los controles del plan: propose/change/start/postpone/cancel/resume."""
    _reject_suspicious_body(body)
    action = body.get("action")
    if not isinstance(action, str) or not action.strip():
        raise TutorPlanError("Falta la acción del plan.",
                             code="invalid_plan_action", status=400)
    action = action.strip().casefold()
    moment = body.get("now")
    if isinstance(moment, str) or isinstance(moment, int) and not isinstance(moment, bool):
        try:
            moment = planner._timestamp(moment)
        except ValueError as exc:
            raise TutorPlanError(str(exc), code="invalid_query", status=400) from exc
    else:
        moment = now_ms()

    if action in ("propose", "plan", "suggest"):
        session_id = body.get("session_id", body.get("session", ""))
        if not isinstance(session_id, str) or len(session_id) > MAX_ID_CHARS:
            raise TutorPlanError("La sesión del plan no es válida.")
        minutes = _normalize_minutes(body.get("minutes", body.get("time")))
        topic = body.get("topic") if isinstance(body.get("topic"), str) else ""
        request_text = _clean_request_text(
            body.get("request", body.get("text", ""))
        )
        option_ids = body.get("option_ids") or body.get("items")
        if option_ids is not None:
            if not isinstance(option_ids, list) or not all(
                isinstance(item, str) for item in option_ids
            ):
                raise TutorPlanError("Las opciones del plan no son válidas.")
            if len(option_ids) > MAX_MODEL_ITEMS:
                raise TutorPlanError("Demasiadas opciones en el plan.")
        return create_plan(
            store_obj, session_id=session_id, minutes=minutes, topic=topic,
            request_text=request_text, option_ids=option_ids, now=moment,
        ) | {"ok": True}

    if action == "change":
        plan_id = _valid_id(body.get("plan_id"), code="invalid_plan")
        row = store_obj.get_tutor_plan(plan_id)
        if row is None:
            raise TutorPlanError("No existe el plan indicado.",
                                 code="plan_not_found", status=404)
        if row.get("status") in ("cancelled", "postponed"):
            raise TutorPlanError("El plan ya está cerrado o pospuesto.",
                                 code="plan_closed", status=409)
        requested = body.get("option_id", body.get("selected_id"))
        if requested is not None:
            requested = _valid_id(requested, code="invalid_plan_option")
        doc = plan_document(store_obj, row, now=moment)
        if (
            requested is not None
            and requested not in doc.get("unavailable", [])
            and not any(item["id"] == requested for item in doc.get("options") or [])
        ):
            raise TutorPlanError("Esa opción no pertenece al plan.",
                                 code="invalid_plan_option", status=422)
        options = doc.get("options") or []
        if not options:
            raise TutorPlanError("No hay otra actividad disponible.",
                                 code="activity_unavailable", status=409)
        if requested and any(item["id"] == requested for item in options):
            selected_id = requested
        else:
            current = doc.get("selected_id")
            ids = [item["id"] for item in options]
            index = ids.index(current) if current in ids else -1
            selected_id = ids[(index + 1) % len(ids)] if len(ids) > 1 else ids[0]
        fresh = store_obj.get_tutor_plan(plan_id)
        updated = dict(fresh)
        updated["selected_id"] = selected_id
        updated["updated_at"] = moment
        saved = _save_plan_row(store_obj, updated,
                               expected_version=fresh.get("version"))
        plan_doc = plan_document(store_obj, saved, now=moment, persist=False)
        return {
            "ok": True, "plan": plan_doc, "executed": False,
            "changed": selected_id != doc.get("selected_id"),
            "unavailable": bool(doc.get("unavailable")),
        }

    if action in ("postpone", "cancel", "later"):
        plan_id = _valid_id(body.get("plan_id"), code="invalid_plan")
        row = store_obj.get_tutor_plan(plan_id)
        if row is None:
            raise TutorPlanError("No existe el plan indicado.",
                                 code="plan_not_found", status=404)
        status = "cancelled" if action == "cancel" else "postponed"
        updated = dict(row)
        updated["status"] = status
        updated["updated_at"] = moment
        saved = _save_plan_row(store_obj, updated,
                               expected_version=row.get("version"))
        plan_doc = plan_document(store_obj, saved, now=moment, persist=False)
        return {"ok": True, "plan": plan_doc, "status": status,
                "postponed": action != "cancel", "cancelled": action == "cancel"}

    if action == "start":
        plan_id = _valid_id(body.get("plan_id"), code="invalid_plan")
        option_id = _valid_id(body.get("option_id", body.get("selected_id")),
                              code="invalid_plan_option")
        row = store_obj.get_tutor_plan(plan_id)
        if row is None:
            raise TutorPlanError("No existe el plan indicado.",
                                 code="plan_not_found", status=404)
        if row.get("status") in ("cancelled", "postponed"):
            raise TutorPlanError("El plan ya está cerrado o pospuesto.",
                                 code="plan_closed", status=409)
        original_ids = [item for item in (row.get("option_ids") or [])
                        if isinstance(item, str)]
        if option_id not in original_ids:
            raise TutorPlanError("Esa opción no pertenece al plan.",
                                 code="invalid_plan_option", status=422)
        doc = plan_document(store_obj, row, now=moment)
        option = next(
            (item for item in doc.get("options") or [] if item["id"] == option_id),
            None,
        )
        if option is None:
            return {
                "ok": True, "executed": False, "unavailable": True,
                "plan": doc,
                "message": "Esa actividad ya no está disponible; te propongo otra.",
            }
        plan_row = store_obj.get_tutor_plan(plan_id)
        ranked, by_id = _ranked_candidates(
            store_obj,
            {
                "text": plan_row.get("request") or "",
                "minutes": plan_row.get("minutes"),
                "topic": plan_row.get("topic") or "",
                "topic_kind": _detect_topic(_norm(
                    (plan_row.get("topic") or "") + " "
                    + (plan_row.get("request") or "")
                )),
                "wants": True,
            },
            moment, plan_row.get("session_id") or "",
        )
        fresh_action = by_id.get(option_id)
        if fresh_action is None or not _action_available(store_obj, fresh_action):
            return {
                "ok": True, "executed": False, "unavailable": True,
                "plan": doc,
                "message": "Esa actividad ya no está disponible; te propongo otra.",
            }
        minutes = plan_row.get("minutes")
        duration = fresh_action.get("estimated_minutes")
        if minutes is not None and (
            not isinstance(duration, (int, float)) or duration > minutes
        ):
            return {
                "ok": True, "executed": False, "unavailable": True,
                "plan": doc,
                "message": "Esa actividad ya no cabe en el tiempo del plan; te propongo otra.",
            }
        launch_id = _launch_id(plan_id, option_id)
        existing = store_obj.get_tutor_launch(launch_id)
        if existing is not None:
            public_option = public_action(fresh_action)
            return {
                "ok": True, "executed": True, "duplicate": True,
                "plan": doc, "launch": _public_launch(existing),
                "href": (existing.get("target") or {}).get("href") or "",
                "activity": existing.get("target") or {},
            }
        launch = {
            "id": launch_id,
            "plan_id": plan_id,
            "session_id": plan_row.get("session_id") or "",
            "action_id": option_id,
            "status": "opened",
            "return": {
                "session_id": plan_row.get("session_id") or "",
                "plan_id": plan_id,
                "option_id": option_id,
            },
            "option": public_action(fresh_action),
            "target": {},
            "created_at": moment,
            "updated_at": moment,
        }
        # El punto de retorno se guarda antes de abrir la actividad.
        store_obj.save_tutor_launch(launch)
        try:
            target = _open_target(store_obj, plan_row, fresh_action, launch_id, moment)
        except Exception:
            store_obj.delete_tutor_launch(launch_id)
            raise
        opened = store_obj.get_tutor_launch(launch_id)
        opened = dict(opened)
        opened["target"] = target
        opened["updated_at"] = moment
        saved_launch = store_obj.save_tutor_launch(opened)
        launch_row = store_obj.get_tutor_launch(launch_id)
        updated_plan = dict(store_obj.get_tutor_plan(plan_id))
        updated_plan["selected_id"] = option_id
        updated_plan["status"] = "launched"
        updated_plan["updated_at"] = moment
        saved_plan = _save_plan_row(
            store_obj, updated_plan,
            expected_version=updated_plan.get("version"),
        )
        return {
            "ok": True, "executed": True, "duplicate": False,
            "plan": plan_document(store_obj, saved_plan, now=moment, persist=False),
            "launch": _public_launch(launch_row),
            "href": target.get("href") or "",
            "activity": target,
        }

    if action == "resume":
        session_id = body.get("session_id", body.get("session"))
        if session_id is None and body.get("plan_id") is not None:
            plan_row = store_obj.get_tutor_plan(
                _valid_id(body.get("plan_id"), code="invalid_plan")
            )
            if plan_row is None:
                raise TutorPlanError("No existe el plan indicado.",
                                     code="plan_not_found", status=404)
            session_id = plan_row.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            raise TutorPlanError("Falta la sesión que se quiere retomar.",
                                 code="invalid_query", status=400)
        session_id = session_id.strip()
        if len(session_id) > MAX_ID_CHARS:
            raise TutorPlanError("La sesión no es válida.", code="invalid_query",
                                 status=400)
        tutor_session = store_obj.get_session(session_id)
        if tutor_session is None or not tutor_session.get("tutor"):
            raise TutorPlanError("No existe una conversación con Sam para retomar.",
                                 code="session_not_found", status=404)
        payload = plan_payload(store_obj, session_id=session_id, now=moment)
        # Reanuda el diálogo previo como sesión abierta más reciente.
        resumed = dict(tutor_session)
        resumed["updated_at"] = moment
        resumed["status"] = "open"
        store_obj.save_session(resumed)
        return {
            "ok": True, "resumed": True, "session_id": session_id,
            "plan": payload.get("plan"), "resume": payload.get("resume"),
            "controls": payload.get("controls") or [],
        }

    raise TutorPlanError("Acción de plan desconocida.", code="invalid_plan_action",
                         status=422)
