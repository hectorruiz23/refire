"""RF-39: unir práctica, drills y shadowing clásicos desde Hoy.

La integración de servidor se prueba con el servidor real, datos temporales,
fixtures del repo y dobles locales sin red (`scripts/rf39_scenario.py`). Las
caídas de material/audio y la resolución por id se prueban en unitario y por
HTTP; el contrato de interfaz fija navegación por teclado, foco al volver y
estados de carga, vacío y error sobre `static/studio.js` y `static/app.js`.
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import classic, planner

STUDIO_JS = Path(support.APP) / "static" / "studio.js"
STUDIO_CSS = Path(support.APP) / "static" / "studio.css"
STUDIO_HTML = Path(support.APP) / "static" / "studio.html"
APP_JS = Path(support.APP) / "static" / "app.js"
INDEX_HTML = Path(support.APP) / "static" / "index.html"
SCRIPT = Path(support.APP) / "scripts" / "rf39_scenario.py"

NOW = 1_700_000_000_000
DAY = 86_400_000


def drill(item_id="d-0001", pattern="conditionals", due="2026-01-01"):
    return {
        "id": item_id, "kind": "gap", "pattern": pattern,
        "prompt": "Even if the report ___ fine, the numbers are wrong.",
        "answer": "looks", "alt_answers": [], "retired": False, "due": due,
    }


def phrase(pid="p1", *, has_ref=True, text="Even if it has side effects, ship it."):
    return {"id": pid, "text": text, "has_ref": has_ref}


def state_with_review():
    lines = ["We need the delivery on Friday.", "I need to push back on Friday."]
    return {
        "sessions": [{
            "id": "s-1", "title": "Entrega", "kind": "Trabajo",
            "goal": "Defender un plazo", "role": "Cliente", "tutor": False,
            "target": "push back", "hint": "", "draft": "", "aids": 0,
            "status": "closed", "created_at": NOW, "updated_at": NOW,
            "turns": [
                {"author": "assistant", "content": lines[0], "created_at": NOW},
                {"author": "user", "content": lines[1], "created_at": NOW + 1},
            ],
        }],
        "history": [{
            "id": "r-1", "session_id": "s-1", "status": "done",
            "title": "Entrega", "kind": "Trabajo", "goal": "Defender un plazo",
            "model": "deepseek-v4.1-flash", "turns_count": 1, "aids": 0,
            "strength": "Explicaste tu postura.", "focus": "push back politely",
            "next": "Pide otra fecha.", "items": [], "dialogue": lines,
            "created_at": NOW, "updated_at": NOW + 2,
        }],
        "cards": [{
            "id": "c-1", "phrase": "push back", "cue": "Cambiar una reserva",
            "level": 0, "uses": 0, "due": NOW + 10 * 60 * 1000,
            "created_at": NOW, "updated_at": NOW,
        }],
    }


class ClassicUnitTests(unittest.TestCase):
    def test_criterion_2_resolve_by_id_and_catalog_fallback_without_material(self):
        items = [drill("d-0001"), drill("d-0002")]
        found = classic.resolve_drill("d-0002", items=items)
        self.assertTrue(found["found"])
        self.assertFalse(found["fallback"])
        self.assertEqual(found["item"]["id"], "d-0002")
        self.assertIn("index.html#drills", found["url"])
        self.assertIn("id=d-0002", found["url"])

        missing = classic.resolve_drill("d-9999", items=items)
        self.assertFalse(missing["found"])
        self.assertTrue(missing["fallback"])
        self.assertEqual([row["id"] for row in missing["catalog"]], ["d-0001", "d-0002"])
        self.assertIn("catálogo", missing["message"])

        empty = classic.resolve_drill("d-0001", items=[])
        self.assertFalse(empty["found"])
        self.assertEqual(empty["reason"], "no_material")
        self.assertIn("No hay drills", empty["message"])

        shadow = classic.resolve_shadow("p1", phrases=[phrase("p1"), phrase("p2")])
        self.assertTrue(shadow["found"])
        self.assertIn("phrase=p1", shadow["url"])
        no_phrase = classic.resolve_shadow("p9", phrases=[phrase("p1")])
        self.assertTrue(no_phrase["fallback"])
        self.assertEqual(len(no_phrase["catalog"]), 1)
        no_material = classic.resolve_shadow("p1", phrases=[])
        self.assertEqual(no_material["reason"], "no_material")

    def test_criterion_2_unavailable_audio_or_material_offers_alternative(self):
        no_audio = classic.select_shadow([phrase("p1")], audio_available=False)
        self.assertFalse(no_audio["available"])
        self.assertEqual(no_audio["reason"], "no_audio")
        self.assertEqual(no_audio["alternative"]["href"], "#practice")
        self.assertIn("catálogo", no_audio["message"])

        no_ref = classic.select_shadow([phrase("p1", has_ref=False)])
        self.assertFalse(no_ref["available"])
        self.assertEqual(no_ref["reason"], "no_audio")
        self.assertTrue(no_ref["alternative"])

        no_phrases = classic.select_shadow([])
        self.assertFalse(no_phrases["available"])
        self.assertEqual(no_phrases["reason"], "no_material")
        self.assertTrue(no_phrases["alternative"])

        no_drills = classic.select_drill([])
        self.assertFalse(no_drills["available"])
        self.assertEqual(no_drills["reason"], "no_material")
        self.assertEqual(no_drills["alternative"]["href"], "#practice")

        doc = classic.recommendations(drills=[], shadow_phrases=[],
                                      audio_available=False)
        self.assertFalse(doc["drills"]["available"])
        self.assertFalse(doc["shadow"]["available"])
        self.assertTrue(doc["alternatives"])
        self.assertIn("drills_url", doc["catalog"])

    def test_criterion_2_url_keeps_safe_return_to_studio(self):
        url = classic.classic_url("drill", "d-0001", return_hash="#home?minutes=15")
        self.assertTrue(url.startswith("index.html#drills?"))
        self.assertIn("id=d-0001", url)
        self.assertIn("return=", url)
        self.assertEqual(classic.return_hash_from(url), "#home?minutes=15")
        # Un return externo o malformado nunca escapa del estudio.
        self.assertEqual(classic.return_hash_from("index.html#drills?return=https://evil"),
                         "#home")
        safe = classic.classic_url("shadow", "p1", return_hash="https://evil")
        self.assertEqual(classic.return_hash_from(safe), "#home")

    def test_criterion_1_selection_prefers_due_drill_and_relevant_shadow(self):
        drills = [drill("d-2", due="2099-01-01"), drill("d-1", due="2020-01-01")]
        picked = classic.select_drill(drills, now="2026-01-01")
        self.assertTrue(picked["available"])
        self.assertEqual(picked["id"], "d-1")
        self.assertTrue(picked["due_now"])
        self.assertIn("d-1", picked["url"])

        phrases = [
            phrase("p1", text="A completely different phrase."),
            phrase("p2", text="We need to push back on the delivery date."),
        ]
        selected = classic.select_shadow(phrases, target="push back")
        self.assertEqual(selected["id"], "p2")
        self.assertIn("relacionada", selected["reason"])


class PlannerClassicTests(unittest.TestCase):
    def test_criterion_1_next_recommendation_explains_previous_result(self):
        state = state_with_review()
        evidence = [{
            "id": "ev-1", "card_id": "c-1", "phrase": "push back",
            "kind": "spontaneous", "occurred_at": NOW + 3000,
            "session_id": "s-1", "turn": 1, "task_type": "transferencia",
            "max_clue": 0, "origin": "observed", "status": "confirmed",
            "quote": "I need to push back on Friday.", "outcome": "achieved",
        }]
        doc = planner.build(
            now=NOW + 10 * DAY,
            history=state["history"], sessions=state["sessions"],
            cards=state["cards"], evidence=evidence,
            drills=[drill("d-0001", due="2020-01-01")],
            shadow_phrases=[phrase("p1")],
            audio_available=True,
        )
        previous = doc["previous_result"]
        self.assertIsNotNone(previous)
        self.assertIn("Resultado anterior", previous["summary"])
        self.assertIn("push back", previous["summary"])
        self.assertIn("uso espontáneo", previous["summary"])
        self.assertIn(previous["summary"], doc["action"]["reason"])
        self.assertEqual(previous["evidence"]["id"], "ev-1")
        self.assertEqual(previous["session_id"], "s-1")

        classic_doc = doc["classic"]
        self.assertTrue(classic_doc["drills"]["available"])
        self.assertEqual(classic_doc["drills"]["id"], "d-0001")
        self.assertTrue(classic_doc["shadow"]["available"])
        self.assertEqual(classic_doc["shadow"]["id"], "p1")
        kinds = {action["kind"] for action in doc["candidates"]}
        self.assertIn("drill", kinds)
        self.assertIn("shadow", kinds)
        drill_action = next(action for action in doc["candidates"]
                            if action["kind"] == "drill")
        self.assertEqual(drill_action["drill_id"], "d-0001")
        self.assertIn("index.html#drills", drill_action["classic_url"])
        shadow_action = next(action for action in doc["candidates"]
                             if action["kind"] == "shadow")
        self.assertEqual(shadow_action["phrase_id"], "p1")
        self.assertIn("index.html#shadow", shadow_action["classic_url"])

    def test_criterion_2_without_audio_the_classic_shadow_action_is_not_offered(self):
        doc = planner.build(
            now=NOW, drills=[drill("d-0001")], shadow_phrases=[phrase("p1")],
            audio_available=False,
        )
        self.assertTrue(doc["classic"]["drills"]["available"])
        self.assertFalse(doc["classic"]["shadow"]["available"])
        self.assertNotIn("shadow", {action["kind"] for action in doc["candidates"]})
        self.assertEqual(doc["classic"]["shadow"]["alternative"]["href"], "#practice")


class ClassicApiTests(unittest.TestCase):
    def test_criterion_2_http_resolves_ids_and_offers_catalog_and_alternatives(self):
        with TestEnv(agent_fixture=None) as env:
            srs = {
                "version": 1,
                "items": [{
                    "id": "d-0001", "kind": "gap", "pattern": "conditionals",
                    "prompt": "Even if the report ___ fine, the numbers are wrong.",
                    "answer": "looks", "alt_answers": [], "source": {},
                    "created": "2020-01-01", "streak": 0, "wrong": 0,
                    "last_seen": None, "retired": False, "due": "2020-01-01",
                }],
                "pattern_stats": {}, "model_marks": {"seen": 0, "to_review": 0},
            }
            (env.data / "srs.json").write_text(json.dumps(srs), encoding="utf-8")
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/next?audio=1")
                self.assertEqual(status, 200, raw)
                doc = json_of(raw)["planner"]
                classic_doc = doc["classic"]
                self.assertTrue(classic_doc["drills"]["available"])
                self.assertEqual(classic_doc["drills"]["id"], "d-0001")
                self.assertTrue(classic_doc["shadow"]["available"])
                self.assertIn("index.html#shadow", classic_doc["shadow"]["url"])

                status, raw, _ = http("GET", base + "/api/studio/classic?kind=drill&id=d-0001")
                self.assertEqual(status, 200, raw)
                resolved = json_of(raw)
                self.assertTrue(resolved["found"])
                self.assertEqual(resolved["item"]["id"], "d-0001")

                status, raw, _ = http("GET", base + "/api/studio/classic?kind=drill&id=missing")
                self.assertEqual(status, 200, raw)
                fallback = json_of(raw)
                self.assertFalse(fallback["found"])
                self.assertTrue(fallback["fallback"])
                self.assertEqual([row["id"] for row in fallback["catalog"]], ["d-0001"])

                status, raw, _ = http("GET", base + "/api/studio/classic?kind=shadow&phrase=missing")
                self.assertEqual(status, 200, raw)
                self.assertTrue(json_of(raw)["fallback"])
                self.assertTrue(json_of(raw)["catalog"])

                status, raw, _ = http("GET", base + "/api/studio/next?audio=0")
                self.assertEqual(status, 200, raw)
                no_audio = json_of(raw)["planner"]["classic"]
                self.assertFalse(no_audio["shadow"]["available"])
                self.assertEqual(no_audio["shadow"]["reason"], "no_audio")
                self.assertEqual(no_audio["shadow"]["alternative"]["href"], "#practice")

                (env.data / "shadow" / "phrases.json").write_text(
                    '{"phrases": []}\n', encoding="utf-8")
                status, raw, _ = http("GET", base + "/api/studio/next?audio=1")
                self.assertEqual(status, 200, raw)
                empty = json_of(raw)["planner"]["classic"]["shadow"]
                self.assertFalse(empty["available"])
                self.assertEqual(empty["reason"], "no_material")
                self.assertTrue(empty["alternative"])

                # El catálogo y el calendario clásicos siguen intactos.
                status, raw, _ = http("GET", base + "/api/drills")
                self.assertEqual(status, 200, raw)
                self.assertEqual(json_of(raw)["items"][0]["id"], "d-0001")
                status, raw, _ = http("GET", base + "/api/state")
                self.assertEqual(status, 200, raw)
                self.assertIn("drills", json_of(raw))

    def test_criterion_1_session_and_draft_survive_rotation_to_classic_endpoint(self):
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                current = {
                    "id": "open-1", "title": "Conversación en curso",
                    "kind": "Trabajo", "goal": "Pedir una fecha",
                    "role": "", "tutor": False, "target": "push back",
                    "hint": "Be firm.", "draft": "borrador que no se pierde",
                    "aids": 0, "status": "open",
                    "created_at": NOW, "updated_at": NOW,
                    "turns": [{"author": "assistant", "content": "Hi", "created_at": NOW}],
                }
                status, raw, _ = http("POST", base + "/api/studio/state",
                                      payload={"state": {"current": current}})
                self.assertEqual(status, 200, raw)
                # Abrir la resolución clásica no escribe ni altera el estudio.
                status, raw, _ = http("GET", base + "/api/studio/classic?kind=drill&id=x")
                self.assertEqual(status, 200, raw)
                state = json_of(http("GET", base + "/api/studio/state")[1])["state"]
                self.assertEqual(state["current"]["id"], "open-1")
                self.assertEqual(state["current"]["draft"], "borrador que no se pierde")
                self.assertEqual(state["current"]["goal"], "Pedir una fecha")


class FrontendContractTests(unittest.TestCase):
    def test_criterion_2_and_3_studio_links_and_return_focus(self):
        source = STUDIO_JS.read_text(encoding="utf-8")
        for text in (
            "function classicCard()", "Práctica clásica", "classicHref",
            "index.html#' + target", "data-classic-link", "classicWithReturn",
            "query.set('return'", "query.set('from', 'studio')", "classicReturnPending",
            "restoreClassicReturnFocus", "scheduleClassicReturnFocus",
            "flushDraftBeforeClassic", "openClassic", "sessionStorage",
            "from=classic", "focus", "Cargando drills y shadowing clásicos",
            "Abrir catálogo de drills", "Abrir catálogo de shadowing",
            "Abrir drill", "Abrir shadowing", "Práctica libre",
            "case 'classic-open'", "'drill', 'shadow'",
        ):
            self.assertTrue(text in source, text)
        # La vuelta desde el clásico enfoca el chat, la práctica o la tarjeta clásica.
        focus_block = source[source.index("function restoreClassicReturnFocus"):source.index("async function flushDraftBeforeClassic")]
        for text in ("$('draft')", "$('recall-answer')", "$('practice-answer')",
                     "classic-practice", "focus({", "notice("):
            self.assertTrue(text in focus_block, text)
        # El borrador se guarda antes de salir y también en pagehide.
        self.assertIn("await flushDraftBeforeClassic()", source)
        self.assertIn("keepalive:true", source)
        # No se introduce un límite diario en Hoy.
        for forbidden in ("límite diario", "limite diario", "daily_limit",
                          "Quedan ", "drills hoy"):
            self.assertNotIn(forbidden, source, forbidden)
        css = STUDIO_CSS.read_text(encoding="utf-8")
        for selector in (".classic-card", ".classic-block", ".classic-prompt"):
            self.assertIn(selector, css, selector)

    def test_criterion_2_and_3_classic_deep_links_loading_empty_error_and_focus(self):
        source = APP_JS.read_text(encoding="utf-8")
        for text in (
            "function parseHash(", "applyDrillDeepLink", "applyShadowDeepLink",
            "resolve", "El drill indicado ya no está disponible", "catálogo de drills",
            "La frase indicada ya no está disponible", "catálogo de shadowing",
            "Cargando drills", "No se pudieron cargar los drills", "btn-drills-retry",
            "Cargando frases de shadowing", "shadow-fallback", "btn-shadow-reload",
            "studio.html", "safeStudioReturn", "from=classic",
            "focus({ preventScroll: true })", "sin frases en el banco",
            "no tiene audio de referencia",
        ):
            self.assertTrue(text in source, text)
        index = INDEX_HTML.read_text(encoding="utf-8")
        for text in (
            'id="back-studio"', "Volver al estudio", 'id="drill-deeplink-status"',
            'id="shadow-fallback"', 'id="btn-shadow-reload"',
            'id="link-shadow-fallback-studio"', 'id="link-shadow-fallback-drills"',
        ):
            self.assertIn(text, index, text)
        # Las rutas y controles clásicos se conservan.
        for panel in ("panel-drills", "panel-shadow", "panel-registro"):
            self.assertIn('id="%s"' % panel, index)

    def test_criterion_4_clean_clone_integration_command_is_documented(self):
        script = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("python3 scripts/rf39_scenario.py", script)
        self.assertIn("REFIRE_DATA", script)
        self.assertNotIn("/home/", script)
        self.assertNotIn("OPENCODE_GO_API_KEY=", script.replace('env["OPENCODE_GO_API_KEY"] = ""', ""))
        doc = (Path(support.APP) / "docs" / "rf39-integracion.md").read_text(encoding="utf-8")
        for text in (
            "python3 scripts/rf39_scenario.py",
            "continuidad de personaje", "objeciones creíbles",
            "capturas/rf-39-", "375", "1280", "dobles",
            "validación manual",
        ):
            self.assertIn(text, doc, text)

    def test_criterion_4_integration_scenario_runs_from_sources_with_doubles(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)], cwd=str(support.APP),
            capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        result = json.loads(proc.stdout)
        self.assertTrue(result["ok"])
        self.assertEqual(result["scenario"], "rf39")
        steps = " ".join(result["steps"])
        for fragment in (
            "sesión importada", "revisión lanzada", "expresión guardada",
            "transferencia falló", "evidencia abierta en Progreso",
            "servidor reiniciado", "drills y shadowing",
        ):
            self.assertIn(fragment, steps)


if __name__ == "__main__":
    unittest.main()
