"""Cola acotada de análisis y entrega de eventos a los navegadores."""
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import coach

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="review")
_changed = threading.Condition()
_jobs = {}


def _expire():
    for key, job in list(_jobs.items()):
        if job.get("expires", float("inf")) <= time.monotonic():
            del _jobs[key]


def submit(data):
    key = data.get("id")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        raise coach.Problem("invalid_job", "Identificador de análisis inválido.")
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).digest()
    with _changed:
        _expire()
        if key in _jobs:
            if _jobs[key]["digest"] != digest:
                raise coach.Problem("review_conflict", "Ya existe otro análisis con ese identificador.", 409)
        else:
            if sum("expires" not in j for j in _jobs.values()) >= 12:
                raise coach.Problem("reviews_busy", "Hay demasiadas revisiones en curso. Reintenta más tarde.", 429)
            _jobs[key] = {"digest": digest, "event": {"state": "queued"}}
            _pool.submit(_run, key, data)
    return key


def _run(key, data):
    with _changed:
        _jobs[key]["event"] = {"state": "running"}
        _changed.notify_all()
    try:
        event = {"state": "done", "result": coach.handle("review", data)}
    except coach.Problem as exc:
        event = {"state": "failed", "error": exc.code, "detail": str(exc)}
    except Exception:
        event = {"state": "failed", "error": "review_failed", "detail": "No se pudo analizar la sesión."}
    with _changed:
        _jobs[key].update(event=event, expires=time.monotonic() + 3600)
        _changed.notify_all()


def events(key):
    previous = None
    while True:
        with _changed:
            _expire()
            job = _jobs.get(key)
            if job is None:
                event = {"state": "missing"}
            else:
                _changed.wait_for(lambda: job["event"] is not previous, timeout=12)
                event = job["event"]
        yield b": ping\n\n" if event is previous else b"data: " + json.dumps(event).encode() + b"\n\n"
        if event["state"] not in ("queued", "running"):
            return
        previous = event
