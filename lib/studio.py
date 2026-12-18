"""Servicio del estudio: estado HTTP, importación de localStorage y exportación.

La base sigue siendo ``lib/store.py`` (M1A). Este módulo traduce el documento
antiguo de ``localStorage`` (``refire.studio.1``) al estado del almacén, valida
tipos y tamaños, y expone las operaciones que necesita ``app.py``.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict

from . import classic, evidence, memory, observations, oral_reference, planner, practice, progress, recall, recurrence, store, transfer, tutor_plan

MAX_TEXT = 4000
MAX_LONG_TEXT = 10000
MAX_ID = 200
MAX_RECORDS = 5000
MAX_TURNS = 1000
MAX_ITEMS = 50
MAX_ITEM_JSON = 100000
MAX_PREFS_JSON = 200000

ENTITY_TYPES = ("session", "card", "review", "job", "evidence")
JOB_STATES = ("queued", "running", "done", "failed")
REVIEW_STATES = ("pending", "done", "failed")
SESSION_STATES = ("open", "closed")


class StudioError(Exception):
    """Error con código HTTP estable para ``app.py``."""

    code = "studio_error"
    status = 422

    def __init__(self, detail: str, *, code: str | None = None, status: int | None = None):
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class InvalidImport(StudioError):
    code = "invalid_import"
    status = 422


class InvalidState(StudioError):
    code = "invalid_state"
    status = 422


class ImportConfirmationRequired(StudioError):
    code = "confirmation_required"
    status = 409

    def __init__(self, detail: str, counts: dict):
        super().__init__(detail)
        self.counts = counts


class NotFound(StudioError):
    code = "not_found"
    status = 404


class InvalidObservation(StudioError):
    code = "invalid_observation"
    status = 422


class InvalidCorrection(StudioError):
    code = "invalid_correction"
    status = 422


class ObservationNotFound(StudioError):
    code = "observation_not_found"
    status = 404


class InvalidCard(StudioError):
    code = "invalid_card"
    status = 422


class InvalidEvidence(StudioError):
    code = "invalid_evidence"
    status = 422


class EvidenceNotFound(StudioError):
    code = "evidence_not_found"
    status = 404


class InvalidQuery(StudioError):
    code = "invalid_query"
    status = 400


class PlannerUnavailable(StudioError):
    code = "planner_unavailable"
    status = 500


class InvalidRecall(StudioError):
    code = "invalid_recall"
    status = 422


class RecallNotFound(StudioError):
    code = "recall_not_found"
    status = 404


class InvalidPractice(StudioError):
    code = "invalid_practice"
    status = 422


class PracticeNotFound(StudioError):
    code = "practice_not_found"
    status = 404


class InvalidMemory(StudioError):
    code = "invalid_memory"
    status = 422


class MemoryNotFound(StudioError):
    code = "memory_not_found"
    status = 404


class MemoryConfirmationRequired(StudioError):
    code = "confirmation_required"
    status = 409


def _practice_exception(exc) -> StudioError:
    if getattr(exc, "status", None) == 404 or getattr(exc, "code", None) == "practice_not_found":
        return PracticeNotFound(exc.detail)
    if getattr(exc, "status", None) == 400:
        return InvalidQuery(exc.detail)
    return InvalidPractice(exc.detail)


def practice_payload(store_obj, *, activity=None, task=None, session_id=None,
                     now=None, new=False) -> dict:
    """Catálogo y sesión de las actividades guiadas (RF-30)."""
    try:
        return practice.open_payload(
            store_obj, activity=activity, task=task, session_id=session_id,
            now=now, new=new,
        )
    except practice.PracticeError as exc:
        raise _practice_exception(exc) from exc


def handle_practice(store_obj, body) -> dict:
    """Acciones de las actividades guiadas (RF-30)."""
    try:
        return practice.handle(store_obj, body)
    except practice.PracticeError as exc:
        raise _practice_exception(exc) from exc


def transfer_payload(store_obj, *, review_id=None, session_id=None, attempt_id=None,
                     kind=None) -> dict:
    """Segundo intento y transferencia enlazados a una revisión (RF-31)."""
    return transfer.payload(
        store_obj, review_id=review_id, session_id=session_id,
        attempt_id=attempt_id, kind=kind,
    )


def handle_transfer(store_obj, body, generator=None) -> dict:
    """Acciones de segundo intento y transferencia (RF-31)."""
    return transfer.handle(store_obj, body, generator=generator)


def _now_ms() -> int:
    return int(time.time() * 1000)


def fingerprint(*parts) -> str:
    """Huella determinista de 32 hex para registros antiguos sin identificador."""
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


# --- validación genérica ----------------------------------------------------


def _obj(value, label, exc=InvalidImport):
    if not isinstance(value, dict):
        raise exc("%s debe ser un objeto." % label)
    return value


def _list(value, label, *, limit=MAX_RECORDS, exc=InvalidImport, default_empty=False):
    if value is None:
        if default_empty:
            return []
        raise exc("%s debe ser una lista." % label)
    if not isinstance(value, list):
        raise exc("%s debe ser una lista." % label)
    if len(value) > limit:
        raise exc("%s supera el límite de %d elementos." % (label, limit))
    return value


def _text(value, label, *, default="", limit=MAX_TEXT, exc=InvalidImport, required=False):
    if value is None:
        if required:
            raise exc("%s es obligatorio." % label)
        return default
    if not isinstance(value, str):
        raise exc("%s debe ser texto." % label)
    if len(value) > limit:
        raise exc("%s supera el límite de %d caracteres." % (label, limit))
    if required and not value.strip():
        raise exc("%s no puede estar vacío." % label)
    return value


def _opt_text(value, label, *, limit=MAX_TEXT, exc=InvalidImport):
    if value is None:
        return None
    return _text(value, label, limit=limit, exc=exc)


def _bool(value, label, *, default=False, exc=InvalidImport):
    if value is None:
        return default
    if not isinstance(value, bool):
        raise exc("%s debe ser booleano." % label)
    return value


def _int(value, label, *, default=None, min_value=0, max_value=None, exc=InvalidImport):
    if value is None:
        if default is None:
            return None
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise exc("%s debe ser un entero." % label)
    if value < min_value or (max_value is not None and value > max_value):
        raise exc("%s está fuera de rango." % label)
    return value


def _identifier(value, label, *, exc=InvalidImport):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise exc("%s debe ser un identificador no vacío." % label)
    if len(value) > MAX_ID:
        raise exc("%s supera el límite de %d caracteres." % (label, MAX_ID))
    return value


def _record_time(record: dict, keys, *, default=None, exc=InvalidImport):
    for key in keys:
        if key in record and record[key] is not None:
            return _int(record[key], key, min_value=0, exc=exc)
    return default


def _items(value, label, *, exc=InvalidImport):
    if value is None:
        return []
    items = _list(value, label, limit=MAX_ITEMS, exc=exc)
    clean = []
    for index, raw in enumerate(items):
        item = _obj(raw, "%s[%d]" % (label, index), exc)
        for key in ("quote", "said", "better", "why", "phrase", "cue",
                    "explanation", "alternative", "category", "type", "kind",
                    "original", "corrected", "pattern"):
            if key in item and item[key] is not None and not isinstance(item[key], str):
                raise exc("%s[%d].%s debe ser texto." % (label, index, key))
            if isinstance(item.get(key), str) and len(item[key]) > MAX_TEXT:
                raise exc("%s[%d].%s supera el límite de tamaño." % (label, index, key))
        if "id" in item and item["id"] is not None:
            _identifier(item["id"], "%s[%d].id" % (label, index), exc=exc)
        if "decision" in item and item["decision"] is not None:
            if item["decision"] not in observations.DECISIONS:
                raise exc("%s[%d].decision no es válida." % (label, index))
        for key in ("decided_at", "edited_at"):
            if key in item and item[key] is not None:
                _int(item[key], "%s[%d].%s" % (label, index, key),
                     min_value=0, exc=exc)
        try:
            encoded = json.dumps(item, ensure_ascii=False)
        except (TypeError, ValueError) as error:
            raise exc("%s[%d] no es JSON válido." % (label, index)) from error
        if len(encoded) > MAX_ITEM_JSON:
            raise exc("%s[%d] supera el límite de tamaño." % (label, index))
        clean.append(item)
    return clean


def _dialogue(value, label, *, exc=InvalidImport):
    if value is None:
        return []
    lines = _list(value, label, limit=MAX_TURNS, exc=exc)
    result = []
    for index, line in enumerate(lines):
        if not isinstance(line, str):
            raise exc("%s[%d] debe ser texto." % (label, index))
        if len(line) > MAX_TEXT:
            raise exc("%s[%d] supera el límite de %d caracteres." % (label, index, MAX_TEXT))
        result.append(line)
    return result


# --- normalización de la copia antigua de localStorage ----------------------


def _normalize_current(value):
    if value is None:
        return None
    record = _obj(value, "current")
    raw_id = _identifier(record.get("session") or record.get("id"), "current.session")
    lines_raw = record.get("lines")
    if lines_raw is None and isinstance(record.get("opener"), str):
        lines_raw = [record["opener"]]
    if lines_raw is None:
        lines_raw = []
    lines = _list(lines_raw, "current.lines", limit=MAX_TURNS)
    for index, line in enumerate(lines):
        if not isinstance(line, str):
            raise InvalidImport("current.lines[%d] debe ser texto." % index)
        if len(line) > MAX_TEXT:
            raise InvalidImport(
                "current.lines[%d] supera el límite de %d caracteres." % (index, MAX_TEXT)
            )

    title = _text(record.get("title"), "current.title")
    kind = _text(record.get("kind"), "current.kind")
    goal = _text(record.get("goal"), "current.goal")
    role = _text(record.get("role"), "current.role")
    tutor = _bool(record.get("tutor"), "current.tutor", default=False)
    target = _text(record.get("target"), "current.target")
    hint = _text(record.get("hint"), "current.hint")
    draft = _text(record.get("draft"), "current.draft")
    aids = _int(record.get("aids"), "current.aids", default=0)

    metrics = record.get("metrics")
    if metrics is not None and not isinstance(metrics, dict):
        raise InvalidImport("current.metrics debe ser un objeto.")
    if metrics is not None and len(metrics) > MAX_TURNS * 2:
        raise InvalidImport("current.metrics supera el límite de tamaño.")
    metric_values = {}
    for key, meta in (metrics or {}).items():
        if not isinstance(key, str) or not key.isdigit():
            raise InvalidImport("current.metrics necesita índices numéricos.")
        index = int(key)
        if index >= len(lines):
            continue
        if not isinstance(meta, dict):
            raise InvalidImport("current.metrics[%s] debe ser un objeto." % key)
        model = _opt_text(meta.get("model"), "current.metrics[%s].model" % key, limit=MAX_ID)
        ms = _int(meta.get("ms"), "current.metrics[%s].ms" % key, default=None, min_value=0)
        metric_values[index] = (model, ms)

    created_at = _record_time(record, ("created_at", "time", "updated_at"))
    if created_at is None:
        created_at = _now_ms()
    updated_at = _record_time(
        record, ("updated_at", "time", "created_at"), default=created_at
    )
    if raw_id is None:
        raw_id = fingerprint("session-current", title, kind, goal, role, tutor, lines)

    turns = []
    for index, content in enumerate(lines):
        model, ms = metric_values.get(index, (None, None))
        turns.append({
            "author": "assistant" if index % 2 == 0 else "user",
            "content": content,
            "model": model,
            "ms": ms,
            "created_at": created_at,
        })
    return {
        "id": raw_id,
        "title": title,
        "kind": kind,
        "goal": goal,
        "role": role,
        "tutor": tutor,
        "target": target,
        "hint": hint,
        "draft": draft,
        "aids": aids,
        "status": "open",
        "created_at": created_at,
        "updated_at": updated_at,
        "turns": turns,
    }


def _closed_session(session_id, *, title, kind, goal, aids, dialogue, moment):
    return {
        "id": session_id,
        "title": title,
        "kind": kind,
        "goal": goal,
        "role": "",
        "tutor": False,
        "target": "",
        "hint": "",
        "draft": "",
        "aids": aids,
        "status": "closed",
        "created_at": moment,
        "updated_at": moment,
        "turns": [
            {
                "author": "assistant" if index % 2 == 0 else "user",
                "content": line,
                "model": None,
                "ms": None,
                "created_at": moment,
            }
            for index, line in enumerate(dialogue)
        ],
    }


def _ensure_closed_session(sessions_by_id, session_id, *, title, kind, goal, aids,
                           dialogue, moment):
    if session_id in sessions_by_id:
        return
    sessions_by_id[session_id] = _closed_session(
        session_id, title=title, kind=kind, goal=goal, aids=aids,
        dialogue=dialogue, moment=moment,
    )


def _normalize_history(raw_items, sessions_by_id):
    reviews = []
    seen = set()
    for index, raw in enumerate(raw_items):
        record = _obj(raw, "history[%d]" % index)
        title = _text(record.get("title"), "history[%d].title" % index)
        kind = _text(record.get("kind"), "history[%d].kind" % index)
        goal = _text(record.get("goal"), "history[%d].goal" % index)
        model = _opt_text(record.get("model"), "history[%d].model" % index, limit=MAX_ID)
        dialogue = _dialogue(
            record.get("dialogue", record.get("lines")), "history[%d].dialogue" % index
        )
        items = _items(record.get("items"), "history[%d].items" % index)
        strength = _text(record.get("strength"), "history[%d].strength" % index)
        focus = _text(record.get("focus"), "history[%d].focus" % index)
        next_goal = _text(record.get("next"), "history[%d].next" % index)
        aids = _int(record.get("aids"), "history[%d].aids" % index, default=0)
        turns_count = _int(record.get("turns_count"), "history[%d].turns_count" % index)
        if turns_count is None:
            turns_count = _int(record.get("turns"), "history[%d].turns" % index)
        if turns_count is None:
            turns_count = len(dialogue) // 2
        raw_id = _identifier(record.get("id"), "history[%d].id" % index)
        raw_session = _identifier(
            record.get("session") or record.get("session_id"),
            "history[%d].session" % index,
        )
        time_present = any(
            record.get(key) is not None for key in ("time", "created_at", "updated_at")
        )
        created_at = _record_time(record, ("time", "created_at", "updated_at"))
        if created_at is None:
            created_at = _now_ms()
        updated_at = _record_time(
            record, ("updated_at", "time", "created_at"), default=created_at
        )
        if raw_id is None:
            raw_id = fingerprint(
                "review-history", raw_session, title, kind, goal, model,
                created_at if time_present else None, turns_count, aids,
                strength, focus, next_goal, dialogue, items,
            )
        if raw_id in seen:
            raise InvalidImport("history repite el identificador %s." % raw_id)
        seen.add(raw_id)
        if raw_session is None:
            raw_session = fingerprint("session-history", raw_id)
        _ensure_closed_session(
            sessions_by_id, raw_session, title=title, kind=kind, goal=goal,
            aids=aids, dialogue=dialogue, moment=created_at,
        )
        reviews.append({
            "id": raw_id,
            "session_id": raw_session,
            "status": "done",
            "goal": goal,
            "kind": kind,
            "title": title,
            "model": model,
            "turns_count": turns_count,
            "aids": aids,
            "strength": strength,
            "focus": focus,
            "next": next_goal,
            "items": items,
            "error_code": None,
            "error_detail": None,
            "created_at": created_at,
            "updated_at": updated_at,
        })
    return reviews


def _normalize_pending(raw_items, sessions_by_id):
    reviews = []
    seen_reviews = set()
    for index, raw in enumerate(raw_items):
        record = _obj(raw, "pending[%d]" % index)
        title = _text(record.get("title"), "pending[%d].title" % index)
        kind = _text(record.get("kind"), "pending[%d].kind" % index)
        goal = _text(record.get("goal"), "pending[%d].goal" % index)
        model = _opt_text(record.get("model"), "pending[%d].model" % index, limit=MAX_ID)
        dialogue = _dialogue(
            record.get("dialogue", record.get("lines")), "pending[%d].dialogue" % index
        )
        items = _items(record.get("items"), "pending[%d].items" % index)
        strength = _text(record.get("strength"), "pending[%d].strength" % index)
        focus = _text(record.get("focus"), "pending[%d].focus" % index)
        next_goal = _text(record.get("next"), "pending[%d].next" % index)
        aids = _int(record.get("aids"), "pending[%d].aids" % index, default=0)
        turns_count = _int(record.get("turns_count"), "pending[%d].turns_count" % index)
        if turns_count is None:
            turns_count = _int(record.get("turns"), "pending[%d].turns" % index)
        if turns_count is None:
            turns_count = len(dialogue) // 2
        raw_job_id = _identifier(record.get("id"), "pending[%d].id" % index)
        raw_review_id = _identifier(
            record.get("review_id") or record.get("reviewId"),
            "pending[%d].review_id" % index,
        )
        raw_session = _identifier(
            record.get("session") or record.get("session_id"),
            "pending[%d].session" % index,
        )
        error_text = _opt_text(record.get("error"), "pending[%d].error" % index)
        if error_text is None:
            error_text = _opt_text(
                record.get("error_detail"), "pending[%d].error_detail" % index
            )
        error_code = _opt_text(
            record.get("error_code"), "pending[%d].error_code" % index, limit=MAX_ID
        )
        state_raw = record.get("state")
        if state_raw is not None:
            if not isinstance(state_raw, str) or state_raw not in JOB_STATES:
                raise InvalidImport("pending[%d].state no es un estado válido." % index)
        attempt = _int(record.get("attempt"), "pending[%d].attempt" % index,
                       default=1, min_value=1, max_value=1000000)
        started_at = _int(record.get("started_at"), "pending[%d].started_at" % index)
        finished_at = _int(record.get("finished_at"), "pending[%d].finished_at" % index)
        time_present = any(
            record.get(key) is not None for key in ("time", "created_at", "updated_at")
        )
        created_at = _record_time(record, ("time", "created_at", "updated_at"))
        if created_at is None:
            created_at = _now_ms()
        updated_at = _record_time(
            record, ("updated_at", "time", "created_at"), default=created_at
        )
        if raw_job_id is None:
            raw_job_id = fingerprint(
                "job-pending", raw_session, raw_review_id, title, kind, goal, model,
                created_at if time_present else None, turns_count, aids, dialogue,
                error_text, attempt,
            )
        if raw_review_id is None:
            raw_review_id = raw_job_id
        if raw_session is None or raw_session == raw_job_id:
            raw_session = fingerprint("session-pending", raw_job_id)
        if raw_review_id in seen_reviews:
            raise InvalidImport("pending repite el identificador de revisión %s." % raw_review_id)
        seen_reviews.add(raw_review_id)

        job_state = state_raw or ("failed" if (error_text or error_code) else "queued")
        if error_text or error_code:
            job_state = "failed"
            if not error_code:
                error_code = "review_failed"
            if not error_text:
                error_text = "La revisión falló."
        elif job_state == "failed":
            error_code = error_code or "review_failed"
            error_text = error_text or "La revisión falló."
        review_status = "failed" if job_state == "failed" else "pending"

        _ensure_closed_session(
            sessions_by_id, raw_session, title=title, kind=kind, goal=goal,
            aids=aids, dialogue=dialogue, moment=created_at,
        )
        job = {
            "id": raw_job_id,
            "review_id": raw_review_id,
            "session_id": raw_session,
            "attempt": attempt,
            "kind": "review",
            "state": job_state,
            "model": model,
            "error_code": error_code if job_state == "failed" else None,
            "error_detail": error_text if job_state == "failed" else None,
            "created_at": created_at,
            "updated_at": updated_at,
        }
        if started_at is not None:
            job["started_at"] = started_at
        if finished_at is not None:
            job["finished_at"] = finished_at
        reviews.append({
            "id": raw_review_id,
            "session_id": raw_session,
            "status": review_status,
            "goal": goal,
            "kind": kind,
            "title": title,
            "model": model,
            "turns_count": turns_count,
            "aids": aids,
            "strength": strength,
            "focus": focus,
            "next": next_goal,
            "items": items,
            "error_code": error_code if review_status == "failed" else None,
            "error_detail": error_text if review_status == "failed" else None,
            "created_at": created_at,
            "updated_at": updated_at,
            "job": job,
        })
    return reviews


def _normalize_alternatives(value, label):
    if value is None:
        return []
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",")]
    if not isinstance(value, list):
        raise InvalidImport("%s debe ser una lista de textos." % label)
    clean = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise InvalidImport("%s[%d] debe ser texto." % (label, index))
        stripped = item.strip()
        if len(stripped) > 500:
            raise InvalidImport("%s[%d] supera el límite de tamaño." % (label, index))
        if stripped and stripped not in clean:
            clean.append(stripped)
    if len(clean) > 20:
        raise InvalidImport("%s supera el límite de 20 alternativas." % label)
    return clean


def _normalize_cards(raw_items):
    cards = []
    seen = set()
    for index, raw in enumerate(raw_items):
        record = _obj(raw, "cards[%d]" % index)
        phrase = _text(record.get("phrase"), "cards[%d].phrase" % index,
                       limit=500, required=True)
        cue = _text(record.get("cue"), "cards[%d].cue" % index, limit=2000)
        raw_id = _identifier(record.get("id"), "cards[%d].id" % index)
        if raw_id is None:
            raw_id = fingerprint("card", phrase.strip().casefold(), cue.strip().casefold())
        if raw_id in seen:
            raise InvalidImport("cards repite el identificador %s." % raw_id)
        seen.add(raw_id)
        level = _int(record.get("level"), "cards[%d].level" % index, default=0)
        uses = _int(record.get("uses"), "cards[%d].uses" % index, default=0)
        due = _int(record.get("due"), "cards[%d].due" % index, default=None)
        if due is None:
            due = _now_ms()
        created_at = _record_time(record, ("created_at",))
        if created_at is None:
            created_at = due
        updated_at = _record_time(record, ("updated_at",), default=created_at)
        card = {
            "id": raw_id,
            "phrase": phrase,
            "cue": cue,
            "level": level,
            "uses": uses,
            "due": due,
            "created_at": created_at,
            "updated_at": updated_at,
        }
        alternatives = _normalize_alternatives(
            record.get("alternatives"), "cards[%d].alternatives" % index
        )
        if alternatives:
            card["alternatives"] = alternatives
        cards.append(card)
    return cards


def _normalize_preferences(data):
    source = data.get("preferences") if isinstance(data.get("preferences"), dict) else data
    notes = _text(source.get("notes"), "notes", default="", limit=MAX_LONG_TEXT)
    audio = _bool(source.get("audio"), "audio", default=True)
    preview = _bool(source.get("preview"), "preview", default=False)
    model = _text(source.get("model"), "model", default="", limit=MAX_ID)
    try:
        memories = memory.normalize_memory_list(source.get("memories"))

    except ValueError as exc:
        raise InvalidImport(str(exc)) from exc
    return {"notes": notes, "audio": audio, "preview": preview, "model": model,
            "memories": memories}


def normalize_legacy(payload) -> dict:
    """Convierte ``refire.studio.1`` en un estado válido para ``store.save_state``."""
    data = _obj(payload, "la copia local")
    current = _normalize_current(data.get("current"))
    sessions_by_id = OrderedDict()
    if current is not None:
        sessions_by_id[current["id"]] = current
    history = _normalize_history(
        _list(data.get("history"), "history", default_empty=True), sessions_by_id
    )
    pending = _normalize_pending(
        _list(data.get("pending"), "pending", default_empty=True), sessions_by_id
    )
    overlap = {review["id"] for review in history} & {review["id"] for review in pending}
    if overlap:
        raise InvalidImport("history y pending repiten el identificador %s." % sorted(overlap)[0])
    cards = _normalize_cards(_list(data.get("cards"), "cards", default_empty=True))
    preferences = _normalize_preferences(data)
    sessions = [
        session for session_id, session in sessions_by_id.items()
        if current is None or session_id != current["id"]
    ]
    return {
        "current": current,
        "sessions": sessions,
        "history": history,
        "pending": pending,
        "cards": cards,
        "preferences": preferences,
    }


def _unwrap_import(body):
    if not isinstance(body, dict):
        raise InvalidImport("El cuerpo de la importación debe ser un objeto JSON.")
    confirm = body.get("confirm") is True or body.get("merge") is True
    if isinstance(body.get("legacy"), dict):
        return body["legacy"], confirm
    if isinstance(body.get("data"), dict) and set(body).issubset(
        {"data", "confirm", "merge", "format"}
    ):
        return body["data"], confirm
    data = {key: value for key, value in body.items()
            if key not in ("confirm", "merge")} if ("confirm" in body or "merge" in body) else body
    return data, confirm


def _summary(state: dict) -> dict:
    current = state.get("current")
    pending = state.get("pending") or []
    return {
        "current": current["id"] if current else None,
        "counts": {
            "current": 1 if current else 0,
            "history": len(state.get("history") or []),
            "pending": len(pending),
            "cards": len(state.get("cards") or []),
        },
        "ids": {
            "sessions": [session["id"] for session in state.get("sessions") or []],
            "history": [review["id"] for review in state.get("history") or []],
            "pending": [review["id"] for review in pending],
            "jobs": [review["job"]["id"] for review in pending if review.get("job")],
            "cards": [card["id"] for card in state.get("cards") or []],
        },
        "cards": [
            {"id": card["id"], "due": card["due"]} for card in state.get("cards") or []
        ],
    }


def _existing_counts(store_obj) -> dict:
    state = store_obj.load_state()
    return {
        "current": 1 if state.get("current") else 0,
        "history": len(state.get("history") or []),
        "pending": len(state.get("pending") or []),
        "cards": len(state.get("cards") or []),
    }


def _strip_record(record: dict, ignore=()) -> dict:
    return {
        key: value for key, value in record.items()
        if key not in ignore and key not in ("version", "created_at", "updated_at",
                                             "started_at", "finished_at")
    }


def _turns_for_compare(turns):
    return [
        {
            "author": turn.get("author"),
            "content": turn.get("content"),
            "model": turn.get("model"),
            "ms": turn.get("ms"),
        }
        for turn in turns or []
    ]


def _requires_confirmation(store_obj, normalized: dict) -> bool:
    """True si la copia local añade o pisa datos ajenos ya guardados."""
    existing_sessions = {row["id"]: row for row in store_obj.list_sessions()}
    existing_reviews = {row["id"]: row for row in store_obj.list_reviews()}
    existing_jobs = {row["id"]: row for row in store_obj.list_jobs()}
    existing_cards = {row["id"]: row for row in store_obj.list_cards()}
    existing_prefs = store_obj.load_preferences()
    if not (existing_sessions or existing_reviews or existing_jobs
            or existing_cards or existing_prefs):
        return False

    incoming_sessions = {}
    if normalized.get("current"):
        incoming_sessions[normalized["current"]["id"]] = normalized["current"]
    for session in normalized.get("sessions") or []:
        incoming_sessions[session["id"]] = session
    incoming_reviews = {
        review["id"]: review for review in
        (normalized.get("history") or []) + (normalized.get("pending") or [])
    }
    incoming_cards = {card["id"]: card for card in normalized.get("cards") or []}
    incoming_jobs = {
        review["job"]["id"]: review["job"]
        for review in normalized.get("pending") or [] if review.get("job")
    }

    if (set(incoming_sessions) != set(existing_sessions)
            or set(incoming_reviews) != set(existing_reviews)
            or set(incoming_cards) != set(existing_cards)
            or set(incoming_jobs) != set(existing_jobs)):
        return True
    if existing_prefs != normalized.get("preferences"):
        return True

    for session_id, incoming in incoming_sessions.items():
        existing = existing_sessions[session_id]
        incoming_meta = _strip_record(incoming, ignore=("turns", "lines"))
        existing_meta = _strip_record(existing, ignore=("turns", "lines"))
        if incoming_meta != existing_meta:
            return True
        if _turns_for_compare(incoming.get("turns")) != _turns_for_compare(existing.get("turns")):
            return True
    for review_id, incoming in incoming_reviews.items():
        existing = existing_reviews[review_id]
        incoming_meta = _strip_record(incoming, ignore=("job", "items", "dialogue"))
        existing_meta = _strip_record(existing, ignore=("job", "items", "dialogue"))
        if incoming_meta != existing_meta or incoming.get("items") != existing.get("items"):
            return True
        if incoming.get("job") is not None:
            job = incoming["job"]
            existing_job = existing_jobs.get(job["id"])
            if existing_job is None:
                return True
            if _strip_record(job) != _strip_record(existing_job):
                return True
    for card_id, incoming in incoming_cards.items():
        existing = existing_cards[card_id]
        if _strip_record(incoming) != _strip_record(existing):
            return True
    return False


def _expected_for_import(store_obj, normalized: dict) -> dict:
    session_versions = {row["id"]: row["version"] for row in store_obj.list_sessions()}
    review_versions = {row["id"]: row["version"] for row in store_obj.list_reviews()}
    job_versions = {row["id"]: row["version"] for row in store_obj.list_jobs()}
    card_versions = {row["id"]: row["version"] for row in store_obj.list_cards()}
    expected = {"sessions": {}, "reviews": {}, "jobs": {}, "cards": {},
                "preferences": store_obj.preferences_version()}
    if normalized.get("current"):
        session_id = normalized["current"]["id"]
        expected["sessions"][session_id] = session_versions.get(session_id, 0)
    for session in normalized.get("sessions") or []:
        session_id = session["id"]
        expected["sessions"][session_id] = session_versions.get(session_id, 0)
    for review in (normalized.get("history") or []) + (normalized.get("pending") or []):
        review_id = review["id"]
        expected["reviews"][review_id] = review_versions.get(review_id, 0)
        job = review.get("job")
        if job:
            expected["jobs"][job["id"]] = job_versions.get(job["id"], 0)
    for card in normalized.get("cards") or []:
        card_id = card["id"]
        expected["cards"][card_id] = card_versions.get(card_id, 0)
    return expected


def import_legacy(store_obj, body, confirm=None) -> dict:
    """Importa la copia local en una sola transacción, sin duplicar al reintentar."""
    data, wrapped_confirm = _unwrap_import(body)
    if confirm is None:
        confirm = wrapped_confirm
    normalized = normalize_legacy(data)
    if not confirm and _requires_confirmation(store_obj, normalized):
        raise ImportConfirmationRequired(
            "Ya hay datos en el estudio; confirma que quieres combinarlos con la copia local.",
            {"existing": _existing_counts(store_obj), "incoming": _summary(normalized)["counts"]},
        )
    expected = _expected_for_import(store_obj, normalized)
    store_obj.save_state(normalized, expected_versions=expected)
    fresh = state_payload(store_obj)
    return {
        "state": fresh["state"],
        "versions": fresh["versions"],
        "imported": _summary(normalized),
        "status": "imported",
    }


# --- estado, validación de tipos y tamaños ---------------------------------


def _validate_turn(turn, label):
    _obj(turn, label, InvalidState)
    author = turn.get("author")
    if author not in ("assistant", "user"):
        raise InvalidState("%s.author debe ser 'assistant' o 'user'." % label)
    _text(turn.get("content", turn.get("text")), "%s.content" % label, exc=InvalidState)
    if "model" in turn:
        _opt_text(turn["model"], "%s.model" % label, limit=MAX_ID, exc=InvalidState)
    if "ms" in turn and turn["ms"] is not None:
        _int(turn["ms"], "%s.ms" % label, min_value=0, exc=InvalidState)
    if "position" in turn and turn["position"] is not None:
        _int(turn["position"], "%s.position" % label, min_value=0, exc=InvalidState)
    for key in ("created_at",):
        if key in turn and turn[key] is not None:
            _int(turn[key], "%s.%s" % (label, key), min_value=0, exc=InvalidState)
    if "references" in turn and turn["references"] is not None:
        refs = _list(turn["references"], "%s.references" % label, limit=20,
                     exc=InvalidState)
        for ref_index, ref in enumerate(refs):
            _obj(ref, "%s.references[%d]" % (label, ref_index), InvalidState)
            if "id" in ref:
                _identifier(ref.get("id"), "%s.references[%d].id" % (label, ref_index),
                            exc=InvalidState)
        try:
            encoded = json.dumps(refs, ensure_ascii=False)
        except (TypeError, ValueError) as error:
            raise InvalidState("%s.references no es JSON válido." % label) from error
        if len(encoded) > MAX_ITEM_JSON:
            raise InvalidState("%s.references supera el límite de tamaño." % label)
    if "uncertainty" in turn and turn["uncertainty"] is not None:
        _obj(turn["uncertainty"], "%s.uncertainty" % label, InvalidState)
        try:
            encoded = json.dumps(turn["uncertainty"], ensure_ascii=False)
        except (TypeError, ValueError) as error:
            raise InvalidState("%s.uncertainty no es JSON válido." % label) from error
        if len(encoded) > MAX_ITEM_JSON:
            raise InvalidState("%s.uncertainty supera el límite de tamaño." % label)


def _validate_session(session, label):
    _obj(session, label, InvalidState)
    for key in ("id", "title", "kind", "goal", "role", "target", "hint", "draft"):
        if key == "id":
            _identifier(session.get("id"), "%s.id" % label, exc=InvalidState)
        else:
            _text(session.get(key), "%s.%s" % (label, key), exc=InvalidState)
    if "tutor" in session:
        _bool(session["tutor"], "%s.tutor" % label, exc=InvalidState)
    if "aids" in session and session["aids"] is not None:
        _int(session["aids"], "%s.aids" % label, min_value=0, exc=InvalidState)
    if "status" in session and session["status"] is not None:
        if session["status"] not in SESSION_STATES:
            raise InvalidState("%s.status no es válido." % label)
    if "clues" in session and session["clues"] is not None:
        clues = session["clues"]
        if isinstance(clues, list):
            clues = {str(index): level for index, level in enumerate(clues)}
        if not isinstance(clues, dict):
            raise InvalidState("%s.clues debe ser un objeto o una lista." % label)
        for turn_key, level in clues.items():
            if not isinstance(turn_key, str) or not str(turn_key).isdigit():
                raise InvalidState("%s.clues necesita índices numéricos." % label)
            if evidence.normalize_clue(level) is None:
                raise InvalidState("%s.clues[%s] no es un nivel válido." % (label, turn_key))
    if "turns" in session:
        turns = _list(session["turns"], "%s.turns" % label, limit=MAX_TURNS, exc=InvalidState)
        for index, turn in enumerate(turns):
            _validate_turn(turn, "%s.turns[%d]" % (label, index))
    if "lines" in session:
        lines = _list(session["lines"], "%s.lines" % label, limit=MAX_TURNS, exc=InvalidState)
        for index, line in enumerate(lines):
            _text(line, "%s.lines[%d]" % (label, index), exc=InvalidState)
    for key in ("created_at", "updated_at"):
        if key in session and session[key] is not None:
            _int(session[key], "%s.%s" % (label, key), min_value=0, exc=InvalidState)


def _validate_job(job, label):
    _obj(job, label, InvalidState)
    for key in ("id", "review_id", "session_id"):
        _identifier(job.get(key), "%s.%s" % (label, key), exc=InvalidState)
    _text(job.get("kind"), "%s.kind" % label, default="review", exc=InvalidState)
    if job.get("state") is not None and job["state"] not in JOB_STATES:
        raise InvalidState("%s.state no es válido." % label)
    if job.get("attempt") is not None:
        _int(job["attempt"], "%s.attempt" % label, min_value=1, exc=InvalidState)
    for key in ("model", "error_code"):
        if key in job:
            _opt_text(job[key], "%s.%s" % (label, key), limit=MAX_ID if key == "model" else MAX_TEXT,
                      exc=InvalidState)
    if "error_detail" in job:
        _opt_text(job["error_detail"], "%s.error_detail" % label, exc=InvalidState)
    for key in ("created_at", "updated_at", "started_at", "finished_at"):
        if key in job and job[key] is not None:
            _int(job[key], "%s.%s" % (label, key), min_value=0, exc=InvalidState)


def _validate_review(review, label):
    _obj(review, label, InvalidState)
    for key in ("id", "session_id"):
        _identifier(review.get(key), "%s.%s" % (label, key), exc=InvalidState)
    if review.get("status") is not None and review["status"] not in REVIEW_STATES:
        raise InvalidState("%s.status no es válido." % label)
    for key in ("goal", "kind", "title", "strength", "focus", "next"):
        _text(review.get(key), "%s.%s" % (label, key), exc=InvalidState)
    if "model" in review:
        _opt_text(review["model"], "%s.model" % label, limit=MAX_ID, exc=InvalidState)
    if "error_code" in review:
        _opt_text(review["error_code"], "%s.error_code" % label, limit=MAX_ID, exc=InvalidState)
    if "error_detail" in review:
        _opt_text(review["error_detail"], "%s.error_detail" % label, exc=InvalidState)
    for key in ("turns_count", "aids"):
        if key in review and review[key] is not None:
            _int(review[key], "%s.%s" % (label, key), min_value=0, exc=InvalidState)
    if "turns" in review and isinstance(review["turns"], int):
        _int(review["turns"], "%s.turns" % label, min_value=0, exc=InvalidState)
    if "items" in review and review["items"] is not None:
        _items(review["items"], "%s.items" % label, exc=InvalidState)
    if "job" in review and review["job"] is not None:
        _validate_job(review["job"], "%s.job" % label)
    for key in ("created_at", "updated_at"):
        if key in review and review[key] is not None:
            _int(review[key], "%s.%s" % (label, key), min_value=0, exc=InvalidState)


def _validate_card(card, label):
    _obj(card, label, InvalidState)
    if "id" in card:
        _identifier(card.get("id"), "%s.id" % label, exc=InvalidState)
    _text(card.get("phrase"), "%s.phrase" % label, limit=500, required=True, exc=InvalidState)
    _text(card.get("cue"), "%s.cue" % label, limit=2000, exc=InvalidState)
    for key in ("level", "uses", "due", "created_at", "updated_at"):
        if key in card and card[key] is not None:
            _int(card[key], "%s.%s" % (label, key), min_value=0, exc=InvalidState)
    if "alternatives" in card and card["alternatives"] is not None:
        alternatives = card["alternatives"]
        if isinstance(alternatives, str):
            alternatives = [part.strip() for part in alternatives.split(",")]
        if not isinstance(alternatives, list):
            raise InvalidState("%s.alternatives debe ser una lista." % label)
        if len(alternatives) > 20:
            raise InvalidState("%s.alternatives supera el límite." % label)
        for index, item in enumerate(alternatives):
            _text(item, "%s.alternatives[%d]" % (label, index), limit=500,
                  exc=InvalidState)


def validate_state(state):
    _obj(state, "state", InvalidState)
    allowed = {"current", "sessions", "history", "pending", "cards", "jobs", "preferences"}
    unknown = set(state) - allowed
    if unknown:
        raise InvalidState("Claves no válidas en state: %s." % ", ".join(sorted(unknown)))
    if state.get("current") is not None:
        _validate_session(state["current"], "state.current")
    for key in ("sessions", "history", "pending", "cards", "jobs"):
        if key not in state or state[key] is None:
            continue
        rows = _list(state[key], "state.%s" % key, exc=InvalidState)
        for index, row in enumerate(rows):
            label = "state.%s[%d]" % (key, index)
            if key == "sessions":
                _validate_session(row, label)
            elif key in ("history", "pending"):
                _validate_review(row, label)
            elif key == "cards":
                _validate_card(row, label)
            else:
                _validate_job(row, label)
    if state.get("preferences") is not None:
        prefs = _obj(state["preferences"], "state.preferences", InvalidState)
        if isinstance(prefs.get("notes"), str):
            _text(prefs["notes"], "preferences.notes", limit=MAX_LONG_TEXT, exc=InvalidState)
        elif "notes" in prefs and prefs["notes"] is not None:
            raise InvalidState("preferences.notes debe ser texto.")
        for key in ("audio", "preview"):
            if key in prefs and prefs[key] is not None:
                _bool(prefs[key], "preferences.%s" % key, exc=InvalidState)
        if "model" in prefs and prefs["model"] is not None:
            _text(prefs["model"], "preferences.model", limit=MAX_ID, exc=InvalidState)
        if "memories" in prefs and prefs["memories"] is not None:
            try:
                memory.normalize_memory_list(prefs["memories"])
            except ValueError as exc:
                raise InvalidState(str(exc)) from exc
        try:
            encoded = json.dumps(prefs, ensure_ascii=False)
        except (TypeError, ValueError) as error:
            raise InvalidState("preferences no es JSON válido.") from error
        if len(encoded) > MAX_PREFS_JSON:
            raise InvalidState("preferences supera el límite de tamaño.")


def validate_expected_versions(expected):
    if expected is None:
        return
    _obj(expected, "expected_versions", InvalidState)
    for key, value in expected.items():
        if key == "preferences":
            if value is not None:
                _int(value, "expected_versions.preferences", min_value=0, exc=InvalidState)
            continue
        if key not in ("sessions", "reviews", "jobs", "cards"):
            raise InvalidState("Categoría no válida en expected_versions: %s." % key)
        if value is None:
            continue
        mapping = _obj(value, "expected_versions.%s" % key, InvalidState)
        for entity_id, version in mapping.items():
            _identifier(entity_id, "expected_versions.%s" % key, exc=InvalidState)
            _int(version, "expected_versions.%s.%s" % (key, entity_id),
                 min_value=0, exc=InvalidState)


def _decorate_evidence(record, sessions_by_id=None) -> dict:
    item = dict(record)
    item["expression"] = item.get("phrase", "")
    item["date"] = item.get("occurred_at")
    item["session"] = item.get("session_id")
    item["turn_index"] = item.get("turn")
    item["clue_level"] = item.get("max_clue")
    session = (sessions_by_id or {}).get(item.get("session_id"))
    if session is not None:
        item["session_title"] = session.get("title", "")
        turns = session.get("turns") or []
        turn = item.get("turn")
        if isinstance(turn, int) and 0 <= turn < len(turns):
            item["turn_content"] = turns[turn].get("content", "")
            item["turn_author"] = turns[turn].get("author")
    return item


def _evidence_by_card(store_obj):
    sessions = {row["id"]: row for row in store_obj.list_sessions()}
    by_card = {}
    all_items = []
    for record in store_obj.list_evidence():
        item = _decorate_evidence(record, sessions)
        all_items.append(item)
        by_card.setdefault(item.get("card_id"), []).append(item)
    return by_card, all_items


def _card_evidence_summary(card, records) -> dict:
    summary = evidence.summarize(records)
    summary["due"] = card.get("due")
    summary["legacy"] = {
        "uses": card.get("uses", 0),
        "level": card.get("level", 0),
    }
    summary["uses"] = card.get("uses", 0)
    summary["level"] = card.get("level", 0)
    summary["expression"] = card.get("phrase", "")
    return summary


def _card_evidence_bundle(store_obj, card_id):
    card = store_obj.get_card(card_id)
    if card is None:
        return None, []
    sessions = {row["id"]: row for row in store_obj.list_sessions()}
    records = [
        _decorate_evidence(record, sessions)
        for record in store_obj.list_evidence(card_id=card_id)
    ]
    return _card_evidence_summary(card, records), records


def _decorate_saved_evidence(store_obj, record) -> dict:
    if record is None:
        return None
    sessions = {}
    if record.get("session_id"):
        session = store_obj.get_session(record["session_id"])
        if session is not None:
            sessions[record["session_id"]] = session
    return _decorate_evidence(record, sessions)


def _classic_context(store_obj, audio_available):
    """Carga los catálogos clásicos para las recomendaciones de Hoy (RF-39)."""
    drill_doc = classic.drills_catalog()
    shadow_doc = classic.shadow_catalog()
    target = ""
    cards = store_obj.list_cards()
    evidence_rows = store_obj.list_evidence()
    if evidence_rows:
        latest = max(evidence_rows, key=lambda row: (int(row.get("occurred_at") or 0),
                                                     str(row.get("id") or "")))
        target = str(latest.get("phrase") or "")
    if not target and cards:
        ordered = sorted(cards, key=lambda row: (row.get("due") if isinstance(row.get("due"), (int, float)) else float("inf"),
                                                 str(row.get("id") or "")))
        target = str(ordered[0].get("phrase") or "")
    return {
        "drills": drill_doc,
        "shadow_phrases": shadow_doc,
        "target": target,
        "audio_available": bool(audio_available),
    }


def state_payload(store_obj) -> dict:
    state = store_obj.load_state()
    for key in ("history", "pending"):
        for review in state.get(key) or []:
            # ``items`` se conserva tal cual (contrato anterior); ``observations``
            # añade la lectura de citas y decisiones de RF-23.
            review["observations"] = observations.decorate_review(review)
    # RF-31: enlaza cada revisión con su segundo intento y su transferencia.
    transfer_doc = transfer.decorate_state(store_obj, state)
    by_card, all_evidence = _evidence_by_card(store_obj)
    cards = state.get("cards") or []
    if cards or all_evidence:
        for card in cards:
            records = by_card.get(card.get("id"), [])
            summary = _card_evidence_summary(card, records)
            card["evidence"] = records
            card["summary"] = summary
            card["evidence_summary"] = summary
        state["evidence"] = all_evidence
        state["evidence_summary"] = evidence.summarize(all_evidence)
    # La consulta de patrones se recalcula aquí para que cualquier lectura del
    # estado (y cada descarte) devuelva los recuentos vigentes. Vive fuera de
    # ``state`` para no cambiar el contrato exacto de `load_state()`.
    recurring = recurrence.build(
        store_obj.list_reviews(status="done"), store_obj.list_sessions()
    )
    evolution = progress.build(
        store_obj.list_reviews(status="done"),
        store_obj.list_sessions(),
        cards=store_obj.list_cards(),
        evidence=store_obj.list_evidence(),
    )
    versions = {
        "sessions": {row["id"]: row["version"] for row in store_obj.list_sessions()},
        "reviews": {row["id"]: row["version"] for row in store_obj.list_reviews()},
        "jobs": {row["id"]: row["version"] for row in store_obj.list_jobs()},
        "cards": {row["id"]: row["version"] for row in store_obj.list_cards()},
        "evidence": {row["id"]: row["version"] for row in store_obj.list_evidence()},
        "preferences": store_obj.preferences_version(),
    }
    preferences = state.get("preferences") or {}
    audio_default = (
        preferences.get("audio")
        if isinstance(preferences.get("audio"), bool) else True
    )
    try:
        classic_ctx = _classic_context(store_obj, audio_default)
        next_practice = planner.build(
            history=store_obj.list_reviews(status="done"),
            sessions=store_obj.list_sessions(),
            evidence=store_obj.list_evidence(),
            cards=store_obj.list_cards(),
            audio_available=audio_default,
            drills=classic_ctx["drills"],
            shadow_phrases=classic_ctx["shadow_phrases"],
            return_hash="#home",
        )
    except Exception as exc:  # noqa: BLE001
        # El catálogo y el estado siguen disponibles aunque el planificador falle.
        next_practice = {
            "ok": False,
            "error": "planner_unavailable",
            "detail": str(exc),
            "action": None,
            "primary": None,
            "alternatives": [],
            "candidates": [],
            "filtered": [],
            "evidence_refs": [],
            "evidence": [],
        }
    return {"state": state, "versions": versions, "recurring": recurring,
            "progress": evolution, "evolution": evolution,
            "planner": next_practice, "next": next_practice,
            "fluency": evolution.get("fluency"),
            "oral_reference": oral_reference.payload(store_obj),
            "transfer": transfer_doc,
            "transfers": transfer_doc.get("transfers", []),
            "second_attempts": transfer_doc.get("second_attempts", []),
            "attempts": transfer_doc.get("attempts", []),
            "review_links": transfer_doc.get("review_links", {}),
            "tutor": tutor_plan.state_document(store_obj)}


def _incoming_sessions(state):
    rows = []
    if isinstance(state.get("current"), dict):
        rows.append(state["current"])
    for session in state.get("sessions") or []:
        if isinstance(session, dict):
            rows.append(session)
    return rows


def _persist_derived_evidence(store_obj, session) -> list[dict]:
    derived = evidence.derive_session_evidence(session, store_obj.list_cards())
    saved = []
    for record in derived:
        result = store_obj.save_evidence(record, dedupe=True)
        current = store_obj.get_evidence(result["id"])
        if current is not None:
            saved.append(current)
    return saved


def save_state(store_obj, body) -> dict:
    if not isinstance(body, dict):
        raise InvalidState("El cuerpo debe ser un objeto JSON.")
    if "state" in body:
        state = body.get("state")
        expected = body.get("expected_versions", body.get("expected"))
    else:
        state = body
        expected = None
    validate_state(state)
    validate_expected_versions(expected)
    clean = dict(state)
    for key in ("history", "pending"):
        if isinstance(clean.get(key), list):
            rows = []
            for review in clean[key]:
                if isinstance(review, dict) and isinstance(review.get("items"), list):
                    review = dict(review)
                    review["items"] = [
                        observations.stored_item(item) for item in review["items"]
                    ]
                rows.append(review)
            clean[key] = rows
    if isinstance(clean.get("preferences"), dict):
        prefs_clean = dict(clean["preferences"])
        if "memories" in prefs_clean and prefs_clean["memories"] is not None:
            try:
                prefs_clean["memories"] = memory.normalize_memory_list(
                    prefs_clean["memories"], now=store.now_ms()
                )
            except ValueError as exc:
                raise InvalidState(str(exc)) from exc
            clean["preferences"] = prefs_clean
    # Alias habituales de las alternativas válidas de una tarjeta.
    if isinstance(clean.get("cards"), list):
        normalized_cards = []
        for row in clean["cards"]:
            if isinstance(row, dict) and "alternatives" not in row:
                for alias in ("synonyms", "valid_alternatives"):
                    if alias in row:
                        row = dict(row)
                        row["alternatives"] = row.get(alias)
                        break
            normalized_cards.append(row)
        clean["cards"] = normalized_cards
    incoming_sessions = _incoming_sessions(state)
    # Las pistas pueden llegar como mapa ``clues``, lista o en cada turno; se
    # normalizan a ``clues`` por índice de turno antes de guardar para que un
    # turno con pista no contamine a los demás al reabrir.
    for payload_session in incoming_sessions:
        if not isinstance(payload_session, dict):
            continue
        extracted = {}
        for alias in ("clues", "turn_clues", "clue_levels", "max_clues"):
            raw = payload_session.get(alias)
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if str(key).strip().isdigit():
                        level = evidence.normalize_clue(value)
                        if level is not None:
                            index = int(str(key).strip())
                            extracted[index] = max(extracted.get(index, 0), level)
            elif isinstance(raw, list):
                for index, value in enumerate(raw):
                    level = evidence.normalize_clue(value)
                    if level is not None:
                        extracted[index] = max(extracted.get(index, 0), level)
        for index, turn in enumerate(payload_session.get("turns") or []):
            if not isinstance(turn, dict):
                continue
            for extra in ("clue", "max_clue", "clue_level", "hint_level"):
                if extra in turn:
                    level = evidence.normalize_clue(turn.get(extra))
                    if level is not None:
                        extracted[index] = max(extracted.get(index, 0), level)
        if extracted:
            payload_session["clues"] = {str(index): level for index, level in extracted.items()}
            sid = payload_session.get("id")
            if sid:
                if isinstance(clean.get("current"), dict) and clean["current"].get("id") == sid:
                    clean["current"] = dict(clean["current"])
                    clean["current"]["clues"] = payload_session["clues"]
                for index, row in enumerate(clean.get("sessions") or []):
                    if isinstance(row, dict) and row.get("id") == sid:
                        row_copy = dict(row)
                        row_copy["clues"] = payload_session["clues"]
                        clean["sessions"] = list(clean["sessions"])
                        clean["sessions"][index] = row_copy
    store_obj.save_state(clean, expected_versions=expected)
    # Al cerrar una sesión desde el flujo normal se derivan sus evidencias una
    # sola vez; el id determinista hace que reintentar el mismo guardado no duplique.
    for payload_session in incoming_sessions:
        if payload_session.get("status") != "closed":
            continue
        sid = payload_session.get("id")
        if not isinstance(sid, str) or not sid:
            continue
        stored = store_obj.get_session(sid)
        if stored is None:
            continue
        merged = dict(stored)
        for key in ("clues", "turn_clues", "clue_levels", "max_clues",
                    "remembered", "outcome", "alternatives", "synonyms",
                    "valid_alternatives", "task_type"):
            if key in payload_session:
                merged[key] = payload_session[key]
        incoming_turns = payload_session.get("turns")
        stored_turns = merged.get("turns") or []
        if isinstance(incoming_turns, list) and stored_turns:
            merged_turns = []
            for index, turn in enumerate(stored_turns):
                item = dict(turn)
                if index < len(incoming_turns) and isinstance(incoming_turns[index], dict):
                    source = incoming_turns[index]
                    for extra in ("clue", "max_clue", "clue_level"):
                        if extra in source:
                            item[extra] = source[extra]
                merged_turns.append(item)
            merged["turns"] = merged_turns
        _persist_derived_evidence(store_obj, merged)
    return state_payload(store_obj)


def clear_studio(store_obj) -> dict:
    store_obj.clear_state()
    return state_payload(store_obj)


def delete_record(store_obj, data) -> dict:
    data = _obj(data, "delete", InvalidState)
    entity = data.get("entity")
    if entity not in ENTITY_TYPES:
        raise InvalidState("entity debe ser session, card, review, job o evidence.")
    entity_id = _identifier(data.get("id"), "id", exc=InvalidState)
    if entity_id is None:
        raise InvalidState("Falta el id que se quiere borrar.")
    expected = data.get("expected_version")
    if expected is not None:
        expected = _int(expected, "expected_version", min_value=0, exc=InvalidState)
    getters = {
        "session": store_obj.get_session,
        "card": store_obj.get_card,
        "review": store_obj.get_review,
        "job": store_obj.get_job,
        "evidence": store_obj.get_evidence,
    }
    deleters = {
        "session": store_obj.delete_session,
        "card": store_obj.delete_card,
        "review": store_obj.delete_review,
        "job": store_obj.delete_job,
        "evidence": store_obj.delete_evidence,
    }
    current = getters[entity](entity_id)
    if current is None:
        raise NotFound("no existe %s %s" % (entity, entity_id))
    if expected is not None and current.get("version") != expected:
        raise store.VersionConflict(entity, entity_id, expected, current.get("version"))
    deleted = deleters[entity](entity_id)
    if not deleted:
        raise NotFound("no existe %s %s" % (entity, entity_id))
    result = {"deleted": True, "entity": entity, "id": entity_id}
    if entity == "evidence":
        card_id = current.get("card_id")
        result["card_id"] = card_id
        summary, _records = _card_evidence_bundle(store_obj, card_id)
        if summary is not None:
            result["summary"] = summary
    return result


# --- evidencias de recuperación (RF-24) ------------------------------------


_EVIDENCE_NOTE_LIMIT = 2000
_EVIDENCE_TEXT_LIMIT = 4000


def _evidence_card(store_obj, body, existing=None):
    if existing is not None:
        card = store_obj.get_card(existing.get("card_id"))
        if card is None:
            raise InvalidEvidence("La tarjeta de la evidencia ya no existe.")
        return card
    card_id = body.get("card_id")
    if card_id is not None:
        card_id = _identifier(card_id, "card_id", exc=InvalidEvidence)
        card = store_obj.get_card(card_id)
        if card is None:
            raise InvalidEvidence("No existe la tarjeta %s." % card_id)
        return card
    phrase = body.get("phrase", body.get("expression"))
    card = evidence.find_card(store_obj.list_cards(), phrase)
    if card is None:
        raise InvalidEvidence("La evidencia necesita una tarjeta existente.")
    return card


def _evidence_kind(value, *, required=False):
    kind = evidence.normalize_kind(value)
    if kind is None and required:
        raise InvalidEvidence("El tipo de evidencia no es válido.")
    return kind


def _evidence_status(value, *, default="confirmed"):
    status = evidence.normalize_status(value, default=default)
    if status is None:
        raise InvalidEvidence("El estado de la evidencia no es válido.")
    return status


def _evidence_time(body, keys, default):
    for key in keys:
        if key in body and body[key] not in (None, ""):
            try:
                return evidence.parse_time(body[key], default)
            except ValueError as exc:
                raise InvalidEvidence(str(exc)) from exc
    return default


def _evidence_turn(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise InvalidEvidence("El turno debe ser un entero no negativo.")
    if isinstance(value, int):
        turn = value
    elif isinstance(value, str) and value.strip().isdigit():
        turn = int(value.strip())
    else:
        raise InvalidEvidence("El turno debe ser un entero no negativo.")
    if turn < 0:
        raise InvalidEvidence("El turno debe ser un entero no negativo.")
    return turn


def _evidence_clue(value):
    level = evidence.normalize_clue(value)
    if level is None:
        raise InvalidEvidence("La pista máxima debe ser un nivel no negativo.")
    return level


def _evidence_text(value, label, *, default="", limit=_EVIDENCE_TEXT_LIMIT):
    return _text(value, label, default=default, limit=limit, exc=InvalidEvidence)


def _evidence_opt_text(value, label, *, limit=_EVIDENCE_TEXT_LIMIT):
    return _opt_text(value, label, limit=limit, exc=InvalidEvidence)


def _evidence_summary_result(store_obj, card_id, saved, *, duplicate=False, **extra):
    summary, records = _card_evidence_bundle(store_obj, card_id)
    payload = {
        "evidence": _decorate_saved_evidence(store_obj, saved),
        "duplicate": bool(duplicate),
        "card_id": card_id,
        "summary": summary,
        "card_evidence": records,
    }
    payload.update(extra)
    return payload


def record_evidence(store_obj, body: dict) -> dict:
    """Registra una evidencia manual o procedente de un turno."""
    if not isinstance(body, dict):
        raise InvalidEvidence("El cuerpo debe ser un objeto JSON.")
    card = _evidence_card(store_obj, body)
    kind = _evidence_kind(body.get("kind", body.get("type")), required=True)
    occurred_at = _evidence_time(
        body, ("occurred_at", "date", "fecha"), _now_ms()
    )
    session_id = _evidence_opt_text(
        body.get("session_id", body.get("session")), "session_id", limit=MAX_ID
    )
    turn = _evidence_turn(body.get("turn", body.get("turn_index")))
    task_type = _evidence_text(
        body.get("task_type", body.get("task_kind", "")), "task_type", limit=MAX_ID
    )
    max_clue = _evidence_clue(
        body.get("max_clue", body.get("clue", body.get("clue_level")))
    )
    origin = _evidence_text(body.get("origin"), "origin", default="manual",
                            limit=MAX_ID) or "manual"
    default_status = ("pending" if body.get("doubtful") or body.get("needs_confirmation")
                      else "confirmed")
    status = _evidence_status(body.get("status"), default=default_status)
    quote = _evidence_text(
        body.get("quote", body.get("text", body.get("context", ""))), "quote"
    )
    note = _evidence_text(body.get("note"), "note", limit=_EVIDENCE_NOTE_LIMIT)
    outcome = _evidence_opt_text(body.get("outcome"), "outcome", limit=MAX_ID)
    matched_text = _evidence_opt_text(body.get("matched_text"), "matched_text")
    used_expression = body.get("used_expression", True)
    if not isinstance(used_expression, bool):
        used_expression = bool(used_expression)
    evidence_key = _identifier(
        body.get("id", body.get("evidence_id")), "id", exc=InvalidEvidence
    )
    if evidence_key is None and (session_id is not None or turn is not None):
        evidence_key = evidence.evidence_id(
            kind, card["id"], session_id, "-" if turn is None else turn, origin
        )
    expected = body.get("expected_version")
    if expected is not None:
        expected = _int(expected, "expected_version", min_value=0, exc=InvalidEvidence)
    data = {
        "id": evidence_key,
        "card_id": card["id"],
        "phrase": card.get("phrase", ""),
        "kind": kind,
        "occurred_at": occurred_at,
        "session_id": session_id,
        "turn": turn,
        "task_type": task_type,
        "max_clue": max_clue,
        "origin": origin,
        "status": status,
        "quote": quote,
        "note": note,
        "outcome": outcome,
        "matched_text": matched_text,
        "used_expression": used_expression,
        "created_at": occurred_at,
        "updated_at": _now_ms(),
    }
    result = store_obj.save_evidence(data, expected_version=expected, dedupe=True)
    saved = store_obj.get_evidence(result["id"])
    return _evidence_summary_result(
        store_obj, card["id"], saved,
        duplicate=result["status"] == "exists",
        version=result["version"],
        status=result["status"],
    )


def update_evidence(store_obj, body: dict) -> dict:
    """Edita, confirma o descarta una evidencia existente."""
    if not isinstance(body, dict):
        raise InvalidEvidence("El cuerpo debe ser un objeto JSON.")
    evidence_key = _identifier(
        body.get("id", body.get("evidence_id")), "id", exc=InvalidEvidence
    )
    if evidence_key is None:
        raise InvalidEvidence("Falta el id de la evidencia.")
    existing = store_obj.get_evidence(evidence_key)
    if existing is None:
        raise EvidenceNotFound("No existe la evidencia %s." % evidence_key)
    action_raw = body.get("action")
    action = (action_raw.strip().casefold().replace("-", "_").replace(" ", "_")
              if isinstance(action_raw, str) else "")
    if action in ("delete", "remove", "erase"):
        return delete_evidence(store_obj, body)
    card = _evidence_card(store_obj, body, existing=existing)
    data = {
        "id": evidence_key,
        "card_id": existing["card_id"],
        "phrase": existing.get("phrase", ""),
        "kind": existing.get("kind"),
        "occurred_at": existing.get("occurred_at"),
        "session_id": existing.get("session_id"),
        "turn": existing.get("turn"),
        "task_type": existing.get("task_type", ""),
        "max_clue": existing.get("max_clue", 0),
        "origin": existing.get("origin", "manual"),
        "status": existing.get("status", "confirmed"),
        "quote": existing.get("quote", ""),
        "note": existing.get("note", ""),
        "outcome": existing.get("outcome"),
        "matched_text": existing.get("matched_text"),
        "used_expression": existing.get("used_expression", True),
    }
    if action in ("confirm", "accept", "accept_evidence", "confirmar"):
        data["status"] = "confirmed"
    elif action in ("dismiss", "discard", "reject", "descartar"):
        data["status"] = "dismissed"
    elif action in ("reopen", "pending", "confirm_pending"):
        data["status"] = "pending"
    if "kind" in body or "type" in body:
        data["kind"] = _evidence_kind(body.get("kind", body.get("type")), required=True)
    if any(key in body for key in ("occurred_at", "date", "fecha")):
        data["occurred_at"] = _evidence_time(
            body, ("occurred_at", "date", "fecha"), existing["occurred_at"]
        )
    if "session_id" in body or "session" in body:
        data["session_id"] = _evidence_opt_text(
            body.get("session_id", body.get("session")), "session_id", limit=MAX_ID
        )
    if "turn" in body or "turn_index" in body:
        data["turn"] = _evidence_turn(body.get("turn", body.get("turn_index")))
    if "task_type" in body or "task_kind" in body:
        data["task_type"] = _evidence_text(
            body.get("task_type", body.get("task_kind", "")), "task_type",
            limit=MAX_ID,
        )
    if "max_clue" in body or "clue" in body or "clue_level" in body:
        data["max_clue"] = _evidence_clue(
            body.get("max_clue", body.get("clue", body.get("clue_level")))
        )
    if "origin" in body:
        data["origin"] = _evidence_text(
            body.get("origin"), "origin", limit=MAX_ID
        ) or existing.get("origin", "manual")
    if "status" in body:
        data["status"] = _evidence_status(body.get("status"))
    if "quote" in body or "text" in body:
        data["quote"] = _evidence_text(body.get("quote", body.get("text", "")), "quote")
    if "phrase" in body or "expression" in body:
        data["phrase"] = _evidence_text(
            body.get("phrase", body.get("expression", "")), "phrase", limit=500
        )
    if "note" in body:
        data["note"] = _evidence_text(
            body.get("note"), "note", limit=_EVIDENCE_NOTE_LIMIT
        )
    if "outcome" in body:
        data["outcome"] = _evidence_opt_text(body.get("outcome"), "outcome", limit=MAX_ID)
    if "matched_text" in body:
        data["matched_text"] = _evidence_opt_text(body.get("matched_text"), "matched_text")
    if "used_expression" in body:
        data["used_expression"] = bool(body.get("used_expression"))
    expected = body.get("expected_version")
    if expected is not None:
        expected = _int(expected, "expected_version", min_value=0, exc=InvalidEvidence)
    data["updated_at"] = _now_ms()
    result = store_obj.save_evidence(data, expected_version=expected)
    saved = store_obj.get_evidence(result["id"])
    return _evidence_summary_result(
        store_obj, card["id"], saved,
        version=result["version"], status=result["status"],
    )


def confirm_evidence(store_obj, body: dict) -> dict:
    if not isinstance(body, dict):
        raise InvalidEvidence("El cuerpo debe ser un objeto JSON.")
    payload = dict(body)
    payload["action"] = "confirm"
    return update_evidence(store_obj, payload)


def delete_evidence(store_obj, body: dict) -> dict:
    if not isinstance(body, dict):
        raise InvalidEvidence("El cuerpo debe ser un objeto JSON.")
    evidence_key = _identifier(
        body.get("id", body.get("evidence_id")), "id", exc=InvalidEvidence
    )
    if evidence_key is None:
        raise InvalidEvidence("Falta el id de la evidencia.")
    existing = store_obj.get_evidence(evidence_key)
    if existing is None:
        raise EvidenceNotFound("No existe la evidencia %s." % evidence_key)
    expected = body.get("expected_version")
    if expected is not None:
        expected = _int(expected, "expected_version", min_value=0, exc=InvalidEvidence)
        if existing.get("version") != expected:
            raise store.VersionConflict(
                "evidence", evidence_key, expected, existing.get("version")
            )
    if not store_obj.delete_evidence(evidence_key):
        raise EvidenceNotFound("No existe la evidencia %s." % evidence_key)
    card_id = existing.get("card_id")
    summary, records = _card_evidence_bundle(store_obj, card_id)
    return {
        "deleted": True,
        "id": evidence_key,
        "card_id": card_id,
        "summary": summary,
        "card_evidence": records,
    }


def handle_evidence(store_obj, body: dict) -> dict:
    """Despacha las acciones de ``/api/studio/evidence``."""
    if not isinstance(body, dict):
        raise InvalidEvidence("El cuerpo debe ser un objeto JSON.")
    action = body.get("action")
    if action is None:
        if "card_id" in body or "phrase" in body or "expression" in body:
            return record_evidence(store_obj, body)
        if "id" in body or "evidence_id" in body:
            return update_evidence(store_obj, body)
        return record_evidence(store_obj, body)
    if not isinstance(action, str):
        raise InvalidEvidence("La acción de evidencia no es válida.")
    key = action.strip().casefold().replace("-", "_").replace(" ", "_")
    if key in ("record", "add", "create", "registrar", "anadir", "añadir"):
        return record_evidence(store_obj, body)
    if key in ("update", "edit", "save", "editar", "guardar"):
        return update_evidence(store_obj, body)
    if key in ("confirm", "accept", "confirmar", "aceptar"):
        return confirm_evidence(store_obj, body)
    if key in ("delete", "remove", "erase", "borrar", "eliminar"):
        return delete_evidence(store_obj, body)
    if key in ("process", "scan", "derive", "procesar"):
        return process_session_evidence(store_obj, body)
    raise InvalidEvidence("Acción de evidencia desconocida: %s." % action)


def process_session_evidence(store_obj, body: dict) -> dict:
    """Deriva evidencias de una sesión cerrada (procesado idempotente)."""
    if not isinstance(body, dict):
        raise InvalidEvidence("El cuerpo debe ser un objeto JSON.")
    payload_session = body.get("session") if isinstance(body.get("session"), dict) else None
    session_id = body.get("session_id")
    if session_id is None and payload_session is not None:
        session_id = payload_session.get("id")
    if session_id is None:
        candidate = body.get("id")
        if isinstance(candidate, str):
            session_id = candidate
    if session_id is not None:
        session_id = _identifier(session_id, "session_id", exc=InvalidEvidence)
    session = None
    if session_id is not None:
        session = store_obj.get_session(session_id)
    if payload_session is not None:
        merged = dict(session or {})
        merged.update(payload_session)
        if not merged.get("id") and session_id is None:
            raise InvalidEvidence("La sesión necesita un id.")
        session = merged
    if session is None:
        if session_id is None:
            raise InvalidEvidence("Falta el id de la sesión que se quiere procesar.")
        raise NotFound("no existe session %s" % session_id)
    if session.get("status") not in (None, "closed"):
        raise InvalidEvidence("Solo se procesan sesiones cerradas.")
    for key in ("remembered", "outcome", "alternatives", "task_type", "clues"):
        if key in body:
            session[key] = body[key]
    before = {record["id"] for record in store_obj.list_evidence(session_id=session["id"])}
    saved_now = _persist_derived_evidence(store_obj, session)
    after = store_obj.list_evidence(session_id=session["id"])
    created_ids = {record["id"] for record in saved_now} - before
    sessions = {session["id"]: session}
    decorated = [_decorate_evidence(record, sessions) for record in after]
    cards = []
    for card_id in sorted({record.get("card_id") for record in after if record.get("card_id")}):
        summary, _records = _card_evidence_bundle(store_obj, card_id)
        if summary is not None:
            cards.append({"card_id": card_id, "summary": summary})
    return {
        "session_id": session["id"],
        "evidence": decorated,
        "created": len(created_ids),
        "duplicates": len(saved_now) - len(created_ids),
        "cards": cards,
    }


# --- observaciones y evidencias (RF-23) ------------------------------------


def _find_observation(store_obj, observation_key: str):
    """Busca una observación por su id estable en todas las revisiones."""
    for review in store_obj.list_reviews():
        items = review.get("items")
        if not isinstance(items, list):
            continue
        for index, raw in enumerate(items):
            if not isinstance(raw, dict):
                continue
            current = observations.decorate_item(review, raw, index)
            if current["id"] == observation_key:
                return review, index, raw, current
    return None


def update_observation(store_obj, body: dict) -> dict:
    """Aplica aceptar, descartar, deshacer, fallo de ASR o corrección."""
    if not isinstance(body, dict):
        raise InvalidObservation("El cuerpo debe ser un objeto JSON.")
    observation_key = _identifier(body.get("id"), "id", exc=InvalidObservation)
    if observation_key is None:
        raise InvalidObservation("Falta el id de la observación.")
    action = observations.normalize_action(body.get("action"))
    if action is None and "decision" in body:
        action = observations.normalize_action(body.get("decision"))
    if action is None:
        raise InvalidObservation("Acción de observación desconocida.")
    found = _find_observation(store_obj, observation_key)
    if found is None:
        raise ObservationNotFound("No existe la observación %s." % observation_key)
    review, index, _raw, current = found
    corrected = None
    if action == "correct":
        value = body.get("corrected")
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_TEXT:
            raise InvalidCorrection(
                "Escribe un texto corregido de hasta %d caracteres." % MAX_TEXT
            )
        corrected = value.strip()
    expected = body.get("expected_version")
    if expected is not None:
        expected = _int(expected, "expected_version", min_value=0, exc=InvalidObservation)
    raw_items = [dict(item) if isinstance(item, dict) else item
                 for item in (review.get("items") or [])]
    base = observations.stored_item(raw_items[index])
    updated = observations.apply_action(
        base, action, corrected=corrected, now=_now_ms()
    )
    if current.get("id"):
        updated["id"] = current["id"]
    raw_items[index] = updated
    saved = store_obj.save_review(
        {"id": review["id"], "items": raw_items, "updated_at": _now_ms()},
        expected_version=expected,
    )
    fresh = store_obj.get_review(review["id"])
    decorated = observations.decorate_review(fresh)
    observation = (decorated[index] if index < len(decorated)
                   else observations.decorate_item(fresh, updated, index))
    return {
        "observation": observation,
        "review_id": review["id"],
        "review_version": saved["version"],
        "status": saved["status"],
    }


def evidence_payload(store_obj) -> dict:
    """Observaciones válidas (RF-23) y evidencias de recuperación (RF-24)."""
    doc = observations.evidence(store_obj.list_reviews(status="done"))
    payload = state_payload(store_obj)
    state = payload["state"]
    cards = []
    for card in state.get("cards") or []:
        summary = card.get("summary") or {}
        cards.append({
            "id": card.get("id"),
            "card_id": card.get("id"),
            "phrase": card.get("phrase", ""),
            "cue": card.get("cue", ""),
            "due": card.get("due"),
            "alternatives": card.get("alternatives", []),
            "summary": summary,
            "counts": summary.get("counts", {}),
            "legacy": summary.get("legacy", {}),
            "evidence": card.get("evidence", []),
        })
    doc["cards"] = cards
    doc["recoveries"] = state.get("evidence", [])
    doc["evidence"] = state.get("evidence", [])
    doc["recovery_profile"] = state.get("evidence_summary", {})
    doc["recurring"] = payload.get("recurring", {})
    doc["progress"] = payload.get("progress", {})
    doc["evolution"] = payload.get("progress", {})
    doc["planner"] = payload.get("planner", {})
    doc["next"] = payload.get("planner", {})
    doc["fluency"] = payload.get("fluency") or (payload.get("progress") or {}).get("fluency")
    return doc


def next_payload(store_obj, *, minutes=None, audio=None, now=None) -> dict:
    """Propuesta determinista de la siguiente práctica (RF-27)."""
    try:
        preferences = store_obj.load_preferences()
        default_audio = (
            preferences.get("audio")
            if isinstance(preferences.get("audio"), bool) else True
        )
        audio_flag = (
            planner._normalize_audio(audio, default_audio)
            if audio is not None else default_audio
        )
        sessions = store_obj.list_sessions()
        current = next(
            (row for row in sessions if row.get("status") == "open"), None
        )
        classic_ctx = _classic_context(store_obj, audio_flag)
        return planner.build(
            now=now,
            history=store_obj.list_reviews(status="done"),
            sessions=sessions,
            current=current,
            evidence=store_obj.list_evidence(),
            cards=store_obj.list_cards(),
            audio_available=audio_flag,
            minutes=minutes,
            drills=classic_ctx["drills"],
            shadow_phrases=classic_ctx["shadow_phrases"],
            return_hash="#home",
        )
    except ValueError as exc:
        raise InvalidQuery(str(exc)) from exc
    except StudioError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PlannerUnavailable(str(exc)) from exc


def classic_payload(store_obj, *, kind=None, item_id=None, catalog_only=False) -> dict:
    """Resuelve un drill o una frase de shadowing por id con caída al catálogo."""
    kind_key = str(kind or "").strip().casefold()
    if catalog_only or not kind_key:
        drills = classic.drills_catalog()
        shadow_doc = classic.shadow_catalog()
        if kind_key in ("shadow", "shadowing", "shadow_phrase"):
            return {"ok": True, "kind": "shadow", "catalog": shadow_doc["items"],
                    "items": shadow_doc["items"], "catalog_url": "index.html#shadow"}
        if kind_key in ("drill", "drills"):
            return {"ok": True, "kind": "drill", "catalog": drills["items"],
                    "items": drills["items"], "catalog_url": "index.html#drills"}
        return {"ok": True, "drills": drills, "shadow": classic.shadow_catalog(),
                "catalog": {"drills": drills["items"], "shadow": classic.shadow_catalog()["items"]}}
    if kind_key in ("drill", "drills"):
        result = classic.resolve_drill(item_id)
    elif kind_key in ("shadow", "shadowing", "shadow_phrase"):
        result = classic.resolve_shadow(item_id)
    else:
        raise InvalidQuery("kind debe ser drill o shadow.")
    return result


def recurrence_payload(store_obj, *, window=None, min_sample=None, family=None,
                       pattern=None, status=None) -> dict:
    """Consulta de errores recurrentes por patrón estable (RF-25)."""
    def _positive(value, label):
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise InvalidQuery("%s debe ser un entero positivo." % label)
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise InvalidQuery("%s debe ser un entero positivo." % label) from exc
        if number < 1 or number > MAX_RECORDS:
            raise InvalidQuery("%s debe estar entre 1 y %d." % (label, MAX_RECORDS))
        return number

    window_value = _positive(window, "window")
    min_value = _positive(min_sample, "min_sample")
    try:
        return recurrence.build(
            store_obj.list_reviews(status="done"),
            store_obj.list_sessions(),
            window=window_value or recurrence.DEFAULT_WINDOW,
            min_sample=min_value or recurrence.DEFAULT_MIN_SAMPLE,
            family=family,
            pattern=pattern,
            status=status,
        )
    except ValueError as exc:
        raise InvalidQuery(str(exc)) from exc


def progress_payload(store_obj, *, period=None, modality=None, task_type=None,
                     window=None, min_sample=None, from_date=None, to_date=None) -> dict:
    """Consulta de evolución del alumno con ejemplos y fuentes comparables (RF-26/RF-35)."""
    try:
        return progress.build(
            store_obj.list_reviews(status="done"),
            store_obj.list_sessions(),
            cards=store_obj.list_cards(),
            evidence=store_obj.list_evidence(),
            period=period,
            modality=modality,
            task_type=task_type,
            window=window if window is not None else progress.DEFAULT_WINDOW,
            min_sample=(
                min_sample if min_sample is not None else progress.DEFAULT_MIN_SAMPLE
            ),
            from_date=from_date,
            to_date=to_date,
        )
    except ValueError as exc:
        raise InvalidQuery(str(exc)) from exc


# Alias pedido por el nombre del encargo («evolución»).
evolution_payload = progress_payload


def oral_reference_payload(store_obj, evaluation_id=None) -> dict:
    """Referencia oral inicial opcional (RF-36)."""
    return oral_reference.payload(store_obj, evaluation_id)


def handle_oral_reference(store_obj, body) -> dict:
    """Acciones de la referencia oral inicial (RF-36)."""
    return oral_reference.handle(store_obj, body)


def card_evidence_payload(store_obj, card_id=None) -> dict:
    """Evidencias de recuperación agrupadas por tarjeta (sin métricas de RF-23)."""
    payload = state_payload(store_obj)
    state = payload["state"]
    cards = []
    for card in state.get("cards") or []:
        if card_id is not None and card.get("id") != card_id:
            continue
        cards.append({
            "id": card.get("id"),
            "card_id": card.get("id"),
            "phrase": card.get("phrase", ""),
            "cue": card.get("cue", ""),
            "due": card.get("due"),
            "alternatives": card.get("alternatives", []),
            "summary": card.get("summary") or {},
            "evidence": card.get("evidence", []),
        })
    return {
        "cards": cards,
        "evidence": state.get("evidence", []),
        "summary": state.get("evidence_summary", {}),
    }


def add_card(store_obj, body: dict) -> dict:
    """Guarda una expresión en Mi inglés sin duplicarla si ya existe."""
    if not isinstance(body, dict):
        raise InvalidCard("El cuerpo debe ser un objeto JSON.")
    phrase = body.get("phrase")
    if not isinstance(phrase, str) or not phrase.strip() or len(phrase.strip()) > 500:
        raise InvalidCard("Escribe una expresión de hasta 500 caracteres.")
    cue = body.get("cue", "")
    if cue is None:
        cue = ""
    if not isinstance(cue, str) or len(cue) > 2000:
        raise InvalidCard("La pista debe ser texto de hasta 2000 caracteres.")
    alternatives = body.get("alternatives")
    if alternatives is None:
        alternatives = body.get("synonyms", body.get("valid_alternatives"))
    if alternatives is None:
        alternatives = []
    if isinstance(alternatives, str):
        alternatives = [part.strip() for part in alternatives.split(",")]
    if not isinstance(alternatives, list) or len(alternatives) > 20:
        raise InvalidCard("Las alternativas deben ser una lista de hasta 20 textos.")
    clean_alternatives = []
    for item in alternatives:
        if not isinstance(item, str) or len(item.strip()) > 500:
            raise InvalidCard("Cada alternativa debe ser texto de hasta 500 caracteres.")
        if item.strip() and item.strip() not in clean_alternatives:
            clean_alternatives.append(item.strip())
    now = _now_ms()
    due = body.get("due", now)
    if due is not None:
        due = _int(due, "due", min_value=0, exc=InvalidCard)
    else:
        due = now
    data = {
        "phrase": phrase.strip(),
        "cue": cue.strip(),
        "level": 0,
        "uses": 0,
        "due": due,
        "created_at": now,
        "updated_at": now,
    }
    if clean_alternatives:
        data["alternatives"] = clean_alternatives
    if body.get("id") is not None:
        data["id"] = _identifier(body.get("id"), "id", exc=InvalidCard)
    result = store_obj.ensure_card(data)
    card = dict(result["card"])
    summary, records = _card_evidence_bundle(store_obj, card["id"])
    card["evidence"] = records
    card["summary"] = summary
    card["evidence_summary"] = summary
    return {
        "card": card,
        "duplicate": result["status"] == "exists",
        "version": result["version"],
    }


# --- recuperación con pistas graduadas (RF-29) ------------------------------


def _recall_clock(value):
    if value is None or value == "":
        return _now_ms()
    try:
        return evidence.parse_time(value)
    except ValueError as exc:
        raise InvalidRecall("La fecha del intento no es válida.") from exc


def _recall_text(value, label, *, limit=MAX_TEXT, required=False):
    return _text(value, label, limit=limit, exc=InvalidRecall, required=required).strip()


def _recall_card_bundle(store_obj, card_id):
    card = store_obj.get_card(card_id)
    if card is None:
        return None
    summary, records = _card_evidence_bundle(store_obj, card_id)
    out = dict(card)
    out["evidence"] = records
    out["summary"] = summary
    out["evidence_summary"] = summary
    return out


def _recall_attempt_result(attempt, evidence_row=None):
    if not isinstance(attempt, dict) or attempt.get("status") != "answered":
        return None
    self_assessment = attempt.get("self_assessment")
    level_before = int(attempt.get("level_before") or 0)
    level_after = int(attempt.get("level_after") or 0)
    # El calendario solo sube un nivel al acertar sin ayuda; el resto de
    # cierres deja el nivel en 0. Así una autoevaluación posterior no reescribe
    # el resultado ya guardado.
    ok = bool(level_after == level_before + 1 and level_after > 0)
    return {
        "ok": ok,
        "kind": (evidence_row or {}).get("kind"),
        "origin": (evidence_row or {}).get("origin"),
        "outcome": attempt.get("outcome"),
        "max_clue": attempt.get("max_clue", 0),
        "literal": bool(attempt.get("literal")),
        "communication": bool(attempt.get("communication")),
        "matched_text": (evidence_row or {}).get("matched_text"),
        "first_answer": attempt.get("first_answer", ""),
        "answer": attempt.get("final_answer", ""),
        "level_before": attempt.get("level_before"),
        "level_after": attempt.get("level_after"),
        "due_before": attempt.get("due_before"),
        "due_after": attempt.get("due_after"),
        "interval_days": attempt.get("interval_days"),
        "self_assessment": self_assessment,
        "evidence_id": attempt.get("evidence_id"),
    }


def _recall_document(store_obj, card, attempt, *, result=None, evidence_row=None,
                     include_solution=False):
    doc = recall.presentation(card, attempt, include_solution=include_solution)
    if not isinstance(attempt, dict):
        return doc
    first = attempt.get("first_answer") or ""
    if attempt.get("status") == "answered":
        ev_row = evidence_row
        if ev_row is None and attempt.get("evidence_id"):
            ev_row = store_obj.get_evidence(attempt["evidence_id"])
        doc["result"] = result or _recall_attempt_result(attempt, ev_row)
        doc["evaluation"] = {
            "literal": bool(attempt.get("literal")),
            "communication": bool(attempt.get("communication")),
            "alternative": bool((ev_row or {}).get("matched_text")),
            "matched_text": (ev_row or {}).get("matched_text"),
        }
        if ev_row is not None:
            doc["evidence"] = ev_row
        doc["needs_retrieval"] = False
    else:
        if first:
            evaluation = recall.evaluate_answer(
                card, first, attempt.get("max_clue", 0), first
            )
            doc["evaluation"] = evaluation
        else:
            doc["evaluation"] = None
        doc["needs_retrieval"] = bool(
            attempt.get("status") == "open" and first and not attempt.get("literal")
        )
    return doc


def _recall_payload(doc, **extra):
    payload = {"ok": True, "recall": doc}
    payload.update(doc)
    payload.update(extra)
    return payload


def _recall_self_assessment(body):
    """Construye la autoevaluación desde ``self_assessment`` o campos sueltos."""
    if not isinstance(body, dict):
        return None
    value = body.get("self_assessment")
    if value is None:
        loose = {}
        aliases = {
            "communication": ("communication", "communication_effective",
                              "effective_communication"),
            "retrieval": ("retrieval", "literal_retrieval", "remembered", "recognized"),
        }
        for target, keys in aliases.items():
            for key in keys:
                if key in body and isinstance(body[key], bool):
                    loose[target] = body[key]
                    break
        value = loose or None
    if value is None:
        return None
    try:
        return recall.normalize_self_assessment(value)
    except ValueError as exc:
        raise InvalidRecall(str(exc)) from exc


def _recall_load(store_obj, body=None, *, require=True):
    body = body if isinstance(body, dict) else {}
    attempt_id = body.get("attempt_id", body.get("attempt"))
    if attempt_id is not None and attempt_id != "":
        attempt_id = _identifier(str(attempt_id), "attempt_id", exc=InvalidRecall)
        attempt = store_obj.get_recall_attempt(attempt_id)
        if attempt is None:
            if require:
                raise RecallNotFound("No existe el intento %s." % attempt_id)
            return None, None
    else:
        card_id = body.get("card_id", body.get("card"))
        if card_id is not None and card_id != "":
            card_id = _identifier(str(card_id), "card_id", exc=InvalidRecall)
            attempts = store_obj.list_recall_attempts(card_id=card_id, status="open")
            attempt = attempts[0] if attempts else None
        else:
            attempt = None
        if attempt is None:
            if require:
                raise RecallNotFound("No hay un intento abierto para esta tarjeta.")
            return None, None
    card = store_obj.get_card(attempt["card_id"])
    if card is None:
        raise NotFound("no existe card %s" % attempt["card_id"])
    body_card = body.get("card_id", body.get("card"))
    if body_card is not None and body_card != "" and body_card != card["id"]:
        raise InvalidRecall("El intento no pertenece a la tarjeta indicada.")
    return attempt, card


def _recall_create_attempt(store_obj, card, now, attempt_id=None):
    data = {
        "card_id": card["id"],
        "status": "open",
        "max_clue": 0,
        "created_at": now,
        "updated_at": now,
    }
    if attempt_id is not None:
        data["id"] = attempt_id
    saved = store_obj.save_recall_attempt(data)
    return store_obj.get_recall_attempt(saved["id"])


def recall_payload(store_obj, card_id=None, attempt_id=None, now=None) -> dict:
    """Presenta la tarjeta sin la expresión objetivo y retoma el intento abierto."""
    card_id = _identifier(str(card_id), "card_id", exc=InvalidQuery) if card_id is not None else None
    if not card_id:
        raise InvalidQuery("card_id es obligatorio.")
    card = store_obj.get_card(card_id)
    if card is None:
        raise NotFound("no existe card %s" % card_id)
    attempt = None
    if attempt_id is not None and attempt_id != "":
        attempt_id = _identifier(str(attempt_id), "attempt_id", exc=InvalidQuery)
        attempt = store_obj.get_recall_attempt(attempt_id)
        if attempt is None:
            raise RecallNotFound("No existe el intento %s." % attempt_id)
        if attempt["card_id"] != card_id:
            raise InvalidRecall("El intento no pertenece a la tarjeta indicada.")
    else:
        attempts = store_obj.list_recall_attempts(card_id=card_id)
        open_attempt = next((row for row in attempts if row["status"] == "open"), None)
        if open_attempt is not None:
            attempt = open_attempt
        elif attempts and attempts[0]["status"] == "answered":
            attempt = attempts[0]
        else:
            attempt = _recall_create_attempt(store_obj, card, _recall_clock(now))
    doc = _recall_document(store_obj, card, attempt)
    return _recall_payload(doc)


def handle_recall(store_obj, body: dict) -> dict:
    """Acciones ``start|hint|answer|finish|assess|abandon`` de una tarjeta."""
    if not isinstance(body, dict):
        raise InvalidRecall("El cuerpo debe ser un objeto JSON.")
    action = body.get("action") or "start"
    if not isinstance(action, str):
        raise InvalidRecall("La acción no es válida.")
    action = action.strip().casefold()
    if action in ("open",):
        action = "start"
    if action not in ("start", "hint", "answer", "finish", "assess", "abandon"):
        raise InvalidRecall("Acción de recuperación desconocida.")
    now = _recall_clock(body.get("now"))

    if action == "start":
        card_id = body.get("card_id", body.get("card"))
        card_id = _identifier(str(card_id), "card_id", exc=InvalidRecall) if card_id is not None else None
        if not card_id:
            attempt, card = _recall_load(store_obj, body)
            doc = _recall_document(store_obj, card, attempt)
            return _recall_payload(doc)
        card = store_obj.get_card(card_id)
        if card is None:
            raise NotFound("no existe card %s" % card_id)
        requested_id = body.get("attempt_id", body.get("attempt"))
        if requested_id is not None and requested_id != "":
            requested_id = _identifier(str(requested_id), "attempt_id", exc=InvalidRecall)
            existing = store_obj.get_recall_attempt(requested_id)
            if existing is not None:
                if existing["card_id"] != card_id:
                    raise InvalidRecall("El intento no pertenece a la tarjeta indicada.")
                doc = _recall_document(store_obj, card, existing)
                return _recall_payload(doc)
            attempt = _recall_create_attempt(store_obj, card, now, requested_id)
            doc = _recall_document(store_obj, card, attempt)
            return _recall_payload(doc)
        force_new = body.get("new") is True or body.get("force_new") is True
        open_attempts = store_obj.list_recall_attempts(card_id=card_id, status="open")
        if open_attempts and not force_new:
            attempt = open_attempts[0]
            doc = _recall_document(store_obj, card, attempt)
            return _recall_payload(doc)
        if force_new:
            for old in open_attempts:
                store_obj.save_recall_attempt(
                    {"id": old["id"], "status": "abandoned", "updated_at": now},
                    expected_version=old["version"],
                )
        attempt = _recall_create_attempt(store_obj, card, now)
        doc = _recall_document(store_obj, card, attempt)
        return _recall_payload(doc)

    if action in ("answer", "finish"):
        if action == "finish":
            attempt, card = _recall_load(store_obj, body)
            if not body.get("answer") and not body.get("text"):
                answer = attempt.get("first_answer") or attempt.get("final_answer")
                if not answer:
                    if attempt["status"] == "open":
                        saved = store_obj.save_recall_attempt(
                            {"id": attempt["id"], "status": "abandoned", "updated_at": now},
                            expected_version=attempt["version"],
                        )
                        attempt = store_obj.get_recall_attempt(saved["id"])
                    doc = _recall_document(store_obj, card, attempt)
                    doc["abandoned"] = attempt.get("status") == "abandoned"
                    return _recall_payload(doc)
                body = dict(body)
                body["answer"] = answer
            action = "answer"
        attempt, card = _recall_load(store_obj, body)
        if attempt["status"] == "answered":
            doc = _recall_document(store_obj, card, attempt)
            return _recall_payload(doc, duplicate=True)
        if attempt["status"] == "abandoned":
            raise InvalidRecall("El intento ya se abandonó; abre uno nuevo.")
        answer = body.get("answer", body.get("text", body.get("response")))
        if not isinstance(answer, str):
            raise InvalidRecall("Escribe o graba una respuesta.")
        answer = _recall_text(answer, "answer", limit=MAX_TEXT, required=True)
        max_clue = recall.normalize_level(card, attempt.get("max_clue", 0))
        evaluation = recall.evaluate_answer(
            card, answer, max_clue, attempt.get("first_answer")
        )
        incoming_self = _recall_self_assessment(body)
        finish_requested = (
            action == "finish"
            or body.get("finish") is True
            or body.get("final") is True
        )
        finalize = bool(
            evaluation["literal"]
            or max_clue >= recall.HINT_SOLUTION
            or finish_requested
            or incoming_self is not None
        )
        first_answer = (attempt.get("first_answer") or answer).strip()
        if not finalize:
            merged_self = recall.merge_self_assessment(
                attempt.get("self_assessment"), incoming_self
            )
            saved = store_obj.save_recall_attempt(
                {
                    "id": attempt["id"],
                    "status": "open",
                    "first_answer": first_answer,
                    "final_answer": answer,
                    "max_clue": max_clue,
                    "communication": bool(
                        attempt.get("communication") or evaluation["communication"]
                    ),
                    "literal": False,
                    "solution_shown": max_clue >= recall.HINT_SOLUTION,
                    "self_assessment": merged_self,
                    "updated_at": now,
                },
                expected_version=attempt["version"],
            )
            attempt = store_obj.get_recall_attempt(saved["id"])
            doc = _recall_document(store_obj, card, attempt)
            doc["needs_retrieval"] = True
            doc["evaluation"] = evaluation
            return _recall_payload(doc)

        merged_self = recall.merge_self_assessment(
            attempt.get("self_assessment"), incoming_self
        )
        plan = recall.plan_outcome(
            card,
            attempt_id=attempt["id"],
            first_answer=first_answer,
            answer=answer,
            max_clue=max_clue,
            now=now,
            self_assessment=merged_self,
        )
        attempt_data = {
            "id": attempt["id"],
            "status": "answered",
            "first_answer": plan["first_answer"],
            "final_answer": plan["answer"],
            "max_clue": plan["max_clue"],
            "communication": bool(plan["communication"]),
            "literal": bool(plan["literal"]),
            "solution_shown": plan["max_clue"] >= recall.HINT_SOLUTION,
            "self_assessment": plan["self_assessment"],
            "outcome": plan["outcome"],
            "evidence_id": plan["evidence"]["id"],
            "due_before": plan["due_before"],
            "due_after": plan["due_after"],
            "level_before": plan["level_before"],
            "level_after": plan["level_after"],
            "interval_days": plan["interval_days"],
            "created_at": attempt.get("created_at") or now,
            "updated_at": now,
            "answered_at": now,
        }
        card_data = {
            "id": card["id"],
            "level": plan["level_after"],
            "due": plan["due_after"],
            "updated_at": now,
        }
        finalized = store_obj.finalize_recall(
            attempt["id"],
            attempt_data,
            card_data,
            plan["evidence"],
            card_expected_version=card.get("version"),
        )
        duplicate = finalized["status"] == "exists"
        updated_attempt = finalized["attempt"]
        evidence_row = finalized.get("evidence")
        result = _recall_attempt_result(updated_attempt, evidence_row)
        if result is not None and not duplicate:
            result.update({
                "ok": plan["ok"],
                "kind": plan["kind"],
                "origin": plan["origin"],
                "outcome": plan["outcome"],
                "literal": plan["literal"],
                "communication": plan["communication"],
                "matched_text": plan["matched_text"],
                "level_before": plan["level_before"],
                "level_after": plan["level_after"],
                "due_before": plan["due_before"],
                "due_after": plan["due_after"],
                "interval_days": plan["interval_days"],
                "self_assessment": plan["self_assessment"],
            })
        doc = _recall_document(
            store_obj, card, updated_attempt, result=result, evidence_row=evidence_row
        )
        if not duplicate:
            doc["evaluation"] = plan["evaluation"]
        doc["card"] = _recall_card_bundle(store_obj, card["id"])
        doc["evidence"] = evidence_row
        doc["duplicate"] = duplicate
        return _recall_payload(doc, duplicate=duplicate)

    if action == "abandon":
        attempt, card = _recall_load(store_obj, body)
        if attempt["status"] == "open":
            saved = store_obj.save_recall_attempt(
                {"id": attempt["id"], "status": "abandoned", "updated_at": now},
                expected_version=attempt["version"],
            )
            attempt = store_obj.get_recall_attempt(saved["id"])
        doc = _recall_document(store_obj, card, attempt)
        doc["abandoned"] = attempt.get("status") == "abandoned"
        return _recall_payload(doc)

    if action == "hint":
        attempt, card = _recall_load(store_obj, body)
        if attempt["status"] == "answered":
            doc = _recall_document(store_obj, card, attempt)
            return _recall_payload(doc, duplicate=True)
        if attempt["status"] == "abandoned":
            raise InvalidRecall("El intento ya se abandonó; abre uno nuevo.")
        requested = body.get("level")
        if requested is None or requested == "":
            target = recall.next_hint_level(card, attempt.get("max_clue", 0))
        else:
            if isinstance(requested, bool):
                raise InvalidRecall("La pista debe ser un nivel entre 1 y 3.")
            try:
                requested_int = int(requested)
            except (TypeError, ValueError) as exc:
                raise InvalidRecall("La pista debe ser un nivel entre 1 y 3.") from exc
            if requested_int < 1 or requested_int > recall.MAX_CLUE:
                raise InvalidRecall("La pista debe ser un nivel entre 1 y 3.")
            target = recall.normalize_level(card, requested_int)
        level = max(int(attempt.get("max_clue") or 0), int(target or 0))
        if level > int(attempt.get("max_clue") or 0):
            saved = store_obj.save_recall_attempt(
                {
                    "id": attempt["id"],
                    "max_clue": level,
                    "solution_shown": level >= recall.HINT_SOLUTION,
                    "updated_at": now,
                },
                expected_version=attempt["version"],
            )
            attempt = store_obj.get_recall_attempt(saved["id"])
        doc = _recall_document(store_obj, card, attempt)
        if attempt.get("max_clue", 0) > 0:
            doc["hint"] = recall.reveal_hint(card, attempt["max_clue"])
        else:
            doc["hint"] = None
        return _recall_payload(doc)

    # action == "assess"
    attempt, card = _recall_load(store_obj, body)
    incoming = _recall_self_assessment(body)
    if incoming is None:
        raise InvalidRecall("Falta la autoevaluación.")
    merged = recall.merge_self_assessment(attempt.get("self_assessment"), incoming)
    saved = store_obj.save_recall_attempt(
        {"id": attempt["id"], "self_assessment": merged, "updated_at": now},
        expected_version=attempt["version"],
    )
    attempt = store_obj.get_recall_attempt(saved["id"])
    doc = _recall_document(store_obj, card, attempt)
    return _recall_payload(doc)


# --- exportación ------------------------------------------------------------


def _legacy_current(session: dict) -> dict:
    metrics = {}
    for index, turn in enumerate(session.get("turns") or []):
        if turn.get("model") is not None or turn.get("ms") is not None:
            metrics[str(index)] = {"model": turn.get("model"), "ms": turn.get("ms")}
    return {
        "id": session["id"],
        "session": session["id"],
        "title": session.get("title", ""),
        "kind": session.get("kind", ""),
        "goal": session.get("goal", ""),
        "role": session.get("role", ""),
        "tutor": bool(session.get("tutor")),
        "target": session.get("target", ""),
        "hint": session.get("hint", ""),
        "draft": session.get("draft", ""),
        "aids": session.get("aids", 0),
        "lines": [turn["content"] for turn in session.get("turns") or []],
        "metrics": metrics,
        "created_at": session.get("created_at"),
        "updated_at": session.get("updated_at"),
    }


def _legacy_review(review: dict) -> dict:
    return {
        "id": review["id"],
        "review_id": review["id"],
        "session": review["session_id"],
        "time": review.get("updated_at", review.get("created_at")),
        "created_at": review.get("created_at"),
        "updated_at": review.get("updated_at"),
        "turns": review.get("turns_count", 0),
        "aids": review.get("aids", 0),
        "title": review.get("title", ""),
        "kind": review.get("kind", ""),
        "goal": review.get("goal", ""),
        "model": review.get("model"),
        "strength": review.get("strength", ""),
        "focus": review.get("focus", ""),
        "next": review.get("next", ""),
        "items": review.get("items", []),
        "dialogue": review.get("dialogue", []),
    }


def _legacy_pending(review: dict) -> dict:
    job = review.get("job") or {}
    return {
        "id": job.get("id", review["id"]),
        "review_id": review["id"],
        "session": review["session_id"],
        "model": job.get("model", review.get("model")),
        "goal": review.get("goal", ""),
        "dialogue": review.get("dialogue", []),
        "kind": review.get("kind", ""),
        "time": review.get("created_at"),
        "created_at": review.get("created_at"),
        "updated_at": review.get("updated_at"),
        "turns": review.get("turns_count", 0),
        "aids": review.get("aids", 0),
        "title": review.get("title", ""),
        "error": review.get("error_detail"),
        "error_code": review.get("error_code"),
        "state": job.get("state", "queued"),
        "attempt": job.get("attempt", 1),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
    }


def _legacy_card(card: dict) -> dict:
    out = {
        "id": card["id"],
        "phrase": card.get("phrase", ""),
        "cue": card.get("cue", ""),
        "level": card.get("level", 0),
        "uses": card.get("uses", 0),
        "due": card.get("due"),
        "created_at": card.get("created_at"),
        "updated_at": card.get("updated_at"),
    }
    if card.get("alternatives"):
        out["alternatives"] = list(card["alternatives"])
    return out


def memory_payload(store_obj) -> dict:
    """Recuerdos editables de Sam (RF-32)."""
    prefs = store_obj.load_preferences()
    notes = prefs.get("notes") if isinstance(prefs.get("notes"), str) else ""
    memories = memory.stored_memories(prefs)
    return {
        "memories": memories,
        "notes": notes,
        "preferences": prefs,
        "version": store_obj.preferences_version(),
    }


def _memory_body_text(body, *, limit=memory.MAX_MEMORY_TEXT):
    text = body.get("text")
    if not isinstance(text, str) or not text.strip() or len(text.strip()) > limit:
        raise InvalidMemory("Escribe un recuerdo de hasta %d caracteres." % limit)
    return text.strip()


def _save_preferences_checked(store_obj, prefs, expected_version=None):
    current = store_obj.preferences_version()
    expected = expected_version if expected_version is not None else current
    result = store_obj.save_preferences(prefs, expected_version=expected)
    saved = store_obj.load_preferences()
    return saved, result["version"]


def handle_memory(store_obj, body) -> dict:
    """Añade, edita, propone, confirma o borra recuerdos desde Preferencias."""
    if not isinstance(body, dict):
        raise InvalidMemory("El cuerpo debe ser un objeto JSON.")
    action = body.get("action")
    action = action.strip().casefold() if isinstance(action, str) else ""
    prefs = store_obj.load_preferences()
    try:
        memories = memory.normalize_memory_list(prefs.get("memories"))
    except ValueError as exc:
        raise InvalidMemory(str(exc)) from exc
    if action in ("", "list") and "text" not in body and "id" not in body:
        return memory_payload(store_obj)
    if action in ("propose", "suggest"):
        text = _memory_body_text(body)
        kind = memory.normalize_kind(body.get("kind", "inference"))
        if kind is None:
            raise InvalidMemory("El tipo de recuerdo no es válido.")
        source = memory.normalize_source(
            body.get("source", "inferred"), kind
        )
        if source != "inferred" and kind != "inference":
            source = "inferred"
        proposal = memory.make_memory(
            text, kind=kind if kind == "inference" else "inference",
            source="inferred", authorized=False, now=store.now_ms(),
        )
        payload = memory_payload(store_obj)
        payload.update({
            "proposed": proposal,
            "proposal": proposal,
            "needs_confirmation": True,
            "saved": False,
        })
        return payload
    if action in ("add", "create", "save", "confirm", "approve") or (
        not action and "text" in body
    ):
        text = _memory_body_text(body)
        kind = memory.normalize_kind(body.get("kind", "note"))
        if kind is None:
            raise InvalidMemory("El tipo de recuerdo no es válido.")
        source = memory.normalize_source(body.get("source", "explicit"), kind)
        if kind == "inference":
            source = "inferred"
        inferred = source == "inferred" or kind == "inference"
        confirmed = (
            body.get("confirm") is True or body.get("confirmed") is True
            or body.get("authorized") is True or action in ("confirm", "approve")
        )
        if inferred and not confirmed:
            raise MemoryConfirmationRequired(
                "Confirma antes de guardar una inferencia personal sobre el alumno."
            )
        requested_id = body.get("id")
        if requested_id is not None:
            _identifier(requested_id, "id", exc=InvalidMemory)
        now = store.now_ms()
        item = memory.make_memory(
            text, kind=kind, source=source,
            authorized=True if inferred else bool(body.get("authorized", True)),
            now=now, memory_id=requested_id or None,
        )
        existing_ids = {row["id"] for row in memories}
        while item["id"] in existing_ids:
            item = memory.make_memory(
                text, kind=kind, source=source,
                authorized=item["authorized"], now=now + len(existing_ids) + 1,
            )
        memories.append(item)
        new_prefs = dict(prefs)
        new_prefs["memories"] = memories
        saved, version = _save_preferences_checked(
            store_obj, new_prefs, body.get("expected_version")
        )
        return {
            "memory": item,
            "memories": memory.stored_memories(saved),
            "notes": saved.get("notes") if isinstance(saved.get("notes"), str) else "",
            "preferences": saved,
            "version": version,
            "saved": True,
            "needs_confirmation": False,
        }
    if action in ("edit", "update", "modify"):
        memory_id = _identifier(body.get("id"), "id", exc=InvalidMemory)
        if memory_id is None:
            raise InvalidMemory("Falta el id del recuerdo.")
        if memory_id in ("notes", "legacy-notes"):
            text = _memory_body_text(body, limit=MAX_LONG_TEXT)
            new_prefs = dict(prefs)
            new_prefs["notes"] = text
            saved, version = _save_preferences_checked(
                store_obj, new_prefs, body.get("expected_version")
            )
            return {
                "memory": {
                    "id": "notes", "text": text, "kind": "note",
                    "authorized": True, "source": "explicit",
                    "created_at": 0, "updated_at": store.now_ms(),
                },
                "memories": memory.stored_memories(saved),
                "notes": saved.get("notes", ""),
                "preferences": saved,
                "version": version,
                "status": "updated",
            }
        found = None
        for item in memories:
            if item["id"] == memory_id:
                found = item
                break
        if found is None:
            raise MemoryNotFound("No existe el recuerdo %s." % memory_id)
        text = _memory_body_text(body)
        kind = found["kind"]
        if "kind" in body:
            normalized_kind = memory.normalize_kind(body.get("kind"))
            if normalized_kind is None:
                raise InvalidMemory("El tipo de recuerdo no es válido.")
            kind = normalized_kind
        source = found["source"]
        if kind == "inference":
            source = "inferred"
        elif source == "inferred" and kind != "inference":
            source = "explicit"
        updated = dict(found)
        updated.update({
            "text": text,
            "kind": kind,
            "source": source,
            "updated_at": store.now_ms(),
        })
        if body.get("kind") is not None:
            updated["authorized"] = bool(found.get("authorized"))
        for index, item in enumerate(memories):
            if item["id"] == memory_id:
                memories[index] = updated
                break
        new_prefs = dict(prefs)
        new_prefs["memories"] = memories
        saved, version = _save_preferences_checked(
            store_obj, new_prefs, body.get("expected_version")
        )
        return {
            "memory": updated,
            "memories": memory.stored_memories(saved),
            "notes": saved.get("notes") if isinstance(saved.get("notes"), str) else "",
            "preferences": saved,
            "version": version,
            "status": "updated",
        }
    if action in ("delete", "remove", "forget"):
        memory_id = _identifier(body.get("id"), "id", exc=InvalidMemory)
        if memory_id is None:
            raise InvalidMemory("Falta el id del recuerdo.")
        if memory_id in ("notes", "legacy-notes"):
            new_prefs = dict(prefs)
            new_prefs["notes"] = ""
            saved, version = _save_preferences_checked(
                store_obj, new_prefs, body.get("expected_version")
            )
            return {
                "deleted": True, "id": memory_id,
                "memories": memory.stored_memories(saved),
                "notes": "",
                "preferences": saved,
                "version": version,
            }
        kept = [item for item in memories if item["id"] != memory_id]
        if len(kept) == len(memories):
            raise MemoryNotFound("No existe el recuerdo %s." % memory_id)
        new_prefs = dict(prefs)
        new_prefs["memories"] = kept
        saved, version = _save_preferences_checked(
            store_obj, new_prefs, body.get("expected_version")
        )
        return {
            "deleted": True, "id": memory_id,
            "memories": memory.stored_memories(saved),
            "notes": saved.get("notes") if isinstance(saved.get("notes"), str) else "",
            "preferences": saved,
            "version": version,
        }
    raise InvalidMemory("Acción de recuerdo desconocida.")


def export_document(store_obj) -> dict:
    """Documento JSON exportable y reimportable con la misma forma que la copia local."""
    state = store_obj.load_state()
    prefs = state.get("preferences") or {}
    return {
        "format": "refire.studio.export",
        "format_version": 1,
        "exported_at": _now_ms(),
        "notes": prefs.get("notes", "") if isinstance(prefs.get("notes"), str) else "",
        "audio": bool(prefs.get("audio", True)),
        "preview": bool(prefs.get("preview", False)),
        "model": prefs.get("model", "") if isinstance(prefs.get("model"), str) else "",
        "memories": memory.stored_memories(prefs),
        "current": _legacy_current(state["current"]) if state.get("current") else None,
        "history": [_legacy_review(review) for review in state.get("history") or []],
        "pending": [_legacy_pending(review) for review in state.get("pending") or []],
        "cards": [_legacy_card(card) for card in state.get("cards") or []],
    }
