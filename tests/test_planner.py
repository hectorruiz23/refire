"""RF-27: priorizar la siguiente práctica de forma determinista."""
from __future__ import annotations

import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import planner
from lib.planner_policy import Policy

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"
PLANNER_PY = Path(support.APP) / "lib" / "planner.py"
POLICY_PY = Path(support.APP) / "lib" / "planner_policy.py"

BASE = 1_700_000_000_000
DAY = 86_400_000
NOW = BASE + 10 * DAY


def card(card_id, phrase, due, cue="Pista", **extra):
    data = {
        "id": card_id,
        "phrase": phrase,
        "cue": cue,
        "level": extra.pop("level", 0),
        "uses": extra.pop("uses", 0),
        "due": due,
        "created_at": extra.pop("created_at", BASE),
        "updated_at": extra.pop("updated_at", BASE),
    }
    data.update(extra)
    return data


def session(session_id, lines, *, created_at=BASE, title=None, kind="Trabajo",
            status="closed", target="", **extra):
    turns = [
        {
            "author": "assistant" if index % 2 == 0 else "user",
            "content": line,
            "created_at": created_at + index * 1000,
        }
        for index, line in enumerate(lines)
    ]
    data = {
        "id": session_id,
        "title": title or ("Sesión " + session_id),
        "kind": kind,
        "goal": "Practicar una reunión",
        "role": "",
        "tutor": False,
        "target": target,
        "hint": "",
        "draft": "",
        "aids": 0,
        "status": status,
        "created_at": created_at,
        "updated_at": created_at + len(lines) * 1000,
        "turns": turns,
    }
    data.update(extra)
    return data


def review(review_id, session_id, lines, items, *, created_at=BASE, **extra):
    data = {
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
        "items": items,
        "dialogue": lines,
        "created_at": created_at,
        "updated_at": created_at,
    }
    data.update(extra)
    return data


def item(turn, quote, *, category="error", pattern="verb-form", decision="open", **extra):
    data = {
        "turn": turn,
        "turn_id": turn,
        "quote": quote,
        "said": quote,
        "category": category,
        "type": category,
        "pattern": pattern,
        "better": "Natural: " + quote,
        "why": "Explicación breve.",
        "decision": decision,
    }
    data.update(extra)
    return data


def seed(base, state):
    status, raw, _ = http("POST", base + "/api/studio/state", payload={"state": state})
    assert status == 200, raw
    return json_of(raw)


def get_next(base, query=""):
    status, raw, _ = http("GET", base + "/api/studio/next" + query)
    assert status == 200, raw
    return json_of(raw)


def record_evidence(base, card_id, *, occurred_at, quote="", status=None, phrase=None):
    payload = {
        "action": "record",
        "card_id": card_id,
        "kind": "spontaneous",
        "occurred_at": occurred_at,
        "origin": "observed",
        "quote": quote or phrase or "Frase de prueba",
        "phrase": phrase or quote or "",
        "task_type": "Trabajo",
        "max_clue": 0,
    }
    if status:
        payload["status"] = status
    code, raw, _ = http("POST", base + "/api/studio/evidence", payload=payload)
    assert code == 200, raw
    return json_of(raw)


def all_refs(doc):
    refs = []
    for action in [doc.get("action"), doc.get("primary")] + list(doc.get("alternatives") or []):
        if isinstance(action, dict):
            refs.extend(action.get("evidence_refs") or [])
    for action in doc.get("candidates") or []:
        if isinstance(action, dict):
            refs.extend(action.get("evidence_refs") or [])
    return refs


class PlannerUnitTests(unittest.TestCase):
    def test_new_user_gets_accessible_scene_and_written_option_without_audio(self):
        fresh = planner.build(now=NOW)
        action = fresh["action"]
        self.assertEqual(action["kind"], "scene")
        self.assertTrue(action["title"])
        self.assertTrue(action["objective"])
        self.assertGreater(action["estimated_minutes"], 0)
        self.assertIn("Primera práctica", action["reason"])
        self.assertEqual(action["evidence_refs"], [])
        self.assertTrue(fresh["alternatives"])
        self.assertFalse(fresh["free_choice"])
        self.assertEqual(fresh["now"], NOW)
        self.assertIn("policy", fresh)

        no_audio = planner.build(now=NOW, audio_available=False)
        written = no_audio["action"]
        self.assertEqual(written["mode"], "written")
        self.assertEqual(written["modes"], ["written"])
        self.assertTrue(written["written_available"])
        self.assertIn("por escrito", written["reason"])
        self.assertFalse(no_audio["audio_available"])

    def test_fixed_clock_two_due_cards_same_order_reason_and_tiebreak(self):
        cards = [
            card("c-z", "reach out", NOW - DAY),
            card("c-a", "touch base", NOW - DAY),
        ]
        first = planner.build(now=NOW, cards=cards, history=[])
        second = planner.build(now=NOW, cards=list(reversed(cards)), history=[])
        self.assertEqual(first, second)
        self.assertEqual(first["action"]["id"], "review:c-a")
        self.assertEqual(first["action"]["reason"], second["action"]["reason"])
        self.assertIn("Repaso vencido", first["action"]["reason"])
        self.assertIn("touch base", first["action"]["reason"])

        # Empate por vencimiento: la tarjeta más vencida va primero.
        earlier = card("c-z", "reach out", NOW - 3 * DAY)
        later = card("c-a", "touch base", NOW - DAY)
        ordered = planner.build(now=NOW, cards=[later, earlier], history=[])
        self.assertEqual(ordered["action"]["id"], "review:c-z")

        # Empate por práctica menos reciente: sin evidencia va antes que con evidencia reciente.
        evidence = [{
            "id": "ev-z", "card_id": "c-z", "phrase": "reach out",
            "kind": "spontaneous", "occurred_at": NOW - 2 * DAY,
            "session_id": "s1", "turn": 1, "task_type": "Trabajo",
            "max_clue": 0, "origin": "observed", "status": "confirmed",
            "quote": "I will reach out.",
        }]
        tie = planner.build(now=NOW, cards=cards, history=[], evidence=evidence)
        self.assertEqual(tie["action"]["id"], "review:c-a")
        self.assertIn("Aún no tiene evidencias confirmadas", tie["action"]["reason"])
        self.assertEqual(tie["action"]["id"], first["action"]["id"])

        # Un id estable decide cuando due y última práctica coinciden.
        same = [card("b", "b phrase", NOW - DAY), card("a", "a phrase", NOW - DAY)]
        self.assertEqual(planner.build(now=NOW, cards=same)["action"]["id"], "review:a")

    def test_priority_order_and_recent_activity_avoidance(self):
        lines = ["Hi.", "I am agree with you."]
        sessions = [
            session("s1", lines, created_at=NOW - 9 * DAY),
            session("s2", lines, created_at=NOW - 3 * DAY),
        ]
        reviews = [
            review("r1", "s1", lines, [item(1, "I am agree")], created_at=NOW - 9 * DAY),
            review("r2", "s2", lines, [item(1, "I am agree")], created_at=NOW - 3 * DAY),
        ]
        cards = [card("c1", "reach out", NOW - DAY)]
        open_session = session(
            "open-1", ["Are we ready?"], created_at=NOW - 1000, status="open",
            title="Conversación abierta",
        )
        with_resume = planner.build(
            now=NOW, history=reviews, sessions=sessions + [open_session], cards=cards,
        )
        self.assertEqual(with_resume["action"]["kind"], "resume")
        self.assertEqual(with_resume["action"]["session_id"], "open-1")
        kinds = [action["kind"] for action in with_resume["alternatives"]]
        # Reanudar se conserva primero; después repaso vencido, patrón y variedad.
        self.assertEqual(kinds[0], "review")
        self.assertIn("pattern", kinds)
        self.assertLess(kinds.index("pattern"), kinds.index("scene"))

        ordered = planner.build(now=NOW, history=reviews, sessions=sessions, cards=cards)
        self.assertEqual(ordered["action"]["kind"], "review")
        self.assertEqual(ordered["action"]["card_id"], "c1")
        self.assertIn("pattern", [a["kind"] for a in ordered["alternatives"]])

        no_cards = planner.build(now=NOW, history=reviews, sessions=sessions)
        self.assertEqual(no_cards["action"]["kind"], "pattern")
        self.assertEqual(no_cards["action"]["pattern_key"], "verb-form")
        self.assertIn("Patrón repetido", no_cards["action"]["reason"])
        self.assertTrue(no_cards["action"]["evidence_refs"])

        # No se recomienda de inmediato una actividad recién completada si hay alternativa.
        recent_scene = session(
            "recent-scene", ["Hello.", "Something."], created_at=NOW - 5 * 60 * 1000,
            title="A Neighbour's Secret", kind="Historias",
        )
        after_scene = planner.build(
            now=NOW, sessions=[recent_scene],
            history=[review("r-scene", "recent-scene",
                            ["Hello.", "Something."], [], created_at=NOW - 4 * 60 * 1000)],
        )
        self.assertNotEqual(after_scene["action"]["id"], "scene:a-neighbour-s-secret")
        recent_candidate = next(
            action for action in after_scene["candidates"]
            if action["id"] == "scene:a-neighbour-s-secret"
        )
        self.assertTrue(recent_candidate["recently_completed"])

        # Una tarjeta recién repasada se pospone si otra está vencida.
        recent_card = planner.build(
            now=NOW,
            cards=[card("c-a", "touch base", NOW - DAY),
                   card("c-z", "reach out", NOW - DAY)],
            evidence=[{
                "id": "ev-recent", "card_id": "c-a", "phrase": "touch base",
                "kind": "recall", "occurred_at": NOW - 60 * 1000,
                "session_id": "s", "turn": None, "task_type": "Repaso",
                "max_clue": 0, "origin": "session_target", "status": "confirmed",
            }],
        )
        self.assertEqual(recent_card["action"]["id"], "review:c-z")

    def test_evidence_refs_exclude_discarded_pending_and_discarded_observations(self):
        lines = ["Hi.", "I am agree with you."]
        reviews = [
            review("r1", "s1", lines, [item(1, "I am agree", decision="discarded")],
                   created_at=NOW - DAY),
        ]
        evidence = [
            {
                "id": "ev-confirmed", "card_id": "c1", "phrase": "reach out",
                "kind": "spontaneous", "occurred_at": NOW - DAY,
                "session_id": "s1", "turn": 1, "task_type": "Trabajo",
                "max_clue": 0, "origin": "observed", "status": "confirmed",
                "quote": "I will reach out.",
            },
            {
                "id": "ev-dismissed", "card_id": "c1", "phrase": "reach out",
                "kind": "recall", "occurred_at": NOW - 2 * DAY,
                "session_id": "s0", "turn": None, "task_type": "Repaso",
                "max_clue": 0, "origin": "declared", "status": "dismissed",
                "quote": "reach out",
            },
            {
                "id": "ev-pending", "card_id": "c1", "phrase": "reach out",
                "kind": "spontaneous", "occurred_at": NOW - 3 * DAY,
                "session_id": "s1", "turn": 1, "task_type": "Trabajo",
                "max_clue": 0, "origin": "interlocutor", "status": "pending",
                "quote": "reach out",
            },
        ]
        doc = planner.build(
            now=NOW, history=reviews,
            cards=[card("c1", "reach out", NOW - DAY)],
            sessions=[session("s1", lines, created_at=NOW - DAY)],
            evidence=evidence,
        )
        ids = {ref["id"] for ref in doc["action"]["evidence_refs"]}
        self.assertEqual(ids, {"ev-confirmed"})
        self.assertNotIn("ev-dismissed", ids)
        self.assertNotIn("ev-pending", ids)

    def test_time_filter_and_free_choice_and_policy_isolation(self):
        scenes_only = planner.build(now=NOW, minutes=10)
        self.assertEqual(scenes_only["action"]["kind"], "scene")
        self.assertEqual(scenes_only["filtered"], [])
        five = planner.build(now=NOW, minutes=5)
        self.assertTrue(five["free_choice"])
        self.assertEqual(five["action"]["kind"], "free")
        self.assertIn("libremente", five["action"]["reason"])
        self.assertTrue(five["filtered"])
        self.assertTrue(all(action["estimated_minutes"] > 5 for action in five["filtered"]))
        self.assertEqual(five["alternatives"], [])

        due = [card("c1", "reach out", NOW - DAY)]
        mixed = planner.build(now=NOW, cards=due, minutes=3)
        self.assertEqual(mixed["action"]["kind"], "review")
        self.assertTrue(all(action["estimated_minutes"] <= 3 for action in [mixed["action"]] + mixed["alternatives"]))
        self.assertTrue(any(action["kind"] == "scene" for action in mixed["filtered"]))
        self.assertNotIn("scene", [action["kind"] for action in mixed["alternatives"]])

        # La política es inyectable: cambiar el orden cambia la propuesta.
        custom = Policy(order=("scene", "review", "pattern", "resume"))
        custom_doc = planner.build(now=NOW, cards=due, policy=custom)
        self.assertEqual(custom_doc["action"]["kind"], "scene")

    def test_planner_does_not_call_model_or_network(self):
        source = PLANNER_PY.read_text(encoding="utf-8") + POLICY_PY.read_text(encoding="utf-8")
        for forbidden in ("call_agent", "from . import agent", "from . import go",
                          "urllib.request", "requests."):
            self.assertNotIn(forbidden, source)


class PlannerApiTests(unittest.TestCase):
    def test_criterion_1_new_user_scene_and_written_without_audio(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                payload = get_next(base, "?now=%d" % NOW)
                self.assertIn("planner", payload)
                self.assertIn("next", payload)
                doc = payload["planner"]
                self.assertEqual(doc["action"]["kind"], "scene")
                self.assertTrue(doc["action"]["title"])
                self.assertTrue(doc["action"]["objective"])
                self.assertTrue(doc["action"]["reason"])
                self.assertEqual(doc["action"]["evidence_refs"], [])
                self.assertTrue(doc["alternatives"])
                state = json_of(http("GET", base + "/api/studio/state")[1])
                self.assertIn("planner", state)
                self.assertIn("next", state)

                no_audio = get_next(base, "?now=%d&audio=0" % NOW)
                action = no_audio["planner"]["action"]
                self.assertFalse(no_audio["planner"]["audio_available"])
                self.assertEqual(action["mode"], "written")
                self.assertIn("por escrito", action["reason"])
                self.assertTrue(action["written_available"])

    def test_criterion_2_fixed_clock_two_due_cards_same_order_and_reason(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, {"cards": [
                    card("c-2", "reach out", NOW - DAY),
                    card("c-1", "touch base", NOW - DAY),
                ]})
                first = get_next(base, "?now=%d" % NOW)["planner"]
                second = get_next(base, "?now=%d" % NOW)["planner"]
                self.assertEqual(first, second)
                self.assertEqual(first["action"]["id"], "review:c-1")
                self.assertEqual(first["action"]["reason"], second["action"]["reason"])
                self.assertEqual(first["order"], second["order"])
                self.assertEqual(first["order"][:2], ["review:c-1", "review:c-2"])
                self.assertIn("Repaso vencido", first["action"]["reason"])
                self.assertIn("touch base", first["action"]["reason"])

    def test_criterion_3_replan_after_review_drops_completed_and_discarded_evidence(self):
        lines = ["Hi.", "I am agree with you."]
        state = {
            "cards": [
                card("c1", "reach out", NOW - 2 * DAY, created_at=BASE),
                card("c2", "touch base", NOW - DAY, created_at=BASE),
            ],
            "sessions": [
                session("s1", lines, created_at=NOW - 9 * DAY),
                session("s2", lines, created_at=NOW - 3 * DAY),
            ],
            "history": [
                review("r1", "s1", lines, [item(1, "I am agree")], created_at=NOW - 9 * DAY),
                review("r2", "s2", lines, [item(1, "I am agree")], created_at=NOW - 3 * DAY),
            ],
        }
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seeded = seed(base, state)
                keep = record_evidence(base, "c1", occurred_at=NOW - 4 * DAY, quote="I will reach out.")
                drop = record_evidence(base, "c1", occurred_at=NOW - 3 * DAY, quote="reach out")
                drop_id = drop["evidence"]["id"] if isinstance(drop.get("evidence"), dict) else drop.get("id")
                code, raw, _ = http(
                    "POST", base + "/api/studio/evidence",
                    payload={"id": drop_id, "action": "update", "status": "dismissed"},
                )
                self.assertEqual(code, 200, raw)
                keep_id = keep["evidence"]["id"] if isinstance(keep.get("evidence"), dict) else keep.get("id")

                before = get_next(base, "?now=%d" % NOW)["planner"]
                self.assertEqual(before["action"]["id"], "review:c1")
                ref_ids = {ref["id"] for ref in before["action"]["evidence_refs"]}
                self.assertIn(keep_id, ref_ids)
                self.assertNotIn(drop_id, ref_ids)
                self.assertIn("pattern:verb-form", before["order"])

                history = json_of(http("GET", base + "/api/studio/state")[1])["state"]["history"]
                review_r1 = next(row for row in history if row["id"] == "r1")
                discarded_id = review_r1["observations"][0]["id"]
                code, raw, _ = http(
                    "POST", base + "/api/studio/observation",
                    payload={"id": discarded_id, "action": "discard"},
                )
                self.assertEqual(code, 200, raw)

                after_discard = get_next(base, "?now=%d" % NOW)["planner"]
                self.assertNotIn("pattern:verb-form", after_discard["order"])
                all_ids = {ref["id"] for ref in all_refs(after_discard)}
                self.assertNotIn(discarded_id, all_ids)
                self.assertNotIn(drop_id, all_ids)

                # Completar el repaso de c1: la tarjeta deja de vencer y se recalcula.
                fresh_state = json_of(http("GET", base + "/api/studio/state")[1])["state"]
                current_c1 = next(row for row in fresh_state["cards"] if row["id"] == "c1")
                updated_c1 = dict(current_c1)
                updated_c1["due"] = NOW + 3 * DAY
                updated_c1["updated_at"] = NOW
                reviewed_session = session(
                    "review-s1", ["Let's review.", "I will reach out before Friday."],
                    created_at=NOW, title="Repaso de reach out", kind="Repaso",
                    target="reach out", remembered=True, outcome="remembered",
                )
                seed(base, {"cards": [updated_c1], "sessions": [reviewed_session]})

                after_review = get_next(base, "?now=%d" % NOW)["planner"]
                self.assertEqual(after_review["action"]["id"], "review:c2")
                self.assertNotIn("review:c1", after_review["order"])
                all_ids_after = {ref["id"] for ref in all_refs(after_review)}
                self.assertNotIn(discarded_id, all_ids_after)
                self.assertNotIn(drop_id, all_ids_after)
                self.assertIn("Repaso vencido", after_review["action"]["reason"])

    def test_criterion_4_time_filters_impossible_actions_and_allows_free_choice(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                twenty = get_next(base, "?now=%d&minutes=20" % NOW)["planner"]
                self.assertEqual(twenty["action"]["kind"], "scene")
                self.assertEqual(twenty["action"]["estimated_minutes"], 10)
                self.assertFalse(twenty["free_choice"])

                five = get_next(base, "?now=%d&minutes=5" % NOW)["planner"]
                self.assertTrue(five["free_choice"])
                self.assertEqual(five["action"]["kind"], "free")
                self.assertIn("libremente", five["action"]["reason"])
                self.assertTrue(five["filtered"])
                self.assertTrue(all(a["estimated_minutes"] > 5 for a in five["filtered"]))
                self.assertEqual(five["alternatives"], [])

                seed(base, {"cards": [card("c1", "reach out", NOW - DAY)]})
                review_three = get_next(base, "?now=%d&minutes=3" % NOW)["planner"]
                self.assertEqual(review_three["action"]["kind"], "review")
                self.assertNotIn("scene", [a["kind"] for a in review_three["alternatives"]])
                self.assertTrue(any(a["kind"] == "scene" for a in review_three["filtered"]))

                status, raw, _ = http("GET", base + "/api/studio/next?now=%d&minutes=-1" % NOW)
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "invalid_query")
                status, raw, _ = http("GET", base + "/api/studio/next?now=no-es-fecha")
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "invalid_query")

    def test_frontend_shows_next_practice_and_time_controls(self):
        source = STUDIO_JS.read_text(encoding="utf-8")
        for text in (
            "/api/studio/next", "plannerCard()", "next-start", "planHash",
            "Tiempo disponible", "Sin límite", "Práctica sin audio",
            "Referencias de evidencia", "Alternativas", "Elegir libremente",
            "por escrito", "plannerActionById",
        ):
            self.assertIn(text, source)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        for selector in (
            ".planner-card", ".planner-times", ".planner-refs",
            ".planner-alternatives", ".planner-written",
        ):
            self.assertIn(selector, css)


if __name__ == "__main__":
    unittest.main()
