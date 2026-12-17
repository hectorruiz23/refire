"""Conexión directa y entrega de revisiones sin usar red ni modelos."""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

import support
from lib import coach, go, reviews, store, studio


class DirectTests(unittest.TestCase):
    @patch.object(go, "key", return_value="local-fixture")
    @patch.object(coach.agent, "agent_mode", return_value="cmd")
    @patch.object(coach.agent, "call_agent", side_effect=AssertionError)
    @patch.object(go.urllib.request, "build_opener")
    def test_direct_models(self, opener, *_):
        options = coach.handle("models", {})
        self.assertNotIn("local-fixture", json.dumps(options))
        self.assertEqual(options["provider"], "OpenCode Go")
        for model in options["models"]:
            with self.subTest(model=model):
                muse = model.startswith("muse")
                response = ({"output": [{"type": "message", "content": [
                    {"type": "output_text", "text": "Hi"}]}]} if muse else
                    {"choices": [{"message": {"content": "Hi"}}]})
                send = opener.return_value.open
                send.return_value = io.BytesIO(json.dumps(response).encode())
                reply = coach.handle("reply", {"model": model, "lines": ["Hi", "Hey"], "role": "Alex"})
                req = send.call_args.args[0]
                self.assertRegex(req.get_header("X-opencode-session") or "", r"^[a-f0-9]{32}$")
                self.assertEqual(req.full_url, go.BASE + ("/responses" if muse else "/chat/completions"))
                self.assertEqual(req.get_header("Authorization"), "Bearer local-fixture")
                self.assertEqual(json.loads(req.data)["model"], model)
                self.assertEqual(reply["model"], model)
                self.assertEqual(reply["text"], "Hi")
                self.assertGreaterEqual(reply["ms"], 0)

    @patch.object(coach, "generate", return_value='{"strength":"bien","focus":"tiempo","next":"try","items":[]}')
    def test_reviews_always_use_deepseek(self, generate):
        for model in (None, "glm-5.3-flash", "muse-ember-1.1"):
            with self.subTest(model=model):
                payload = {"id": uuid.uuid4().hex, "lines": ["Hello", "Hi"], "model": model}
                events = list(reviews.events(reviews.submit(payload)))
                result = json.loads(events[-1][6:])["result"]
                self.assertEqual(generate.call_args.args[1], "deepseek-v4.1-flash")
                self.assertEqual(result["model"], "deepseek-v4.1-flash")
                self.assertEqual(result["model"], coach.handle("models", {})["review_model"])

    @patch.object(go, "key", return_value="fixture")
    @patch.object(coach.agent, "agent_mode", return_value="cmd")
    @patch.object(go.urllib.request, "build_opener")
    def test_session_header_across_turns_and_review(self, opener, *_):
        send = opener.return_value.open
        for session in (uuid.uuid4().hex, uuid.uuid4().hex):
            for action in ("reply", "help", "review"):
                content = '{"strength":"bien","focus":"time","next":"try","items":[]}'
                send.return_value = io.BytesIO(json.dumps(
                    {"choices": [{"message": {"content": content}}]}).encode())
                coach.handle(action, dict(session=session, lines=["Hi", "Hello"],
                                          role="Alex", question="Help"))
                self.assertEqual(send.call_args.args[0].get_header("X-opencode-session"), session)

    def test_invalid_model(self):
        with self.assertRaisesRegex(go.Problem, "Selecciona"):
            coach.handle("reply", {"model": "other"})

    @patch.object(go, "key", return_value="fake")
    @patch.object(coach.agent, "agent_mode", return_value="cmd")
    @patch.object(go.urllib.request, "build_opener")
    def test_no_silent_fallback(self, opener, *_):
        opener.return_value.open.side_effect = TimeoutError
        with self.assertRaises(go.Problem) as failure:
            coach.generate([], go.DEFAULT)
        self.assertEqual(failure.exception.code, "go_connection")


def read_event(stream):
    return json.loads(next(stream).removeprefix(b"data: "))


class ReviewTests(unittest.TestCase):
    def test_background_and_replay(self):
        started = threading.Event()
        release = threading.Event()

        def slow(action, data):
            started.set()
            release.wait(5)
            return {"focus": "time"}

        data = {"id": uuid.uuid4().hex, "lines": ["Hello", "Hi"]}
        with patch.object(coach, "handle", side_effect=slow) as handler:
            key = reviews.submit(data)
            try:
                self.assertTrue(started.wait(1))
                stream = reviews.events(key)
                self.assertEqual(read_event(stream)["state"], "running")
                self.assertEqual(reviews.submit(data), key)
                with self.assertRaises(go.Problem):
                    reviews.submit(dict(data, goal="other"))
            finally:
                release.set()
            done = read_event(stream)
            self.assertEqual(done, {"state": "done", "result": {"focus": "time"}})
            self.assertEqual(read_event(reviews.events(key)), done)
            handler.assert_called_once()

    def test_failure_and_missing(self):
        key = uuid.uuid4().hex
        self.assertEqual(read_event(reviews.events(key))["state"], "missing")
        with patch.object(coach, "handle", side_effect=go.Problem("go_limit", "limit")):
            reviews.submit({"id": key})
            event = list(reviews.events(key))[-1]
            self.assertEqual(json.loads(event[6:])["error"], "go_limit")


@contextlib.contextmanager
def review_env():
    """REFIRE_DATA temporal y caché en memoria limpia, como tras un reinicio."""
    previous = os.environ.get("REFIRE_DATA")
    with tempfile.TemporaryDirectory(prefix="refire-review-") as tmp:
        os.environ["REFIRE_DATA"] = tmp
        reviews._jobs.clear()
        reviews._running.clear()
        try:
            yield
        finally:
            reviews._jobs.clear()
            reviews._running.clear()
            if previous is None:
                os.environ.pop("REFIRE_DATA", None)
            else:
                os.environ["REFIRE_DATA"] = previous


def final_event(key):
    raw = list(reviews.events(key))[-1]
    return json.loads(raw.removeprefix(b"data: "))


def seed_pending(session_id, review_id, job_id, state="queued", lines=("Hi", "Hello")):
    now = store.now_ms()
    turns = [
        {"author": "assistant" if index % 2 == 0 else "user",
         "content": line, "created_at": now}
        for index, line in enumerate(lines)
    ]
    with store.open_studio() as db:
        db.save_state({
            "sessions": [{
                "id": session_id, "title": "T", "kind": "K", "goal": "G",
                "status": "closed", "created_at": now, "updated_at": now,
                "turns": turns,
            }],
            "pending": [{
                "id": review_id, "session_id": session_id, "status": "pending",
                "goal": "G", "kind": "K", "title": "T",
                "model": "deepseek-v4.1-flash", "turns_count": 1, "aids": 0,
                "created_at": now, "updated_at": now,
                "job": {
                    "id": job_id, "review_id": review_id, "session_id": session_id,
                    "attempt": 1, "kind": "review", "state": state,
                    "model": "deepseek-v4.1-flash",
                    "created_at": now, "updated_at": now,
                },
            }],
        })


def review_result(focus="f"):
    return {"strength": "s", "focus": focus, "next": "n", "items": [],
            "model": "deepseek-v4.1-flash"}


class RecoveryTests(unittest.TestCase):
    def test_criterion_1_identical_submission_calls_once_and_conflict_is_409(self):
        calls = []

        def fake(action, data):
            calls.append(data)
            return review_result()

        with review_env():
            session = uuid.uuid4().hex
            key = uuid.uuid4().hex
            payload = {"id": key, "session": session,
                       "lines": ["Hi", "Hello"], "goal": "G"}
            with patch.object(coach, "handle", side_effect=fake):
                reviews.submit(payload)
                self.assertEqual(final_event(key)["state"], "done")
                self.assertEqual(len(calls), 1)
                # Reenvío idéntico (mismo proceso y tras vaciar la caché): un solo cobro.
                reviews.submit(payload)
                self.assertEqual(final_event(key)["state"], "done")
                reviews._jobs.clear()
                reviews.submit(payload)
                self.assertEqual(final_event(key)["state"], "done")
                self.assertEqual(len(calls), 1)
                # Mismo id con contenido distinto: 409, también sin caché.
                with self.assertRaises(go.Problem) as caught:
                    reviews.submit(dict(payload, goal="otro"))
                self.assertEqual((caught.exception.code, caught.exception.status),
                                 ("review_conflict", 409))
                with self.assertRaises(go.Problem) as caught:
                    reviews.submit(dict(payload, lines=["Hi", "Different"]))
                self.assertEqual((caught.exception.code, caught.exception.status),
                                 ("review_conflict", 409))
            with store.open_studio() as db:
                state = db.load_state()
                self.assertEqual(len(state["history"]), 1)
                self.assertEqual(state["pending"], [])

    def test_criterion_2_three_interruption_paths_on_restart(self):
        # Antes del envío: intención en cola, nunca iniciada; al reiniciar se recupera.
        with review_env():
            session, review_id, job = (uuid.uuid4().hex for _ in range(3))
            seed_pending(session, review_id, job, state="queued")
            calls = []

            def fake(action, data):
                calls.append(data)
                return review_result()

            with patch.object(coach, "handle", side_effect=fake):
                reviews.recover()
                event = final_event(job)
            self.assertEqual(event["state"], "done")
            self.assertEqual(len(calls), 1)
            self.assertEqual((calls[0]["session"], calls[0]["lines"],
                              calls[0]["goal"]), (session, ["Hi", "Hello"], "G"))

        # Durante la llamada: el proveedor pudo procesarlo; se interrumpe sin relanzar.
        with review_env():
            session, review_id, job = (uuid.uuid4().hex for _ in range(3))
            seed_pending(session, review_id, job, state="running")
            calls = []
            with patch.object(coach, "handle",
                              side_effect=lambda action, data: calls.append(data) or review_result()):
                reviews.recover()
                event = final_event(job)
                self.assertEqual(event["state"], "failed")
                self.assertEqual(event["error"], reviews.INTERRUPTED_CODE)
                self.assertEqual(calls, [])
                # Un reenvío idéntico tampoco repite el cobro.
                reviews.submit({"id": job, "session": session,
                                "lines": ["Hi", "Hello"], "goal": "G"})
                self.assertEqual(final_event(job)["error"], reviews.INTERRUPTED_CODE)
                self.assertEqual(calls, [])
                # Reintento explícito: nuevo intento, misma revisión y mismo id de sesión.
                retry = uuid.uuid4().hex
                reviews.submit({"id": retry, "review_id": review_id, "session": session,
                                "lines": ["Hi", "Hello"], "goal": "G",
                                "attempt": 2, "model": "deepseek-v4.1-flash"})
                self.assertEqual(final_event(retry)["state"], "done")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["session"], session)
            with store.open_studio() as db:
                state = db.load_state()
                self.assertEqual(len(state["history"]), 1)
                self.assertEqual(state["history"][0]["id"], review_id)
                self.assertEqual(state["pending"], [])
                jobs = db.list_jobs(review_id)
                self.assertEqual([(row["attempt"], row["state"], row["model"])
                                  for row in jobs],
                                 [(1, "failed", "deepseek-v4.1-flash"),
                                  (2, "done", "deepseek-v4.1-flash")])

        # Después de persistir el resultado: se recupera por SSE sin volver a llamar.
        with review_env():
            session, key = uuid.uuid4().hex, uuid.uuid4().hex
            payload = {"id": key, "session": session,
                       "lines": ["Hi", "Hello"], "goal": "G"}
            calls = []

            def fake(action, data):
                calls.append(data)
                return review_result("focus guardado")

            with patch.object(coach, "handle", side_effect=fake):
                reviews.submit(payload)
                original = final_event(key)
                self.assertEqual(original["result"]["focus"], "focus guardado")
                reviews._jobs.clear()
                reviews.recover()
                recovered = final_event(key)
                self.assertEqual(recovered, original)
                self.assertEqual(len(calls), 1)
            with store.open_studio() as db:
                state = db.load_state()
                self.assertEqual(len(state["history"]), 1)
                self.assertEqual(state["history"][0]["focus"], "focus guardado")

    def test_criterion_3_slow_review_keeps_new_session_and_draft(self):
        started = threading.Event()
        release = threading.Event()

        def slow(action, data):
            started.set()
            release.wait(5)
            return review_result()

        with review_env():
            session_one, review_id, job = (uuid.uuid4().hex for _ in range(3))
            seed_pending(session_one, review_id, job, state="queued")
            with patch.object(coach, "handle", side_effect=slow):
                reviews.submit({"id": job, "session": session_one,
                                "lines": ["Hi", "Hello"], "goal": "G"})
                try:
                    self.assertTrue(started.wait(2))
                    session_two = uuid.uuid4().hex
                    now = store.now_ms()
                    with store.open_studio() as db:
                        db.save_state({"current": {
                            "id": session_two, "title": "Nueva", "kind": "K",
                            "goal": "G2", "role": "", "tutor": False,
                            "target": "", "hint": "", "draft": "borrador nuevo",
                            "aids": 0, "status": "open",
                            "created_at": now, "updated_at": now,
                            "turns": [{"author": "assistant", "content": "New opener",
                                       "created_at": now}],
                        }})
                finally:
                    release.set()
                self.assertEqual(final_event(job)["state"], "done")
            with store.open_studio() as db:
                state = db.load_state()
                self.assertEqual(state["current"]["id"], session_two)
                self.assertEqual(state["current"]["draft"], "borrador nuevo")
                self.assertEqual(len(state["history"]), 1)
                self.assertEqual(state["history"][0]["id"], review_id)
                self.assertEqual(state["pending"], [])
                self.assertEqual(db.get_session(session_one)["status"], "closed")

    def test_criterion_4_old_review_opens_and_malformed_is_recoverable(self):
        legacy = {"said": "I wait.", "better": "I'll wait.", "why": "Futuro.",
                  "phrase": "I'll", "cue": "Later?"}
        with review_env():
            now = store.now_ms()
            session_id = uuid.uuid4().hex
            review_id = uuid.uuid4().hex
            with store.open_studio() as db:
                db.save_state({
                    "sessions": [{
                        "id": session_id, "title": "Vieja", "kind": "Trabajo",
                        "goal": "Esperar", "status": "closed",
                        "created_at": now, "updated_at": now,
                        "turns": [
                            {"author": "assistant", "content": "Ready?", "created_at": now},
                            {"author": "user", "content": "I wait.", "created_at": now},
                        ],
                    }],
                    "history": [{
                        "id": review_id, "session_id": session_id, "status": "done",
                        "title": "Vieja", "kind": "Trabajo", "goal": "Esperar",
                        "model": "deepseek-v4.1-flash", "turns_count": 1, "aids": 0,
                        "strength": "bien", "focus": "futuro", "next": "Try again",
                        "items": [legacy], "created_at": now, "updated_at": now,
                    }],
                })
            with store.open_studio() as db:
                state = studio.state_payload(db)["state"]
            opened = state["history"][0]
            self.assertEqual(opened["id"], review_id)
            self.assertEqual(opened["items"], [legacy])

            key = uuid.uuid4().hex
            payload = {"id": key, "session": session_id,
                       "lines": ["Ready?", "I wait."], "goal": "Esperar"}
            with patch.object(coach, "generate", return_value="not JSON") as generate:
                reviews.submit(payload)
                failed = final_event(key)
                self.assertEqual(failed["state"], "failed")
                self.assertEqual(failed["error"], "coach_format")
                self.assertEqual(generate.call_count, 1)
            with store.open_studio() as db:
                state = db.load_state()
            self.assertEqual(len(state["pending"]), 1)
            malformed_id = state["pending"][0]["id"]
            retry = uuid.uuid4().hex
            with patch.object(coach, "generate", return_value=json.dumps(
                    {"version": 2, "strength": "bien", "focus": "futuro",
                     "next": "Try again", "items": []})) as generate:
                reviews.submit({"id": retry, "review_id": malformed_id, "session": session_id,
                                "lines": ["Ready?", "I wait."], "goal": "Esperar",
                                "attempt": 2})
                done = final_event(retry)
            self.assertEqual(done["state"], "done")
            self.assertEqual(done["result"]["version"], 2)
            self.assertEqual(generate.call_count, 1)

    def test_criterion_4_http_400_keeps_dialogue_and_retry_creates_one_review(self):
        session, key = uuid.uuid4().hex, uuid.uuid4().hex
        payload = {"id": key, "session": session,
                   "lines": ["Hello", "Hi"], "goal": "Pedir un plazo"}
        error = go.urllib.error.HTTPError(
            "https://opencode.invalid", 400, "Bad Request", {}, io.BytesIO(b"bad"))
        reply = {"choices": [{"message": {"content": (
            '{"strength":"Buen tono","focus":"Plazos","next":"Pide una fecha",'
            '"items":[]}')}}]}
        with review_env(), \
                patch.object(go, "key", return_value="fixture"), \
                patch.object(coach.agent, "agent_mode", return_value="cmd"), \
                patch.object(go.urllib.request, "build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [error, io.BytesIO(json.dumps(reply).encode())]
            reviews.submit(payload)
            failed = final_event(key)
            self.assertEqual(failed["state"], "failed")
            self.assertEqual(failed["error"], "go_rejected")
            with store.open_studio() as db:
                state = db.load_state()
                pending = state["pending"][0]
                self.assertEqual(pending["status"], "failed")
                self.assertEqual(pending["dialogue"], ["Hello", "Hi"])
                self.assertEqual(pending["job"]["attempt"], 1)
                self.assertEqual(pending["job"]["model"], "deepseek-v4.1-flash")
                review_id = pending["id"]

            retry = uuid.uuid4().hex
            reviews.submit({"id": retry, "review_id": review_id, "session": session,
                            "lines": ["Hello", "Hi"], "goal": "Pedir un plazo",
                            "attempt": 2, "model": "deepseek-v4.1-flash"})
            done = final_event(retry)
            self.assertEqual(done["state"], "done")
            self.assertEqual(done["result"]["focus"], "Plazos")
            self.assertEqual(send.call_count, 2)
            request = send.call_args_list[1].args[0]
            self.assertEqual(json.loads(request.data)["model"], "deepseek-v4.1-flash")
            self.assertEqual(request.get_header("X-opencode-session"), session)
            with store.open_studio() as db:
                state = db.load_state()
                self.assertEqual(len(state["history"]), 1)
                self.assertEqual(len(state["pending"]), 0)
                final = state["history"][0]
                self.assertEqual(final["id"], review_id)
                self.assertEqual(final["status"], "done")
                self.assertEqual(final["dialogue"], ["Hello", "Hi"])
                self.assertEqual([(row["attempt"], row["state"], row["model"])
                                  for row in db.list_jobs(review_id)],
                                 [(1, "failed", "deepseek-v4.1-flash"),
                                  (2, "done", "deepseek-v4.1-flash")])
