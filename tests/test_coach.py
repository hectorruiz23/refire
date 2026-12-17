"""Contrato del profesor y del personaje sin red ni modelos."""
import json
import unittest
from unittest.mock import Mock, patch

import support
from lib import coach


class CoachTests(unittest.TestCase):
    def test_scenes(self):
        scenes = json.loads((support.APP / "static" / "scenes.json").read_text())
        self.assertEqual(len({s["title"] for s in scenes}), 24)
        self.assertEqual(len({s["kind"] for s in scenes}), 8)
        for scene in scenes:
            for key in ("kind", "role", "goal", "opener", "hint", "title"):
                self.assertTrue(coach.field(scene, key))

    @patch.object(coach, "generate", return_value="That's tight.")
    def test_role_and_opening(self, generate):
        lines = ["Ready?", "Not yet.", "Why?", "We need time."]
        coach.handle("reply", dict(lines=lines, role="You are Sarah.",
                                   notes="private", goal="private", hint="private"))
        messages = generate.call_args.args[0]
        self.assertNotIn("private", str(messages))
        self.assertIn("You are Sarah.", messages[0]["content"])
        self.assertEqual([m["role"] for m in messages],
                         ["system", "assistant", "user", "assistant", "user"])
        self.assertEqual([m["content"] for m in messages[1:]], lines)

    @patch.object(coach, "generate", return_value="Hi!")
    def test_tutor_memory(self, generate):
        coach.handle("reply", dict(lines=["Hello", "Hi"], tutor=True,
                                   notes="pacing", role="manager"))
        prompt = generate.call_args.args[0][0]["content"]
        self.assertIn("pacing", prompt)
        self.assertNotIn("manager", prompt)

    @patch.object(coach, "generate", return_value="Interesting.")
    def test_conversation_pacing(self, generate):
        for tutor in (False, True):
            for count, cue in ((1, "specific example"), (4, "realistic constraint"),
                               (6, "trade-off"), (9, "next step"), (15, "natural ending")):
                coach.handle("reply", dict(lines=["Hello", "Hi"] * count, role="Alex",
                                           tutor=tutor, notes="Practice"))
                messages = generate.call_args.args[0]
                self.assertIn(cue, messages[0]["content"])
                self.assertEqual("Do not wrap up yet" in messages[0]["content"], count < 8)
                self.assertEqual("realistic pushback" in messages[0]["content"], 2 <= count <= 7)
                self.assertEqual(len(messages), 1 + min(count * 2, 24))

    def test_short_practice(self):
        for kind in ("Rápidas", "Repaso"):
            self.assertIn("mini-exercise", coach.pacing(kind, 4))

    def test_evidence(self):
        card = dict(said="I wait", better="I'll wait", phrase="I'll", why="futuro", cue="Later?")
        report = dict(strength="bien", focus="futuro", next="Try again",
                      items=[dict(card, said="Ready?"), card])
        with patch.object(coach, "generate", return_value=json.dumps(report)):
            result = coach.handle("review", {"lines": ["Ready?", "I wait", "OK"]})
        self.assertEqual(result["items"], [card])

    def test_rejects_bad_dialogue(self):
        with self.assertRaises(coach.Problem) as error:
            coach.handle("reply", {"lines": ["Hi"]})
        self.assertEqual(error.exception.code, "missing_reply")

    @patch.object(coach, "generate", return_value="Not JSON")
    def test_bad_review(self, _generate):
        with self.assertRaises(coach.Problem) as error:
            coach.handle("review", {"lines": ["Hi", "Hello"]})
        self.assertEqual(error.exception.code, "coach_format")

    def test_audio(self):
        stt, tts = Mock(), Mock()
        stt.transcribe.return_value = " Hello "
        tts.speak.return_value = b"abc"
        with patch.object(coach, "providers", return_value=(stt, None, tts)):
            self.assertEqual(coach.audio(raw=b"audio"), {"text": "Hello"})
            self.assertEqual(coach.handle("voice", {"text": "Hi"}), {"wav": "YWJj"})
            stt.transcribe.return_value = ""
            with self.assertRaises(coach.Problem) as error:
                coach.audio(raw=b"audio")
            self.assertEqual(error.exception.code, "silent")

    @patch.object(coach.go, "key", return_value="")
    @patch.object(coach.agent, "agent_mode", return_value="cmd")
    @patch.object(coach.agent, "call_agent", return_value="Hi")
    def test_command_fallback(self, agent, *_):
        self.assertEqual(coach.generate([{"role": "user", "content": "Hello"}]), "Hi")
        self.assertIn("Hello", agent.call_args.args[0])
