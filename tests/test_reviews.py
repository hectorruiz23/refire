"""Conexión directa y entrega de revisiones sin usar red ni modelos."""
import io
import json
import threading
import unittest
import uuid
from unittest.mock import patch

import support
from lib import coach, go, reviews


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
