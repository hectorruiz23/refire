"""RF-28: proponer una actividad en Hoy sin perder la sesión ni el borrador.

Los criterios de interfaz se fijan sobre el contrato de ``static/studio.js`` y
las pruebas de servidor usan el planificador real con datos ficticios, sin red.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import support
from support import TestEnv, http, json_of, run_server

from lib import planner, store, studio

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

BASE = 1_700_000_000_000
DAY = 86_400_000
NOW = BASE + 10 * DAY


def card(card_id, phrase, due, cue="Pista"):
    return {
        "id": card_id, "phrase": phrase, "cue": cue, "level": 0, "uses": 0,
        "due": due, "created_at": BASE, "updated_at": BASE,
    }


def session(session_id, lines, *, status="closed", title=None, kind="Trabajo",
            target="", draft="", created_at=BASE):
    return {
        "id": session_id,
        "title": title or ("Sesión " + session_id),
        "kind": kind,
        "goal": "Practicar una reunión",
        "role": "",
        "tutor": False,
        "target": target,
        "hint": "",
        "draft": draft,
        "aids": 0,
        "status": status,
        "created_at": created_at,
        "updated_at": created_at + len(lines) * 1000,
        "turns": [
            {"author": "assistant" if index % 2 == 0 else "user",
             "content": line, "created_at": created_at + index * 1000}
            for index, line in enumerate(lines)
        ],
    }


def review(review_id, session_id, lines, *, created_at=BASE):
    return {
        "id": review_id,
        "session_id": session_id,
        "status": "done",
        "title": "Revisión " + review_id,
        "kind": "Trabajo",
        "goal": "Practicar una reunión",
        "model": "deepseek-v4.1-flash",
        "turns_count": len(lines) // 2,
        "aids": 0,
        "strength": "Mantuviste el hilo.",
        "focus": "Concretar el siguiente paso.",
        "next": "Pide una fecha.",
        "items": [],
        "dialogue": lines,
        "created_at": created_at,
        "updated_at": created_at,
    }


def seed(base, state):
    status, raw, _ = http("POST", base + "/api/studio/state", payload={"state": state})
    assert status == 200, raw
    return json_of(raw)


def get_next(base, query=""):
    status, raw, _ = http("GET", base + "/api/studio/next" + query)
    assert status == 200, raw
    return json_of(raw)


class HomeAcceptanceTests(unittest.TestCase):
    def test_criterion_1_empty_data_scene_and_due_review_exact_card(self):
        empty = planner.build(now=NOW)
        action = empty["action"]
        self.assertEqual(action["kind"], "scene")
        self.assertIsInstance(action["scene_index"], int)
        self.assertTrue(empty["alternatives"])

        cards = [
            card("c-2", "reach out", NOW - DAY),
            card("c-1", "touch base", NOW - 2 * DAY),
        ]
        due = planner.build(now=NOW, cards=cards)
        self.assertEqual(due["action"]["kind"], "review")
        self.assertEqual(due["action"]["card_id"], "c-1")
        self.assertEqual(due["action"]["phrase"], "touch base")

        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                first = get_next(base, "?now=%d" % NOW)["planner"]
                self.assertEqual(first["action"]["kind"], "scene")
                seed(base, {"cards": cards})
                waited = get_next(base, "?now=%d" % NOW)["planner"]
                self.assertEqual(waited["action"]["kind"], "review")
                self.assertEqual(waited["action"]["card_id"], "c-1")

        source = STUDIO_JS.read_text(encoding="utf-8")
        home_start = source.index("function home()")
        home_end = source.index("function practice()", home_start)
        home = source[home_start:home_end]
        self.assertIn("plannerCard()", home)
        self.assertIn("openSessionCard()", home)
        self.assertNotIn("% 5", home)
        self.assertNotIn("recommended", home)
        self.assertNotIn("banner(catalog", home)
        self.assertNotIn("offset", home)
        card_start = source.index("function plannerCard()")
        card_end = source.index("function plannerFallback()", card_start)
        planner_card = source[card_start:card_end]
        for text in ("Objetivo:", "estimated_minutes", "Motivo:", "evidence_refs",
                     "Referencias de evidencia", "Empezar", "Otra propuesta",
                     "Práctica libre", "next-start", "next-other"):
            self.assertIn(text, planner_card, text)
        start_block = source[source.index("case 'next-start':"):
                             source.index("case 'next-other':")]
        self.assertIn("plan.card_id", start_block)
        self.assertIn("plan.scene_index", start_block)

    def test_criterion_2_other_proposal_cycles_without_recording_or_dates(self):
        cards = [card("c-1", "touch base", NOW - 2 * DAY),
                 card("c-2", "reach out", NOW - DAY)]
        doc = planner.build(now=NOW, cards=cards)
        ids = [doc["action"]["id"]] + [alt["id"] for alt in doc["alternatives"]]
        self.assertGreaterEqual(len(set(ids)), 2)
        self.assertNotEqual(ids[0], ids[1])

        source = STUDIO_JS.read_text(encoding="utf-8")
        other_start = source.index("case 'next-other':")
        other_end = source.index("case 'next-reload':", other_start)
        other = source[other_start:other_end]
        self.assertIn("proposalIndex", other)
        self.assertIn("pool.length > 1", other)
        for forbidden in ("fetch(", "sendState", "grade(", "finish(", "/api/",
                          "deleteEntity", "toCardState"):
            self.assertNotIn(forbidden, other, forbidden)
        pool_start = source.index("function plannerPool()")
        pool_end = source.index("function activeProposal()", pool_start)
        pool = source[pool_start:pool_end]
        self.assertIn("isImplementedAction(action)", pool)
        self.assertIn("implementedKinds", source[source.index("const implementedKinds"):source.index("function plannerActionById")])
        self.assertIn("seen.has(id)", pool)
        self.assertIn("action.kind === 'resume' && db.current", pool)

        # El contrato de la propuesta no modifica el estado al leerlo.
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"cards": cards})
                before = json_of(http("GET", base + "/api/studio/state")[1])["state"]["cards"]
                first = get_next(base, "?now=%d" % NOW)["planner"]
                after = json_of(http("GET", base + "/api/studio/state")[1])["state"]["cards"]
                self.assertEqual(before, after)
                self.assertEqual(first["action"]["evidence_refs"], [])

    def test_criterion_3_review_while_typing_keeps_draft_and_refreshes_home(self):
        lines = ["Good morning.", "I am agree with you.", "Let's decide.", "I will send it."]
        current = session("open-1", ["Good morning.", "I am writing."], status="open",
                          title="Conversación en curso", draft="mi borrador intacto")
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"current": current})
                before = get_next(base, "?now=%d" % NOW)["planner"]
                # La propuesta alternativa cambia cuando llega la revisión.
                before_alt = before["alternatives"][0]["reason"]
                closed = session("s-1", lines, created_at=NOW - 2 * DAY)
                seed(base, {
                    "sessions": [closed],
                    "history": [review("r-1", "s-1", lines, created_at=NOW - DAY)],
                })
                fresh = json_of(http("GET", base + "/api/studio/state")[1])
                self.assertEqual(fresh["state"]["current"]["draft"], "mi borrador intacto")
                after = get_next(base, "?now=%d" % NOW)["planner"]
                self.assertEqual(after["action"]["kind"], "resume")
                after_alt = after["alternatives"][0]["reason"]
                self.assertNotEqual(before_alt, after_alt)

        source = STUDIO_JS.read_text(encoding="utf-8")
        self.assertIn("function editingForm()", source)
        complete_start = source.index("async function completePending(")
        complete_end = source.index("async function failPending(", complete_start)
        complete = source[complete_start:complete_end]
        self.assertIn("!editingForm()", complete)
        self.assertNotIn("db.current =", complete)
        self.assertNotIn("state.current", complete)
        self.assertNotIn("render()", complete.split("updateBadge();")[0])
        # applyReviewSlice refresca la propuesta sin tocar la sesión en curso.
        slice_start = source.index("function applyReviewSlice(")
        slice_end = source.index("async function syncReviewState(", slice_start)
        slice_body = source[slice_start:slice_end]
        self.assertIn("db.planner = payload.planner", slice_body)
        self.assertNotIn("db.current", slice_body)
        hash_start = source.index("window.onhashchange")
        hash_end = source.index("window.onpagehide", hash_start)
        self.assertIn("if (route()==='home') invalidatePlanner()", source[hash_start:hash_end])

    def test_criterion_4_no_daily_limit_after_repeated_practice_and_mobile_css(self):
        sessions = []
        reviews = []
        for index in range(6):
            sid = "s-%d" % index
            lines = ["Question %d." % index, "Answer %d." % index]
            sessions.append(session(sid, lines, created_at=NOW - (6 - index) * DAY))
            reviews.append(review("r-%d" % index, sid, lines,
                                  created_at=NOW - (6 - index) * DAY))
        doc = planner.build(now=NOW, sessions=sessions, history=reviews)
        self.assertIn(doc["action"]["kind"], ("scene", "pattern", "review"))
        self.assertTrue(doc["action"]["reason"])
        self.assertFalse(doc["free_choice"])
        self.assertNotIn("daily_limit", doc)
        self.assertNotIn("limit", doc["action"])

        source = STUDIO_JS.read_text(encoding="utf-8")
        for forbidden in ("límite diario", "limite diario", "daily_limit",
                          "Quedan ", "drills hoy"):
            self.assertNotIn(forbidden, source, forbidden)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        self.assertIn("@media(max-width:720px)", css)
        for selector in (".planner-main", ".open-activity", ".planner-failed",
                         ".planner-warning"):
            self.assertIn(selector, css)

    def test_planner_failure_keeps_state_and_catalog_available(self):
        with TestEnv(agent_fixture=None) as env:
            with store.open_studio() as studio_store:
                with mock.patch.object(planner, "build", side_effect=RuntimeError("sin plan")):
                    payload = studio.state_payload(studio_store)
                    self.assertIn("state", payload)
                    self.assertIn("versions", payload)
                    self.assertFalse(payload["planner"]["ok"])
                    self.assertEqual(payload["planner"]["error"], "planner_unavailable")
                    with self.assertRaises(studio.PlannerUnavailable):
                        studio.next_payload(studio_store)
        source = STUDIO_JS.read_text(encoding="utf-8")
        fallback_start = source.index("function plannerFallback()")
        fallback_end = source.index("function plannerWarning()", fallback_start)
        fallback = source[fallback_start:fallback_end]
        self.assertIn("#practice", fallback)
        self.assertIn("Práctica libre", fallback)
        self.assertIn("catálogo sigue disponible", fallback)
        self.assertIn("button('Empezar', 'start'", fallback)


if __name__ == "__main__":
    unittest.main()
