"""RF-31: comparar segundo intento y transferencia desde una revisión.

Criterios probados sin red ni modelo: escenario de transferencia con fixture o
doble, evaluación local determinista, persistencia en SQLite y recuperación tras
reiniciar el servidor.
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import store, transfer

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"

NOW = 1_700_000_000_000
TARGET = "push back"
QUOTE_1 = "I need to push back on Friday."
QUOTE_2 = "I have to push back on the delivery date because testing is not finished."


def review_state(*, clues=None, aids=1, card=True):
    turns = [
        {"author": "assistant", "content": "We need the delivery on Friday.", "created_at": NOW},
        {"author": "user", "content": QUOTE_1, "created_at": NOW + 1},
    ]
    state = {
        "sessions": [{
            "id": "s1",
            "title": "Delivery deadline",
            "kind": "Trabajo",
            "goal": "Practicar push back en una entrega",
            "role": "You are the delivery manager.",
            "tutor": False,
            "target": TARGET,
            "hint": "Be polite but firm.",
            "status": "closed",
            "created_at": NOW,
            "updated_at": NOW,
            "turns": turns,
        }],
        "history": [{
            "id": "r1",
            "session_id": "s1",
            "status": "done",
            "goal": "Practicar push back en una entrega",
            "kind": "Trabajo",
            "title": "Delivery deadline",
            "model": None,
            "turns_count": 1,
            "aids": aids,
            "strength": "Mantuviste el foco en el plazo.",
            "focus": "push back politely",
            "next": "Try the same function in a new situation.",
            "items": [{
                "id": "it1",
                "turn": 1,
                "quote": QUOTE_1,
                "category": "optional",
                "pattern": "discourse",
                "why": "Expresa desacuerdo con claridad.",
                "better": "I need to push back on Friday.",
                "phrase": TARGET,
                "cue": "You are calling a restaurant to change tomorrow's booking.",
            }],
            "created_at": NOW,
            "updated_at": NOW,
        }],
    }
    if clues is not None:
        state["sessions"][0]["clues"] = clues
    if card:
        state["cards"] = [{
            "id": "c1",
            "phrase": TARGET,
            "cue": "say no politely",
            "due": NOW,
        }]
    return state


def seed(base, **kwargs):
    status, raw, _ = http(
        "POST", base + "/api/studio/state", payload={"state": review_state(**kwargs)},
    )
    assert status == 200, raw
    return json_of(raw)


def get_state(base):
    status, raw, _ = http("GET", base + "/api/studio/state")
    assert status == 200, raw
    return json_of(raw)


def post_transfer(base, payload):
    status, raw, _ = http("POST", base + "/api/studio/transfer", payload=payload)
    return status, json_of(raw) if raw else None


class TransferCriterionOneTests(unittest.TestCase):
    def test_criterion_1_push_back_in_delivery_transfers_to_reservation_without_showing_expression(self):
        # Doble del generador: comprueba que recibe la expresión objetivo y que
        # la ficha visible/apertura que devuelve no la revela.
        with TestEnv(agent_fixture=None):
            db = store.open_studio()
            try:
                seed_doc = db.save_state(review_state())
                reviewed = db.get_review("r1")
                seen = {}

                def generator(payload):
                    seen.update(payload)
                    return {
                        "title": "Change a restaurant reservation",
                        "situation": "You are calling a restaurant to change tomorrow's booking.",
                        "goal": "Consigue otro horario razonable.",
                        "role": "You play the restaurant host on the phone.",
                        "opener": "Good evening, thanks for calling. How can I help you tonight?",
                        "hint": "Explica qué necesitas y por qué la opción ofrecida no te sirve.",
                        "useful": ["I was hoping to...", "That doesn't work for us because..."],
                    }

                result = transfer.propose_transfer(
                    db, {"review_id": reviewed["id"]}, generator=generator, now=NOW + 1000,
                )
                attempt = result["transfer"]
                self.assertEqual(seen["target"], TARGET)
                self.assertEqual(seen["function"], "push_back")
                self.assertEqual(attempt["status"], "ready")
                self.assertEqual(attempt["function"], "push_back")
                self.assertIn("reservation", attempt["title"].lower())
                for visible in (
                    attempt["title"], attempt["situation"], attempt["goal"],
                    attempt["opener"], attempt["card"]["opener"], attempt["card"]["goal"],
                ):
                    self.assertNotIn(TARGET, visible.lower())
                    self.assertFalse(transfer.detect_solution_reveal(
                        {"text": visible}, TARGET)["reveals"])
                self.assertNotIn(TARGET, json.dumps(result, ensure_ascii=False).lower())
            finally:
                db.close()

        # Recorrido HTTP con el fixture local: se propone cambiar una reserva.
        with TestEnv(agent_fixture="agent-transfer.json") as env:
            with run_server(env) as base:
                seed(base)
                status, doc = post_transfer(base, {
                    "action": "transfer", "review_id": "r1", "now": NOW + 1000,
                })
                self.assertEqual(status, 200, doc)
                attempt = doc["transfer"]
                self.assertEqual(attempt["status"], "ready")
                self.assertIn("reservation", attempt["title"].lower())
                self.assertNotIn(TARGET, json.dumps(doc, ensure_ascii=False).lower())
                self.assertNotIn(TARGET, attempt["opener"].lower())
                self.assertFalse(attempt["revealed_solution"])

                # Empezar la transferencia conserva la función en una sesión nueva
                # y mantiene la expresión fuera de la ficha visible y la apertura.
                status, started = post_transfer(base, {
                    "action": "start", "attempt_id": attempt["id"], "now": NOW + 2000,
                })
                self.assertEqual(status, 200, started)
                session = started["session"]
                self.assertEqual(session["kind"], "Transferencia")
                self.assertEqual(session["id"], started["attempt"]["session_id"])
                self.assertNotIn(TARGET, session["title"].lower())
                self.assertNotIn(TARGET, session["goal"].lower())
                self.assertNotIn(TARGET, session["hint"].lower())
                self.assertNotIn(TARGET, session["turns"][0]["content"].lower())
                state = get_state(base)
                reviewed = state["state"]["history"][0]
                self.assertEqual(reviewed["links"]["transfer_id"], attempt["id"])
                self.assertEqual(reviewed["transfer"]["session_id"], session["id"])


class TransferCriterionTwoTests(unittest.TestCase):
    def test_criterion_2_hinted_and_free_attempts_stay_separate_and_survive_restart(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, clues={"1": 1}, aids=1)
                status, second = post_transfer(base, {
                    "action": "second_attempt", "review_id": "r1", "now": NOW + 1000,
                })
                self.assertEqual(status, 200, second)
                attempt_id = second["attempt"]["id"]
                session_id = second["session"]["id"]
                self.assertEqual(second["attempt"]["links"]["original_review_id"], "r1")
                self.assertEqual(second["attempt"]["links"]["original_session_id"], "s1")
                # Conserva objetivo y contexto y permite responder de nuevo.
                self.assertEqual(second["session"]["goal"], "Practicar push back en una entrega")
                self.assertEqual(second["session"]["title"], "Delivery deadline")
                self.assertEqual(second["session"]["turns"][0]["content"],
                                 "We need the delivery on Friday.")

                status, answered = post_transfer(base, {
                    "action": "answer", "attempt_id": attempt_id,
                    "answer": QUOTE_2, "now": NOW + 2000,
                })
                self.assertEqual(status, 200, answered)
                attempt = answered["attempt"]
                self.assertTrue(attempt["spontaneous"])
                self.assertFalse(attempt["assisted"])
                self.assertFalse(attempt["hint_used"])
                self.assertEqual(attempt["evidence_kind"], "spontaneous")
                self.assertEqual(attempt["communicative_result"], "achieved")

                state = get_state(base)
                review = state["state"]["history"][0]
                comparison = review["comparison"]
                self.assertTrue(comparison["first_attempt"]["hint_used"])
                self.assertTrue(comparison["first_attempt"]["assisted"])
                self.assertEqual(comparison["first_attempt"]["evidence_kind"], "assisted")
                self.assertFalse(comparison["second_attempt"]["hint_used"])
                self.assertTrue(comparison["second_attempt"]["spontaneous"])
                self.assertEqual(comparison["second_attempt"]["evidence_kind"], "spontaneous")
                self.assertEqual(comparison["quote_first"], QUOTE_1)
                self.assertEqual(comparison["quote_second"], QUOTE_2)
                self.assertEqual(comparison["aid_first"]["max_clue"], 1)
                self.assertEqual(comparison["aid_second"]["max_clue"], 0)
                # Ambos usos quedan como evidencias distintas, no fusionadas.
                card = state["state"]["cards"][0]
                self.assertGreaterEqual(card["summary"]["counts"]["assisted"], 1)
                self.assertGreaterEqual(card["summary"]["counts"]["spontaneous"], 1)
                evidence_kinds = {row["id"]: row["kind"] for row in card["evidence"]}
                self.assertIn("assisted", evidence_kinds.values())
                self.assertIn("spontaneous", evidence_kinds.values())

            # Reinicio real del servidor sobre el mismo REFIRE_DATA.
            with run_server(env) as base:
                state = get_state(base)
                review = state["state"]["history"][0]
                self.assertEqual(review["links"]["original_review_id"], "r1")
                self.assertEqual(review["links"]["original_session_id"], "s1")
                self.assertEqual(review["links"]["second_attempt_id"], attempt_id)
                self.assertEqual(review["links"]["second_attempt_session_id"], session_id)
                self.assertEqual(review["comparison"]["quote_first"], QUOTE_1)
                self.assertEqual(review["comparison"]["quote_second"], QUOTE_2)
                self.assertTrue(review["comparison"]["first_attempt"]["hint_used"])
                self.assertFalse(review["comparison"]["second_attempt"]["hint_used"])
                status, raw, _ = http(
                    "GET", base + "/api/studio/transfer?review_id=r1",
                )
                self.assertEqual(status, 200, raw)
                doc = json_of(raw)
                self.assertEqual(doc["links"]["second_attempt_id"], attempt_id)
                self.assertEqual(len(doc["second_attempts"]), 1)
                self.assertEqual(doc["second_attempts"][0]["quote"], QUOTE_2)


class TransferCriterionThreeTests(unittest.TestCase):
    def test_criterion_3_valid_alternative_no_opportunity_and_revealing_opener(self):
        # Alternativa válida: logra la función sin atribuir uso literal ni espontáneo.
        alternative = transfer.evaluate_attempt(
            TARGET, "I would like to object to that option and move the booking.",
            ["object to"], scene="Change the booking because the new time is full.",
        )
        self.assertEqual(alternative["communicative_result"], "achieved")
        self.assertTrue(alternative["accepted_alternative"])
        self.assertTrue(alternative["used_alternative"])
        self.assertFalse(alternative["used_expression"])
        self.assertFalse(alternative["spontaneous"])
        self.assertEqual(alternative["evidence_kind"], "recognition")
        self.assertEqual(alternative["evidence"]["origin"], "valid_alternative")

        # Ausencia de oportunidad: no concluye olvido ni guarda evidencia negativa.
        no_op_scene = {
            "situation": "Talk about your favourite colour.",
            "goal": "Responde en inglés.",
            "opener": "What is your favourite colour?",
        }
        opportunity = transfer.detect_opportunity(
            no_op_scene, target=TARGET, function="disagree",
        )
        self.assertFalse(opportunity["available"])
        self.assertTrue(opportunity["no_opportunity"])
        no_op = transfer.evaluate_attempt(
            TARGET, "Blue is my favourite colour.", scene=no_op_scene,
            explicit_opportunity=False,
        )
        self.assertEqual(no_op["communicative_result"], "no_opportunity")
        self.assertTrue(no_op["no_opportunity"])
        self.assertTrue(no_op["insufficient_opportunity"])
        self.assertFalse(no_op["forgotten"])
        self.assertEqual(no_op["conclusion"], "no_opportunity")
        self.assertIsNone(no_op["evidence_kind"])
        self.assertIsNone(no_op["evidence"])

        # Apertura que revela la solución: se detecta y se ofrece otra consigna segura.
        with TestEnv(agent_fixture=None):
            db = store.open_studio()
            try:
                db.save_state(review_state())
                def revealing(payload):
                    return {
                        "title": "Change a restaurant reservation",
                        "situation": "Call the restaurant to change the booking.",
                        "goal": "Consigue otro horario.",
                        "role": "You play the restaurant host.",
                        "opener": "Could you push back on the booking for me?",
                        "hint": "Pide otro horario.",
                        "useful": ["push back", "Could we move it?"],
                    }
                result = transfer.propose_transfer(
                    db, {"review_id": "r1"}, generator=revealing, now=NOW + 1000,
                )
                attempt = result["transfer"]
                self.assertTrue(attempt["revealed_solution"])
                self.assertTrue(attempt["reveals_solution"])
                self.assertTrue(attempt["opener_reveals"])
                self.assertEqual(attempt["warning"], "scenario_reveals_solution")
                self.assertIn("opener", attempt["revealed_fields"])
                self.assertNotIn(TARGET, attempt["opener"].lower())
                self.assertNotIn(TARGET, attempt["card"]["opener"].lower())
                self.assertNotIn(TARGET, attempt["card"]["goal"].lower())
                self.assertTrue(attempt["safe_prompt"])
                self.assertNotIn(TARGET, attempt["safe_prompt"].lower())
                self.assertNotIn(TARGET, json.dumps(result, ensure_ascii=False).lower())
                another = transfer.handle(
                    db, {"action": "safe_prompt", "attempt_id": attempt["id"]},
                )
                self.assertTrue(another["safe_prompt"])
                self.assertNotIn(TARGET, json.dumps(another, ensure_ascii=False).lower())
            finally:
                db.close()

        # En HTTP, answer con falta de oportunidad queda marcado y sin evidencia.
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                seed(base, clues={"1": 1}, aids=1)
                status, second = post_transfer(base, {
                    "action": "second_attempt", "review_id": "r1", "now": NOW + 1000,
                })
                self.assertEqual(status, 200, second)
                attempt_id = second["attempt"]["id"]
                status, answered = post_transfer(base, {
                    "action": "answer", "attempt_id": attempt_id,
                    "answer": "I had a quiet weekend at home.",
                    "opportunity": False, "now": NOW + 2000,
                })
                self.assertEqual(status, 200, answered)
                attempt = answered["attempt"]
                self.assertEqual(attempt["communicative_result"], "no_opportunity")
                self.assertTrue(attempt["no_opportunity"])
                self.assertFalse(attempt["forgotten"])
                self.assertIsNone(attempt["evidence_kind"])
                state = get_state(base)
                card = state["state"]["cards"][0]
                self.assertEqual(card["summary"]["counts"]["spontaneous"], 0)


class TransferCriterionFourTests(unittest.TestCase):
    def test_criterion_4_generation_failure_keeps_review_and_retry_reuses_attempt(self):
        with TestEnv(agent_fixture=None) as env:
            fixture = env.tmp / "transfer-fixture.json"
            fixture.write_text("not json", encoding="utf-8")
            os.environ["REFIRE_AGENT_FIXTURE"] = str(fixture)
            with run_server(env) as base:
                seed(base)
                status, failed = post_transfer(base, {
                    "action": "transfer", "review_id": "r1", "now": NOW + 1000,
                })
                self.assertEqual(status, 502, failed)
                self.assertFalse(failed["ok"])
                self.assertEqual(failed["error"], "generation_failed")
                self.assertTrue(failed["retry_available"])
                failed_attempt = failed["transfer"]
                self.assertEqual(failed_attempt["status"], "failed")
                failed_id = failed_attempt["id"]

                state = get_state(base)
                self.assertEqual([row["id"] for row in state["state"]["history"]], ["r1"])
                review = state["state"]["history"][0]
                self.assertEqual(review["transfer"]["status"], "failed")
                self.assertEqual(len(review["transfers"]), 1)
                self.assertTrue(review["transfer"]["retry_available"])

                # El siguiente intento de generación reutiliza el mismo id.
                fixture.write_text(
                    (support.FIXTURES / "agent-transfer.json").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
                status, retried = post_transfer(base, {
                    "action": "retry", "review_id": "r1", "now": NOW + 2000,
                })
                self.assertEqual(status, 200, retried)
                self.assertEqual(retried["transfer"]["id"], failed_id)
                self.assertEqual(retried["transfer"]["status"], "ready")
                self.assertFalse(retried["transfer"]["revealed_solution"])
                self.assertEqual(retried["transfer"]["generation_attempts"], 2)

                state = get_state(base)
                review = state["state"]["history"][0]
                self.assertEqual(len(review["transfers"]), 1)
                self.assertEqual(review["links"]["transfer_id"], failed_id)

                # Repetir la propuesta ya generada devuelve el mismo intento.
                status, again = post_transfer(base, {
                    "action": "transfer", "review_id": "r1", "now": NOW + 3000,
                })
                self.assertEqual(status, 200, again)
                self.assertTrue(again["duplicate"])
                self.assertEqual(again["transfer"]["id"], failed_id)
                status, raw, _ = http(
                    "GET", base + "/api/studio/transfer?review_id=r1",
                )
                self.assertEqual(status, 200, raw)
                doc = json_of(raw)
                self.assertEqual(len(doc["transfers"]), 1)
                self.assertEqual(len(doc["attempts"]), 1)


class TransferUiContractTests(unittest.TestCase):
    def test_visible_flow_uses_links_side_by_side_and_safe_prompt(self):
        source = STUDIO_JS.read_text(encoding="utf-8")
        for text in (
            "reviewComparisonHtml", "transferAttemptCard", "transferSideCard",
            "Segundo intento y transferencia", "Ayuda utilizada",
            "Resultado comunicativo", "Sin pista", "Otra consigna segura",
            "Reintentar generación", "Empezar transferencia",
            "case 'second-attempt'", "case 'transfer-scene'",
            "case 'transfer-retry'", "case 'transfer-safe'", "case 'transfer-start'",
            "'/api/studio/transfer'", "linked_attempt_ids",
        ):
            self.assertIn(text, source, text)
        self.assertNotIn("custom('New context to practise '", source)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        for selector in (
            ".transfer-comparison", ".transfer-side-by-side", ".transfer-side",
            ".transfer-attempt", ".transfer-failed", ".transfer-safe-prompt",
            ".transfer-reveal-warning",
        ):
            self.assertIn(selector, css, selector)
        self.assertIn("@media(max-width:720px)", css)
        self.assertIn(".transfer-attempt .actions button", css)


if __name__ == "__main__":
    unittest.main()
