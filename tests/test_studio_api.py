"""RF-20: estado del estudio, importación de localStorage, conflictos y borrado.

Los criterios de aceptación se prueban contra el servidor real (``run_server``)
con un REFIRE_DATA temporal y sin red ni modelo.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import support
from support import TestEnv, http, json_of, run_server

from lib import store, studio

STUDIO_JS = Path(support.APP) / "static" / "studio.js"


def legacy_example():
    """Copia antigua de refire.studio.1 con 4 revisiones, 1 pendiente, 2 tarjetas y 1 sesión."""
    due_a = 1_700_000_100_000
    due_b = 1_700_000_200_000
    return {
        "notes": "Notas ficticias del alumno de prueba.",
        "audio": True,
        "preview": False,
        "model": "glm-5.3-flash",
        "current": {
            "session": "sesion-abierta-1",
            "title": "Entrevista",
            "kind": "Entrevista",
            "goal": "Defiende tu experiencia",
            "role": "Entrevistadora",
            "tutor": False,
            "target": "",
            "hint": "Give one example.",
            "draft": "I have experience in...",
            "aids": 1,
            "lines": [
                "Tell me about your work.",
                "I lead a small logistics team.",
                "Which result are you proudest of?",
            ],
            "metrics": {
                "0": {"ms": 1200, "model": "glm-5.3-flash"},
                "2": {"ms": 900, "model": "glm-5.3-flash"},
            },
        },
        "history": [
            {
                "id": "rev-hist-0001",
                "session": "sesion-hist-1",
                "time": 1_700_000_001_000,
                "turns": 2,
                "aids": 0,
                "title": "Reunión",
                "kind": "Trabajo",
                "goal": "Pedir un plazo",
                "model": "deepseek-v4.1-flash",
                "strength": "Mantuviste el tono.",
                "focus": "Concretar plazos",
                "next": "Pide una alternativa concreta.",
                "items": [{
                    "said": "I am ready.",
                    "better": "I'm ready to go.",
                    "why": "Más natural.",
                    "phrase": "be ready to go",
                    "cue": "You are about to start.",
                }],
                "dialogue": ["Can you finish this week?", "I need two more days.",
                             "What can you deliver?", "A working draft on Friday."],
            },
            {
                "id": "rev-hist-0002",
                "session": "sesion-hist-2",
                "time": 1_700_000_002_000,
                "turns": 2,
                "aids": 1,
                "title": "Cliente enfadado",
                "kind": "Personalizada",
                "goal": "Calmar a un cliente",
                "model": "deepseek-v4.1-flash",
                "strength": "Reconociste el problema.",
                "focus": "Dar una solución",
                "next": "Propón un plan con fechas.",
                "items": [],
                "dialogue": ["This is late again.", "I understand your concern.",
                             "So what now?", "I will send a plan today."],
            },
            {
                "id": "rev-hist-0003",
                "session": "sesion-hist-3",
                "time": 1_700_000_003_000,
                "turns": 1,
                "aids": 0,
                "title": "Rápida: café",
                "kind": "Rápidas",
                "goal": "Pedir un café",
                "model": "deepseek-v4.1-flash",
                "strength": "Pediste con claridad.",
                "focus": "Pedir por favor",
                "next": "Pide algo para llevar.",
                "items": [],
                "dialogue": ["Good morning!", "A flat white, please."],
            },
            {
                "id": "rev-hist-0004",
                "session": "sesion-hist-4",
                "time": 1_700_000_004_000,
                "turns": 1,
                "aids": 0,
                "title": "Repaso: reach out",
                "kind": "Repaso",
                "goal": "Recuperar reach out",
                "model": "deepseek-v4.1-flash",
                "strength": "Usaste la expresión.",
                "focus": "Mantener la expresión",
                "next": "Úsala con un compañero.",
                "items": [],
                "dialogue": ["Do you need anything?", "I'll reach out to the supplier."],
            },
        ],
        "pending": [
            {
                "id": "job-pending-0001",
                "session": "sesion-pendiente-1",
                "model": "deepseek-v4.1-flash",
                "goal": "Explicar un retraso",
                "dialogue": ["Why is it late?", "The supplier delayed the order.",
                             "What is your plan?", "I will update the customer today."],
                "kind": "Trabajo",
                "time": 1_700_000_005_000,
                "turns": 2,
                "title": "Explicar un retraso",
                "aids": 0,
            }
        ],
        "cards": [
            {"phrase": "reach out", "cue": "Contactar a alguien",
             "level": 1, "uses": 2, "due": due_a},
            {"phrase": "follow up", "cue": "Hacer seguimiento",
             "level": 0, "uses": 0, "due": due_b},
        ],
    }


def save_state(client_base, state, expected_versions=None, headers=None):
    body = {"state": state}
    if expected_versions is not None:
        body["expected_versions"] = expected_versions
    return http("POST", client_base + "/api/studio/state", payload=body, headers=headers)


class StudioApiTests(unittest.TestCase):
    def test_criterion_1_import_twice_keeps_counts_due_original_and_export(self):
        legacy = legacy_example()
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": legacy, "confirm": False})
                self.assertEqual(status, 200, raw)
                imported = json_of(raw)
                self.assertTrue(imported["ok"])
                self.assertEqual(imported["imported"]["counts"],
                                 {"current": 1, "history": 4, "pending": 1, "cards": 2})

                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200)
                state = json_of(raw)["state"]
                self.assertEqual(len(state["history"]), 4)
                self.assertEqual(len(state["pending"]), 1)
                self.assertEqual(len(state["cards"]), 2)
                self.assertIsNotNone(state["current"])
                self.assertEqual(state["current"]["id"], "sesion-abierta-1")
                self.assertEqual([card["due"] for card in state["cards"]],
                                 [1_700_000_100_000, 1_700_000_200_000])
                self.assertEqual(state["preferences"]["notes"], legacy["notes"])
                self.assertEqual(state["preferences"]["audio"], True)
                self.assertEqual(state["preferences"]["preview"], False)
                self.assertEqual(state["preferences"]["model"], "glm-5.3-flash")
                self.assertEqual({row["id"] for row in state["history"]},
                                 {"rev-hist-0001", "rev-hist-0002",
                                  "rev-hist-0003", "rev-hist-0004"})
                pending = state["pending"][0]
                self.assertEqual(pending["id"], "job-pending-0001")
                self.assertEqual(pending["job"]["id"], "job-pending-0001")
                self.assertEqual(pending["session_id"], "sesion-pendiente-1")
                self.assertEqual(pending["dialogue"], legacy["pending"][0]["dialogue"])

                # Exportar conserva los mismos datos y vencimientos.
                status, raw, headers = http("GET", base + "/api/studio/export")
                self.assertEqual(status, 200)
                self.assertIn("refire.json", headers.get("Content-Disposition", ""))
                exported = json_of(raw)
                self.assertEqual(len(exported["history"]), 4)
                self.assertEqual(len(exported["pending"]), 1)
                self.assertEqual(len(exported["cards"]), 2)
                self.assertEqual([card["due"] for card in exported["cards"]],
                                 [1_700_000_100_000, 1_700_000_200_000])
                self.assertEqual(exported["current"]["session"], "sesion-abierta-1")

                # Reimportar la misma copia no cambia recuentos ni duplica nada.
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": legacy, "confirm": False})
                self.assertEqual(status, 200, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                state2 = json_of(raw)["state"]
                self.assertEqual(
                    [len(state2["history"]), len(state2["pending"]),
                     len(state2["cards"]), 1 if state2["current"] else 0],
                    [4, 1, 2, 1],
                )
                ids_hist = [row["id"] for row in state2["history"]]
                ids_cards = [card["id"] for card in state2["cards"]]
                self.assertEqual(len(ids_hist), len(set(ids_hist)))
                self.assertEqual(len(ids_cards), len(set(ids_cards)))
                self.assertEqual([card["due"] for card in state2["cards"]],
                                 [1_700_000_100_000, 1_700_000_200_000])

                # La exportación también se puede reimportar sin duplicar.
                status, raw, _ = http(
                    "POST", base + "/api/studio/import",
                    payload={"legacy": exported, "confirm": True},
                )
                self.assertEqual(status, 200, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                state3 = json_of(raw)["state"]
                self.assertEqual(
                    [len(state3["history"]), len(state3["pending"]),
                     len(state3["cards"]), 1 if state3["current"] else 0],
                    [4, 1, 2, 1],
                )

    def test_criterion_2_empty_profile_recovers_session_new_turn_survives_restart(self):
        legacy = legacy_example()
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": legacy, "confirm": False})
                self.assertEqual(status, 200, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                payload = json_of(raw)
                current = payload["state"]["current"]
                self.assertEqual(current["id"], "sesion-abierta-1")
                version = payload["versions"]["sessions"][current["id"]]
                turns = list(current["turns"])
                turns.append({
                    "author": "user", "content": "I will send the report today.",
                    "model": None, "ms": None, "created_at": 1_700_000_300_000,
                })
                updated = dict(current, turns=turns, updated_at=1_700_000_300_000)
                status, raw, _ = save_state(
                    base, {"current": updated},
                    {"sessions": {current["id"]: version}},
                )
                self.assertEqual(status, 200, raw)
                saved = json_of(raw)["state"]["current"]
                self.assertEqual(len(saved["turns"]), 4)
                self.assertEqual(saved["turns"][-1]["content"],
                                 "I will send the report today.")

            # Reinicio del servidor con el mismo REFIRE_DATA: el perfil vacío lee del servidor.
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200)
                state = json_of(raw)["state"]
                self.assertEqual(state["current"]["id"], "sesion-abierta-1")
                self.assertEqual(len(state["current"]["turns"]), 4)
                self.assertEqual(state["current"]["turns"][-1]["content"],
                                 "I will send the report today.")
                self.assertEqual(len(state["history"]), 4)
                self.assertEqual(len(state["pending"]), 1)
                self.assertEqual(len(state["cards"]), 2)

    def test_criterion_3_corrupt_json_conflict_and_mid_save_failure_keep_copy(self):
        legacy = legacy_example()
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": legacy, "confirm": False})
                self.assertEqual(status, 200, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                before = json_of(raw)
                card = before["state"]["cards"][0]
                card_version = before["versions"]["cards"][card["id"]]

                # JSON dañado: 400 y no se toca la única copia.
                status, raw, _ = http(
                    "POST", base + "/api/studio/state",
                    body=b'{"state": {"cards": [',
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "bad_request")
                status, raw, _ = http(
                    "POST", base + "/api/studio/import",
                    body=b'not-json',
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 400)
                self.assertEqual(json_of(raw)["error"], "bad_request")
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(json_of(raw)["state"], before["state"])

                # Conflicto entre dos pestañas: la segunda escritura recibe 409 y no pisa.
                tab_a = {"cards": [dict(card, cue="Primera pestaña")]}
                tab_b = {"cards": [dict(card, cue="Segunda pestaña")]}
                status, raw, _ = save_state(
                    base, tab_a, {"cards": {card["id"]: card_version}}
                )
                self.assertEqual(status, 200, raw)
                status, raw, _ = save_state(
                    base, tab_b, {"cards": {card["id"]: card_version}}
                )
                self.assertEqual(status, 409)
                error = json_of(raw)
                self.assertEqual(error["error"], "version_conflict")
                self.assertEqual(error["entity"], "card")
                status, raw, _ = http("GET", base + "/api/studio/state")
                state = json_of(raw)["state"]
                self.assertEqual(state["cards"][0]["cue"], "Primera pestaña")
                self.assertEqual(len(state["cards"]), 2)
                self.assertEqual(len(state["history"]), 4)
                # Reintentar con la versión nueva funciona.
                next_version = json_of(
                    http("GET", base + "/api/studio/state")[1]
                )["versions"]["cards"][card["id"]]
                status, raw, _ = save_state(
                    base, {"cards": [dict(card, cue="Reintento")]},
                    {"cards": {card["id"]: next_version}},
                )
                self.assertEqual(status, 200, raw)
                self.assertEqual(json_of(raw)["state"]["cards"][0]["cue"], "Reintento")

                # Fallo a mitad de guardado: transacción completa o nada.
                bad_review = {
                    "id": "rev-huérfana", "session_id": "sesion-que-no-existe",
                    "status": "done", "title": "No debe quedar",
                }
                new_session = {
                    "id": "sesion-a-medias", "title": "Tampoco debe quedar",
                    "status": "closed", "created_at": 1_700_000_400_000,
                    "updated_at": 1_700_000_400_000,
                }
                status, raw, _ = save_state(
                    base, {"sessions": [new_session], "history": [bad_review]}
                )
                self.assertEqual(status, 422, raw)
                self.assertEqual(json_of(raw)["error"], "invalid_state")
                status, raw, _ = http("GET", base + "/api/studio/state")
                after = json_of(raw)["state"]
                self.assertEqual({row["id"] for row in after["history"]},
                                 {row["id"] for row in before["state"]["history"]})
                self.assertNotIn("sesion-a-medias",
                                 [row["id"] for row in after["pending"]])
                self.assertEqual(len(after["history"]), 4)
                self.assertEqual(len(after["cards"]), 2)
                self.assertEqual(len(after["pending"]), 1)
                self.assertIsNotNone(after["current"])
                self.assertEqual(after["current"]["id"], "sesion-abierta-1")

    def test_criterion_4_first_boot_export_clear_reload_leaves_empty(self):
        legacy = legacy_example()
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                # Primer arranque sin datos.
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200)
                first = json_of(raw)["state"]
                self.assertEqual(first, {
                    "current": None, "history": [], "cards": [],
                    "preferences": {}, "pending": [],
                })
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": legacy, "confirm": False})
                self.assertEqual(status, 200, raw)
                # Exportar antes de borrar.
                status, raw, _ = http("GET", base + "/api/studio/export")
                self.assertEqual(status, 200)
                exported = json_of(raw)
                self.assertEqual(
                    [len(exported["history"]), len(exported["pending"]),
                     len(exported["cards"])], [4, 1, 2]
                )
                # Botón de borrado explícito.
                status, raw, _ = http("POST", base + "/api/studio/clear", payload={})
                self.assertEqual(status, 200, raw)
                cleared = json_of(raw)["state"]
                self.assertEqual(cleared, {
                    "current": None, "history": [], "cards": [],
                    "preferences": {}, "pending": [],
                })
            # Recargar (reiniciar) deja el estudio vacío.
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(status, 200)
                self.assertEqual(json_of(raw)["state"], {
                    "current": None, "history": [], "cards": [],
                    "preferences": {}, "pending": [],
                })
                status, raw, _ = http("GET", base + "/api/studio/export")
                doc = json_of(raw)
                self.assertEqual(
                    [doc["current"], doc["history"], doc["pending"], doc["cards"]],
                    [None, [], [], []],
                )

    def test_later_edits_deletes_and_exports_persist(self):
        legacy = legacy_example()
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                http("POST", base + "/api/studio/import",
                     payload={"legacy": legacy, "confirm": False})
                status, raw, _ = http("GET", base + "/api/studio/state")
                payload = json_of(raw)
                card = payload["state"]["cards"][0]
                version = payload["versions"]["cards"][card["id"]]
                edited = dict(card, phrase="reach out now", cue="Editar y guardar",
                              updated_at=card["updated_at"] + 1)
                status, raw, _ = save_state(
                    base, {"cards": [edited]},
                    {"cards": {card["id"]: version}},
                )
                self.assertEqual(status, 200, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                state = json_of(raw)["state"]
                self.assertEqual(state["cards"][0]["phrase"], "reach out now")
                self.assertEqual(state["cards"][0]["cue"], "Editar y guardar")
                new_version = state["cards"][0]["version"]

                # Borrado explícito de una tarjeta con conflicto de versión.
                status, raw, _ = http("POST", base + "/api/studio/delete", payload={
                    "entity": "card", "id": card["id"],
                    "expected_version": new_version - 1,
                })
                self.assertEqual(status, 409, raw)
                self.assertEqual(json_of(raw)["error"], "version_conflict")
                status, raw, _ = http("POST", base + "/api/studio/delete", payload={
                    "entity": "card", "id": card["id"],
                    "expected_version": new_version,
                })
                self.assertEqual(status, 200, raw)
                self.assertTrue(json_of(raw)["deleted"])
                status, raw, _ = http("GET", base + "/api/studio/state")
                state = json_of(raw)["state"]
                self.assertEqual(len(state["cards"]), 1)
                self.assertNotEqual(state["cards"][0]["id"], card["id"])
                # La exportación tras editar y borrar refleja el servidor.
                status, raw, _ = http("GET", base + "/api/studio/export")
                doc = json_of(raw)
                self.assertEqual(len(doc["cards"]), 1)
                self.assertEqual(doc["cards"][0]["phrase"], "follow up")
            with run_server(env) as base:
                status, raw, _ = http("GET", base + "/api/studio/state")
                state = json_of(raw)["state"]
                self.assertEqual(len(state["cards"]), 1)
                self.assertEqual(state["cards"][0]["phrase"], "follow up")

    def test_import_confirmation_and_validation_of_types_and_sizes(self):
        legacy = legacy_example()
        with TestEnv(agent_fixture=None) as env:
            with run_server(env) as base:
                bad_types = dict(legacy, notes=123)
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": bad_types})
                self.assertEqual(status, 422, raw)
                self.assertEqual(json_of(raw)["error"], "invalid_import")
                big = dict(legacy, notes="x" * (studio.MAX_LONG_TEXT + 1))
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": big})
                self.assertEqual(status, 422, raw)
                bad_list = dict(legacy, cards={"no": "es lista"})
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": bad_list})
                self.assertEqual(status, 422, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(json_of(raw)["state"]["cards"], [])

                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": legacy})
                self.assertEqual(status, 200, raw)
                other = {
                    "notes": "Otra copia",
                    "audio": False,
                    "history": [],
                    "pending": [],
                    "cards": [{"phrase": "take over", "cue": "Asumir", "level": 0,
                               "uses": 0, "due": 1_700_000_300_000}],
                }
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": other})
                self.assertEqual(status, 409, raw)
                error = json_of(raw)
                self.assertEqual(error["error"], "confirmation_required")
                self.assertEqual(error["counts"]["existing"]["cards"], 2)
                self.assertEqual(error["counts"]["incoming"]["cards"], 1)
                status, raw, _ = http("POST", base + "/api/studio/import",
                                      payload={"legacy": other, "confirm": True})
                self.assertEqual(status, 200, raw)
                status, raw, _ = http("GET", base + "/api/studio/state")
                self.assertEqual(len(json_of(raw)["state"]["cards"]), 3)

                # Tipos y tamaños también en /api/studio/state.
                status, raw, _ = save_state(base, {"cards": [
                    {"phrase": "x", "cue": "y", "due": "mañana"}
                ]})
                self.assertEqual(status, 422, raw)
                self.assertEqual(json_of(raw)["error"], "invalid_state")
                status, raw, _ = save_state(base, {"preferences": {"notes": 4}})
                self.assertEqual(status, 422, raw)
                self.assertEqual(json_of(raw)["error"], "invalid_state")

    def test_deterministic_fingerprints_for_legacy_records_without_id(self):
        old = {
            "notes": "n", "audio": True, "preview": False, "model": "m",
            "current": {"title": "Sin id", "kind": "Trabajo", "goal": "g",
                        "lines": ["Question?", "Answer."]},
            "history": [{
                "session": "ses-hist", "time": 1_700_000_000_000, "turns": 1,
                "aids": 0, "title": "Historial sin id", "kind": "Trabajo",
                "goal": "g", "model": "m", "strength": "s", "focus": "f",
                "next": "n", "items": [], "dialogue": ["Q", "A"],
            }],
            "pending": [{
                "id": "job-sin-sesion-propia", "model": "m", "goal": "gp",
                "dialogue": ["Q", "A"], "kind": "Trabajo",
                "time": 1_700_000_001_000, "turns": 1, "title": "Pendiente",
                "aids": 0, "session": "job-sin-sesion-propia",
            }],
            "cards": [{"phrase": "hold on", "cue": "esperar",
                       "level": 0, "uses": 0, "due": 1_700_000_002_000}],
        }
        first = studio.normalize_legacy(old)
        second = studio.normalize_legacy(old)
        self.assertEqual(first["current"]["id"], second["current"]["id"])
        self.assertEqual(first["history"][0]["id"], second["history"][0]["id"])
        self.assertEqual(first["pending"][0]["id"], second["pending"][0]["id"])
        self.assertEqual(first["pending"][0]["job"]["id"],
                         second["pending"][0]["job"]["id"])
        self.assertEqual(first["cards"][0]["id"], second["cards"][0]["id"])
        # El id del trabajo no puede coincidir con el de su sesión aunque la copia
        # antigua tuviera el mismo valor en ambos campos.
        pending = first["pending"][0]
        self.assertEqual(pending["job"]["id"], "job-sin-sesion-propia")
        self.assertNotEqual(pending["job"]["session_id"], pending["job"]["id"])
        self.assertNotEqual(pending["session_id"], pending["job"]["id"])

    def test_studio_js_keeps_local_copy_verifies_migration_and_handles_conflict(self):
        source = STUDIO_JS.read_text(encoding="utf-8")
        self.assertIn("refire.studio.1", source)
        self.assertIn("readLegacy", source)
        self.assertIn("JSON.parse", source)
        self.assertIn("status:'verified'", source)
        self.assertIn("status:'cleared'", source)
        self.assertIn("/api/studio/import", source)
        self.assertIn("/api/studio/state", source)
        self.assertIn("/api/studio/export", source)
        self.assertIn("/api/studio/clear", source)
        self.assertIn("conflict-retry", source)
        self.assertIn("conflict-server", source)
        self.assertIn("verifyImported", source)
        # La copia original se conserva: nunca se borra la clave antigua.
        self.assertNotIn("removeItem(storeKey)", source)
        self.assertNotIn("removeItem('refire.studio.1')", source)
        # En caso de error se mantiene el borrador y no se anuncia éxito.
        self.assertIn("Conservamos tu copia local y el borrador", source)
        self.assertIn("No se pudo guardar", source)
        self.assertLess(source.index("fresh = await getServerState()"),
                        source.index("commitMigrationVerified") if "commitMigrationVerified" in source else len(source))


if __name__ == "__main__":
    unittest.main()
