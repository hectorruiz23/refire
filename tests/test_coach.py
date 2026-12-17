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

    def test_criterion_1_turn_attribution_and_assistant_quote(self):
        lines = ["I can help you.", "I can help you.", "Let us start.", "Okay."]
        item = {"turn": 1, "quote": "I can help you.", "category": "error",
                "why": "Falta el auxiliar.", "better": "I can help you.",
                "phrase": "can help", "cue": "Alguien necesita ayuda."}
        report = {
            "version": 2, "strength": "Bien", "focus": "Auxiliares", "next": "Try again.",
            "items": [
                dict(item, turn=0, quote="I can help you."),
                dict(item, turn=0, quote="Let us start."),
                item,
            ],
        }
        with patch.object(coach, "generate", return_value=json.dumps(report)) as generate:
            result = coach.handle("review", {"lines": lines})
        payload = json.loads(generate.call_args.args[0][1]["content"])
        self.assertEqual([t["author"] for t in payload["turns"]],
                         ["assistant", "user", "assistant", "user"])
        self.assertEqual([t["id"] for t in payload["turns"]], [0, 1, 2, 3])
        self.assertEqual(result["version"], 2)
        self.assertEqual(len(result["items"]), 1)
        card = result["items"][0]
        self.assertEqual((card["turn"], card["quote"], card["said"]),
                         (1, "I can help you.", "I can help you."))

    def test_criterion_2_long_dialogue_keeps_original_turn_numbers(self):
        lines = []
        for index in range(50):
            lines.extend([f"Question {index}?", f"Answer {index}."])
        lines[-1] = "My final answer is ready."
        turn = len(lines) - 1
        item = {"turn": turn, "quote": "final answer is ready", "category": "optional",
                "why": "Más natural.", "better": "My final answer is ready.",
                "phrase": "final answer", "cue": "Dilo en una reunión."}
        report = {
            "version": 2, "strength": "Bien", "focus": "Cierre", "next": "Try again.",
            "items": [
                dict(item, quote="invented words never said"),
                item,
            ],
        }
        with patch.object(coach, "generate", return_value=json.dumps(report)) as generate:
            result = coach.handle("review", {"lines": lines})
        payload = json.loads(generate.call_args.args[0][1]["content"])
        self.assertEqual([t["id"] for t in payload["turns"]], list(range(60, 100)))
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["turn"], turn)
        self.assertEqual(result["items"][0]["quote"], "final answer is ready")

    def test_criterion_3_style_and_transcription_are_not_errors(self):
        lines = ["What do you think?", "I think it works good."]
        items = [
            {"turn": 1, "quote": "works good", "category": "optional",
             "why": "Más natural con adverbio.", "better": "works well",
             "phrase": "works well", "cue": "Valora un resultado."},
            {"turn": 1, "quote": "I think", "category": "transcription",
             "why": "Puede faltar una palabra en la transcripción.", "better": "I think so"},
        ]
        report = {"version": 2, "strength": "Bien", "focus": "Precisión",
                  "next": "Try again.", "items": items}
        with patch.object(coach, "generate", return_value=json.dumps(report)):
            result = coach.handle("review", {"lines": lines})
        self.assertEqual([item["category"] for item in result["items"]],
                         ["optional", "transcription"])
        self.assertEqual([item["category"] for item in result["items"]
                          if item["category"] == "error"], [])
        self.assertNotIn("phrase", result["items"][1])

    def test_old_report_and_malformed_review(self):
        legacy = dict(said="I wait", better="I'll wait", phrase="I'll", why="futuro", cue="Later?")
        old = {"strength": "bien", "focus": "futuro", "next": "Try again", "items": [legacy]}
        with patch.object(coach, "generate", return_value=json.dumps(old)):
            result = coach.handle("review", {"lines": ["Ready?", "I wait"]})
        self.assertEqual(result["items"], [legacy])
        self.assertEqual(result["version"], 2)
        with patch.object(coach, "generate", return_value='{"version":2,"items":[]}') as generate:
            with self.assertRaises(coach.Problem) as error:
                coach.handle("review", {"lines": ["Ready?", "I wait"]})
        self.assertEqual(error.exception.code, "coach_format")
        self.assertEqual(generate.call_count, 1)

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
