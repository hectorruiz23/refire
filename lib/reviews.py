"""Cola persistente de análisis y entrega de eventos a los navegadores.

Estados de un trabajo de análisis (``jobs.state`` del almacén del estudio):

- ``queued`` (en cola): la intención está guardada y todavía no se ha llamado al
  proveedor. Si el servidor se reinicia en este estado, ``recover()`` lo relanza:
  nunca llegó a iniciarse y no hay riesgo de repetir un cobro.
- ``running`` (en ejecución): ya se llamó al proveedor. Si el proceso muere aquí no
  se sabe si el proveedor llegó a procesar la petición; al reiniciar se marca como
  interrumpida (``failed`` con ``error_code = review_interrupted``) y se pide un
  reintento explícito, nunca automático.
- ``done`` (completada): la revisión y el resultado se guardan en la misma
  transacción que el estado del trabajo, antes de publicar el evento final.
- ``failed`` (fallida): el proveedor o el modelo devolvieron un error conocido; el
  diálogo se conserva y el reintento explícito crea otro intento con el mismo id de
  revisión y el mismo id de conversación para OpenCode Go.
- interrumpida: transición ``running -> failed`` con ``review_interrupted``; el
  cliente la trata como una revisión pendiente que solo se reintenta a petición.

La caché en memoria (``_jobs``) solo acelera el SSE y conserva eventos recientes;
el historial y los resultados viven en ``lib/store.py``. Caducar la caché no borra
nada del almacén: un evento terminal se reconstruye desde SQLite.
"""
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import coach, go, store

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="review")
_changed = threading.Condition()
_jobs = {}
_running = set()
CACHE_TTL = 3600.0
MAX_ACTIVE = 12
INTERRUPTED_CODE = "review_interrupted"
INTERRUPTED_DETAIL = (
    "La revisión se interrumpió al reiniciar el servidor. "
    "Reintenta para analizarla de nuevo."
)
_CONFLICT_DETAIL = "Ya existe otro análisis con ese identificador."


def _fingerprint(data):
    """Huella estable del contenido de una petición de análisis."""
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _expire():
    """Caduca solo la caché de eventos; el almacén conserva trabajos e historial."""
    for key, job in list(_jobs.items()):
        expires = job.get("expires")
        if expires is not None and expires <= time.monotonic():
            del _jobs[key]


def _clean_lines(value):
    if not isinstance(value, list) or not all(isinstance(line, str) for line in value):
        return []
    return list(value)


def _turns_from_lines(lines, created_at):
    return [
        {
            "author": "assistant" if index % 2 == 0 else "user",
            "content": line,
            "created_at": created_at,
        }
        for index, line in enumerate(lines)
    ]


def _session_lines(session):
    if not session:
        return []
    return [turn["content"] for turn in session.get("turns") or []]


def _result_text(value):
    return value if isinstance(value, str) else ""


def _payload_from_records(db, review, job):
    """Reconstruye la petición que entiende ``coach.handle('review', ...)``."""
    session = db.get_session(job["session_id"])
    return {
        "id": job["id"],
        "session": job["session_id"],
        "lines": _session_lines(session),
        "goal": review.get("goal", "") if review else "",
    }


def _data_compatible_with_review(db, review, data):
    """Comprueba que un nuevo intento corresponde a la misma revisión guardada."""
    session = db.get_session(review["session_id"])
    lines = _session_lines(session)
    requested_session = data.get("session", data.get("session_id"))
    if requested_session is not None:
        if requested_session != review["session_id"]:
            return False
    elif not str(review["session_id"]).startswith("review-session-"):
        return False
    raw_lines = data.get("lines", data.get("dialogue"))
    if raw_lines is not None:
        if _clean_lines(raw_lines) != lines:
            return False
    elif lines:
        return False
    if "goal" in data:
        goal = data.get("goal")
        if not isinstance(goal, str) or goal != (review.get("goal") or ""):
            return False
    elif review.get("goal"):
        return False
    for key, stored in (("title", review.get("title", "")),
                        ("kind", review.get("kind", ""))):
        if key in data and data.get(key) is not None and data.get(key) != stored:
            return False
    if "turns" in data and data.get("turns") != review.get("turns_count"):
        return False
    if "aids" in data and data.get("aids") != review.get("aids"):
        return False
    return True


def _payload_matches(db, job, data):
    """Compara una petición repetida con el trabajo ya guardado (id + huella)."""
    review = db.get_review(job["review_id"])
    session = db.get_session(job["session_id"])
    if review is None or session is None:
        return False
    lines = _session_lines(session)
    requested_session = data.get("session", data.get("session_id"))
    if requested_session is not None:
        if requested_session != job["session_id"]:
            return False
    elif not str(job["session_id"]).startswith("review-session-"):
        return False
    review_id = data.get("review_id", data.get("reviewId"))
    if review_id is not None and review_id != job["review_id"]:
        return False
    if "attempt" in data and data.get("attempt") != job.get("attempt"):
        return False
    raw_lines = data.get("lines", data.get("dialogue"))
    if raw_lines is not None:
        if _clean_lines(raw_lines) != lines:
            return False
    elif lines:
        return False
    if "goal" in data:
        goal = data.get("goal")
        if not isinstance(goal, str) or goal != (review.get("goal") or ""):
            return False
    elif review.get("goal"):
        return False
    for key, stored in (("title", review.get("title", "")),
                        ("kind", review.get("kind", ""))):
        if key in data and data.get(key) is not None and data.get(key) != stored:
            return False
    if "turns" in data and data.get("turns") != review.get("turns_count"):
        return False
    if "aids" in data and data.get("aids") != review.get("aids"):
        return False
    return True


def _check_capacity(db, key):
    active = sum(
        1
        for job in db.list_jobs()
        if job["id"] != key and job["state"] in ("queued", "running")
    )
    if active >= MAX_ACTIVE:
        raise coach.Problem("reviews_busy",
                            "Hay demasiadas revisiones en curso. Reintenta más tarde.", 429)


def _schedule_locked(key, data, digest=None):
    """Encola un trabajo en el pool. Debe llamarse con ``_changed`` tomado."""
    if key in _running:
        return
    entry = _jobs.get(key)
    if entry is None:
        _jobs[key] = {"digest": digest, "event": {"state": "queued"}}
    else:
        entry.pop("expires", None)
        entry["event"] = {"state": "queued"}
        if digest is not None:
            entry["digest"] = digest
        else:
            entry.setdefault("digest", None)
    _running.add(key)
    _pool.submit(_run, key, data)


def _remember_terminal(key, event, digest=None):
    """Guarda un evento terminal en la caché con caducidad. No toca SQLite."""
    expires = time.monotonic() + CACHE_TTL
    entry = _jobs.get(key)
    if entry is None:
        _jobs[key] = {"digest": digest, "event": event, "expires": expires}
    else:
        entry["event"] = event
        entry["expires"] = expires
        if digest is not None:
            entry["digest"] = digest
    _changed.notify_all()


def _event_for_job(db, job):
    state = job["state"]
    if state == "queued":
        return {"state": "queued"}
    if state == "running":
        return {"state": "running"}
    review = db.get_review(job["review_id"]) if job.get("review_id") else None
    if state == "done":
        stored = db.get_job_result(job["id"])
        if isinstance(stored, dict):
            return {"state": "done", "result": stored}
        review = review or {}
        result = {
            "strength": review.get("strength") or "",
            "focus": review.get("focus") or "",
            "next": review.get("next") or "",
            "items": review.get("items") if isinstance(review.get("items"), list) else [],
        }
        model = review.get("model") or job.get("model")
        if model is not None:
            result["model"] = model
        return {"state": "done", "result": result}
    review = review or {}
    error = job.get("error_code") or review.get("error_code") or "review_failed"
    detail = (job.get("error_detail") or review.get("error_detail")
              or "No se pudo analizar la sesión.")
    return {"state": "failed", "error": error, "detail": detail}


def _save_failure(db, job, code, detail):
    """Guarda revisión fallida y trabajo en una sola transacción."""
    review = db.get_review(job["review_id"])
    if review is not None and review["status"] == "done":
        return False
    now = store.now_ms()
    payload = {
        "id": job["review_id"],
        "status": "failed",
        "error_code": code,
        "error_detail": detail,
        "updated_at": now,
        "job": {
            "id": job["id"],
            "review_id": job["review_id"],
            "session_id": job["session_id"],
            "state": "failed",
            "error_code": code,
            "error_detail": detail,
            "updated_at": now,
            "finished_at": now,
        },
    }
    db.save_state({"pending": [payload]})
    return True


def _persist_failure(key, code, detail):
    with store.open_studio() as db:
        job = db.get_job(key)
        if job is None:
            return False
        return _save_failure(db, job, code, detail)


def _persist_success(key, result):
    with store.open_studio() as db:
        job = db.get_job(key)
        if job is None:
            return False
        now = store.now_ms()
        model = result.get("model")
        if not isinstance(model, str) or not model:
            model = job.get("model") or go.REVIEW_MODEL
        try:
            result_json = json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError):
            result_json = None
        payload = {
            "id": job["review_id"],
            "status": "done",
            "strength": _result_text(result.get("strength")),
            "focus": _result_text(result.get("focus")),
            "next": _result_text(result.get("next")),
            "items": result.get("items") if isinstance(result.get("items"), list) else [],
            "model": model,
            "error_code": None,
            "error_detail": None,
            "updated_at": now,
            "job": {
                "id": key,
                "review_id": job["review_id"],
                "session_id": job["session_id"],
                "state": "done",
                "error_code": None,
                "error_detail": None,
                "updated_at": now,
                "finished_at": now,
                **({"result_json": result_json} if result_json is not None else {}),
            },
        }
        # Resultado y estado del trabajo se confirman juntos antes del evento final.
        db.save_state({"history": [payload]})
        return True


def _mark_running(key):
    with store.open_studio() as db:
        job = db.get_job(key)
        if job is None or job["state"] != "queued":
            return False
        now = store.now_ms()
        db.save_job({
            "id": key,
            "review_id": job["review_id"],
            "session_id": job["session_id"],
            "state": "running",
            "started_at": now,
            "updated_at": now,
        })
        return True


def _sync_terminal_from_store(key):
    with store.open_studio() as db:
        job = db.get_job(key)
        event = _event_for_job(db, job) if job is not None else {"state": "missing"}
    with _changed:
        if event["state"] not in ("queued", "running"):
            _remember_terminal(key, event)
        else:
            _changed.notify_all()


def _run(key, data):
    try:
        with _changed:
            entry = _jobs.get(key)
            if entry is None:
                _jobs[key] = {"digest": None, "event": {"state": "running"}}
            else:
                entry["event"] = {"state": "running"}
            _changed.notify_all()
        if not _mark_running(key):
            _sync_terminal_from_store(key)
            return
        try:
            result = coach.handle("review", data)
            event = {"state": "done", "result": result}
            _persist_success(key, result)
        except coach.Problem as exc:
            event = {"state": "failed", "error": exc.code, "detail": str(exc)}
            _persist_failure(key, exc.code, str(exc))
        except Exception:  # noqa: BLE001
            event = {"state": "failed", "error": "review_failed",
                     "detail": "No se pudo analizar la sesión."}
            _persist_failure(key, "review_failed", "No se pudo analizar la sesión.")
        with _changed:
            _remember_terminal(key, event)
    finally:
        with _changed:
            _running.discard(key)


def _resolve_missing_cache(key):
    """Reconstruye el evento desde el almacén si la caché ya no lo tiene."""
    with store.open_studio() as db:
        job = db.get_job(key)
        if job is None:
            return {"state": "missing"}
        state = job["state"]
        if state == "queued":
            review = db.get_review(job["review_id"])
            if review is not None and review["status"] == "pending":
                if key in _running:
                    entry = _jobs.setdefault(
                        key, {"digest": None, "event": {"state": "queued"}})
                    return entry["event"]
                data = _payload_from_records(db, review, job)
                _schedule_locked(key, data)
                entry = _jobs.get(key)
                return entry["event"] if entry is not None else {"state": "queued"}
            event = _event_for_job(db, job)
            if event["state"] not in ("queued", "running"):
                _remember_terminal(key, event)
            return event
        if state == "running":
            if key in _running:
                entry = _jobs.setdefault(key, {"digest": None,
                                               "event": {"state": "running"}})
                return entry["event"]
            # Trabajo huérfano tras un reinicio: no se relanza por si el proveedor
            # ya lo procesó; se conserva como interrumpido para reintento explícito.
            _save_failure(db, job, INTERRUPTED_CODE, INTERRUPTED_DETAIL)
            event = {"state": "failed", "error": INTERRUPTED_CODE,
                     "detail": INTERRUPTED_DETAIL}
            _remember_terminal(key, event)
            return event
        event = _event_for_job(db, job)
        _remember_terminal(key, event)
        return event


def recover():
    """Al arrancar: interrumpe lo que quedó en ejecución y reanuda lo no iniciado."""
    with _changed:
        _expire()
        interrupted = []
        queued = []
        with store.open_studio() as db:
            for job in db.list_jobs():
                if job["id"] in _running:
                    continue
                if job["state"] == "running":
                    _save_failure(db, job, INTERRUPTED_CODE, INTERRUPTED_DETAIL)
                    interrupted.append(job["id"])
                elif job["state"] == "queued":
                    review = db.get_review(job["review_id"])
                    if review is not None and review["status"] == "pending":
                        queued.append((job["id"], _payload_from_records(db, review, job)))
        for key in interrupted:
            event = {"state": "failed", "error": INTERRUPTED_CODE,
                     "detail": INTERRUPTED_DETAIL}
            _remember_terminal(key, event)
        for key, data in queued:
            _schedule_locked(key, data)


def submit(data):
    if not isinstance(data, dict):
        raise coach.Problem("invalid_job", "Identificador de análisis inválido.")
    key = data.get("id")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        raise coach.Problem("invalid_job", "Identificador de análisis inválido.")
    digest = _fingerprint(data)
    with _changed:
        _expire()
        with store.open_studio() as db:
            job = db.get_job(key)
            if job is not None:
                entry = _jobs.get(key)
                cached_digest = entry.get("digest") if entry else None
                stored_digest = db.get_job_fingerprint(key)
                if cached_digest is not None and cached_digest != digest:
                    raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
                if stored_digest is not None and stored_digest != digest:
                    raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
                if stored_digest is None and not _payload_matches(db, job, data):
                    raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
                if stored_digest is None and not db.set_job_fingerprint(key, digest):
                    raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
                if job["state"] == "queued" and key not in _running:
                    review = db.get_review(job["review_id"])
                    if review is not None and review["status"] == "pending":
                        payload = _payload_from_records(db, review, job)
                        _schedule_locked(key, payload, digest)
                elif entry is None:
                    event = _event_for_job(db, job)
                    if event["state"] in ("queued", "running"):
                        _jobs[key] = {"digest": digest, "event": event}
                    else:
                        _remember_terminal(key, event, digest)
                elif entry.get("digest") is None:
                    entry["digest"] = digest
                return key

            review_id = data.get("review_id", data.get("reviewId"))
            if review_id is not None and (not isinstance(review_id, str)
                                          or not review_id.strip()):
                raise coach.Problem("invalid_job", "Identificador de análisis inválido.")
            session_id = data.get("session", data.get("session_id"))
            if session_id is not None and (not isinstance(session_id, str)
                                           or not session_id.strip()):
                raise coach.Problem("invalid_job", "Identificador de sesión inválido.")

            review = None
            if review_id is not None:
                review = db.get_review(review_id)
            else:
                candidate = db.get_review(key)
                if candidate is not None:
                    review = candidate
                    review_id = key
            if review is None and session_id is not None and review_id is None:
                for candidate in db.list_reviews():
                    if (candidate["session_id"] == session_id
                            and candidate["status"] in ("pending", "failed")):
                        review = candidate
                        review_id = candidate["id"]
                        break

            if review is not None:
                if review["status"] == "done":
                    raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
                if not _data_compatible_with_review(db, review, data):
                    raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
                review_id = review["id"]
                session_id = review["session_id"]
                jobs = db.list_jobs(review_id)
                if any(item["state"] in ("queued", "running") for item in jobs):
                    raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
                _check_capacity(db, key)
                attempts = [item["attempt"] for item in jobs]
                requested_attempt = data.get("attempt")
                if (isinstance(requested_attempt, int)
                        and not isinstance(requested_attempt, bool)
                        and requested_attempt >= 1
                        and requested_attempt not in attempts):
                    attempt = requested_attempt
                else:
                    attempt = max(attempts or [0]) + 1
                now = store.now_ms()
                model = go.REVIEW_MODEL
                review_payload = {
                    "id": review_id,
                    "status": "pending",
                    "model": model,
                    "strength": "",
                    "focus": "",
                    "next": "",
                    "items": [],
                    "error_code": None,
                    "error_detail": None,
                    "updated_at": now,
                    "job": {
                        "id": key,
                        "review_id": review_id,
                        "session_id": session_id,
                        "attempt": attempt,
                        "kind": "review",
                        "state": "queued",
                        "model": model,
                        "error_code": None,
                        "error_detail": None,
                        "created_at": now,
                        "updated_at": now,
                        "fingerprint": digest,
                    },
                }
                db.save_state({"pending": [review_payload]})
                payload = _payload_from_records(
                    db, db.get_review(review_id), db.get_job(key))
                _schedule_locked(key, payload, digest)
                return key

            if review_id is None:
                review_id = key
            if db.get_review(review_id) is not None:
                raise coach.Problem("review_conflict", _CONFLICT_DETAIL, 409)
            if session_id is None:
                session_id = "review-session-" + key
            _check_capacity(db, key)
            now = store.now_ms()
            lines = _clean_lines(data.get("lines"))
            goal = data.get("goal") if isinstance(data.get("goal"), str) else ""
            session = db.get_session(session_id)
            title = (data.get("title") if isinstance(data.get("title"), str)
                     else (session or {}).get("title", ""))
            kind = (data.get("kind") if isinstance(data.get("kind"), str)
                    else (session or {}).get("kind", ""))
            aids = data.get("aids")
            if not isinstance(aids, int) or isinstance(aids, bool) or aids < 0:
                aids = (session or {}).get("aids", 0) or 0
            turns_count = data.get("turns")
            if (not isinstance(turns_count, int) or isinstance(turns_count, bool)
                    or turns_count < 0):
                turns_count = len(lines) // 2
            model = go.REVIEW_MODEL
            review_payload = {
                "id": review_id,
                "session_id": session_id,
                "status": "pending",
                "goal": goal,
                "kind": kind,
                "title": title,
                "model": model,
                "turns_count": turns_count,
                "aids": aids,
                "strength": "",
                "focus": "",
                "next": "",
                "items": [],
                "error_code": None,
                "error_detail": None,
                "created_at": now,
                "updated_at": now,
                "job": {
                    "id": key,
                    "review_id": review_id,
                    "session_id": session_id,
                    "attempt": 1,
                    "kind": "review",
                    "state": "queued",
                    "model": model,
                    "error_code": None,
                    "error_detail": None,
                    "created_at": now,
                    "updated_at": now,
                    "fingerprint": digest,
                },
            }
            state = {"pending": [review_payload]}
            if session is None:
                state["sessions"] = [{
                    "id": session_id,
                    "title": title,
                    "kind": kind,
                    "goal": goal,
                    "role": data.get("role") if isinstance(data.get("role"), str) else "",
                    "tutor": bool(data.get("tutor")) if isinstance(data.get("tutor"), bool) else False,
                    "target": data.get("target") if isinstance(data.get("target"), str) else "",
                    "hint": data.get("hint") if isinstance(data.get("hint"), str) else "",
                    "draft": data.get("draft") if isinstance(data.get("draft"), str) else "",
                    "aids": aids,
                    "status": "closed",
                    "created_at": now,
                    "updated_at": now,
                    "turns": _turns_from_lines(lines, now),
                }]
            else:
                existing_lines = _session_lines(session)
                if ((lines and existing_lines != lines)
                        or session.get("status") != "closed"):
                    session_update = {
                        "id": session_id,
                        "status": "closed",
                        "updated_at": now,
                    }
                    if lines and existing_lines != lines:
                        session_update["turns"] = _turns_from_lines(lines, now)
                    state["sessions"] = [session_update]
            # Sesión e intención quedan guardadas antes de confirmar la recepción (202).
            db.save_state(state)
            payload = _payload_from_records(
                db, db.get_review(review_id), db.get_job(key))
            _schedule_locked(key, payload, digest)
            return key


def events(key):
    previous = None
    while True:
        with _changed:
            _expire()
            entry = _jobs.get(key)
            if entry is None:
                event = _resolve_missing_cache(key)
                current = _jobs.get(key)
            else:
                cached = entry["event"]
                if cached is previous and cached["state"] in ("queued", "running"):
                    _changed.wait_for(
                        lambda: (_jobs.get(key) or {}).get("event") is not cached,
                        timeout=12,
                    )
                    entry = _jobs.get(key)
                    if entry is None:
                        event = _resolve_missing_cache(key)
                        current = _jobs.get(key)
                    else:
                        event = entry["event"]
                        current = entry
                else:
                    event = cached
                    current = entry
        yield (b": ping\n\n" if event is previous
               else b"data: " + json.dumps(event).encode() + b"\n\n")
        if event["state"] not in ("queued", "running"):
            return
        previous = current["event"] if current is not None else event
