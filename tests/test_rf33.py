"""RF-33: abrir entrenamientos desde la conversación con Sam.

Los criterios se prueban contra el servidor real con datos ficticios y dobles de
modelo sin red. El diálogo previo vive en una sesión de profesor guardada en el
estudio; los controles del plan se separan de la respuesta hablada.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

NOW = 1_700_000_000_000
DAY = 86_400_000
TUTOR_HEADER = {"X-Refire": "studio"}

CAPTURE_SCRIPT = """import json, os, sys
prompt = sys.argv[-1] if len(sys.argv) > 1 else ""
path = os.environ.get("RF33_CAPTURE")
if path:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"prompt": prompt, "length": len(prompt)},
                            ensure_ascii=False) + "\\n")
reply = os.environ.get("RF33_REPLY")
text = open(reply, encoding="utf-8").read() if reply and os.path.exists(reply) else "Noted."
sys.stdout.write(text)
"""


class ModelDouble:
    def __init__(self, capture_path: Path, reply_path: Path):
        self.capture_path = capture_path
        self.reply_path = reply_path

    def set_reply(self, text: str):
        self.reply_path.write_text(text, encoding="utf-8")

    def requests(self):
        if not self.capture_path.exists():
            return []
        rows = []
        for line in self.capture_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def latest(self):
        rows = self.requests()
        assert rows, "el doble no recibió ninguna petición"
        return rows[-1]["prompt"]


@contextlib.contextmanager
def model_double(env: TestEnv, reply: str = "Noted."):
    script = env.tmp / "rf33-double.py"
    script.write_text(CAPTURE_SCRIPT, encoding="utf-8")
    capture = env.tmp / "rf33-capture.jsonl"
    reply_path = env.tmp / "rf33-reply.txt"
    reply_path.write_text(reply, encoding="utf-8")
    keys = ("REFIRE_AGENT_CMD", "REFIRE_AGENT_FIXTURE", "RF33_CAPTURE",
            "RF33_REPLY", "OPENCODE_GO_API_KEY")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.pop("REFIRE_AGENT_FIXTURE", None)
    os.environ["OPENCODE_GO_API_KEY"] = ""
    os.environ["REFIRE_AGENT_CMD"] = "%s %s" % (sys.executable, script)
    os.environ["RF33_CAPTURE"] = str(capture)
    os.environ["RF33_REPLY"] = str(reply_path)
    try:
        yield ModelDouble(capture, reply_path)
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def tutor_session(user_text="Tengo una entrevista mañana y dispongo de 15 minutos.",
                  session_id="sam-1"):
    lines = [
        "Hey, I'm Sam. What would you like to work on today?",
        user_text,
    ]
    return {
        "id": session_id, "title": "Sam", "kind": "Profesor",
        "goal": "Preparar una entrevista", "role": "", "tutor": True,
        "target": "", "hint": "", "draft": "", "aids": 0, "status": "open",
        "created_at": NOW, "updated_at": NOW,
        "turns": [
            {"author": "assistant", "content": lines[0], "created_at": NOW},
            {"author": "user", "content": lines[1], "created_at": NOW + 1},
        ],
    }


def due_card(card_id="card-follow-up", phrase="follow up", due=NOW - DAY):
    return {
        "id": card_id, "phrase": phrase, "cue": "Hacer seguimiento",
        "level": 0, "uses": 0, "due": due, "created_at": NOW, "updated_at": NOW,
        "_version": 1,
    }


def seed_state(base, current=None, cards=None, preferences=None, sessions=None):
    state = {}
    if current is not None:
        state["current"] = current
    if cards is not None:
        state["cards"] = cards
    if preferences is not None:
        state["preferences"] = preferences
    if sessions is not None:
        state["sessions"] = sessions
    status, raw, _ = http("POST", base + "/api/studio/state", payload={"state": state})
    assert status == 200, raw
    return json_of(raw)


def get_state(base):
    status, raw, _ = http("GET", base + "/api/studio/state")
    assert status == 200, raw
    return json_of(raw)


def post_reply(base, payload):
    status, raw, _ = http("POST", base + "/api/coach/reply", payload=payload,
                          headers=dict(TUTOR_HEADER))
    return status, json_of(raw) if raw else None


def post_plan(base, payload):
    status, raw, _ = http("POST", base + "/api/studio/tutor-plan",
                          payload=payload)
    return status, json_of(raw) if raw else None


def get_plan(base, **query):
    suffix = ""
    if query:
        suffix = "?" + "&".join("%s=%s" % (key, value) for key, value in query.items())
    status, raw, _ = http("GET", base + "/api/studio/tutor-plan" + suffix)
    return status, json_of(raw) if raw else None


class ConversationPlanCriterionOneTests(unittest.TestCase):
    def test_criterion_1_interview_plan_fits_15_minutes_and_change_keeps_budget(self):
        with TestEnv(agent_fixture=None) as env:
            with model_double(env, reply="Let's get you ready for that interview.") as double:
                with run_server(env) as base:
                    seed_state(
                        base,
                        current=tutor_session(),
                        preferences={
                            "notes": "Busco un puesto de diseño",
                            "audio": True, "preview": False, "model": "",
                            "memories": [{
                                "id": "goal-interview", "text": "Preparar entrevistas",
                                "kind": "goal", "authorized": True,
                                "source": "explicit", "created_at": NOW, "updated_at": NOW,
                            }],
                        },
                    )
                    status, reply = post_reply(base, {
                        "session": "sam-1",
                        "lines": [
                            "Hey, I'm Sam. What would you like to work on today?",
                            "Tengo una entrevista mañana y dispongo de 15 minutos.",
                        ],
                        "role": "", "tutor": True, "goal": "Preparar una entrevista",
                        "model": None,
                    })
                    self.assertEqual(status, 200, reply)
                    self.assertEqual(reply["text"], "Let's get you ready for that interview.")
                    plan = reply["plan"]
                    self.assertIsNotNone(plan)
                    self.assertEqual(plan["minutes"], 15)
                    self.assertTrue(plan["options"])
                    for option in plan["options"]:
                        self.assertTrue(option["available"])
                        self.assertLessEqual(option["estimated_minutes"], 15)
                    kinds = {option.get("scene_kind") for option in plan["options"]}
                    self.assertIn("Entrevista", kinds)
                    self.assertEqual(plan["selected"]["scene_kind"], "Entrevista")
                    self.assertNotIn("https://", json.dumps(reply["controls"]))
                    self.assertTrue(any(control["type"] == "start"
                                        for control in reply["controls"]))
                    # El doble recibió los controles permitidos separados de la memoria.
                    prompt = double.latest()
                    self.assertIn("<actions>", prompt)
                    self.assertIn("scene:the-last-minute-candidate", prompt)

                    status, changed = post_plan(base, {
                        "action": "change", "plan_id": plan["id"],
                    })
                    self.assertEqual(status, 200, changed)
                    new_plan = changed["plan"]
                    self.assertEqual(new_plan["minutes"], 15)
                    self.assertEqual(new_plan["budget_minutes"], 15)
                    self.assertTrue(changed["changed"])
                    self.assertNotEqual(new_plan["selected_id"], plan["selected_id"])
                    for option in new_plan["options"]:
                        self.assertLessEqual(option["estimated_minutes"], 15)
                        self.assertTrue(option["available"])

    def test_criterion_1_model_can_propose_valid_plan_but_nothing_opens(self):
        with TestEnv(agent_fixture=None) as env:
            proposal = {
                "reply": "I suggest this short interview block.",
                "actions": [{
                    "type": "propose_plan", "minutes": 15,
                    "items": ["scene:the-last-minute-candidate"],
                }],
            }
            with model_double(env, reply=json.dumps(proposal)) as double:
                with run_server(env) as base:
                    seed_state(base, current=tutor_session())
                    status, reply = post_reply(base, {
                        "session": "sam-1",
                        "lines": [
                            "Hey, I'm Sam. What would you like to work on today?",
                            "Tengo una entrevista mañana y dispongo de 15 minutos.",
                        ],
                        "role": "", "tutor": True, "model": None,
                    })
                    self.assertEqual(status, 200, reply)
                    self.assertEqual(reply["text"], proposal["reply"])
                    self.assertEqual(reply["plan"]["selected_id"],
                                     "scene:the-last-minute-candidate")
                    self.assertEqual(reply["plan"]["minutes"], 15)
                    status, raw, _ = http("GET", base + "/api/studio/practice")
                    self.assertEqual(status, 200, raw)
                    doc = json_of(raw)
                    self.assertIsNone(doc.get("session"))
                    status, resume = get_plan(base, session_id="sam-1")
                    self.assertEqual(status, 200, resume)
                    self.assertIsNone(resume["resume"])


class ConversationPlanCriterionTwoTests(unittest.TestCase):
    def test_criterion_2_start_finish_return_keeps_dialogue_and_reload_is_idempotent(self):
        with TestEnv(agent_fixture=None) as env:
            answer = {
                "reply": "Let's explain a mortgage without those words.",
                "actions": [{"type": "open_practice", "id": "activity:explain"}],
            }
            with model_double(env, reply=json.dumps(answer)) as double:
                with run_server(env) as base:
                    seed_state(base, current=tutor_session(
                        "Quiero practicar explicar sin palabras en 15 minutos."
                    ))
                    status, reply = post_reply(base, {
                        "session": "sam-1",
                        "lines": [
                            "Hey, I'm Sam. What would you like to work on today?",
                            "Quiero practicar explicar sin palabras en 15 minutos.",
                        ],
                        "role": "", "tutor": True, "model": None,
                    })
                    self.assertEqual(status, 200, reply)
                    plan = reply["plan"]
                    self.assertEqual(plan["selected_id"], "activity:explain")
                    self.assertEqual(plan["minutes"], 15)
                    # Nada se abre hasta que el alumno pulsa Iniciar.
                    practice_doc = json_of(http("GET", base + "/api/studio/practice")[1])
                    self.assertIsNone(practice_doc.get("session"))

                    status, started = post_plan(base, {
                        "action": "start", "plan_id": plan["id"],
                        "option_id": "activity:explain",
                    })
                    self.assertEqual(status, 200, started)
                    self.assertTrue(started["executed"])
                    self.assertFalse(started["duplicate"])
                    self.assertTrue(started["href"].startswith("#practice?"))
                    practice_id = started["activity"]["session_id"]
                    launch_id = started["launch"]["id"]

                    # Recargar/reenviar el mismo lanzamiento devuelve el mismo recurso.
                    status, again = post_plan(base, {
                        "action": "start", "plan_id": plan["id"],
                        "option_id": "activity:explain",
                    })
                    self.assertEqual(status, 200, again)
                    self.assertTrue(again["executed"])
                    self.assertTrue(again["duplicate"])
                    self.assertEqual(again["launch"]["id"], launch_id)
                    self.assertEqual(again["activity"]["session_id"], practice_id)
                    status, raw, _ = http(
                        "GET", base + "/api/studio/practice?activity=explain&task=mortgage"
                    )
                    self.assertEqual(status, 200, raw)
                    catalog_doc = json_of(raw)
                    self.assertEqual(catalog_doc["session"]["id"], practice_id)
                    self.assertEqual(len(catalog_doc.get("recent") or []), 1)

                    status, raw, _ = http("POST", base + "/api/studio/practice", payload={
                        "action": "answer", "session_id": practice_id,
                        "answer": "It is a long-term loan used to purchase a property.",
                    })
                    self.assertEqual(status, 200, raw)
                    status, raw, _ = http("POST", base + "/api/studio/practice", payload={
                        "action": "complete", "session_id": practice_id,
                    })
                    self.assertEqual(status, 200, raw)
                    self.assertEqual(json_of(raw)["session"]["status"], "completed")

                    status, returned = get_plan(base, session_id="sam-1")
                    self.assertEqual(status, 200, returned)
                    resume = returned["resume"]
                    self.assertIsNotNone(resume)
                    self.assertEqual(resume["status"], "completed")
                    self.assertIn("completada", resume["summary"])
                    self.assertIsNotNone(resume["next_block"])
                    self.assertTrue(resume["controls"])
                    self.assertEqual(resume["controls"][0]["type"], "start")

                    status, resumed = post_plan(base, {
                        "action": "resume", "session_id": "sam-1",
                    })
                    self.assertEqual(status, 200, resumed)
                    self.assertTrue(resumed["resumed"])
                    fresh = get_state(base)
                    self.assertEqual(fresh["state"]["current"]["id"], "sam-1")
                    self.assertEqual(
                        [turn["content"] for turn in fresh["state"]["current"]["turns"]],
                        [
                            "Hey, I'm Sam. What would you like to work on today?",
                            "Quiero practicar explicar sin palabras en 15 minutos.",
                        ],
                    )
                    self.assertIsNotNone(fresh.get("tutor"))
                    self.assertIsNotNone(fresh["tutor"].get("plan"))

    def test_criterion_2_scene_launch_is_idempotent_and_returns_to_tutor(self):
        with TestEnv(agent_fixture=None) as env:
            with model_double(env, reply="Opening that scene."):
                with run_server(env) as base:
                    seed_state(base, current=tutor_session())
                    status, created = post_plan(base, {
                        "action": "propose", "session_id": "sam-1",
                        "minutes": 15, "topic": "Entrevista",
                        "request": "Tengo una entrevista y 15 minutos",
                        "option_ids": ["scene:the-last-minute-candidate"],
                    })
                    self.assertEqual(status, 200, created)
                    plan_id = created["id"]
                    status, started = post_plan(base, {
                        "action": "start", "plan_id": plan_id,
                        "option_id": "scene:the-last-minute-candidate",
                    })
                    self.assertEqual(status, 200, started)
                    self.assertTrue(started["executed"])
                    scene_id = started["activity"]["session_id"]
                    status, again = post_plan(base, {
                        "action": "start", "plan_id": plan_id,
                        "option_id": "scene:the-last-minute-candidate",
                    })
                    self.assertEqual(status, 200, again)
                    self.assertTrue(again["duplicate"])
                    self.assertEqual(again["activity"]["session_id"], scene_id)
                    status, raw, _ = http("GET", base + "/api/studio/state")
                    self.assertEqual(status, 200, raw)
                    self.assertEqual(json_of(raw)["state"]["current"]["id"], scene_id)
                    status, resumed = post_plan(base, {
                        "action": "resume", "session_id": "sam-1",
                    })
                    self.assertEqual(status, 200, resumed)
                    status, raw, _ = http("GET", base + "/api/studio/state")
                    self.assertEqual(status, 200, raw)
                    current = json_of(raw)["state"]["current"]
                    self.assertEqual(current["id"], "sam-1")
                    self.assertTrue(current["tutor"])
                    self.assertEqual(len(current["turns"]), 2)


class ConversationPlanCriterionThreeTests(unittest.TestCase):
    def test_criterion_3_cancel_keeps_history_and_missing_activity_is_replaced(self):
        with TestEnv(agent_fixture=None) as env:
            with model_double(env, reply="Here is a plan."):
                with run_server(env) as base:
                    seed_state(
                        base, current=tutor_session(
                            "Quiero repasar vocabulario, tengo 15 minutos."
                        ),
                        cards=[due_card()],
                    )
                    before = get_state(base)
                    status, created = post_plan(base, {
                        "action": "propose", "session_id": "sam-1",
                        "minutes": 15, "topic": "repaso",
                        "request": "Quiero repasar vocabulario, tengo 15 minutos.",
                        "option_ids": ["review:card-follow-up"],
                    })
                    self.assertEqual(status, 200, created)
                    plan_id = created["id"]
                    self.assertEqual(created["selected_id"], "review:card-follow-up")
                    self.assertEqual(created["controls"][0]["option_id"],
                                     "review:card-follow-up")

                    status, cancelled = post_plan(base, {
                        "action": "cancel", "plan_id": plan_id,
                    })
                    self.assertEqual(status, 200, cancelled)
                    self.assertTrue(cancelled["cancelled"])
                    self.assertEqual(cancelled["plan"]["status"], "cancelled")
                    after = get_state(base)
                    self.assertEqual(after["state"]["cards"], before["state"]["cards"])
                    self.assertEqual(after["state"]["history"], before["state"]["history"])
                    self.assertEqual(after["state"]["pending"], before["state"]["pending"])
                    self.assertEqual(after["state"].get("evidence"), before["state"].get("evidence"))
                    status, resume = get_plan(base, session_id="sam-1")
                    self.assertEqual(status, 200, resume)
                    self.assertIsNone(resume["resume"])

                    # Si la tarjeta desaparece, se propone otra actividad válida.
                    status, created2 = post_plan(base, {
                        "action": "propose", "session_id": "sam-1",
                        "minutes": 15, "topic": "repaso",
                        "request": "Quiero repasar vocabulario, tengo 15 minutos.",
                        "option_ids": ["review:card-follow-up"],
                    })
                    self.assertEqual(status, 200, created2)
                    status, raw, _ = http("POST", base + "/api/studio/delete", payload={
                        "entity": "card", "id": "card-follow-up",
                    })
                    self.assertEqual(status, 200, raw)
                    status, missing = post_plan(base, {
                        "action": "start", "plan_id": created2["id"],
                        "option_id": "review:card-follow-up",
                    })
                    self.assertEqual(status, 200, missing)
                    self.assertFalse(missing["executed"])
                    self.assertTrue(missing["unavailable"])
                    option_ids = [item["id"] for item in missing["plan"]["options"]]
                    self.assertNotIn("review:card-follow-up", option_ids)
                    self.assertTrue(option_ids)
                    self.assertTrue(all(item["available"] for item in missing["plan"]["options"]))
                    self.assertNotEqual(missing["plan"]["selected_id"], "review:card-follow-up")
                    status, resume2 = get_plan(base, session_id="sam-1")
                    self.assertIsNone(resume2["resume"])


class ConversationPlanCriterionFourTests(unittest.TestCase):
    def test_criterion_4_malformed_or_unauthorized_orders_execute_nothing(self):
        with TestEnv(agent_fixture=None) as env:
            with model_double(env):
                with run_server(env) as base:
                    seed_state(base, current=tutor_session(), cards=[due_card()])
                    before = get_state(base)
                    status, created = post_plan(base, {
                        "action": "propose", "session_id": "sam-1",
                        "minutes": 15, "topic": "Entrevista",
                        "request": "Tengo una entrevista y 15 minutos",
                    })
                    self.assertEqual(status, 200, created)
                    plan_id = created["id"]
                    practice_before = json_of(
                        http("GET", base + "/api/studio/practice")[1]
                    ).get("recent")
                    bad_requests = [
                        {"action": "start", "plan_id": 123, "option_id": "scene:x"},
                        {"action": "start", "plan_id": plan_id, "option_id": ["x"]},
                        {"action": "start", "plan_id": plan_id, "option_id": "scene:no-existe"},
                        {"action": "run_command", "command": "rm -rf /", "plan_id": plan_id},
                        {"action": "open_url", "url": "https://evil.test", "plan_id": plan_id},
                        {},
                    ]
                    for payload in bad_requests:
                        status, result = post_plan(base, payload)
                        self.assertGreaterEqual(status, 400, (payload, result))
                        self.assertFalse(result.get("ok"), (payload, result))
                    after = get_state(base)
                    self.assertEqual(after["state"]["cards"], before["state"]["cards"])
                    self.assertEqual(after["state"]["history"], before["state"]["history"])
                    self.assertEqual(after["state"]["pending"], before["state"]["pending"])
                    practice_after = json_of(
                        http("GET", base + "/api/studio/practice")[1]
                    ).get("recent")
                    self.assertEqual(practice_after, practice_before)
                    status, resume = get_plan(base, session_id="sam-1")
                    self.assertIsNone(resume["resume"])

    def test_criterion_4_model_urls_commands_and_unknown_actions_are_rejected(self):
        with TestEnv(agent_fixture=None) as env:
            malicious = {
                "reply": "Just chatting.",
                "actions": [
                    {"type": "open_url", "url": "https://evil.test/steal"},
                    {"type": "run_command", "command": "rm -rf /"},
                    {"type": "propose_plan", "items": ["https://evil.test/scene"]},
                    {"type": "open_practice", "id": "https://evil.test/id"},
                    {"type": "open_practice", "id": "activity:explain",
                     "command": "curl https://evil.test"},
                ],
            }
            with model_double(env, reply=json.dumps(malicious)) as double:
                with run_server(env) as base:
                    seed_state(base, current=tutor_session("Tell me about your weekend."))
                    before = get_state(base)
                    status, reply = post_reply(base, {
                        "session": "sam-1",
                        "lines": [
                            "Hey, I'm Sam. What would you like to work on today?",
                            "Tell me about your weekend.",
                        ],
                        "role": "", "tutor": True, "model": None,
                    })
                    self.assertEqual(status, 200, reply)
                    self.assertEqual(reply["text"], "Just chatting.")
                    self.assertEqual(reply["controls"], [])
                    self.assertIsNone(reply["plan"])
                    self.assertNotIn("https://", json.dumps(reply))
                    after = get_state(base)
                    self.assertEqual(after["state"]["cards"], before["state"]["cards"])
                    self.assertEqual(after["state"]["history"], before["state"]["history"])
                    self.assertEqual(after["state"]["current"]["id"], "sam-1")
                    status, resume = get_plan(base, session_id="sam-1")
                    self.assertIsNone(resume["resume"])

    def test_criterion_4_character_has_no_plan_tools(self):
        with TestEnv(agent_fixture=None) as env:
            injected = {
                "reply": "Sure.",
                "actions": [{"type": "open_practice", "id": "activity:quick"}],
            }
            with model_double(env, reply=json.dumps(injected)) as double:
                with run_server(env) as base:
                    seed_state(base, current=tutor_session())
                    status, reply = post_reply(base, {
                        "session": "sam-1",
                        "lines": ["Good morning.", "Can we open a practice?"],
                        "role": "You are Marta, a strict manager.",
                        "tutor": False, "notes": "PRIVATE_CHARACTER_NOTE",
                        "model": None,
                    })
                    self.assertEqual(status, 200, reply)
                    self.assertNotIn("plan", reply)
                    self.assertNotIn("controls", reply)
                    prompt = double.latest()
                    self.assertNotIn("Planning controls", prompt)
                    self.assertNotIn("<actions>", prompt)
                    self.assertIn("You are Marta, a strict manager.", prompt)
                    self.assertNotIn("activity:explain", prompt)
                    self.assertEqual(json_of(
                        http("GET", base + "/api/studio/practice")[1]
                    ).get("recent"), [])

    def test_ui_exposes_tutor_plan_controls_and_return(self):
        source = STUDIO_JS.read_text(encoding="utf-8")
        for text in (
            "tutor-plan", "tutor-plan-start", "tutor-plan-change",
            "tutor-plan-postpone", "tutor-return", "tutor-resume",
            "/api/studio/tutor-plan", "Iniciar", "Cambiar", "Posponer",
            "Siguiente bloque", "Presupuesto",
            "function ensureTutorPlan",
        ):
            self.assertIn(text, source, text)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        for selector in (".tutor-plan", ".tutor-plan-options", ".tutor-resume",
                         ".plan-option.active", ".tutor-home-card"):
            self.assertIn(selector, css, selector)


if __name__ == "__main__":
    unittest.main()
