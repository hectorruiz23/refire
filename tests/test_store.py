"""El almacén SQLite del estudio: esquema versionado, recuperación, rollback y contexto."""
from __future__ import annotations

import contextlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401  (añade APP al sys.path)

from lib import config, store


@contextlib.contextmanager
def temp_refire_data(data_dir=None):
    prev_data = os.environ.get("REFIRE_DATA")
    prev_vault = os.environ.get("REFIRE_VAULT")
    with tempfile.TemporaryDirectory(prefix="refire-store-") as tmp:
        data = Path(data_dir) if data_dir is not None else Path(tmp) / "data"
        data.mkdir(parents=True, exist_ok=True)
        os.environ["REFIRE_DATA"] = str(data)
        os.environ.pop("REFIRE_VAULT", None)
        try:
            yield data
        finally:
            if prev_data is None:
                os.environ.pop("REFIRE_DATA", None)
            else:
                os.environ["REFIRE_DATA"] = prev_data
            if prev_vault is None:
                os.environ.pop("REFIRE_VAULT", None)
            else:
                os.environ["REFIRE_VAULT"] = prev_vault


class StudioStoreTests(unittest.TestCase):
    def test_two_opens_create_one_schema_version(self):
        with temp_refire_data() as data:
            first = store.open_studio()
            self.assertEqual(first.path, data / "studio.sqlite3")
            first.close()
            second = store.open_studio()
            try:
                self.assertEqual(second.path, config.studio_path())
                self.assertEqual(second.schema_versions(), [store.SCHEMA_VERSION])
                self.assertEqual(second.schema_version(), store.SCHEMA_VERSION)
            finally:
                second.close()

            raw = sqlite3.connect(data / "studio.sqlite3")
            try:
                rows = raw.execute("SELECT version FROM schema_migrations").fetchall()
                self.assertEqual(rows, [(store.SCHEMA_VERSION,)])
                self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0],
                                 store.SCHEMA_VERSION)
            finally:
                raw.close()

    def test_saves_and_recovers_state_from_another_connection(self):
        base = 1_700_000_000_000
        current = {
            "id": "sesion-abierta",
            "title": "Entrevista",
            "kind": "Entrevista",
            "goal": "Defiende tu experiencia",
            "role": "Entrevistadora",
            "tutor": False,
            "target": "",
            "hint": "Give one concrete example.",
            "draft": "Una intervención a medias",
            "aids": 1,
            "status": "open",
            "created_at": base,
            "updated_at": base + 1000,
            "turns": [
                {"author": "assistant", "content": "Tell me about your work.",
                 "model": "modelo-charla", "ms": 4321, "created_at": base},
                {"author": "user", "content": "I lead a small team.",
                 "model": None, "ms": None, "created_at": base + 1000},
            ],
        }
        closed = {
            "id": "sesion-cerrada",
            "title": "Reunión",
            "kind": "Trabajo",
            "goal": "Pedir un plazo",
            "role": "Cliente",
            "tutor": False,
            "target": "",
            "hint": "",
            "draft": "",
            "aids": 0,
            "status": "closed",
            "created_at": base + 2000,
            "updated_at": base + 3000,
            "turns": [
                {"author": "assistant", "content": "Welcome.", "created_at": base + 2000},
                {"author": "user", "content": "I am ready.", "created_at": base + 3000},
            ],
        }
        done_review = {
            "id": "revision-hecha",
            "session_id": "sesion-cerrada",
            "status": "done",
            "goal": "Pedir un plazo",
            "kind": "Trabajo",
            "title": "Reunión",
            "model": "modelo-revision",
            "turns_count": 1,
            "aids": 0,
            "strength": "Mantuviste el tono.",
            "focus": "Exprimir el plazo",
            "next": "Pide una alternativa concreta.",
            "items": [{"said": "I am ready.", "better": "I'm ready to go.",
                       "why": "Más natural.", "phrase": "be ready to go",
                       "cue": "You are about to start."}],
            "error_code": None,
            "error_detail": None,
            "created_at": base + 4000,
            "updated_at": base + 5000,
        }
        pending_review = {
            "id": "revision-pendiente",
            "session_id": "sesion-abierta",
            "status": "pending",
            "goal": "Defiende tu experiencia",
            "kind": "Entrevista",
            "title": "Entrevista",
            "model": "modelo-revision",
            "turns_count": 1,
            "aids": 1,
            "created_at": base + 6000,
            "updated_at": base + 7000,
            "job": {
                "id": "intento-analisis-1",
                "review_id": "revision-pendiente",
                "session_id": "sesion-abierta",
                "attempt": 1,
                "kind": "review",
                "state": "queued",
                "model": "modelo-revision",
                "created_at": base + 6000,
                "updated_at": base + 7000,
            },
        }
        card = {
            "id": "tarjeta-1",
            "phrase": "reach out",
            "cue": "Contactar a alguien",
            "level": 2,
            "uses": 3,
            "due": base + 9000,
            "created_at": base + 8000,
            "updated_at": base + 8500,
        }
        preferences = {
            "notes": "Trabajo en logística.",
            "audio": True,
            "preview": False,
            "model": "modelo-charla",
        }

        with temp_refire_data() as data:
            first = store.open_studio()
            try:
                saved = first.save_state({
                    "current": current,
                    "sessions": [closed],
                    "history": [done_review],
                    "pending": [pending_review],
                    "cards": [card],
                    "preferences": preferences,
                })
                self.assertEqual(saved["current"]["status"], "created")
                self.assertEqual(saved["preferences"]["status"], "created")
                self.assertEqual(len(saved["reviews"]), 2)
                self.assertEqual(len(saved["jobs"]), 1)
            finally:
                first.close()

            second = store.open_studio()
            try:
                state = second.load_state()
                self.assertEqual(state["current"]["id"], "sesion-abierta")
                self.assertEqual(state["current"]["title"], "Entrevista")
                self.assertEqual(state["current"]["draft"], "Una intervención a medias")
                self.assertEqual(state["current"]["aids"], 1)
                self.assertEqual(state["current"]["created_at"], base)
                self.assertEqual(state["current"]["updated_at"], base + 1000)
                self.assertEqual(state["current"]["version"], 1)
                self.assertEqual(state["current"]["turns"], [
                    {"position": 0, "author": "assistant",
                     "content": "Tell me about your work.",
                     "model": "modelo-charla", "ms": 4321, "created_at": base},
                    {"position": 1, "author": "user",
                     "content": "I lead a small team.",
                     "model": None, "ms": None, "created_at": base + 1000},
                ])

                self.assertEqual(len(state["history"]), 1)
                history = state["history"][0]
                for key, value in done_review.items():
                    self.assertEqual(history[key], value, key)
                self.assertEqual(history["version"], 1)
                self.assertEqual(history["dialogue"], ["Welcome.", "I am ready."])
                self.assertIsNone(history["job"])

                self.assertEqual(state["preferences"], preferences)
                self.assertEqual(state["cards"], [{
                    "id": "tarjeta-1",
                    "phrase": "reach out",
                    "cue": "Contactar a alguien",
                    "level": 2,
                    "uses": 3,
                    "due": base + 9000,
                    "created_at": base + 8000,
                    "updated_at": base + 8500,
                    "version": 1,
                }])

                self.assertEqual(len(state["pending"]), 1)
                pending = state["pending"][0]
                self.assertEqual(pending["id"], "revision-pendiente")
                self.assertEqual(pending["session_id"], "sesion-abierta")
                self.assertEqual(pending["status"], "pending")
                self.assertEqual(pending["goal"], "Defiende tu experiencia")
                self.assertEqual(pending["title"], "Entrevista")
                self.assertEqual(pending["turns_count"], 1)
                self.assertEqual(pending["aids"], 1)
                self.assertEqual(pending["created_at"], base + 6000)
                self.assertEqual(pending["updated_at"], base + 7000)
                self.assertEqual(pending["dialogue"], [
                    "Tell me about your work.",
                    "I lead a small team.",
                ])
                job = pending["job"]
                self.assertEqual(job["id"], "intento-analisis-1")
                self.assertNotEqual(job["id"], job["session_id"])
                self.assertEqual(job["review_id"], "revision-pendiente")
                self.assertEqual(job["session_id"], "sesion-abierta")
                self.assertEqual(job["state"], "queued")
                self.assertEqual(job["attempt"], 1)
                self.assertEqual(job["model"], "modelo-revision")
                self.assertEqual(job["created_at"], base + 6000)
                self.assertEqual(job["updated_at"], base + 7000)
                self.assertEqual(job["version"], 1)
            finally:
                second.close()
            self.assertTrue((data / "studio.sqlite3").is_file())

    def test_failed_save_rolls_back_and_stale_version_conflicts(self):
        with temp_refire_data() as data:
            first = store.open_studio()
            try:
                with self.assertRaises(store.InvalidRecord):
                    first.save_session({
                        "id": "sesion-fallida",
                        "title": "No debe quedar nada",
                        "turns": [
                            {"author": "assistant", "content": "Primer turno"},
                            {"author": "autor-invalido", "content": "Segundo turno"},
                        ],
                    })
            finally:
                first.close()

            reopened = store.open_studio()
            try:
                self.assertIsNone(reopened.get_session("sesion-fallida"))
                self.assertEqual(reopened.list_sessions(), [])
                self.assertEqual(reopened.load_state()["current"], None)
                raw = sqlite3.connect(data / "studio.sqlite3")
                try:
                    self.assertEqual(raw.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 0)
                finally:
                    raw.close()

                created = reopened.save_session({"id": "sesion-versionada", "title": "Primera"})
                self.assertEqual(created["status"], "created")
                self.assertEqual(created["version"], 1)
                updated = reopened.save_session(
                    {"id": "sesion-versionada", "title": "Segunda"},
                    expected_version=1,
                )
                self.assertEqual(updated["status"], "updated")
                self.assertEqual(updated["version"], 2)
                with self.assertRaises(store.VersionConflict) as caught:
                    reopened.save_session(
                        {"id": "sesion-versionada", "title": "Escritura obsoleta"},
                        expected_version=1,
                    )
                self.assertEqual(caught.exception.current, 2)
                kept = reopened.get_session("sesion-versionada")
                self.assertEqual(kept["title"], "Segunda")
                self.assertEqual(kept["version"], 2)
            finally:
                reopened.close()

    def test_switching_refire_data_opens_empty_studio_and_keeps_other_files(self):
        with tempfile.TemporaryDirectory(prefix="refire-store-data-") as tmp:
            root = Path(tmp)
            data_a = root / "a"
            data_b = root / "b"
            data_a.mkdir()
            data_b.mkdir()
            vault = root / "Inglés hablado — B2+ hacia C1.md"
            vault_content = "# Registro\n\n| fecha | tema |\n| --- | --- |\n"
            vault.write_text(vault_content, encoding="utf-8")
            srs = data_a / "srs.json"
            srs_content = '{"cards": [{"word": "reach out", "due": 123}]}\n'
            srs.write_text(srs_content, encoding="utf-8")

            with temp_refire_data(data_a):
                os.environ["REFIRE_VAULT"] = str(vault)
                first = store.open_studio()
                try:
                    first.save_state({
                        "current": {"id": "sesion-a", "title": "Solo en A"},
                        "preferences": {"notes": "notas de A", "audio": False},
                    })
                finally:
                    first.close()

                os.environ["REFIRE_DATA"] = str(data_b)
                second = store.open_studio()
                try:
                    self.assertEqual(second.path, data_b / "studio.sqlite3")
                    self.assertEqual(second.load_state(), {
                        "current": None,
                        "history": [],
                        "cards": [],
                        "preferences": {},
                        "pending": [],
                    })
                finally:
                    second.close()

                self.assertEqual(vault.read_text(encoding="utf-8"), vault_content)
                self.assertEqual(srs.read_text(encoding="utf-8"), srs_content)
                self.assertTrue((data_a / "studio.sqlite3").is_file())


if __name__ == "__main__":
    unittest.main()
