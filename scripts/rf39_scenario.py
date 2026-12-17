#!/usr/bin/env python3
"""Escenario reproducible de integración RF-39 (solo biblioteca estándar).

Uso desde la raíz de un clon limpio:

    python3 scripts/rf39_scenario.py

Crea un REFIRE_DATA temporal, levanta el servidor real con un doble local del
modelo (sin red), recorre la sesión completa, reinicia el servidor y comprueba
que no se duplican sesiones ni evidencias. El recorrido alternativo provocando
un fallo de generación de transferencia y reintentándolo está dentro del mismo
flujo. No toca `data/` del repo, no usa claves ni datos personales y borra el
directorio temporal al terminar (salvo `--keep`).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
NOW = 1_700_000_000_000
DAY = 86_400_000

DOUBLE_SCRIPT = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
prompt = sys.argv[-1] if len(sys.argv) > 1 else ""
state = Path(os.environ["RF39_STATE_DIR"])
if "Review only user turns" in prompt:
    time.sleep(float(os.environ.get("RF39_REVIEW_DELAY", "0.5")))
    review = {
        "version": 2,
        "strength": "Explicaste tu postura con claridad.",
        "focus": "push back politely",
        "next": "Pide un aplazamiento concreto con una fecha alternativa.",
        "items": [{
            "turn": 1,
            "quote": "I need to push back on Friday.",
            "category": "optional",
            "pattern": "discourse",
            "why": "Suaviza el desacuerdo antes de pedir el cambio.",
            "better": "I need to push back on the Friday deadline.",
            "phrase": "push back",
            "cue": "You are calling a restaurant to change tomorrow's booking.",
        }],
    }
    print(json.dumps(review, ensure_ascii=False))
elif "transfer task" in prompt:
    counter = state / "transfer_calls"
    calls = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(calls + 1))
    if calls == 0:
        print("not json")  # fallo controlado de la primera generación
    else:
        print(Path(os.environ["RF39_TRANSFER_FIXTURE"]).read_text(encoding="utf-8"))
else:
    print("That is a fair concern. How would you handle the Friday deadline?")
'''


SERVER_DOUBLE = r'''#!/usr/bin/env python3
import json, os, sys, time
sys.path.insert(0, os.environ["RF39_ROOT"])
import app
from lib import coach, go
_original_generate = coach.generate
def _review_payload():
    return {
        "version": 2,
        "strength": "Explicaste tu postura con claridad.",
        "focus": "push back politely",
        "next": "Pide un aplazamiento concreto con una fecha alternativa.",
        "items": [{
            "turn": 1,
            "quote": "I need to push back on Friday.",
            "category": "optional",
            "pattern": "discourse",
            "why": "Suaviza el desacuerdo antes de pedir el cambio.",
            "better": "I need to push back on the Friday deadline.",
            "phrase": "push back",
            "cue": "You are calling a restaurant to change tomorrow's booking.",
        }],
    }
def _fake_generate(messages, model=None, session=None):
    if model == go.REVIEW_MODEL:
        time.sleep(float(os.environ.get("RF39_REVIEW_DELAY", "0.5")))
        return json.dumps(_review_payload(), ensure_ascii=False)
    return _original_generate(messages, model, session)
coach.generate = _fake_generate
raise SystemExit(app.main())
'''


class ScenarioError(RuntimeError):
    pass


def check(condition, message):
    if not condition:
        raise ScenarioError(message)


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def tone_wav(seconds=1.0, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"".join(
            struct.pack("<h", int(12000 * math.sin(2 * math.pi * 220 * i / rate)))
            for i in range(int(rate * seconds))
        ))
    return buf.getvalue()


def request(base, method, path, payload=None, timeout=15):
    data = None
    headers = {"X-Refire": "studio"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = {"raw": raw.decode("utf-8", "replace")[:500]}
        return exc.code, body


class Server:
    def __init__(self, env, log_path):
        self.env = env
        self.log_path = log_path
        self.proc = None
        self.port = None
        self.base = None

    def start(self):
        self.port = free_port()
        env = dict(self.env)
        env["REFIRE_PORT"] = str(self.port)
        env["OPENCODE_GO_API_KEY"] = ""
        self.log = open(self.log_path, "ab")
        script = env.get("RF39_SERVER_SCRIPT") or str(ROOT / "app.py")
        self.proc = subprocess.Popen(
            [sys.executable, script],
            env=env, cwd=str(ROOT), stdout=self.log, stderr=subprocess.STDOUT,
        )
        self.base = "http://127.0.0.1:%d" % self.port
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                self.log.close()
                raise ScenarioError("el servidor murió:\n%s" % self.log_path.read_text(errors="replace"))
            try:
                status, body = request(self.base, "GET", "/api/health", timeout=1)
                if status == 200 and body.get("ok"):
                    return self
            except OSError:
                time.sleep(0.1)
        raise ScenarioError("el servidor no arrancó")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if getattr(self, "log", None):
            self.log.close()


def seed_files(tmp: Path, double_path: Path):
    data = tmp / "data"
    data.mkdir(parents=True)
    (data / "shadow" / "refs").mkdir(parents=True)
    for pid in ("p1", "p2", "p3", "p4"):
        (data / "shadow" / "refs" / (pid + ".wav")).write_bytes(tone_wav())
    today = date.today().isoformat()
    due = (date.today() - timedelta(days=1)).isoformat()
    srs = {
        "version": 1,
        "items": [{
            "id": "d-0001", "kind": "gap", "pattern": "conditionals",
            "prompt": "Even if the report ___ fine, the numbers are wrong.",
            "answer": "looks", "alt_answers": [],
            "source": {"said": "Even it look fine.", "better": "Even if it looks fine."},
            "created": today, "streak": 0, "wrong": 0, "last_seen": None,
            "retired": False, "due": due,
        }],
        "pattern_stats": {},
        "model_marks": {"seen": 0, "to_review": 0},
        "updated": None,
    }
    (data / "srs.json").write_text(json.dumps(srs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    vault = tmp / "vault-nota.md"
    shutil.copyfile(FIXTURES / "vault-note.md", vault)
    double_path.write_text(DOUBLE_SCRIPT, encoding="utf-8")
    server_double_path = tmp / "server-double.py"
    server_double_path.write_text(SERVER_DOUBLE, encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "REFIRE_DATA": str(data),
        "REFIRE_VAULT": str(vault),
        "REFIRE_AGENT_CMD": "%s %s" % (sys.executable, double_path),
        "REFIRE_SHADOW_PYTHON": "",
        "REFIRE_SHADOW_WORKER": "",
        "RF39_ROOT": str(ROOT),
        "RF39_SERVER_SCRIPT": str(server_double_path),
        "RF39_STATE_DIR": str(tmp / "double-state"),
        "RF39_TRANSFER_FIXTURE": str(FIXTURES / "agent-transfer.json"),
        "RF39_REVIEW_DELAY": "0.6",
    })
    (tmp / "double-state").mkdir()
    env.pop("REFIRE_AGENT_FIXTURE", None)
    return data, env


def legacy_copy():
    return {
        "notes": "Notas ficticias de integración.",
        "audio": True,
        "preview": False,
        "model": "glm-5.3-flash",
        "current": {
            "session": "sesion-importada-1",
            "title": "Revisión de entrega",
            "kind": "Trabajo",
            "goal": "Defender un plazo de entrega.",
            "role": "Eres el responsable de entrega; el interlocutor es cliente.",
            "tutor": False,
            "target": "",
            "hint": "Explain the risk and ask for a concrete date.",
            "draft": "borrador importado intacto",
            "aids": 0,
            "lines": [
                "We need the delivery on Friday. Can you commit?",
            ],
        },
        "history": [],
        "pending": [],
        "cards": [],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="conserva el directorio temporal")
    args = parser.parse_args(argv)
    tmp = Path(tempfile.mkdtemp(prefix="refire-rf39-"))
    double_path = tmp / "model-double.py"
    data, env = seed_files(tmp, double_path)
    server = Server(env, tmp / "server.log")
    steps = []
    try:
        server.start()
        base = server.base
        steps.append("servidor temporal arrancado")

        # 1. Importar la copia antigua y recuperar la sesión abierta.
        status, body = request(base, "POST", "/api/studio/import", {
            "legacy": legacy_copy(), "confirm": False,
        })
        check(status == 200, "importación falló: %s %s" % (status, body))
        state = body["state"]
        check(state["current"] and state["current"]["id"] == "sesion-importada-1",
              "no se recuperó la sesión importada")
        check(state["current"]["draft"] == "borrador importado intacto",
              "el borrador importado no se conservó")
        steps.append("sesión importada recuperada con su borrador")

        # 2. Conversar: petición al doble y guardar los dos turnos nuevos.
        dialog = [
            "We need the delivery on Friday. Can you commit?",
            "I need to push back on Friday.",
        ]
        status, reply = request(base, "POST", "/api/coach/reply", {
            "session": "sesion-importada-1", "kind": "Trabajo", "lines": dialog,
            "role": "Eres el responsable de entrega; el interlocutor es cliente.",
            "tutor": False, "goal": "Defender un plazo de entrega.",
        })
        check(status == 200 and reply.get("text"), "reply falló: %s %s" % (status, reply))
        turns = [
            {"author": "assistant", "content": dialog[0], "created_at": NOW},
            {"author": "user", "content": dialog[1], "created_at": NOW + 1},
            {"author": "assistant", "content": reply["text"], "created_at": NOW + 2},
        ]
        closed = {
            "id": "sesion-importada-1", "title": "Revisión de entrega", "kind": "Trabajo",
            "goal": "Defender un plazo de entrega.",
            "role": "Eres el responsable de entrega; el interlocutor es cliente.",
            "tutor": False, "target": "", "hint": "Explain the risk and ask for a concrete date.",
            "draft": "borrador importado intacto", "aids": 0, "status": "closed",
            "created_at": NOW, "updated_at": NOW + 3, "turns": turns,
            "remembered": False, "outcome": "review",
        }
        job_id = hashlib.sha256(b"rf39-review-1").hexdigest()[:32]
        pending = {
            "id": job_id, "session_id": "sesion-importada-1", "status": "pending",
            "goal": closed["goal"], "kind": "Trabajo", "title": closed["title"],
            "model": "deepseek-v4.1-flash", "turns_count": 1, "aids": 0,
            "strength": "", "focus": "", "next": "", "items": [],
            "created_at": NOW + 3, "updated_at": NOW + 3,
            "dialogue": [turn["content"] for turn in turns],
            "job": {"id": job_id, "review_id": job_id, "session_id": "sesion-importada-1",
                    "attempt": 1, "kind": "review", "state": "queued",
                    "model": "deepseek-v4.1-flash", "created_at": NOW + 3,
                    "updated_at": NOW + 3},
        }
        status, saved = request(base, "POST", "/api/studio/state", {
            "state": {"sessions": [closed], "pending": [pending]},
        })
        check(status == 200, "guardar cierre falló: %s %s" % (status, saved))

        # 3. Durante la revisión lenta, terminar de guardar y empezar otra sesión.
        second = {
            "id": "sesion-nueva-2", "title": "Llamada de seguimiento", "kind": "Trabajo",
            "goal": "Pedir otro horario sin aceptar el primero.",
            "role": "Eres anfitrión de un restaurante.",
            "tutor": False, "target": "push back", "hint": "Be polite but firm.",
            "draft": "borrador de la segunda sesión", "aids": 0, "status": "open",
            "created_at": NOW + 10, "updated_at": NOW + 10,
            "turns": [{"author": "assistant",
                       "content": "Good evening. How can I help you tonight?",
                       "created_at": NOW + 10}],
        }
        status, saved = request(base, "POST", "/api/studio/state", {
            "state": {"current": second},
        })
        check(status == 200, "no se pudo empezar la segunda sesión: %s %s" % (status, saved))
        status, accepted = request(base, "POST", "/api/coach/reviews", {
            "id": job_id, "review_id": job_id, "session": "sesion-importada-1",
            "lines": [turn["content"] for turn in turns],
            "goal": closed["goal"], "title": closed["title"], "kind": closed["kind"],
            "attempt": 1, "model": "deepseek-v4.1-flash",
        })
        check(status == 202, "no se encoló la revisión: %s %s" % (status, accepted))
        steps.append("revisión lanzada y segunda sesión abierta durante el análisis")

        deadline = time.time() + 15
        review = None
        while time.time() < deadline:
            status, payload = request(base, "GET", "/api/studio/state")
            check(status == 200, "lectura de estado falló")
            history = payload["state"].get("history") or []
            review = next((row for row in history if row["id"] == job_id), None)
            if review is not None:
                break
            time.sleep(0.15)
        check(review is not None, "la revisión no terminó a tiempo")
        check(payload["state"]["current"]["id"] == "sesion-nueva-2",
              "la segunda sesión se perdió durante la revisión")
        check(payload["state"]["current"]["draft"] == "borrador de la segunda sesión",
              "el borrador de la segunda sesión cambió")
        check(review["status"] == "done" and review.get("items"),
              "la revisión no guardó observaciones")
        steps.append("revisión terminada sin tocar la segunda sesión ni su borrador")

        # 4. Guardar una expresión y practicarla con pista (uso asistido).
        status, card_result = request(base, "POST", "/api/studio/card", {
            "phrase": "push back",
            "cue": "You are calling a restaurant to change tomorrow's booking.",
        })
        check(status == 200, "guardar expresión falló: %s %s" % (status, card_result))
        status, duplicate = request(base, "POST", "/api/studio/card", {
            "phrase": "push back",
            "cue": "You are calling a restaurant to change tomorrow's booking.",
        })
        check(status == 200 and duplicate.get("duplicate") is True,
              "guardar dos veces la expresión debería ser idempotente")
        card_id = card_result["card"]["id"]
        status, recall_doc = request(base, "POST", "/api/studio/recall", {
            "action": "start", "card_id": card_id, "now": NOW + 1000,
        })
        check(status == 200 and recall_doc.get("attempt"), "inicio de repaso falló")
        attempt_id = recall_doc["attempt"]["id"]
        status, hinted = request(base, "POST", "/api/studio/recall", {
            "action": "hint", "attempt_id": attempt_id, "card_id": card_id,
            "now": NOW + 1100,
        })
        check(status == 200 and hinted["attempt"]["max_clue"] == 1,
              "pedir pista falló: %s %s" % (status, hinted))
        status, answered = request(base, "POST", "/api/studio/recall", {
            "action": "answer", "attempt_id": attempt_id, "card_id": card_id,
            "answer": "push back", "now": NOW + 1200,
        })
        check(status == 200 and answered["result"]["kind"] == "assisted",
              "la práctica con pista no quedó como uso asistido: %s" % answered.get("result"))
        steps.append("expresión guardada y practicada con pista (asistido)")

        # 5. Transferir sin pista: fallo de generación y reintento.
        status, failed = request(base, "POST", "/api/studio/transfer", {
            "action": "transfer", "review_id": job_id, "now": NOW + 2000,
        })
        check(status == 502 and failed.get("error") == "generation_failed",
              "el fallo de transferencia no se reportó: %s %s" % (status, failed))
        failed_id = failed["transfer"]["id"]
        status, retried = request(base, "POST", "/api/studio/transfer", {
            "action": "retry", "review_id": job_id, "now": NOW + 2100,
        })
        check(status == 200 and retried["transfer"]["status"] == "ready",
              "el reintento de transferencia falló: %s %s" % (status, retried))
        check(retried["transfer"]["id"] == failed_id,
              "el reintento creó otro intento en vez de reutilizarlo")
        transfer_id = retried["transfer"]["id"]
        check("push back" not in json.dumps(retried, ensure_ascii=False).lower(),
              "la transferencia visible reveló la expresión")
        status, started = request(base, "POST", "/api/studio/transfer", {
            "action": "start", "attempt_id": transfer_id, "now": NOW + 2200,
        })
        check(status == 200 and started.get("session"), "no se abrió la transferencia")
        transfer_session_id = started["session"]["id"]
        status, transfer_done = request(base, "POST", "/api/studio/transfer", {
            "action": "answer", "attempt_id": transfer_id,
            "answer": "I have to push back on the delivery date because testing is not finished.",
            "now": NOW + 2300,
        })
        check(status == 200 and transfer_done["attempt"]["spontaneous"]
              and transfer_done["attempt"]["evidence_kind"] == "spontaneous",
              "la transferencia sin pista no quedó espontánea: %s"
              % transfer_done.get("attempt"))
        steps.append("transferencia falló, reintentó sin duplicar y se logró sin pista")

        # 6. Abrir la evidencia en Progreso.
        status, progress = request(base, "GET", "/api/studio/progress")
        check(status == 200, "Progreso falló")
        evidence_id = transfer_done["attempt"].get("evidence", {}).get("id")
        check(bool(evidence_id), "la transferencia no dejó evidencia")
        serialized_progress = json.dumps(progress, ensure_ascii=False)
        check(evidence_id in serialized_progress,
              "la evidencia transferida no aparece en Progreso")
        check(transfer_session_id in serialized_progress,
              "la sesión de transferencia no aparece en Progreso")
        steps.append("evidencia abierta en Progreso")

        # 7. Reiniciar el servidor: sin duplicados y con recomendación explicada.
        server.stop()
        server = Server(env, tmp / "server-restart.log")
        server.start()
        base = server.base
        status, after = request(base, "GET", "/api/studio/state")
        check(status == 200, "lectura tras reinicio falló")
        state = after["state"]
        status, exported = request(base, "GET", "/api/studio/export")
        check(status == 200, "export tras reinicio falló")
        history_ids = [row.get("id") for row in exported.get("history") or []]
        check(history_ids == [job_id], "revisión duplicada o perdida tras reiniciar")
        check(not (exported.get("pending") or []), "quedó una revisión pendiente tras reiniciar")
        check(len(exported.get("cards") or []) == 1, "la expresión se duplicó tras reiniciar")
        with sqlite3.connect(str(data / "studio.sqlite3")) as conn:
            rows = conn.execute("SELECT id, status FROM sessions ORDER BY created_at, id").fetchall()
        session_ids = [row[0] for row in rows]
        check(len(session_ids) == len(set(session_ids)) == 3,
              "sesiones duplicadas o perdidas tras reiniciar: %s" % rows)
        check(set(session_ids) == {"sesion-importada-1", "sesion-nueva-2", transfer_session_id},
              "identificadores de sesión inesperados: %s" % session_ids)
        check({"sesion-nueva-2": "open", transfer_session_id: "open",
               "sesion-importada-1": "closed"}.items() <= dict(rows).items(),
              "estados de sesión alterados tras reiniciar: %s" % rows)
        cards = state.get("cards") or []
        check(len(cards) == 1, "la expresión se duplicó tras reiniciar")
        evidence_ids = [row["id"] for row in cards[0].get("evidence") or []]
        check(len(evidence_ids) == len(set(evidence_ids)),
              "evidencias duplicadas tras reiniciar")
        check("assisted" in {row["kind"] for row in cards[0]["evidence"]},
              "se perdió la evidencia asistida")
        check("spontaneous" in {row["kind"] for row in cards[0]["evidence"]},
              "se perdió la evidencia espontánea")
        status, planner = request(base, "GET", "/api/studio/next")
        check(status == 200, "planificador falló tras reiniciar")
        doc = planner["planner"]
        previous = doc.get("previous_result") or {}
        check("push back" in (previous.get("summary") or "").lower(),
              "la recomendación no explica el resultado anterior: %s" % previous)
        check((previous.get("summary") or "") in (doc["action"].get("reason") or ""),
              "el motivo de la siguiente práctica no incluye el resultado anterior")
        steps.append("servidor reiniciado sin duplicar sesiones, evidencias ni tarjetas")

        # 8. Recomendaciones clásicas, resolución por id y caídas alternativas.
        status, next_payload = request(base, "GET", "/api/studio/next?audio=1")
        check(status == 200, "next clásico falló")
        classic = next_payload["planner"].get("classic") or {}
        drill = classic.get("drills") or {}
        shadow = classic.get("shadow") or {}
        check(drill.get("available") and drill.get("id") == "d-0001",
              "no se recomendó el drill clásico por id: %s" % drill)
        check("index.html#drills" in drill.get("url", "") and "id=d-0001" in drill.get("url", ""),
              "URL de drill sin id: %s" % drill.get("url"))
        check(shadow.get("available") and shadow.get("id") in ("p1", "p2", "p3", "p4"),
              "no se recomendó shadowing clásico: %s" % shadow)
        check("index.html#shadow" in shadow.get("url", ""),
              "URL de shadowing inválida: %s" % shadow.get("url"))
        status, resolved = request(base, "GET", "/api/studio/classic?kind=drill&id=d-0001")
        check(status == 200 and resolved.get("found") is True, "no se resolvió el drill por id")
        status, missing = request(base, "GET", "/api/studio/classic?kind=drill&id=no-existe")
        check(status == 200 and missing.get("found") is False and missing.get("fallback") is True
              and missing.get("catalog"), "falta el catálogo al no encontrar el drill")
        status, missing_shadow = request(base, "GET", "/api/studio/classic?kind=shadow&phrase=no-existe")
        check(status == 200 and missing_shadow.get("fallback") is True
              and missing_shadow.get("catalog"), "falta el catálogo al no encontrar shadowing")
        status, no_audio = request(base, "GET", "/api/studio/next?audio=0")
        check(status == 200, "next sin audio falló")
        shadow_no_audio = no_audio["planner"]["classic"]["shadow"]
        check(shadow_no_audio.get("available") is False
              and shadow_no_audio.get("alternative", {}).get("href") == "#practice",
              "sin audio no se ofreció alternativa de shadowing: %s" % shadow_no_audio)
        (data / "shadow" / "phrases.json").write_text('{"phrases": []}\n', encoding="utf-8")
        status, empty_shadow = request(base, "GET", "/api/studio/next?audio=1")
        check(status == 200, "next sin frases falló")
        shadow_empty = empty_shadow["planner"]["classic"]["shadow"]
        check(shadow_empty.get("available") is False
              and shadow_empty.get("reason") == "no_material"
              and shadow_empty.get("alternative"), "sin material no se ofreció alternativa")
        steps.append("drills y shadowing resueltos por id, con catálogo y alternativas")

        # 9. El registro clásico y el calendario siguen respondiendo.
        status, drills = request(base, "GET", "/api/drills")
        check(status == 200 and drills.get("items"), "/api/drills clásico sigue disponible")
        status, phrases = request(base, "GET", "/api/shadow/phrases")
        check(status == 200 and "phrases" in phrases, "/api/shadow/phrases sigue disponible")
        status, classic_state = request(base, "GET", "/api/state")
        check(status == 200 and "drills" in classic_state, "/api/state clásico sigue disponible")
        steps.append("rutas clásicas y registro intactos")

        print(json.dumps({
            "ok": True,
            "scenario": "rf39",
            "steps": steps,
            "checks": {
                "sessions": len(session_ids),
                "history": len(history_ids),
                "cards": len(cards),
                "evidence": len(cards[0]["evidence"]),
                "drill": drill.get("id"),
                "shadow": shadow.get("id"),
                "evidence_id": evidence_id,
            },
            "tmp": str(tmp) if args.keep else None,
        }, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        log_tail = ""
        try:
            log_tail = (tmp / "server.log").read_text(errors="replace")[-1500:]
        except OSError:
            pass
        sys.stderr.write("RF-39 scenario failed: %s\n%s\n" % (exc, log_tail))
        return 1
    finally:
        try:
            server.stop()
        except Exception:  # noqa: BLE001
            pass
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
