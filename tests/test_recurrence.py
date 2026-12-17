"""RF-25: errores recurrentes por patrón estable, ventanas y citas fechadas."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import support
from support import TestEnv, http, json_of, run_server

from lib import coach, observations, recurrence

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

DAY = 86_400_000
BASE = 1_700_000_000_000


def item(turn, quote, category="error", pattern="prepositions", **extra):
    data = {
        "turn": turn,
        "turn_id": turn,
        "quote": quote,
        "said": quote,
        "category": category,
        "type": category,
        "kind": category,
        "pattern": pattern,
        "why": "Corrección de prueba.",
        "explanation": "Corrección de prueba.",
        "better": "Natural: " + quote,
        "alternative": "Natural: " + quote,
    }
    data.update(extra)
    return data


def review(review_id, session_id, dialogue, items, created_at=BASE, **extra):
    data = {
        "id": review_id,
        "session_id": session_id,
        "status": "done",
        "title": "Revisión " + review_id,
        "kind": "Trabajo",
        "goal": "Practicar una reunión",
        "model": "deepseek-v4.1-flash",
        "turns_count": len(dialogue) // 2,
        "aids": 0,
        "strength": "Bien",
        "focus": "Preposiciones",
        "next": "Practica since y for.",
        "items": items,
        "dialogue": dialogue,
        "created_at": created_at,
        "updated_at": created_at,
    }
    data.update(extra)
    return data


def session(session_id, lines, created_at=BASE, title=None):
    turns = [
        {
            "author": "user" if index % 2 else "assistant",
            "content": line,
            "created_at": created_at + index * 1000,
        }
        for index, line in enumerate(lines)
    ]
    return {
        "id": session_id,
        "title": title or ("Sesión " + session_id),
        "kind": "Trabajo",
        "goal": "Practicar una reunión",
        "role": "",
        "tutor": False,
        "target": "",
        "hint": "",
        "draft": "",
        "aids": 0,
        "status": "closed",
        "created_at": created_at,
        "updated_at": created_at + len(lines) * 1000,
        "turns": turns,
    }


def example_state():
    lines_a = [
        "Let's plan the trip.",
        "I have lived here since Monday.",
        "How long was the trip?",
        "We worked there since two years.",
    ]
    lines_b = [
        "Any news from the team?",
        "I am waiting since last week.",
    ]
    dialogue_a, dialogue_b = lines_a, lines_b
    return {
        "sessions": [
            session("s1", lines_a, created_at=BASE, title="Primera conversación"),
            session("s2", lines_b, created_at=BASE + DAY, title="Segunda conversación"),
        ],
        "history": [
            review("r1", "s1", dialogue_a, [
                item(1, "since Monday"),
                item(3, "since two years"),
            ], created_at=BASE + 10_000),
            review("r2", "s2", dialogue_b, [
                item(1, "since last week"),
            ], created_at=BASE + DAY + 10_000),
        ],
    }


def seed(base, state):
    status, raw, _ = http("POST", base + "/api/studio/state", payload={"state": state})
    assert status == 200, raw
    return json_of(raw)


def get_state(base):
    status, raw, _ = http("GET", base + "/api/studio/state")
    assert status == 200, raw
    return json_of(raw)


class RecurrenceUnitTests(unittest.TestCase):
    def test_unknown_patterns_keep_identity_and_known_aliases_normalize(self):
        known = recurrence.classify_pattern("Prepositions")
        self.assertEqual(known["key"], "prepositions")
        self.assertEqual(known["family"], "grammar")
        self.assertTrue(known["known"])
        unknown_a = recurrence.classify_pattern("since/for")
        unknown_b = recurrence.classify_pattern("since-for")
        self.assertEqual(unknown_a["family"], "other")
        self.assertNotEqual(unknown_a["key"], unknown_b["key"])
        self.assertEqual(unknown_a["pattern"], "since/for")
        self.assertFalse(unknown_a["known"])
        empty = recurrence.classify_pattern("")
        self.assertEqual(empty["key"], "unspecified")
        self.assertEqual(empty["family"], "other")

    def test_coach_keeps_pattern_and_does_not_fall_back_for_unknown(self):
        lines = ["How are you?", "I wait since Monday."]
        raw = {
            "version": 2,
            "strength": "Bien",
            "focus": "Preposiciones",
            "next": "Try again.",
            "items": [
                {"turn": 1, "quote": "since Monday", "category": "error",
                 "pattern": "since/for", "why": "Usa for.", "better": "for Monday"},
                {"turn": 1, "quote": "I wait", "category": "error",
                 "pattern": "Prepositions", "why": "Tiempo.", "better": "I am waiting"},
            ],
        }
        with patch.object(coach, "generate", return_value=json.dumps(raw)):
            result = coach.handle("review", {"lines": lines})
        self.assertEqual(result["items"][0]["pattern"], "since/for")
        self.assertEqual(result["items"][1]["pattern"], "prepositions")
        self.assertIn('"pattern"', coach.REVIEW)


class RecurrenceApiTests(unittest.TestCase):
    def test_criterion_1_example_gives_three_occurrences_two_sessions_and_reprocess_keeps_them(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, example_state())
                payload = get_state(base)
                doc = payload["recurring"]
                errors = [group for group in doc["errors"]
                          if group["key"] == "prepositions"]
                self.assertEqual(len(errors), 1)
                group = errors[0]
                self.assertEqual(group["occurrences"], 3)
                self.assertEqual(group["sessions"], 2)
                self.assertEqual(group["days"], 2)
                self.assertTrue(group["is_recurring"])
                self.assertEqual(group["family"], "grammar")
                self.assertEqual(len(group["items"]), 3)
                self.assertEqual(len(group["examples"]), 3)
                self.assertEqual(len(group["by_session"]), 2)
                evidence_ids = {row["evidence_id"] for row in group["items"]}
                self.assertEqual(len(evidence_ids), 3)
                for occurrence in group["items"]:
                    self.assertEqual(len(occurrence["evidence_id"]), 32)
                    self.assertEqual(len(occurrence["observation_id"]), 32)
                    self.assertIn(occurrence["session_id"], ("s1", "s2"))
                    self.assertIn(occurrence["turn"], (1, 3))
                    self.assertTrue(occurrence["date"])
                    self.assertTrue(occurrence["quote"])
                    self.assertTrue(occurrence["better"])
                    self.assertEqual(occurrence["category"], "error")
                # El endpoint de evidencias y la consulta dedicada coinciden.
                status, raw, _ = http("GET", base + "/api/studio/evidence")
                self.assertEqual(status, 200, raw)
                doc_evidence = json_of(raw)["recurring"]
                self.assertEqual(doc_evidence["errors"][0]["occurrences"], 3)
                self.assertEqual(doc_evidence["errors"][0]["sessions"], 2)

                # Reprocesar/reintentar el informe no duplica apariciones.
                state = example_state()
                seed(base, state)
                again = get_state(base)["recurring"]["errors"][0]
                self.assertEqual((again["occurrences"], again["sessions"]), (3, 2))
                # Un reintento con otro id de revisión para la misma sesión y cita
                # tampoco vuelve a contar la misma evidencia.
                duplicate = example_state()
                s1_lines = [turn["content"] for turn in duplicate["sessions"][0]["turns"]]
                duplicate["history"].append(review(
                    "r1-retry", "s1", s1_lines, [
                        item(1, "since Monday"),
                        item(3, "since two years"),
                    ], created_at=BASE + 20_000,
                ))
                seed(base, duplicate)
                retried_doc = get_state(base)["recurring"]
                retried = retried_doc["errors"][0]
                self.assertEqual((retried["occurrences"], retried["sessions"]), (3, 2))
                self.assertGreaterEqual(retried_doc["duplicates_ignored"], 2)

    def test_criterion_2_discard_only_example_of_second_session_recalculates(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                first = seed(base, example_state())
                second_review = next(
                    row for row in first["state"]["history"]
                    if row["id"] == "r2"
                )
                observation = second_review["observations"][0]
                status, raw, _ = http(
                    "POST", base + "/api/studio/observation",
                    payload={"id": observation["id"], "action": "discard"},
                )
                self.assertEqual(status, 200, raw)
                doc = get_state(base)["recurring"]
                group = next(group for group in doc["errors"]
                             if group["key"] == "prepositions")
                self.assertEqual(group["occurrences"], 2)
                self.assertEqual(group["sessions"], 1)
                self.assertEqual(group["days"], 1)
                self.assertEqual(group["by_session"][0]["session_id"], "s1")
                self.assertNotIn(observation["id"], group["evidence_ids"])
                self.assertEqual(doc["excluded"]["discarded"], 1)
                # Deshacer vuelve a sumar la aparición descartada.
                status, raw, _ = http(
                    "POST", base + "/api/studio/observation",
                    payload={"id": observation["id"], "action": "undo"},
                )
                self.assertEqual(status, 200, raw)
                restored = next(group for group in get_state(base)["recurring"]["errors"]
                                if group["key"] == "prepositions")
                self.assertEqual((restored["occurrences"], restored["sessions"]), (3, 2))

    def test_criterion_3_suggestions_doubtful_citations_and_unknown_patterns_stay_out_of_errors(self):
        lines = [
            "Tell me about the trip.",
            "I am waiting since Monday.",
            "And the hotel?",
            "We stayed there during two weeks.",
        ]
        ambiguous_lines = [
            "Repeat that.",
            "I go there often.",
            "Another question.",
            "I go there often.",
        ]
        state = {
            "sessions": [
                session("s-unknown", [
                    "What happened?",
                    "I look forward to see you.",
                ], created_at=BASE, title="Patrón desconocido"),
                session("s-other", [
                    "Any question?",
                    "I explain it to him.",
                ], created_at=BASE + DAY, title="Otro desconocido"),
                session("s-amb", ambiguous_lines, created_at=BASE + 2 * DAY),
                session("s-mixed", lines, created_at=BASE + 3 * DAY),
            ],
            "history": [
                review("r-unknown-a", "s-unknown", [
                    "What happened?",
                    "I look forward to see you.",
                ], [
                    item(1, "look forward to see", pattern="phrasal verbs"),
                ], created_at=BASE + 10_000),
                review("r-unknown-b", "s-other", [
                    "Any question?",
                    "I explain it to him.",
                ], [
                    item(1, "explain it to him", pattern="phrasal verbs!"),
                ], created_at=BASE + DAY + 10_000),
                review("r-amb", "s-amb", ambiguous_lines, [
                    {"said": "I go there often.", "better": "I usually go there.",
                     "why": "Frecuencia.", "pattern": "word-choice"},
                ], created_at=BASE + 2 * DAY + 10_000),
                review("r-mixed", "s-mixed", lines, [
                    item(1, "since Monday", pattern="prepositions"),
                    item(3, "during two weeks", category="optional",
                         pattern="prepositions", better="for two weeks"),
                    item(1, "I am waiting", category="transcription",
                         pattern="verb-form", better="I am waiting"),
                    item(1, "since Monday", pattern="prepositions", decision="discarded"),
                    item(0, "Tell me about the trip.", pattern="prepositions"),
                ], created_at=BASE + 3 * DAY + 10_000),
            ],
        }
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                payload = seed(base, state)
                doc = payload["recurring"]
                errors = {group["key"]: group for group in doc["errors"]}
                # Los dos patrones desconocidos semejantes no se fusionan.
                self.assertIn("unknown:phrasal verbs", errors)
                self.assertIn("unknown:phrasal verbs!", errors)
                self.assertEqual(errors["unknown:phrasal verbs"]["occurrences"], 1)
                self.assertEqual(errors["unknown:phrasal verbs!"]["occurrences"], 1)
                self.assertEqual(errors["unknown:phrasal verbs"]["family"], "other")
                self.assertNotEqual(
                    errors["unknown:phrasal verbs"]["occurrences"],
                    errors["unknown:phrasal verbs!"]["occurrences"] + 1,
                )
                # prepositions solo cuenta el error confirmado y con cita válida.
                self.assertEqual(errors["prepositions"]["occurrences"], 1)
                self.assertEqual(
                    errors["prepositions"]["evidence_ids"],
                    [observations.observation_id("r-mixed", 0)],
                )
                # La alternativa estilística se mantiene aparte.
                suggestion = next(group for group in doc["suggestions"]
                                  if group["key"] == "prepositions")
                self.assertEqual(suggestion["occurrences"], 1)
                self.assertEqual(suggestion["items"][0]["category"], "optional")
                self.assertEqual(suggestion["items"][0]["quote"], "during two weeks")
                self.assertNotIn(
                    suggestion["evidence_ids"][0],
                    errors["prepositions"]["evidence_ids"],
                )
                # Citas dudosas, descartes, transcripciones e inválidas fuera.
                self.assertEqual(doc["excluded"]["ambiguous"], 1)
                self.assertEqual(doc["excluded"]["transcription"], 1)
                self.assertEqual(doc["excluded"]["discarded"], 1)
                self.assertGreaterEqual(doc["excluded"]["invalid"], 1)
                error_ids = {
                    evidence_id for group in doc["errors"]
                    for evidence_id in group["evidence_ids"]
                }
                ambiguous_id = observations.observation_id("r-amb", 0)
                transcription_id = observations.observation_id("r-mixed", 2)
                self.assertNotIn(ambiguous_id, error_ids)
                self.assertNotIn(transcription_id, error_ids)

    def test_criterion_4_filters_citations_dates_and_frontend_roundtrip(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, example_state())
                status, raw, _ = http(
                    "GET", base + "/api/studio/recurring?family=grammar&pattern=prepositions")
                self.assertEqual(status, 200, raw)
                doc = json_of(raw)
                self.assertEqual(doc["recurring"]["errors"][0]["key"], "prepositions")
                self.assertEqual(doc["recurring"]["errors"][0]["occurrences"], 3)
                status, raw, _ = http(
                    "GET", base + "/api/studio/recurring?family=discourse")
                self.assertEqual(status, 200, raw)
                self.assertEqual(json_of(raw)["errors"], [])
                status, raw, _ = http(
                    "GET", base + "/api/studio/recurring?window=0")
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "invalid_query")
                status, raw, _ = http(
                    "GET", base + "/api/studio/recurring?family=inventada")
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "invalid_query")
                occurrence = doc["recurring"]["errors"][0]["items"][0]
                self.assertEqual(occurrence["evidence_id"], occurrence["observation_id"])
                self.assertEqual(occurrence["turn"], 1)
                self.assertEqual(occurrence["session_id"], "s2")
                self.assertTrue(occurrence["date"])
                status, raw, _ = http(
                    "GET", base + "/api/studio/state")
                first = json_of(raw)["recurring"]["errors"][0]
                self.assertEqual(first["evidence_ids"][0], occurrence["evidence_id"])

        source = STUDIO_JS.read_text(encoding="utf-8")
        self.assertIn("Dificultades recurrentes", source)
        self.assertIn("recurringSummary()", source)
        self.assertIn("recurringTurnHref", source)
        self.assertIn("query.set('back'", source)
        self.assertIn("params.get('back')", source)
        self.assertIn("Volver al mismo filtro", source)
        self.assertIn("Se mantienen aparte", source)
        self.assertIn("Falta evidencia", source)
        self.assertIn("Abrir patrón y citas", source)
        self.assertIn("recurring: payload.recurring", source)
        self.assertIn("if (payload.recurring && typeof payload.recurring === 'object')", source)
        progress_start = source.index("function progress()")
        progress_end = source.index("function settings()")
        self.assertIn("recurring-back", source[progress_start:progress_end])
        library_start = source.index("function library()")
        self.assertIn("recurringSummary()", source[library_start:])
        css = STUDIO_CSS.read_text(encoding="utf-8")
        self.assertIn(".recurring-summary", css)
        self.assertIn(".recurring-citations", css)
        self.assertIn(".badge-recurring", css)
        self.assertIn(".badge-fading", css)

    def test_windows_compare_equal_samples_and_flag_insufficient_evidence(self):
        # Dos sesiones totales: ventana equivalente de 1 + 1, muestra insuficiente.
        short = recurrence.build(
            example_state()["history"], example_state()["sessions"]
        )
        self.assertTrue(short["insufficient_evidence"])
        self.assertEqual(short["sample_size"], {
            "recent": 1, "previous": 1, "min": 2, "unit": "sessions",
        })
        self.assertIn("Falta evidencia", short["message"])
        group = next(group for group in short["errors"]
                     if group["key"] == "prepositions")
        self.assertEqual(group["status"], "insufficient_evidence")
        self.assertTrue(group["insufficient_evidence"])
        self.assertTrue(group["is_recurring"])

        # Cuatro sesiones: dos por ventana; un patrón desaparece y otro se repite.
        sessions = []
        history = []
        for index in range(4):
            sid = "s%d" % (index + 1)
            created = BASE + index * DAY
            lines = ["Question?", "I have an article problem." if index < 2
                     else "I have a conditional problem."]
            sessions.append(session(sid, lines, created_at=created))
            items = ([item(1, "an article", pattern="articles")] if index < 2
                     else [item(1, "a conditional", pattern="conditionals")])
            history.append(review("r%d" % (index + 1), sid, lines, items,
                                  created_at=created + 5000))
        doc = recurrence.build(history, sessions)
        self.assertFalse(doc["insufficient_evidence"])
        self.assertEqual(doc["sample_size"], {
            "recent": 2, "previous": 2, "min": 2, "unit": "sessions",
        })
        groups = {group["key"]: group for group in doc["errors"]}
        self.assertEqual(groups["articles"]["status"], "fading")
        self.assertEqual(groups["articles"]["previous_occurrences"], 2)
        self.assertEqual(groups["articles"]["recent_occurrences"], 0)
        self.assertEqual(groups["articles"]["sessions"], 2)
        self.assertEqual(groups["conditionals"]["status"], "new")
        self.assertEqual(groups["conditionals"]["recent_occurrences"], 2)
        self.assertEqual(groups["conditionals"]["previous_occurrences"], 0)
        self.assertEqual(groups["articles"]["family"], "grammar")


if __name__ == "__main__":
    unittest.main()
