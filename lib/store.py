"""Almacén SQLite del estudio.

Guarda sesiones, turnos ordenados, preferencias, tarjetas, revisiones y trabajos de
análisis. El contrato público está en ``docs/studio-storage.md``. No conoce HTTP ni el
navegador: los endpoints y la migración de localStorage llegan en M1B.
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from . import config, evidence, speech

SCHEMA_VERSION = 1

MIGRATIONS = {
    1: (
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT '',
            goal TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT '',
            tutor INTEGER NOT NULL DEFAULT 0 CHECK (tutor IN (0, 1)),
            target TEXT NOT NULL DEFAULT '',
            hint TEXT NOT NULL DEFAULT '',
            draft TEXT NOT NULL DEFAULT '',
            aids INTEGER NOT NULL DEFAULT 0 CHECK (aids >= 0),
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
        )
        """,
        """
        CREATE TABLE turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            position INTEGER NOT NULL CHECK (position >= 0),
            author TEXT NOT NULL CHECK (author IN ('assistant', 'user')),
            content TEXT NOT NULL,
            model TEXT,
            ms INTEGER,
            created_at INTEGER NOT NULL,
            UNIQUE (session_id, position)
        )
        """,
        "CREATE INDEX idx_turns_session ON turns(session_id, position)",
        """
        CREATE TABLE preferences (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            data TEXT NOT NULL,
            updated_at INTEGER NOT NULL,
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
        )
        """,
        """
        CREATE TABLE cards (
            id TEXT PRIMARY KEY,
            phrase TEXT NOT NULL,
            cue TEXT NOT NULL DEFAULT '',
            level INTEGER NOT NULL DEFAULT 0 CHECK (level >= 0),
            uses INTEGER NOT NULL DEFAULT 0 CHECK (uses >= 0),
            due INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
        )
        """,
        """
        CREATE TABLE reviews (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'done', 'failed')),
            goal TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            model TEXT,
            turns_count INTEGER NOT NULL DEFAULT 0 CHECK (turns_count >= 0),
            aids INTEGER NOT NULL DEFAULT 0 CHECK (aids >= 0),
            strength TEXT NOT NULL DEFAULT '',
            focus TEXT NOT NULL DEFAULT '',
            next TEXT NOT NULL DEFAULT '',
            items TEXT NOT NULL DEFAULT '[]',
            error_code TEXT,
            error_detail TEXT,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
        )
        """,
        """
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY,
            review_id TEXT NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            attempt INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
            kind TEXT NOT NULL DEFAULT 'review',
            state TEXT NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued', 'running', 'done', 'failed')),
            model TEXT,
            error_code TEXT,
            error_detail TEXT,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            started_at INTEGER,
            finished_at INTEGER,
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
            UNIQUE (review_id, attempt)
        )
        """,
        "CREATE INDEX idx_jobs_review ON jobs(review_id, attempt)",
        # Metadatos internos de RF-21: no forman parte de load_state()/export().
        """
        CREATE TABLE job_meta (
            job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
            fingerprint TEXT,
            result_json TEXT
        )
        """,
        # RF-34: agregados acústicos por turno, sin guardar audio bruto.
        """
        CREATE TABLE speech_measurements (
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            position INTEGER NOT NULL CHECK (position >= 0),
            algorithm_version INTEGER NOT NULL CHECK (algorithm_version >= 1),
            quality TEXT NOT NULL,
            valid INTEGER NOT NULL CHECK (valid IN (0, 1)),
            metrics TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (session_id, position)
        )
        """,
        # RF-36: referencia oral inicial opcional. El detalle de tareas,
        # muestras y evaluación validada vive en ``data`` (JSON).
        """
        CREATE TABLE oral_evaluations (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            rubric_version TEXT NOT NULL,
            data TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
        )
        """,
    ),
}


class StoreError(Exception):
    """Error del almacén que el siguiente hito traducirá a un código HTTP."""

    code = "store_error"


class VersionConflict(StoreError):
    """La versión esperada no coincide con la guardada: otra escritura ganó."""

    code = "version_conflict"

    def __init__(self, entity: str, key: str, expected, current):
        self.entity = entity
        self.key = key
        self.expected = expected
        self.current = current
        super().__init__(
            "Conflicto de versión en %s %s: esperada %s, actual %s."
            % (entity, key, expected, current)
        )


class InvalidRecord(StoreError):
    """Faltan campos obligatorios o algún valor no cumple el esquema."""

    code = "invalid_record"


def now_ms() -> int:
    """Marca de tiempo en milisegundos, igual que ``Date.now()`` en el navegador."""
    return int(time.time() * 1000)


def _timestamp(value, default=None) -> int:
    if value is None:
        return now_ms() if default is None else default
    if isinstance(value, bool):
        raise InvalidRecord("La marca de tiempo debe ser un entero en milisegundos.")
    try:
        stamp = int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidRecord("La marca de tiempo debe ser un entero en milisegundos.") from exc
    if stamp < 0:
        raise InvalidRecord("La marca de tiempo no puede ser negativa.")
    return stamp


def _optional_timestamp(value):
    if value is None:
        return None
    return _timestamp(value)


def _optional_turn(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise InvalidRecord("El turno debe ser un entero no negativo o nulo.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidRecord("El turno debe ser un entero no negativo o nulo.") from exc
    if number < 0:
        raise InvalidRecord("El turno debe ser un entero no negativo o nulo.")
    return number


def _non_negative_int(value, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise InvalidRecord("El campo %s debe ser un entero no negativo." % field)
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidRecord("El campo %s debe ser un entero no negativo." % field) from exc
    if number < 0:
        raise InvalidRecord("El campo %s debe ser un entero no negativo." % field)
    return number


def _identifier(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRecord("El campo %s necesita un identificador no vacío." % field)
    return value


def _text(value, field: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise InvalidRecord("El campo %s debe ser texto." % field)
    return value


def _encode_clues(value) -> str:
    if value is None:
        return "{}"
    if isinstance(value, (list, tuple)):
        value = {str(index): item for index, item in enumerate(value)}
    if not isinstance(value, dict):
        raise InvalidRecord("Las pistas de la sesión deben ser un objeto o una lista.")
    clean = {}
    for raw_key, raw_value in value.items():
        try:
            index = int(str(raw_key).strip())
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("Los índices de pista deben ser enteros.") from exc
        level = evidence.normalize_clue(raw_value)
        if level is None:
            raise InvalidRecord("La pista debe ser un nivel entero no negativo.")
        if index >= 0:
            clean[str(index)] = max(level, clean.get(str(index), 0))
    return json.dumps(clean, ensure_ascii=False, sort_keys=True)


def _decode_clues(raw) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(value, dict):
        return {}
    clean = {}
    for key, item in value.items():
        try:
            index = int(str(key).strip())
        except (TypeError, ValueError):
            continue
        level = evidence.normalize_clue(item)
        if index >= 0 and level is not None:
            clean[str(index)] = level
    return clean


def _encode_alternatives(value) -> str:
    if value is None:
        return "[]"
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",")]
    if not isinstance(value, (list, tuple)):
        raise InvalidRecord("Las alternativas deben ser una lista de textos.")
    clean = []
    for item in value:
        if not isinstance(item, str):
            raise InvalidRecord("Cada alternativa debe ser texto.")
        stripped = item.strip()
        if stripped and stripped not in clean:
            clean.append(stripped)
    return json.dumps(clean, ensure_ascii=False)


def _decode_alternatives(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        value = raw
    else:
        try:
            value = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(value, list):
        return []
    clean = []
    for item in value:
        if isinstance(item, str) and item.strip() and item.strip() not in clean:
            clean.append(item.strip())
    return clean


class StudioStore:
    """Almacén con una conexión SQLite por hilo y transacciones explícitas."""

    TUTOR_PLAN_STATUSES = ("offered", "launched", "postponed", "cancelled")
    TUTOR_LAUNCH_STATUSES = ("opened", "completed", "cancelled", "missing")

    def __init__(self, path=None):
        self.path = Path(path).expanduser() if path is not None else config.studio_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()

    def connection(self) -> sqlite3.Connection:
        """Devuelve la conexión del hilo actual, creando el esquema si hace falta."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            self._local.conn = conn
            self._ensure_schema()
        return conn

    def close(self) -> None:
        """Cierra la conexión del hilo actual; cada hilo cierra la suya."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            del self._local.conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    @contextlib.contextmanager
    def _write(self):
        conn = self.connection()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    @contextlib.contextmanager
    def _read(self):
        conn = self.connection()
        conn.execute("BEGIN")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    def _ensure_schema(self) -> None:
        with self._write() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL)"
            )
            applied = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations")
            }
            newest = 0
            for version in sorted(MIGRATIONS):
                if version in applied:
                    newest = max(newest, version)
                    continue
                for statement in MIGRATIONS[version]:
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (version, now_ms()),
                )
                newest = max(newest, version)
            if newest:
                conn.execute("PRAGMA user_version = %d" % newest)
            # Bases creadas por RF-19/20 (versión 1 sin metadatos de revisión).
            conn.execute(
                "CREATE TABLE IF NOT EXISTS job_meta ("
                "job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, "
                "fingerprint TEXT, result_json TEXT)"
            )
            # RF-34: mediciones de habla por turno en bases anteriores, sin subir
            # SCHEMA_VERSION (igual que job_meta).
            conn.execute(
                "CREATE TABLE IF NOT EXISTS speech_measurements ("
                "session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, "
                "position INTEGER NOT NULL CHECK (position >= 0), "
                "algorithm_version INTEGER NOT NULL CHECK (algorithm_version >= 1), "
                "quality TEXT NOT NULL, "
                "valid INTEGER NOT NULL CHECK (valid IN (0, 1)), "
                "metrics TEXT NOT NULL, "
                "created_at INTEGER NOT NULL, "
                "updated_at INTEGER NOT NULL, "
                "PRIMARY KEY (session_id, position))"
            )
            # RF-36: referencia oral inicial en bases anteriores, sin subir
            # SCHEMA_VERSION (igual que job_meta y speech_measurements).
            conn.execute(
                "CREATE TABLE IF NOT EXISTS oral_evaluations ("
                "id TEXT PRIMARY KEY, status TEXT NOT NULL, "
                "rubric_version TEXT NOT NULL, data TEXT NOT NULL, "
                "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, "
                "version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1))"
            )
            # RF-24: evidencias trazables de recuperación de expresiones y
            # metadatos opcionales en sesiones/tarjetas sin cambiar SCHEMA_VERSION.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS evidence ("
                "id TEXT PRIMARY KEY, "
                "card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE, "
                "phrase TEXT NOT NULL DEFAULT '', "
                "kind TEXT NOT NULL CHECK (kind IN ('recognition', 'assisted', 'recall', 'spontaneous')), "
                "occurred_at INTEGER NOT NULL, "
                "session_id TEXT, "
                "turn INTEGER CHECK (turn IS NULL OR turn >= 0), "
                "task_type TEXT NOT NULL DEFAULT '', "
                "max_clue INTEGER NOT NULL DEFAULT 0 CHECK (max_clue >= 0), "
                "origin TEXT NOT NULL DEFAULT '', "
                "status TEXT NOT NULL DEFAULT 'confirmed' "
                "CHECK (status IN ('confirmed', 'pending', 'dismissed')), "
                "quote TEXT NOT NULL DEFAULT '', "
                "note TEXT NOT NULL DEFAULT '', "
                "outcome TEXT, "
                "matched_text TEXT, "
                "used_expression INTEGER NOT NULL DEFAULT 1 "
                "CHECK (used_expression IN (0, 1)), "
                "created_at INTEGER NOT NULL, "
                "updated_at INTEGER NOT NULL, "
                "version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)"
                ")"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_evidence_card "
                "ON evidence(card_id, occurred_at, id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_evidence_session ON evidence(session_id)"
            )
            session_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(sessions)")
            }
            if "clues" not in session_columns:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN clues TEXT NOT NULL DEFAULT '{}'"
                )
            card_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(cards)")
            }
            if "alternatives" not in card_columns:
                conn.execute(
                    "ALTER TABLE cards ADD COLUMN alternatives TEXT NOT NULL DEFAULT '[]'"
                )
            # RF-32: referencias locales de una respuesta de Sam para abrir el
            # turno original; se guardan solo cuando existen.
            turn_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(turns)")
            }
            if "refs" not in turn_columns:
                conn.execute("ALTER TABLE turns ADD COLUMN refs TEXT")
            # RF-29: intentos de recuperación de una tarjeta con pistas graduadas.
            # Guarda pistas pedidas, primera respuesta y autoevaluación; el
            # vencimiento de la tarjeta solo cambia al finalizar una respuesta.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS recall_attempts ("
                "id TEXT PRIMARY KEY, "
                "card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE, "
                "status TEXT NOT NULL DEFAULT 'open' "
                "CHECK (status IN ('open', 'answered', 'abandoned')), "
                "first_answer TEXT NOT NULL DEFAULT '', "
                "final_answer TEXT NOT NULL DEFAULT '', "
                "max_clue INTEGER NOT NULL DEFAULT 0 CHECK (max_clue >= 0 AND max_clue <= 3), "
                "communication INTEGER NOT NULL DEFAULT 0 CHECK (communication IN (0, 1)), "
                "literal INTEGER NOT NULL DEFAULT 0 CHECK (literal IN (0, 1)), "
                "solution_shown INTEGER NOT NULL DEFAULT 0 CHECK (solution_shown IN (0, 1)), "
                "self_assessment TEXT NOT NULL DEFAULT '', "
                "outcome TEXT, "
                "evidence_id TEXT, "
                "due_before INTEGER, "
                "due_after INTEGER, "
                "level_before INTEGER, "
                "level_after INTEGER, "
                "interval_days INTEGER, "
                "created_at INTEGER NOT NULL, "
                "updated_at INTEGER NOT NULL, "
                "answered_at INTEGER, "
                "version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)"
                ")"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_recall_attempts_card "
                "ON recall_attempts(card_id, updated_at DESC, id DESC)"
            )
            # RF-30: sesiones de las actividades guiadas de Practicar. Los
            # intentos vinculados y su evaluación viven en ``data`` (JSON).
            conn.execute(
                "CREATE TABLE IF NOT EXISTS practice_sessions ("
                "id TEXT PRIMARY KEY, activity TEXT NOT NULL, "
                "task_id TEXT NOT NULL, status TEXT NOT NULL "
                "CHECK (status IN ('open', 'completed', 'abandoned')), "
                "data TEXT NOT NULL, created_at INTEGER NOT NULL, "
                "updated_at INTEGER NOT NULL, "
                "version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1))"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_practice_sessions_activity "
                "ON practice_sessions(activity, status, updated_at DESC)"
            )
            # RF-31: intentos vinculados a una revisión original (segundo intento
            # y transferencia). Los datos del intento y sus citas viven en ``data``.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS transfer_attempts ("
                "id TEXT PRIMARY KEY, review_id TEXT NOT NULL, "
                "original_session_id TEXT, kind TEXT NOT NULL "
                "CHECK (kind IN ('second_attempt', 'transfer')), "
                "status TEXT NOT NULL "
                "CHECK (status IN ('ready', 'completed', 'failed', 'abandoned')), "
                "session_id TEXT, data TEXT NOT NULL, "
                "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, "
                "version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1))"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_transfer_attempts_review "
                "ON transfer_attempts(review_id, kind, updated_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_transfer_attempts_session "
                "ON transfer_attempts(session_id)"
            )
            # RF-33: planes propuestos desde la conversación con Sam y puntos de
            # retorno idempotentes al abrir una actividad. El detalle vive en
            # ``data`` (JSON), sin cambiar SCHEMA_VERSION.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tutor_plans ("
                "id TEXT PRIMARY KEY, session_id TEXT NOT NULL DEFAULT '', "
                "status TEXT NOT NULL DEFAULT 'offered', data TEXT NOT NULL DEFAULT '{}', "
                "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, "
                "version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1))"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tutor_plans_session "
                "ON tutor_plans(session_id, updated_at DESC, id DESC)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tutor_launches ("
                "id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, "
                "session_id TEXT NOT NULL DEFAULT '', action_id TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'opened', data TEXT NOT NULL DEFAULT '{}', "
                "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, "
                "version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1), "
                "UNIQUE (plan_id, action_id))"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tutor_launches_session "
                "ON tutor_launches(session_id, updated_at DESC, id DESC)"
            )

    def schema_versions(self) -> list[int]:
        """Versiones de esquema aplicadas, en orden."""
        with self._read() as conn:
            return [row["version"] for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version ASC"
            )]

    def schema_version(self) -> int:
        versions = self.schema_versions()
        return versions[-1] if versions else 0

    # --- sesiones y turnos -------------------------------------------------

    @staticmethod
    def _session_row(conn, session_id):
        return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()

    @staticmethod
    def _turns(conn, session_id):
        rows = conn.execute(
            "SELECT position, author, content, model, ms, created_at, refs "
            "FROM turns WHERE session_id = ? ORDER BY position ASC",
            (session_id,),
        ).fetchall()
        measurements = {}
        for row in conn.execute(
            "SELECT position, metrics FROM speech_measurements WHERE session_id = ?",
            (session_id,),
        ):
            try:
                parsed = json.loads(row["metrics"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(parsed, dict):
                measurements[row["position"]] = parsed
        out = []
        for row in rows:
            item = dict(row)
            raw_refs = item.pop("refs", None)
            if raw_refs:
                try:
                    parsed = json.loads(raw_refs)
                except (TypeError, json.JSONDecodeError):
                    parsed = None
                if isinstance(parsed, dict):
                    if parsed.get("references"):
                        item["references"] = parsed["references"]
                    if parsed.get("uncertainty"):
                        item["uncertainty"] = parsed["uncertainty"]
                elif isinstance(parsed, list) and parsed:
                    item["references"] = parsed
            if row["position"] in measurements:
                item["speech"] = measurements[row["position"]]
            out.append(item)
        return out

    def _session_out(self, conn, row):
        item = dict(row)
        item["tutor"] = bool(item["tutor"])
        raw_clues = item.pop("clues", None)
        clues = _decode_clues(raw_clues)
        if clues:
            item["clues"] = clues
        item["turns"] = self._turns(conn, item["id"])
        return item

    def _save_session(self, conn, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("La sesión debe ser un objeto.")
        session_id = data.get("id")
        if session_id is None:
            session_id = uuid.uuid4().hex
        session_id = _identifier(session_id, "id")
        existing = self._session_row(conn, session_id)

        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("session", session_id, expected_version, None)
            created_at = _timestamp(data.get("created_at"))
            updated_at = _timestamp(data.get("updated_at"), created_at)
            values = {
                "id": session_id,
                "title": _text(data.get("title"), "title"),
                "kind": _text(data.get("kind"), "kind"),
                "goal": _text(data.get("goal"), "goal"),
                "role": _text(data.get("role"), "role"),
                "tutor": 1 if data.get("tutor") else 0,
                "target": _text(data.get("target"), "target"),
                "hint": _text(data.get("hint"), "hint"),
                "draft": _text(data.get("draft"), "draft"),
                "aids": _non_negative_int(data.get("aids"), "aids"),
                "status": _text(data.get("status"), "status", "open"),
                "clues": _encode_clues(data.get("clues", {})),
                "created_at": created_at,
                "updated_at": updated_at,
                "version": 1,
            }
            conn.execute(
                "INSERT INTO sessions (id, title, kind, goal, role, tutor, target, hint, "
                "draft, aids, status, clues, created_at, updated_at, version) "
                "VALUES (:id, :title, :kind, :goal, :role, :tutor, :target, :hint, "
                ":draft, :aids, :status, :clues, :created_at, :updated_at, :version)",
                values,
            )
            status = "created"
            version = 1
        else:
            current = existing["version"]
            if expected_version is not None and int(expected_version) != current:
                raise VersionConflict("session", session_id, expected_version, current)
            updated_at = _timestamp(data.get("updated_at"))
            values = {
                "id": session_id,
                "title": _text(data.get("title", existing["title"]), "title"),
                "kind": _text(data.get("kind", existing["kind"]), "kind"),
                "goal": _text(data.get("goal", existing["goal"]), "goal"),
                "role": _text(data.get("role", existing["role"]), "role"),
                "tutor": 1 if data.get("tutor", bool(existing["tutor"])) else 0,
                "target": _text(data.get("target", existing["target"]), "target"),
                "hint": _text(data.get("hint", existing["hint"]), "hint"),
                "draft": _text(data.get("draft", existing["draft"]), "draft"),
                "aids": _non_negative_int(
                    data.get("aids", existing["aids"]), "aids", existing["aids"]
                ),
                "status": _text(data.get("status", existing["status"]), "status"),
                "clues": (_encode_clues(data["clues"]) if "clues" in data
                          else existing["clues"]),
                "created_at": existing["created_at"],
                "updated_at": updated_at,
                "version": current + 1,
            }
            conn.execute(
                "UPDATE sessions SET title=:title, kind=:kind, goal=:goal, role=:role, "
                "tutor=:tutor, target=:target, hint=:hint, draft=:draft, aids=:aids, "
                "status=:status, clues=:clues, updated_at=:updated_at, version=:version "
                "WHERE id=:id AND version=:current",
                {**values, "current": current},
            )
            status = "updated"
            version = current + 1

        if "turns" in data or "lines" in data:
            self._replace_turns(conn, session_id, data)
        return {"id": session_id, "status": status, "version": version}

    def _replace_turns(self, conn, session_id: str, data: dict) -> None:
        if "turns" in data:
            raw_turns = data.get("turns")
            if raw_turns is None:
                raw_turns = []
            if not isinstance(raw_turns, list):
                raise InvalidRecord("Los turnos deben ser una lista ordenada.")
        else:
            raw_lines = data.get("lines")
            if not isinstance(raw_lines, list):
                raise InvalidRecord("Las líneas deben ser una lista ordenada.")
            raw_turns = [
                {
                    "author": "assistant" if index % 2 == 0 else "user",
                    "content": line,
                }
                for index, line in enumerate(raw_lines)
            ]
        old_turns = {
            row["position"]: {
                "author": row["author"],
                "content": row["content"],
                "created_at": row["created_at"],
            }
            for row in conn.execute(
                "SELECT position, author, content, created_at FROM turns "
                "WHERE session_id = ?",
                (session_id,),
            )
        }
        same_length = bool(old_turns) and len(raw_turns) == len(old_turns)
        old_measurements = {}
        for row in conn.execute(
            "SELECT position, metrics FROM speech_measurements WHERE session_id = ?",
            (session_id,),
        ):
            try:
                parsed = json.loads(row["metrics"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(parsed, dict):
                old_measurements[row["position"]] = parsed
        conn.execute("DELETE FROM speech_measurements WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
        consumed_measurements = set()
        for index, turn in enumerate(raw_turns):
            if not isinstance(turn, dict):
                raise InvalidRecord("Cada turno debe ser un objeto.")
            if "position" in turn and turn["position"] != index:
                raise InvalidRecord(
                    "La posición del turno debe coincidir con su orden en la lista."
                )
            author = turn.get("author")
            if author not in ("assistant", "user"):
                raise InvalidRecord("El autor del turno debe ser 'assistant' o 'user'.")
            content = turn.get("content", turn.get("text"))
            if not isinstance(content, str):
                raise InvalidRecord("El turno necesita un texto.")
            model = turn.get("model")
            if model is not None and not isinstance(model, str):
                raise InvalidRecord("El modelo del turno debe ser texto o nulo.")
            ms = turn.get("ms")
            if ms is not None:
                ms = _non_negative_int(ms, "ms")
            created_at = _timestamp(turn.get("created_at"))
            refs = turn.get("references", turn.get("refs"))
            uncertainty = turn.get("uncertainty")
            refs_encoded = None
            if refs is not None or uncertainty is not None:
                stored_refs = {}
                if refs:
                    if not isinstance(refs, list):
                        raise InvalidRecord("Las referencias del turno deben ser una lista.")
                    stored_refs["references"] = refs
                if uncertainty:
                    if not isinstance(uncertainty, dict):
                        raise InvalidRecord("La incertidumbre del turno debe ser un objeto.")
                    stored_refs["uncertainty"] = uncertainty
                if stored_refs:
                    try:
                        refs_encoded = json.dumps(stored_refs, ensure_ascii=False)
                    except (TypeError, ValueError) as exc:
                        raise InvalidRecord("Las referencias del turno no son JSON válido.") from exc
            conn.execute(
                "INSERT INTO turns (session_id, position, author, content, model, ms, "
                "created_at, refs) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, index, author, content, model, ms, created_at, refs_encoded),
            )
            if author != "user":
                continue
            measurement = None
            supplied = turn.get("speech")
            if isinstance(supplied, dict):
                measurement = speech.accepted(supplied, content, turn_id=index)
            elif old_measurements:
                # Editar solo el texto conserva los silencios y recalcula el numerador.
                # Si la lista encoge o cambia de posición (deshacer un turno), una
                # medición antigua solo se reutiliza para el mismo turno por texto;
                # nunca se reasigna a otro turno por el índice.
                source = None
                if (same_length
                        and old_turns.get(index, {}).get("author") == "user"
                        and index in old_measurements
                        and index not in consumed_measurements):
                    source = index
                else:
                    candidates = [
                        position for position in sorted(old_measurements)
                        if position not in consumed_measurements
                        and old_turns.get(position, {}).get("author") == "user"
                        and old_turns.get(position, {}).get("content") == content
                    ]
                    if candidates:
                        same_index = [position for position in candidates
                                      if position == index]
                        if same_index:
                            source = same_index[0]
                        else:
                            same_time = [
                                position for position in candidates
                                if created_at is not None
                                and old_turns.get(position, {}).get("created_at")
                                == created_at
                            ]
                            source = (same_time or candidates)[0]
                if source is not None:
                    consumed_measurements.add(source)
                    measurement = speech.accepted(
                        old_measurements[source], content, turn_id=index
                    )
            if measurement is not None:
                self._write_measurement(conn, session_id, index, measurement)

    @staticmethod
    def _write_measurement(conn, session_id: str, position: int, measurement: dict,
                           created_at=None) -> dict:
        stamp = now_ms()
        row = conn.execute(
            "SELECT created_at FROM speech_measurements "
            "WHERE session_id = ? AND position = ?",
            (session_id, position),
        ).fetchone()
        created = created_at if created_at is not None else (
            row["created_at"] if row is not None else stamp
        )
        values = {
            "session_id": session_id,
            "position": position,
            "algorithm_version": measurement["algorithm_version"],
            "quality": measurement["quality"],
            "valid": 1 if measurement["valid"] else 0,
            "metrics": json.dumps(measurement, ensure_ascii=False),
            "created_at": created,
            "updated_at": stamp,
        }
        conn.execute(
            "INSERT INTO speech_measurements (session_id, position, algorithm_version, "
            "quality, valid, metrics, created_at, updated_at) "
            "VALUES (:session_id, :position, :algorithm_version, :quality, :valid, "
            ":metrics, :created_at, :updated_at) "
            "ON CONFLICT(session_id, position) DO UPDATE SET "
            "algorithm_version = excluded.algorithm_version, "
            "quality = excluded.quality, valid = excluded.valid, "
            "metrics = excluded.metrics, updated_at = excluded.updated_at",
            values,
        )
        return values

    @staticmethod
    def _measurement_out(row) -> dict:
        item = dict(row)
        item["valid"] = bool(item.get("valid"))
        item["turn_id"] = item.get("position")
        try:
            item["metrics"] = json.loads(item["metrics"]) if item.get("metrics") else {}
        except (TypeError, json.JSONDecodeError):
            item["metrics"] = {}
        return item

    def save_speech_measurement(self, session_id: str, position: int, measurement,
                                content=None) -> dict:
        """Guarda o actualiza la medición de un turno grabado del alumno."""
        session_id = _identifier(session_id, "session_id")
        position = _non_negative_int(position, "position")
        try:
            with self._write() as conn:
                turn = conn.execute(
                    "SELECT author, content FROM turns "
                    "WHERE session_id = ? AND position = ?",
                    (session_id, position),
                ).fetchone()
                if turn is None or turn["author"] != "user":
                    raise InvalidRecord(
                        "Solo los turnos grabados del alumno tienen medición."
                    )
                text = turn["content"] if content is None else _text(content, "content")
                clean = speech.accepted(measurement, text, turn_id=position)
                if clean is None:
                    raise InvalidRecord("La medición no tiene un formato válido.")
                self._write_measurement(conn, session_id, position, clean)
                row = conn.execute(
                    "SELECT * FROM speech_measurements "
                    "WHERE session_id = ? AND position = ?",
                    (session_id, position),
                ).fetchone()
                return self._measurement_out(row)
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_speech_measurement(self, session_id: str, position: int):
        with self._read() as conn:
            row = conn.execute(
                "SELECT * FROM speech_measurements "
                "WHERE session_id = ? AND position = ?",
                (session_id, position),
            ).fetchone()
            return self._measurement_out(row) if row is not None else None

    def list_speech_measurements(self, session_id=None) -> list[dict]:
        with self._read() as conn:
            if session_id is None:
                rows = conn.execute(
                    "SELECT * FROM speech_measurements "
                    "ORDER BY session_id ASC, position ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM speech_measurements WHERE session_id = ? "
                    "ORDER BY position ASC",
                    (session_id,),
                ).fetchall()
            return [self._measurement_out(row) for row in rows]

    def save_session(self, data: dict, expected_version=None) -> dict:
        """Crea o actualiza una sesión y, si trae ``turns``/``lines``, todo en una transacción."""
        try:
            with self._write() as conn:
                return self._save_session(conn, data, expected_version)
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_session(self, session_id: str):
        with self._read() as conn:
            row = self._session_row(conn, session_id)
            return self._session_out(conn, row) if row is not None else None

    def list_sessions(self, status=None) -> list[dict]:
        with self._read() as conn:
            if status is None:
                rows = conn.execute(
                    "SELECT * FROM sessions ORDER BY updated_at DESC, id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sessions WHERE status = ? "
                    "ORDER BY updated_at DESC, id ASC",
                    (status,),
                ).fetchall()
            return [self._session_out(conn, row) for row in rows]

    def delete_session(self, session_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            return cursor.rowcount > 0

    # --- preferencias ------------------------------------------------------

    @staticmethod
    def _preferences_row(conn):
        return conn.execute("SELECT * FROM preferences WHERE id = 1").fetchone()

    @staticmethod
    def _preferences_data(row) -> dict:
        if row is None:
            return {}
        try:
            data = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_preferences(self, conn, values: dict, expected_version=None) -> dict:
        if not isinstance(values, dict):
            raise InvalidRecord("Las preferencias deben ser un objeto.")
        try:
            encoded = json.dumps(values, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("Las preferencias deben poder guardarse como JSON.") from exc
        existing = self._preferences_row(conn)
        updated_at = now_ms()
        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("preferences", "1", expected_version, None)
            conn.execute(
                "INSERT INTO preferences (id, data, updated_at, version) VALUES (1, ?, ?, 1)",
                (encoded, updated_at),
            )
            return {"status": "created", "version": 1}
        current = existing["version"]
        if expected_version is not None and int(expected_version) != current:
            raise VersionConflict("preferences", "1", expected_version, current)
        conn.execute(
            "UPDATE preferences SET data = ?, updated_at = ?, version = ? WHERE id = 1",
            (encoded, updated_at, current + 1),
        )
        return {"status": "updated", "version": current + 1}

    def save_preferences(self, values: dict, expected_version=None) -> dict:
        with self._write() as conn:
            return self._save_preferences(conn, values, expected_version)

    def load_preferences(self) -> dict:
        with self._read() as conn:
            return self._preferences_data(self._preferences_row(conn))

    def preferences_version(self) -> int:
        with self._read() as conn:
            row = self._preferences_row(conn)
            return row["version"] if row is not None else 0

    # --- tarjetas ----------------------------------------------------------

    @staticmethod
    def _card_row(conn, card_id):
        return conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()

    @staticmethod
    def _card_out(row):
        item = dict(row)
        raw = item.pop("alternatives", None)
        alternatives = _decode_alternatives(raw)
        if alternatives:
            item["alternatives"] = alternatives
        return item

    def _save_card(self, conn, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("La tarjeta debe ser un objeto.")
        card_id = data.get("id")
        if card_id is None:
            card_id = uuid.uuid4().hex
        card_id = _identifier(card_id, "id")
        existing = self._card_row(conn, card_id)
        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("card", card_id, expected_version, None)
            created_at = _timestamp(data.get("created_at"))
            phrase = _text(data.get("phrase"), "phrase")
            if not phrase.strip():
                raise InvalidRecord("La tarjeta necesita una expresión.")
            values = {
                "id": card_id,
                "phrase": phrase,
                "cue": _text(data.get("cue"), "cue"),
                "level": _non_negative_int(data.get("level"), "level"),
                "uses": _non_negative_int(data.get("uses"), "uses"),
                "due": _timestamp(data.get("due")),
                "alternatives": _encode_alternatives(data.get("alternatives")),
                "created_at": created_at,
                "updated_at": _timestamp(data.get("updated_at"), created_at),
                "version": 1,
            }
            conn.execute(
                "INSERT INTO cards (id, phrase, cue, level, uses, due, alternatives, "
                "created_at, updated_at, version) VALUES (:id, :phrase, :cue, :level, "
                ":uses, :due, :alternatives, :created_at, :updated_at, :version)",
                values,
            )
            return {"id": card_id, "status": "created", "version": 1}
        current = existing["version"]
        if expected_version is not None and int(expected_version) != current:
            raise VersionConflict("card", card_id, expected_version, current)
        phrase = _text(data.get("phrase", existing["phrase"]), "phrase")
        if not phrase.strip():
            raise InvalidRecord("La tarjeta necesita una expresión.")
        values = {
            "id": card_id,
            "phrase": phrase,
            "cue": _text(data.get("cue", existing["cue"]), "cue"),
            "level": _non_negative_int(
                data.get("level", existing["level"]), "level", existing["level"]
            ),
            "uses": _non_negative_int(
                data.get("uses", existing["uses"]), "uses", existing["uses"]
            ),
            "due": _timestamp(data.get("due", existing["due"])),
            "alternatives": (_encode_alternatives(data["alternatives"])
                             if "alternatives" in data else existing["alternatives"]),
            "updated_at": _timestamp(data.get("updated_at")),
            "version": current + 1,
        }
        conn.execute(
            "UPDATE cards SET phrase=:phrase, cue=:cue, level=:level, uses=:uses, "
            "due=:due, alternatives=:alternatives, updated_at=:updated_at, "
            "version=:version WHERE id=:id AND version=:current",
            {**values, "current": current},
        )
        return {"id": card_id, "status": "updated", "version": current + 1}

    def save_card(self, data: dict, expected_version=None) -> dict:
        try:
            with self._write() as conn:
                return self._save_card(conn, data, expected_version)
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def ensure_card(self, data: dict) -> dict:
        """Guarda una tarjeta sin duplicar una expresión ya existente.

        La comparación normaliza espacios y mayúsculas. La escritura va en una
        transacción ``BEGIN IMMEDIATE`` para que dos guardados seguidos no creen
        dos filas con la misma expresión.
        """
        if not isinstance(data, dict):
            raise InvalidRecord("La tarjeta debe ser un objeto.")
        phrase = _text(data.get("phrase"), "phrase")
        if not phrase.strip():
            raise InvalidRecord("La tarjeta necesita una expresión.")
        key = " ".join(phrase.split()).casefold()
        try:
            with self._write() as conn:
                rows = conn.execute(
                    "SELECT * FROM cards ORDER BY due ASC, created_at ASC, id ASC"
                ).fetchall()
                for row in rows:
                    if " ".join(row["phrase"].split()).casefold() == key:
                        return {
                            "id": row["id"], "status": "exists",
                            "version": row["version"], "card": self._card_out(row),
                        }
                saved = self._save_card(conn, data)
                row = self._card_row(conn, saved["id"])
                return {
                    "id": saved["id"], "status": saved["status"],
                    "version": saved["version"], "card": self._card_out(row),
                }
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_card(self, card_id: str):
        with self._read() as conn:
            row = self._card_row(conn, card_id)
            return self._card_out(row) if row is not None else None

    def list_cards(self) -> list[dict]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM cards ORDER BY due ASC, created_at ASC, id ASC"
            ).fetchall()
            return [self._card_out(row) for row in rows]

    def delete_card(self, card_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM cards WHERE id = ?", (card_id,))
            return cursor.rowcount > 0

    # --- revisiones --------------------------------------------------------

    @staticmethod
    def _review_row(conn, review_id):
        return conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()

    def _save_review(self, conn, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("La revisión debe ser un objeto.")
        review_id = data.get("id")
        if review_id is None:
            review_id = uuid.uuid4().hex
        review_id = _identifier(review_id, "id")
        existing = self._review_row(conn, review_id)

        turns_count = data.get("turns_count")
        if turns_count is None and isinstance(data.get("turns"), int):
            turns_count = data.get("turns")

        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("review", review_id, expected_version, None)
            session_id = data.get("session_id")
            if session_id is None:
                raise InvalidRecord("La revisión necesita el id de su sesión.")
            session_id = _identifier(session_id, "session_id")
            items = data.get("items", [])
            if not isinstance(items, list):
                raise InvalidRecord("Los items de la revisión deben ser una lista.")
            created_at = _timestamp(data.get("created_at"))
            values = {
                "id": review_id,
                "session_id": session_id,
                "status": _text(data.get("status"), "status", "pending"),
                "goal": _text(data.get("goal"), "goal"),
                "kind": _text(data.get("kind"), "kind"),
                "title": _text(data.get("title"), "title"),
                "model": _optional_text(data.get("model"), "model"),
                "turns_count": _non_negative_int(turns_count, "turns_count"),
                "aids": _non_negative_int(data.get("aids"), "aids"),
                "strength": _text(data.get("strength"), "strength"),
                "focus": _text(data.get("focus"), "focus"),
                "next": _text(data.get("next"), "next"),
                "items": json.dumps(items, ensure_ascii=False),
                "error_code": _optional_text(data.get("error_code"), "error_code"),
                "error_detail": _optional_text(data.get("error_detail"), "error_detail"),
                "created_at": created_at,
                "updated_at": _timestamp(data.get("updated_at"), created_at),
                "version": 1,
            }
            conn.execute(
                "INSERT INTO reviews (id, session_id, status, goal, kind, title, model, "
                "turns_count, aids, strength, focus, next, items, error_code, error_detail, "
                "created_at, updated_at, version) VALUES (:id, :session_id, :status, :goal, "
                ":kind, :title, :model, :turns_count, :aids, :strength, :focus, :next, "
                ":items, :error_code, :error_detail, :created_at, :updated_at, :version)",
                values,
            )
            return {"id": review_id, "status": "created", "version": 1}

        current = existing["version"]
        if expected_version is not None and int(expected_version) != current:
            raise VersionConflict("review", review_id, expected_version, current)
        existing_items = json.loads(existing["items"]) if existing["items"] else []
        items = data.get("items", existing_items)
        if not isinstance(items, list):
            raise InvalidRecord("Los items de la revisión deben ser una lista.")
        values = {
            "id": review_id,
            "status": _text(data.get("status", existing["status"]), "status"),
            "goal": _text(data.get("goal", existing["goal"]), "goal"),
            "kind": _text(data.get("kind", existing["kind"]), "kind"),
            "title": _text(data.get("title", existing["title"]), "title"),
            "model": _optional_text(
                data["model"] if "model" in data else existing["model"], "model"
            ),
            "turns_count": _non_negative_int(
                turns_count if turns_count is not None else existing["turns_count"],
                "turns_count",
                existing["turns_count"],
            ),
            "aids": _non_negative_int(
                data.get("aids", existing["aids"]), "aids", existing["aids"]
            ),
            "strength": _text(data.get("strength", existing["strength"]), "strength"),
            "focus": _text(data.get("focus", existing["focus"]), "focus"),
            "next": _text(data.get("next", existing["next"]), "next"),
            "items": json.dumps(items, ensure_ascii=False),
            "error_code": _optional_text(
                data["error_code"] if "error_code" in data else existing["error_code"],
                "error_code",
            ),
            "error_detail": _optional_text(
                data["error_detail"] if "error_detail" in data else existing["error_detail"],
                "error_detail",
            ),
            "updated_at": _timestamp(data.get("updated_at")),
            "version": current + 1,
        }
        conn.execute(
            "UPDATE reviews SET status=:status, goal=:goal, kind=:kind, title=:title, "
            "model=:model, turns_count=:turns_count, aids=:aids, strength=:strength, "
            "focus=:focus, next=:next, items=:items, error_code=:error_code, "
            "error_detail=:error_detail, updated_at=:updated_at, version=:version "
            "WHERE id=:id AND version=:current",
            {**values, "current": current},
        )
        return {"id": review_id, "status": "updated", "version": current + 1}

    def save_review(self, data: dict, expected_version=None) -> dict:
        try:
            with self._write() as conn:
                return self._save_review(conn, data, expected_version)
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def _review_out(self, conn, row) -> dict:
        item = dict(row)
        try:
            item["items"] = json.loads(item["items"]) if item["items"] else []
        except (TypeError, json.JSONDecodeError):
            item["items"] = []
        turns = conn.execute(
            "SELECT content FROM turns WHERE session_id = ? ORDER BY position ASC",
            (item["session_id"],),
        ).fetchall()
        item["dialogue"] = [turn["content"] for turn in turns]
        job = conn.execute(
            "SELECT * FROM jobs WHERE review_id = ? "
            "ORDER BY attempt DESC, updated_at DESC, id DESC LIMIT 1",
            (item["id"],),
        ).fetchone()
        item["job"] = dict(job) if job is not None else None
        return item

    def get_review(self, review_id: str):
        with self._read() as conn:
            row = self._review_row(conn, review_id)
            return self._review_out(conn, row) if row is not None else None

    def list_reviews(self, status=None) -> list[dict]:
        with self._read() as conn:
            if status is None:
                rows = conn.execute(
                    "SELECT * FROM reviews ORDER BY updated_at DESC, created_at DESC, id DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM reviews WHERE status = ? "
                    "ORDER BY updated_at DESC, created_at DESC, id DESC",
                    (status,),
                ).fetchall()
            return [self._review_out(conn, row) for row in rows]

    def delete_review(self, review_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM reviews WHERE id = ?", (review_id,))
            return cursor.rowcount > 0

    # --- trabajos de análisis ---------------------------------------------

    @staticmethod
    def _job_row(conn, job_id):
        return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

    @staticmethod
    def _save_job_meta(conn, job_id, data: dict) -> None:
        if "fingerprint" not in data and "result_json" not in data:
            return
        row = conn.execute(
            "SELECT fingerprint, result_json FROM job_meta WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        fingerprint = (data["fingerprint"] if "fingerprint" in data
                       else (row["fingerprint"] if row is not None else None))
        result_json = (data["result_json"] if "result_json" in data
                       else (row["result_json"] if row is not None else None))
        if fingerprint is not None:
            fingerprint = _text(fingerprint, "fingerprint")
        if result_json is not None:
            result_json = _text(result_json, "result_json")
        if row is None:
            conn.execute(
                "INSERT INTO job_meta (job_id, fingerprint, result_json) VALUES (?, ?, ?)",
                (job_id, fingerprint, result_json),
            )
        else:
            conn.execute(
                "UPDATE job_meta SET fingerprint = ?, result_json = ? WHERE job_id = ?",
                (fingerprint, result_json, job_id),
            )

    def _save_job(self, conn, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("El trabajo debe ser un objeto.")
        job_id = data.get("id")
        if job_id is None:
            job_id = uuid.uuid4().hex
        job_id = _identifier(job_id, "id")
        existing = self._job_row(conn, job_id)

        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("job", job_id, expected_version, None)
            review_id = data.get("review_id")
            session_id = data.get("session_id")
            if review_id is None or session_id is None:
                raise InvalidRecord("El trabajo necesita review_id y session_id.")
            review_id = _identifier(review_id, "review_id")
            session_id = _identifier(session_id, "session_id")
            if job_id == session_id:
                raise InvalidRecord(
                    "El id del intento de análisis no puede coincidir con el de la sesión."
                )
            created_at = _timestamp(data.get("created_at"))
            values = {
                "id": job_id,
                "review_id": review_id,
                "session_id": session_id,
                "attempt": _non_negative_int(data.get("attempt"), "attempt", 1) or 1,
                "kind": _text(data.get("kind"), "kind", "review"),
                "state": _text(data.get("state"), "state", "queued"),
                "model": _optional_text(data.get("model"), "model"),
                "error_code": _optional_text(data.get("error_code"), "error_code"),
                "error_detail": _optional_text(data.get("error_detail"), "error_detail"),
                "created_at": created_at,
                "updated_at": _timestamp(data.get("updated_at"), created_at),
                "started_at": _optional_timestamp(data.get("started_at")),
                "finished_at": _optional_timestamp(data.get("finished_at")),
                "version": 1,
            }
            conn.execute(
                "INSERT INTO jobs (id, review_id, session_id, attempt, kind, state, "
                "model, error_code, error_detail, created_at, updated_at, started_at, "
                "finished_at, version) VALUES (:id, :review_id, :session_id, :attempt, "
                ":kind, :state, :model, :error_code, :error_detail, :created_at, "
                ":updated_at, :started_at, :finished_at, :version)",
                values,
            )
            self._save_job_meta(conn, job_id, data)
            return {"id": job_id, "status": "created", "version": 1}

        current = existing["version"]
        if expected_version is not None and int(expected_version) != current:
            raise VersionConflict("job", job_id, expected_version, current)
        if existing["id"] == (data.get("session_id", existing["session_id"])):
            raise InvalidRecord(
                "El id del intento de análisis no puede coincidir con el de la sesión."
            )
        values = {
            "id": job_id,
            "attempt": _non_negative_int(
                data.get("attempt", existing["attempt"]), "attempt", existing["attempt"]
            ) or existing["attempt"],
            "kind": _text(data.get("kind", existing["kind"]), "kind"),
            "state": _text(data.get("state", existing["state"]), "state"),
            "model": _optional_text(
                data["model"] if "model" in data else existing["model"], "model"
            ),
            "error_code": _optional_text(
                data["error_code"] if "error_code" in data else existing["error_code"],
                "error_code",
            ),
            "error_detail": _optional_text(
                data["error_detail"] if "error_detail" in data else existing["error_detail"],
                "error_detail",
            ),
            "updated_at": _timestamp(data.get("updated_at")),
            "started_at": _optional_timestamp(
                data["started_at"] if "started_at" in data else existing["started_at"]
            ),
            "finished_at": _optional_timestamp(
                data["finished_at"] if "finished_at" in data else existing["finished_at"]
            ),
            "version": current + 1,
        }
        conn.execute(
            "UPDATE jobs SET attempt=:attempt, kind=:kind, state=:state, model=:model, "
            "error_code=:error_code, error_detail=:error_detail, "
            "updated_at=:updated_at, started_at=:started_at, "
            "finished_at=:finished_at, version=:version "
            "WHERE id=:id AND version=:current",
            {**values, "current": current},
        )
        self._save_job_meta(conn, job_id, data)
        return {"id": job_id, "status": "updated", "version": current + 1}

    def save_job(self, data: dict, expected_version=None) -> dict:
        try:
            with self._write() as conn:
                return self._save_job(conn, data, expected_version)
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_job(self, job_id: str):
        with self._read() as conn:
            row = self._job_row(conn, job_id)
            return dict(row) if row is not None else None

    def get_job_fingerprint(self, job_id: str):
        """Huella guardada de la petición que creó el trabajo, o None."""
        with self._read() as conn:
            row = conn.execute(
                "SELECT fingerprint FROM job_meta WHERE job_id = ?", (job_id,)
            ).fetchone()
            return row["fingerprint"] if row is not None else None

    def set_job_fingerprint(self, job_id: str, fingerprint: str) -> bool:
        fingerprint = _text(fingerprint, "fingerprint")
        with self._write() as conn:
            if self._job_row(conn, job_id) is None:
                return False
            row = conn.execute(
                "SELECT job_id FROM job_meta WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO job_meta (job_id, fingerprint) VALUES (?, ?)",
                    (job_id, fingerprint),
                )
            else:
                conn.execute(
                    "UPDATE job_meta SET fingerprint = ? WHERE job_id = ?",
                    (fingerprint, job_id),
                )
            return True

    def get_job_result(self, job_id: str):
        """Resultado original guardado para un trabajo terminado, o None."""
        with self._read() as conn:
            row = conn.execute(
                "SELECT result_json FROM job_meta WHERE job_id = ?", (job_id,)
            ).fetchone()
        if row is None or row["result_json"] is None:
            return None
        try:
            return json.loads(row["result_json"])
        except (TypeError, json.JSONDecodeError):
            return None

    def list_jobs(self, review_id=None) -> list[dict]:
        with self._read() as conn:
            if review_id is None:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at ASC, id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE review_id = ? "
                    "ORDER BY attempt ASC, created_at ASC, id ASC",
                    (review_id,),
                ).fetchall()
            return [dict(row) for row in rows]

    def delete_job(self, job_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cursor.rowcount > 0

    # --- evidencias de recuperación (RF-24) -------------------------------

    @staticmethod
    def _evidence_row(conn, evidence_id):
        return conn.execute(
            "SELECT * FROM evidence WHERE id = ?", (evidence_id,)
        ).fetchone()

    @staticmethod
    def _evidence_out(row) -> dict:
        item = dict(row)
        item["used_expression"] = bool(item.get("used_expression", 1))
        return item

    def _save_evidence(self, conn, data: dict, expected_version=None,
                       dedupe=False) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("La evidencia debe ser un objeto.")
        evidence_id = data.get("id")
        if evidence_id is None:
            evidence_id = uuid.uuid4().hex
        evidence_id = _identifier(evidence_id, "id")
        existing = self._evidence_row(conn, evidence_id)
        if existing is not None and dedupe:
            return {
                "id": evidence_id, "status": "exists",
                "version": existing["version"],
            }
        card_id = data.get("card_id")
        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("evidence", evidence_id, expected_version, None)
            card_id = _identifier(card_id, "card_id")
            card_row = self._card_row(conn, card_id)
            if card_row is None:
                raise InvalidRecord("La evidencia necesita una tarjeta existente.")
            kind = data.get("kind")
            if kind not in evidence.KINDS:
                raise InvalidRecord("El tipo de evidencia no es válido.")
            status = data.get("status", "confirmed")
            if status not in evidence.STATUSES:
                raise InvalidRecord("El estado de la evidencia no es válido.")
            occurred_at = _timestamp(
                data.get("occurred_at", data.get("date")), now_ms()
            )
            created_at = _timestamp(data.get("created_at"), occurred_at)
            values = {
                "id": evidence_id,
                "card_id": card_id,
                "phrase": _text(data.get("phrase", card_row["phrase"]), "phrase"),
                "kind": kind,
                "occurred_at": occurred_at,
                "session_id": _optional_text(data.get("session_id"), "session_id"),
                "turn": _optional_turn(data.get("turn")),
                "task_type": _text(data.get("task_type"), "task_type"),
                "max_clue": _non_negative_int(data.get("max_clue"), "max_clue"),
                "origin": _text(data.get("origin"), "origin", "manual"),
                "status": status,
                "quote": _text(data.get("quote"), "quote"),
                "note": _text(data.get("note"), "note"),
                "outcome": _optional_text(data.get("outcome"), "outcome"),
                "matched_text": _optional_text(data.get("matched_text"), "matched_text"),
                "used_expression": 1 if data.get("used_expression", True) else 0,
                "created_at": created_at,
                "updated_at": _timestamp(data.get("updated_at"), created_at),
                "version": 1,
            }
            conn.execute(
                "INSERT INTO evidence (id, card_id, phrase, kind, occurred_at, "
                "session_id, turn, task_type, max_clue, origin, status, quote, note, "
                "outcome, matched_text, used_expression, created_at, updated_at, "
                "version) VALUES (:id, :card_id, :phrase, :kind, :occurred_at, "
                ":session_id, :turn, :task_type, :max_clue, :origin, :status, :quote, "
                ":note, :outcome, :matched_text, :used_expression, :created_at, "
                ":updated_at, :version)",
                values,
            )
            return {"id": evidence_id, "status": "created", "version": 1}
        current = existing["version"]
        if expected_version is not None and int(expected_version) != current:
            raise VersionConflict("evidence", evidence_id, expected_version, current)
        kind = data.get("kind", existing["kind"])
        if kind not in evidence.KINDS:
            raise InvalidRecord("El tipo de evidencia no es válido.")
        status = data.get("status", existing["status"])
        if status not in evidence.STATUSES:
            raise InvalidRecord("El estado de la evidencia no es válido.")
        values = {
            "id": evidence_id,
            "card_id": existing["card_id"],
            "phrase": _text(data.get("phrase", existing["phrase"]), "phrase"),
            "kind": kind,
            "occurred_at": _timestamp(
                data.get("occurred_at", data.get("date", existing["occurred_at"]))
            ),
            "session_id": _optional_text(
                data["session_id"] if "session_id" in data else existing["session_id"],
                "session_id",
            ),
            "turn": (_optional_turn(data["turn"]) if "turn" in data
                     else existing["turn"]),
            "task_type": _text(data.get("task_type", existing["task_type"]), "task_type"),
            "max_clue": _non_negative_int(
                data.get("max_clue", existing["max_clue"]), "max_clue",
                existing["max_clue"],
            ),
            "origin": _text(data.get("origin", existing["origin"]), "origin"),
            "status": status,
            "quote": _text(data.get("quote", existing["quote"]), "quote"),
            "note": _text(data.get("note", existing["note"]), "note"),
            "outcome": _optional_text(
                data["outcome"] if "outcome" in data else existing["outcome"],
                "outcome",
            ),
            "matched_text": _optional_text(
                data["matched_text"] if "matched_text" in data
                else existing["matched_text"], "matched_text",
            ),
            "used_expression": (1 if data.get("used_expression") else 0)
            if "used_expression" in data else existing["used_expression"],
            "updated_at": _timestamp(data.get("updated_at")),
            "version": current + 1,
        }
        conn.execute(
            "UPDATE evidence SET phrase=:phrase, kind=:kind, occurred_at=:occurred_at, "
            "session_id=:session_id, turn=:turn, task_type=:task_type, "
            "max_clue=:max_clue, origin=:origin, status=:status, quote=:quote, "
            "note=:note, outcome=:outcome, matched_text=:matched_text, "
            "used_expression=:used_expression, updated_at=:updated_at, "
            "version=:version WHERE id=:id AND version=:current",
            {**values, "current": current},
        )
        return {"id": evidence_id, "status": "updated", "version": current + 1}

    def save_evidence(self, data: dict, expected_version=None,
                      dedupe=False) -> dict:
        try:
            with self._write() as conn:
                return self._save_evidence(
                    conn, data, expected_version, dedupe=dedupe
                )
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_evidence(self, evidence_id: str):
        with self._read() as conn:
            row = self._evidence_row(conn, evidence_id)
            return self._evidence_out(row) if row is not None else None

    def list_evidence(self, card_id=None, session_id=None, status=None) -> list[dict]:
        with self._read() as conn:
            clauses = []
            params = []
            if card_id is not None:
                clauses.append("card_id = ?")
                params.append(card_id)
            if session_id is not None:
                clauses.append("session_id = ?")
                params.append(session_id)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                "SELECT * FROM evidence" + where
                + " ORDER BY occurred_at ASC, created_at ASC, id ASC",
                params,
            ).fetchall()
            return [self._evidence_out(row) for row in rows]

    def delete_evidence(self, evidence_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM evidence WHERE id = ?", (evidence_id,))
            return cursor.rowcount > 0

    # --- referencia oral inicial (RF-36) ----------------------------------

    ORAL_STATUSES = ("in_progress", "paused", "failed", "completed", "skipped")

    @staticmethod
    def _oral_evaluation_row(conn, evaluation_id):
        return conn.execute(
            "SELECT * FROM oral_evaluations WHERE id = ?", (evaluation_id,)
        ).fetchone()

    @staticmethod
    def _oral_evaluation_out(row) -> dict:
        item = dict(row)
        raw = item.pop("data", "{}")
        try:
            data = json.loads(raw) if raw else {}
        except (TypeError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.update({
            "id": item["id"],
            "status": item["status"],
            "rubric_version": item["rubric_version"],
            "created_at": item["created_at"],
            "updated_at": item["updated_at"],
            "version": item["version"],
        })
        return data

    def _save_oral_evaluation(self, conn, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("La evaluación oral debe ser un objeto.")
        evaluation_id = data.get("id")
        if evaluation_id is None:
            evaluation_id = uuid.uuid4().hex
        evaluation_id = _identifier(evaluation_id, "id")
        existing = self._oral_evaluation_row(conn, evaluation_id)
        status = data.get("status", "in_progress")
        if status not in self.ORAL_STATUSES:
            raise InvalidRecord("El estado de la evaluación oral no es válido.")
        rubric_version = _text(data.get("rubric_version"), "rubric_version", "rf-36.1")
        payload = dict(data)
        for key in ("id", "status", "rubric_version", "created_at", "updated_at",
                    "version"):
            payload.pop(key, None)
        try:
            encoded = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("La evaluación oral debe ser JSON válido.") from exc
        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("oral_evaluation", evaluation_id, expected_version, None)
            created_at = _timestamp(data.get("created_at"))
            updated_at = _timestamp(data.get("updated_at"), created_at)
            conn.execute(
                "INSERT INTO oral_evaluations (id, status, rubric_version, data, "
                "created_at, updated_at, version) VALUES (?, ?, ?, ?, ?, ?, 1)",
                (evaluation_id, status, rubric_version, encoded, created_at, updated_at),
            )
            return {"id": evaluation_id, "status": "created", "version": 1}
        current = existing["version"]
        if expected_version is not None and int(expected_version) != current:
            raise VersionConflict(
                "oral_evaluation", evaluation_id, expected_version, current
            )
        updated_at = _timestamp(data.get("updated_at"))
        conn.execute(
            "UPDATE oral_evaluations SET status = ?, rubric_version = ?, data = ?, "
            "updated_at = ?, version = ? WHERE id = ? AND version = ?",
            (status, rubric_version, encoded, updated_at, current + 1,
             evaluation_id, current),
        )
        return {"id": evaluation_id, "status": "updated", "version": current + 1}

    def save_oral_evaluation(self, data: dict, expected_version=None) -> dict:
        """Crea o actualiza una evaluación de referencia oral (RF-36)."""
        try:
            with self._write() as conn:
                return self._save_oral_evaluation(conn, data, expected_version)
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_oral_evaluation(self, evaluation_id=None):
        """La evaluación indicada o, sin id, la más reciente."""
        with self._read() as conn:
            if evaluation_id is None:
                row = conn.execute(
                    "SELECT * FROM oral_evaluations "
                    "ORDER BY updated_at DESC, created_at DESC, id DESC LIMIT 1"
                ).fetchone()
            else:
                row = self._oral_evaluation_row(conn, evaluation_id)
            return self._oral_evaluation_out(row) if row is not None else None

    def list_oral_evaluations(self) -> list[dict]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM oral_evaluations "
                "ORDER BY updated_at DESC, created_at DESC, id DESC"
            ).fetchall()
            return [self._oral_evaluation_out(row) for row in rows]

    def delete_oral_evaluation(self, evaluation_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute(
                "DELETE FROM oral_evaluations WHERE id = ?", (evaluation_id,)
            )
            return cursor.rowcount > 0

    # --- recuperación con pistas graduadas (RF-29) -------------------------

    @staticmethod
    def _recall_attempt_row(conn, attempt_id):
        return conn.execute(
            "SELECT * FROM recall_attempts WHERE id = ?", (attempt_id,)
        ).fetchone()

    @staticmethod
    def _recall_attempt_out(row) -> dict:
        item = dict(row)
        for key in ("communication", "literal", "solution_shown"):
            item[key] = bool(item.get(key))
        raw = item.get("self_assessment")
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                parsed = None
            item["self_assessment"] = parsed if isinstance(parsed, dict) else None
        else:
            item["self_assessment"] = None
        return item

    @staticmethod
    def _encode_self_assessment(value) -> str:
        if value is None:
            return ""
        if not isinstance(value, dict):
            raise InvalidRecord("La autoevaluación debe ser un objeto.")
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("La autoevaluación no es JSON válido.") from exc

    def _save_recall_attempt(self, conn, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("El intento de recuperación debe ser un objeto.")
        attempt_id = data.get("id")
        if attempt_id is None:
            attempt_id = uuid.uuid4().hex
        attempt_id = _identifier(attempt_id, "id")
        existing = self._recall_attempt_row(conn, attempt_id)
        status = data.get("status")
        if status is not None and status not in ("open", "answered", "abandoned"):
            raise InvalidRecord("El estado del intento no es válido.")
        max_clue = data.get("max_clue")
        if max_clue is not None:
            max_clue = _non_negative_int(max_clue, "max_clue")
            if max_clue > 3:
                raise InvalidRecord("La pista máxima debe estar entre 0 y 3.")
        if existing is None:
            if expected_version is not None and int(expected_version) != 0:
                raise VersionConflict("recall_attempt", attempt_id, expected_version, None)
            card_id = _identifier(data.get("card_id"), "card_id")
            if self._card_row(conn, card_id) is None:
                raise InvalidRecord("El intento necesita una tarjeta existente.")
            created_at = _timestamp(data.get("created_at"))
            values = {
                "id": attempt_id,
                "card_id": card_id,
                "status": status or "open",
                "first_answer": _text(data.get("first_answer"), "first_answer"),
                "final_answer": _text(data.get("final_answer"), "final_answer"),
                "max_clue": 0 if max_clue is None else max_clue,
                "communication": 1 if data.get("communication") else 0,
                "literal": 1 if data.get("literal") else 0,
                "solution_shown": 1 if data.get("solution_shown") else 0,
                "self_assessment": self._encode_self_assessment(data.get("self_assessment")),
                "outcome": _optional_text(data.get("outcome"), "outcome"),
                "evidence_id": _optional_text(data.get("evidence_id"), "evidence_id"),
                "due_before": (_optional_timestamp(data.get("due_before"))
                               if data.get("due_before") is not None else None),
                "due_after": (_optional_timestamp(data.get("due_after"))
                              if data.get("due_after") is not None else None),
                "level_before": (_non_negative_int(data.get("level_before"), "level_before")
                                 if data.get("level_before") is not None else None),
                "level_after": (_non_negative_int(data.get("level_after"), "level_after")
                                if data.get("level_after") is not None else None),
                "interval_days": (_non_negative_int(data.get("interval_days"), "interval_days")
                                  if data.get("interval_days") is not None else None),
                "created_at": created_at,
                "updated_at": _timestamp(data.get("updated_at"), created_at),
                "answered_at": (_optional_timestamp(data.get("answered_at"))
                                if data.get("answered_at") is not None else None),
                "version": 1,
            }
            conn.execute(
                "INSERT INTO recall_attempts (id, card_id, status, first_answer, "
                "final_answer, max_clue, communication, literal, solution_shown, "
                "self_assessment, outcome, evidence_id, due_before, due_after, "
                "level_before, level_after, interval_days, created_at, updated_at, "
                "answered_at, version) VALUES (:id, :card_id, :status, :first_answer, "
                ":final_answer, :max_clue, :communication, :literal, :solution_shown, "
                ":self_assessment, :outcome, :evidence_id, :due_before, :due_after, "
                ":level_before, :level_after, :interval_days, :created_at, :updated_at, "
                ":answered_at, :version)",
                values,
            )
            return {"id": attempt_id, "status": "created", "version": 1}
        current = existing["version"]
        if expected_version is not None and int(expected_version) != current:
            raise VersionConflict("recall_attempt", attempt_id, expected_version, current)
        self_assessment = (
            self._encode_self_assessment(data["self_assessment"])
            if "self_assessment" in data else existing["self_assessment"]
        )
        values = {
            "id": attempt_id,
            "card_id": existing["card_id"],
            "status": status or existing["status"],
            "first_answer": _text(
                data.get("first_answer", existing["first_answer"]), "first_answer"
            ),
            "final_answer": _text(
                data.get("final_answer", existing["final_answer"]), "final_answer"
            ),
            "max_clue": (max_clue if max_clue is not None else existing["max_clue"]),
            "communication": (1 if data.get("communication") else 0)
            if "communication" in data else existing["communication"],
            "literal": (1 if data.get("literal") else 0)
            if "literal" in data else existing["literal"],
            "solution_shown": (1 if data.get("solution_shown") else 0)
            if "solution_shown" in data else existing["solution_shown"],
            "self_assessment": self_assessment,
            "outcome": (_optional_text(data["outcome"], "outcome")
                        if "outcome" in data else existing["outcome"]),
            "evidence_id": (_optional_text(data["evidence_id"], "evidence_id")
                            if "evidence_id" in data else existing["evidence_id"]),
            "due_before": (_optional_timestamp(data["due_before"])
                           if "due_before" in data else existing["due_before"]),
            "due_after": (_optional_timestamp(data["due_after"])
                          if "due_after" in data else existing["due_after"]),
            "level_before": (_non_negative_int(data["level_before"], "level_before")
                             if "level_before" in data else existing["level_before"]),
            "level_after": (_non_negative_int(data["level_after"], "level_after")
                            if "level_after" in data else existing["level_after"]),
            "interval_days": (_non_negative_int(data["interval_days"], "interval_days")
                              if "interval_days" in data else existing["interval_days"]),
            "updated_at": _timestamp(data.get("updated_at")),
            "answered_at": (_optional_timestamp(data["answered_at"])
                            if "answered_at" in data else existing["answered_at"]),
            "version": current + 1,
        }
        conn.execute(
            "UPDATE recall_attempts SET status=:status, first_answer=:first_answer, "
            "final_answer=:final_answer, max_clue=:max_clue, "
            "communication=:communication, literal=:literal, "
            "solution_shown=:solution_shown, self_assessment=:self_assessment, "
            "outcome=:outcome, evidence_id=:evidence_id, due_before=:due_before, "
            "due_after=:due_after, level_before=:level_before, "
            "level_after=:level_after, interval_days=:interval_days, "
            "updated_at=:updated_at, answered_at=:answered_at, version=:version "
            "WHERE id=:id AND version=:current",
            {**values, "current": current},
        )
        return {"id": attempt_id, "status": "updated", "version": current + 1}

    def save_recall_attempt(self, data: dict, expected_version=None) -> dict:
        try:
            with self._write() as conn:
                return self._save_recall_attempt(conn, data, expected_version)
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_recall_attempt(self, attempt_id: str):
        with self._read() as conn:
            row = self._recall_attempt_row(conn, attempt_id)
            return self._recall_attempt_out(row) if row is not None else None

    def list_recall_attempts(self, card_id=None, status=None) -> list[dict]:
        with self._read() as conn:
            clauses = []
            params = []
            if card_id is not None:
                clauses.append("card_id = ?")
                params.append(card_id)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                "SELECT * FROM recall_attempts" + where
                + " ORDER BY updated_at DESC, created_at DESC, id DESC",
                params,
            ).fetchall()
            return [self._recall_attempt_out(row) for row in rows]

    def delete_recall_attempt(self, attempt_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute(
                "DELETE FROM recall_attempts WHERE id = ?", (attempt_id,)
            )
            return cursor.rowcount > 0

    def finalize_recall(self, attempt_id: str, attempt_data: dict, card_data: dict,
                        evidence_data: dict, card_expected_version=None) -> dict:
        """Cierra un intento, actualiza vencimiento y guarda evidencia en una transacción.

        Repetir el mismo intento ya cerrado devuelve el resultado original sin
        volver a tocar la tarjeta ni duplicar la evidencia.
        """
        try:
            with self._write() as conn:
                row = self._recall_attempt_row(conn, attempt_id)
                if row is None:
                    raise InvalidRecord("No existe el intento de recuperación.")
                if row["status"] == "answered":
                    evidence_row = self._evidence_row(conn, row["evidence_id"])
                    card_row = self._card_row(conn, row["card_id"])
                    return {
                        "status": "exists",
                        "attempt": self._recall_attempt_out(row),
                        "card": self._card_out(card_row) if card_row is not None else None,
                        "evidence": (self._evidence_out(evidence_row)
                                     if evidence_row is not None else None),
                        "evidence_created": False,
                    }
                saved_attempt = self._save_recall_attempt(
                    conn, attempt_data, expected_version=row["version"]
                )
                saved_card = self._save_card(
                    conn, card_data, expected_version=card_expected_version
                )
                saved_evidence = self._save_evidence(
                    conn, evidence_data, dedupe=True
                )
                attempt_row = self._recall_attempt_row(conn, saved_attempt["id"])
                card_row = self._card_row(conn, card_data["id"])
                evidence_row = self._evidence_row(conn, saved_evidence["id"])
                return {
                    "status": "finalized",
                    "attempt": self._recall_attempt_out(attempt_row),
                    "card": self._card_out(card_row) if card_row is not None else None,
                    "card_version": saved_card["version"],
                    "evidence": (self._evidence_out(evidence_row)
                                 if evidence_row is not None else None),
                    "evidence_created": saved_evidence["status"] == "created",
                }
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    # --- actividades guiadas (RF-30) --------------------------------------

    PRACTICE_STATUSES = ("open", "completed", "abandoned")

    @staticmethod
    def _practice_session_row(conn, session_id):
        return conn.execute(
            "SELECT * FROM practice_sessions WHERE id = ?", (session_id,)
        ).fetchone()

    @staticmethod
    def _practice_session_out(row) -> dict:
        item = dict(row)
        raw = item.pop("data", "{}")
        try:
            data = json.loads(raw) if raw else {}
        except (TypeError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.update({
            "id": item["id"],
            "activity": item["activity"],
            "task_id": item["task_id"],
            "status": item["status"],
            "created_at": item["created_at"],
            "updated_at": item["updated_at"],
            "version": item["version"],
        })
        return data

    def save_practice_session(self, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("La actividad guiada debe ser un objeto.")
        session_id = data.get("id")
        if session_id is None:
            session_id = uuid.uuid4().hex
        session_id = _identifier(session_id, "id")
        activity = _text(data.get("activity"), "activity")
        task_id = _text(data.get("task_id"), "task_id")
        if not activity or not task_id:
            raise InvalidRecord("La actividad guiada necesita activity y task_id.")
        status = data.get("status", "open")
        if status not in self.PRACTICE_STATUSES:
            raise InvalidRecord("El estado de la actividad guiada no es válido.")
        payload = dict(data)
        for key in ("id", "activity", "task_id", "status", "created_at",
                    "updated_at", "version"):
            payload.pop(key, None)
        try:
            encoded = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("La actividad guiada debe ser JSON válido.") from exc
        try:
            with self._write() as conn:
                existing = self._practice_session_row(conn, session_id)
                if existing is None:
                    if expected_version is not None and int(expected_version) != 0:
                        raise VersionConflict("practice_session", session_id,
                                              expected_version, None)
                    created_at = _timestamp(data.get("created_at"))
                    updated_at = _timestamp(data.get("updated_at"), created_at)
                    conn.execute(
                        "INSERT INTO practice_sessions (id, activity, task_id, status, "
                        "data, created_at, updated_at, version) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                        (session_id, activity, task_id, status, encoded,
                         created_at, updated_at),
                    )
                    return {"id": session_id, "status": "created", "version": 1}
                current = existing["version"]
                if expected_version is not None and int(expected_version) != current:
                    raise VersionConflict("practice_session", session_id,
                                          expected_version, current)
                updated_at = _timestamp(data.get("updated_at"))
                conn.execute(
                    "UPDATE practice_sessions SET activity = ?, task_id = ?, "
                    "status = ?, data = ?, updated_at = ?, version = ? "
                    "WHERE id = ? AND version = ?",
                    (activity, task_id, status, encoded, updated_at,
                     current + 1, session_id, current),
                )
                return {"id": session_id, "status": "updated",
                        "version": current + 1}
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_practice_session(self, session_id: str):
        with self._read() as conn:
            row = self._practice_session_row(conn, session_id)
            return self._practice_session_out(row) if row is not None else None

    def list_practice_sessions(self, status=None, activity=None) -> list[dict]:
        with self._read() as conn:
            clauses = []
            params = []
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            if activity is not None:
                clauses.append("activity = ?")
                params.append(activity)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                "SELECT * FROM practice_sessions" + where
                + " ORDER BY updated_at DESC, created_at DESC, id DESC",
                params,
            ).fetchall()
            return [self._practice_session_out(row) for row in rows]

    def delete_practice_session(self, session_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute(
                "DELETE FROM practice_sessions WHERE id = ?", (session_id,)
            )
            return cursor.rowcount > 0

    # --- segundo intento y transferencia (RF-31) --------------------------

    TRANSFER_KINDS = ("second_attempt", "transfer")
    TRANSFER_STATUSES = ("ready", "completed", "failed", "abandoned")

    @staticmethod
    def _transfer_attempt_row(conn, attempt_id):
        return conn.execute(
            "SELECT * FROM transfer_attempts WHERE id = ?", (attempt_id,)
        ).fetchone()

    @staticmethod
    def _transfer_attempt_out(row) -> dict:
        item = dict(row)
        raw = item.pop("data", "{}")
        try:
            data = json.loads(raw) if raw else {}
        except (TypeError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.update({
            "id": item["id"],
            "review_id": item["review_id"],
            "original_session_id": item.get("original_session_id"),
            "kind": item["kind"],
            "status": item["status"],
            "session_id": item.get("session_id"),
            "created_at": item["created_at"],
            "updated_at": item["updated_at"],
            "version": item["version"],
        })
        return data

    def save_transfer_attempt(self, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("El intento vinculado debe ser un objeto.")
        attempt_id = data.get("id")
        if attempt_id is None:
            attempt_id = uuid.uuid4().hex
        attempt_id = _identifier(attempt_id, "id")
        review_id = _identifier(data.get("review_id"), "review_id")
        if review_id is None:
            raise InvalidRecord("El intento vinculado necesita review_id.")
        kind = data.get("kind")
        if kind not in self.TRANSFER_KINDS:
            raise InvalidRecord("El tipo de intento vinculado no es válido.")
        status = data.get("status", "ready")
        if status not in self.TRANSFER_STATUSES:
            raise InvalidRecord("El estado del intento vinculado no es válido.")
        original_session_id = data.get("original_session_id")
        if original_session_id is not None:
            original_session_id = _identifier(original_session_id, "original_session_id")
        session_id = data.get("session_id")
        if session_id is not None:
            session_id = _identifier(session_id, "session_id")
        payload = dict(data)
        for key in ("id", "review_id", "original_session_id", "kind", "status",
                    "session_id", "created_at", "updated_at", "version"):
            payload.pop(key, None)
        try:
            encoded = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("El intento vinculado debe ser JSON válido.") from exc
        try:
            with self._write() as conn:
                existing = self._transfer_attempt_row(conn, attempt_id)
                if existing is None:
                    if expected_version is not None and int(expected_version) != 0:
                        raise VersionConflict("transfer_attempt", attempt_id,
                                              expected_version, None)
                    created_at = _timestamp(data.get("created_at"))
                    updated_at = _timestamp(data.get("updated_at"), created_at)
                    conn.execute(
                        "INSERT INTO transfer_attempts (id, review_id, "
                        "original_session_id, kind, status, session_id, data, "
                        "created_at, updated_at, version) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                        (attempt_id, review_id, original_session_id, kind, status,
                         session_id, encoded, created_at, updated_at),
                    )
                    return {"id": attempt_id, "status": "created", "version": 1}
                current = existing["version"]
                if expected_version is not None and int(expected_version) != current:
                    raise VersionConflict("transfer_attempt", attempt_id,
                                          expected_version, current)
                updated_at = _timestamp(data.get("updated_at"))
                conn.execute(
                    "UPDATE transfer_attempts SET review_id = ?, "
                    "original_session_id = ?, kind = ?, status = ?, session_id = ?, "
                    "data = ?, updated_at = ?, version = ? "
                    "WHERE id = ? AND version = ?",
                    (review_id, original_session_id, kind, status, session_id,
                     encoded, updated_at, current + 1, attempt_id, current),
                )
                return {"id": attempt_id, "status": "updated",
                        "version": current + 1}
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_transfer_attempt(self, attempt_id: str):
        with self._read() as conn:
            row = self._transfer_attempt_row(conn, attempt_id)
            return self._transfer_attempt_out(row) if row is not None else None

    def list_transfer_attempts(self, review_id=None, session_id=None, kind=None,
                               status=None) -> list[dict]:
        with self._read() as conn:
            clauses = []
            params = []
            if review_id is not None:
                clauses.append("review_id = ?")
                params.append(review_id)
            if session_id is not None:
                clauses.append("session_id = ?")
                params.append(session_id)
            if kind is not None:
                clauses.append("kind = ?")
                params.append(kind)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                "SELECT * FROM transfer_attempts" + where
                + " ORDER BY updated_at DESC, created_at DESC, id DESC",
                params,
            ).fetchall()
            return [self._transfer_attempt_out(row) for row in rows]

    def delete_transfer_attempt(self, attempt_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute(
                "DELETE FROM transfer_attempts WHERE id = ?", (attempt_id,)
            )
            return cursor.rowcount > 0

    @staticmethod
    def _tutor_plan_row(conn, plan_id):
        return conn.execute(
            "SELECT * FROM tutor_plans WHERE id = ?", (plan_id,)
        ).fetchone()

    @staticmethod
    def _tutor_plan_out(row) -> dict:
        item = dict(row)
        raw = item.pop("data", "{}")
        try:
            data = json.loads(raw) if raw else {}
        except (TypeError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.update({
            "id": item["id"],
            "session_id": item["session_id"],
            "status": item["status"],
            "created_at": item["created_at"],
            "updated_at": item["updated_at"],
            "version": item["version"],
        })
        return data

    def save_tutor_plan(self, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("El plan de conversación debe ser un objeto.")
        plan_id = _identifier(data.get("id"), "id")
        session_id = _text(data.get("session_id"), "session_id", "")
        status = _text(data.get("status"), "status", "offered")
        if status not in self.TUTOR_PLAN_STATUSES:
            raise InvalidRecord("El estado del plan de conversación no es válido.")
        payload = dict(data)
        for key in ("id", "session_id", "status", "created_at", "updated_at", "version"):
            payload.pop(key, None)
        try:
            encoded = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("El plan de conversación debe ser JSON válido.") from exc
        try:
            with self._write() as conn:
                existing = self._tutor_plan_row(conn, plan_id)
                if existing is None:
                    if expected_version is not None and int(expected_version) != 0:
                        raise VersionConflict("tutor_plan", plan_id, expected_version, None)
                    created_at = _timestamp(data.get("created_at"))
                    updated_at = _timestamp(data.get("updated_at"), created_at)
                    conn.execute(
                        "INSERT INTO tutor_plans (id, session_id, status, data, "
                        "created_at, updated_at, version) VALUES (?, ?, ?, ?, ?, ?, 1)",
                        (plan_id, session_id, status, encoded, created_at, updated_at),
                    )
                    return {"id": plan_id, "status": "created", "version": 1}
                current = existing["version"]
                if expected_version is not None and int(expected_version) != current:
                    raise VersionConflict("tutor_plan", plan_id, expected_version, current)
                updated_at = _timestamp(data.get("updated_at"))
                conn.execute(
                    "UPDATE tutor_plans SET session_id = ?, status = ?, data = ?, "
                    "updated_at = ?, version = ? WHERE id = ? AND version = ?",
                    (session_id, status, encoded, updated_at, current + 1,
                     plan_id, current),
                )
                return {"id": plan_id, "status": "updated", "version": current + 1}
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_tutor_plan(self, plan_id: str):
        with self._read() as conn:
            row = self._tutor_plan_row(conn, plan_id)
            return self._tutor_plan_out(row) if row is not None else None

    def list_tutor_plans(self, session_id=None, status=None) -> list[dict]:
        with self._read() as conn:
            clauses = []
            params = []
            if session_id is not None:
                clauses.append("session_id = ?")
                params.append(session_id)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                "SELECT * FROM tutor_plans" + where
                + " ORDER BY updated_at DESC, created_at DESC, id DESC",
                params,
            ).fetchall()
            return [self._tutor_plan_out(row) for row in rows]

    def delete_tutor_plan(self, plan_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM tutor_plans WHERE id = ?", (plan_id,))
            return cursor.rowcount > 0

    @staticmethod
    def _tutor_launch_row(conn, launch_id):
        return conn.execute(
            "SELECT * FROM tutor_launches WHERE id = ?", (launch_id,)
        ).fetchone()

    @staticmethod
    def _tutor_launch_out(row) -> dict:
        item = dict(row)
        raw = item.pop("data", "{}")
        try:
            data = json.loads(raw) if raw else {}
        except (TypeError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.update({
            "id": item["id"],
            "plan_id": item["plan_id"],
            "session_id": item["session_id"],
            "action_id": item["action_id"],
            "status": item["status"],
            "created_at": item["created_at"],
            "updated_at": item["updated_at"],
            "version": item["version"],
        })
        return data

    def save_tutor_launch(self, data: dict, expected_version=None) -> dict:
        if not isinstance(data, dict):
            raise InvalidRecord("El lanzamiento debe ser un objeto.")
        launch_id = _identifier(data.get("id"), "id")
        plan_id = _identifier(data.get("plan_id"), "plan_id")
        action_id = _identifier(data.get("action_id"), "action_id")
        session_id = _text(data.get("session_id"), "session_id", "")
        status = _text(data.get("status"), "status", "opened")
        if status not in self.TUTOR_LAUNCH_STATUSES:
            raise InvalidRecord("El estado del lanzamiento no es válido.")
        payload = dict(data)
        for key in ("id", "plan_id", "session_id", "action_id", "status",
                    "created_at", "updated_at", "version"):
            payload.pop(key, None)
        try:
            encoded = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise InvalidRecord("El lanzamiento debe ser JSON válido.") from exc
        try:
            with self._write() as conn:
                existing = self._tutor_launch_row(conn, launch_id)
                if existing is None:
                    if expected_version is not None and int(expected_version) != 0:
                        raise VersionConflict("tutor_launch", launch_id, expected_version, None)
                    created_at = _timestamp(data.get("created_at"))
                    updated_at = _timestamp(data.get("updated_at"), created_at)
                    conn.execute(
                        "INSERT INTO tutor_launches (id, plan_id, session_id, action_id, "
                        "status, data, created_at, updated_at, version) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
                        (launch_id, plan_id, session_id, action_id, status,
                         encoded, created_at, updated_at),
                    )
                    return {"id": launch_id, "status": "created", "version": 1}
                current = existing["version"]
                if expected_version is not None and int(expected_version) != current:
                    raise VersionConflict("tutor_launch", launch_id, expected_version, current)
                updated_at = _timestamp(data.get("updated_at"))
                conn.execute(
                    "UPDATE tutor_launches SET plan_id = ?, session_id = ?, action_id = ?, "
                    "status = ?, data = ?, updated_at = ?, version = ? "
                    "WHERE id = ? AND version = ?",
                    (plan_id, session_id, action_id, status, encoded, updated_at,
                     current + 1, launch_id, current),
                )
                return {"id": launch_id, "status": "updated", "version": current + 1}
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc

    def get_tutor_launch(self, launch_id: str):
        with self._read() as conn:
            row = self._tutor_launch_row(conn, launch_id)
            return self._tutor_launch_out(row) if row is not None else None

    def find_tutor_launch(self, plan_id: str, action_id: str):
        with self._read() as conn:
            row = conn.execute(
                "SELECT * FROM tutor_launches WHERE plan_id = ? AND action_id = ?",
                (plan_id, action_id),
            ).fetchone()
            return self._tutor_launch_out(row) if row is not None else None

    def list_tutor_launches(self, plan_id=None, session_id=None, status=None) -> list[dict]:
        with self._read() as conn:
            clauses = []
            params = []
            if plan_id is not None:
                clauses.append("plan_id = ?")
                params.append(plan_id)
            if session_id is not None:
                clauses.append("session_id = ?")
                params.append(session_id)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                "SELECT * FROM tutor_launches" + where
                + " ORDER BY updated_at DESC, created_at DESC, id DESC",
                params,
            ).fetchall()
            return [self._tutor_launch_out(row) for row in rows]

    def delete_tutor_launch(self, launch_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM tutor_launches WHERE id = ?", (launch_id,))
            return cursor.rowcount > 0

    def clear_state(self) -> None:
        """Vacía todas las tablas del estudio en una sola transacción."""
        with self._write() as conn:
            conn.execute("DELETE FROM tutor_launches")
            conn.execute("DELETE FROM tutor_plans")
            conn.execute("DELETE FROM transfer_attempts")
            conn.execute("DELETE FROM practice_sessions")
            conn.execute("DELETE FROM oral_evaluations")
            conn.execute("DELETE FROM evidence")
            conn.execute("DELETE FROM recall_attempts")
            conn.execute("DELETE FROM job_meta")
            conn.execute("DELETE FROM jobs")
            conn.execute("DELETE FROM reviews")
            conn.execute("DELETE FROM speech_measurements")
            conn.execute("DELETE FROM turns")
            conn.execute("DELETE FROM cards")
            conn.execute("DELETE FROM preferences")
            conn.execute("DELETE FROM sessions")

    # --- estado completo ---------------------------------------------------

    def load_state(self) -> dict:
        """Devuelve el estado que necesita el estudio para reabrirse."""
        with self._read() as conn:
            current_row = conn.execute(
                "SELECT * FROM sessions WHERE status = 'open' "
                "ORDER BY updated_at DESC, created_at DESC, id DESC LIMIT 1"
            ).fetchone()
            current = self._session_out(conn, current_row) if current_row is not None else None
            history_rows = conn.execute(
                "SELECT * FROM reviews WHERE status = 'done' "
                "ORDER BY updated_at DESC, created_at DESC, id DESC"
            ).fetchall()
            pending_rows = conn.execute(
                "SELECT * FROM reviews WHERE status != 'done' "
                "ORDER BY updated_at DESC, created_at DESC, id DESC"
            ).fetchall()
            cards = [
                self._card_out(row)
                for row in conn.execute(
                    "SELECT * FROM cards ORDER BY due ASC, created_at ASC, id ASC"
                )
            ]
            return {
                "current": current,
                "history": [self._review_out(conn, row) for row in history_rows],
                "cards": cards,
                "preferences": self._preferences_data(self._preferences_row(conn)),
                "pending": [self._review_out(conn, row) for row in pending_rows],
            }

    def save_state(self, state: dict, expected_versions=None) -> dict:
        """Guarda un estado completo en una sola transacción.

        Las claves ausentes no borran nada. Las claves presentes hacen upsert y los
        turnos de una sesión se reemplazan solo si la sesión trae ``turns`` o ``lines``.
        """
        if not isinstance(state, dict):
            raise InvalidRecord("El estado debe ser un objeto.")
        expected = expected_versions or {}
        session_expected = expected.get("sessions") or {}
        review_expected = expected.get("reviews") or {}
        job_expected = expected.get("jobs") or {}
        card_expected = expected.get("cards") or {}
        results = {
            "current": None,
            "sessions": [],
            "cards": [],
            "preferences": None,
            "reviews": [],
            "jobs": [],
        }
        try:
            with self._write() as conn:
                current = state.get("current")
                if current is not None:
                    if not isinstance(current, dict):
                        raise InvalidRecord("La sesión abierta debe ser un objeto.")
                    sid = current.get("id")
                    expected_version = current.get(
                        "expected_version",
                        session_expected.get(sid) if sid in session_expected else None,
                    )
                    results["current"] = self._save_session(
                        conn, current, expected_version
                    )
                for session in state.get("sessions") or []:
                    if not isinstance(session, dict):
                        raise InvalidRecord("Cada sesión debe ser un objeto.")
                    sid = session.get("id")
                    expected_version = session.get(
                        "expected_version",
                        session_expected.get(sid) if sid in session_expected else None,
                    )
                    results["sessions"].append(
                        self._save_session(conn, session, expected_version)
                    )

                saved_reviews = []
                for key in ("history", "pending"):
                    for review in state.get(key) or []:
                        if not isinstance(review, dict):
                            raise InvalidRecord("Cada revisión debe ser un objeto.")
                        rid = review.get("id")
                        expected_version = review.get(
                            "expected_version",
                            review_expected.get(rid) if rid in review_expected else None,
                        )
                        saved = self._save_review(conn, review, expected_version)
                        results["reviews"].append(saved)
                        saved_reviews.append((review, saved))
                for review, saved in saved_reviews:
                    job = review.get("job")
                    if job is None:
                        continue
                    if not isinstance(job, dict):
                        raise InvalidRecord("El trabajo debe ser un objeto.")
                    job_data = dict(job)
                    job_data.setdefault("review_id", saved["id"])
                    if "session_id" not in job_data and review.get("session_id") is not None:
                        job_data["session_id"] = review["session_id"]
                    jid = job_data.get("id")
                    expected_version = job_data.get(
                        "expected_version",
                        job_expected.get(jid) if jid in job_expected else None,
                    )
                    results["jobs"].append(self._save_job(conn, job_data, expected_version))
                for job in state.get("jobs") or []:
                    if not isinstance(job, dict):
                        raise InvalidRecord("El trabajo debe ser un objeto.")
                    jid = job.get("id")
                    expected_version = job.get(
                        "expected_version",
                        job_expected.get(jid) if jid in job_expected else None,
                    )
                    results["jobs"].append(self._save_job(conn, job, expected_version))

                for card in state.get("cards") or []:
                    if not isinstance(card, dict):
                        raise InvalidRecord("La tarjeta debe ser un objeto.")
                    cid = card.get("id")
                    expected_version = card.get(
                        "expected_version",
                        card_expected.get(cid) if cid in card_expected else None,
                    )
                    results["cards"].append(self._save_card(conn, card, expected_version))

                if state.get("preferences") is not None:
                    results["preferences"] = self._save_preferences(
                        conn,
                        state["preferences"],
                        expected.get("preferences"),
                    )
        except sqlite3.IntegrityError as exc:
            raise InvalidRecord(str(exc)) from exc
        return results


def _optional_text(value, field: str):
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidRecord("El campo %s debe ser texto o nulo." % field)
    return value


def open_studio(path=None) -> StudioStore:
    """Abre el almacén (o lo crea si el directorio está vacío)."""
    store = StudioStore(path)
    store.connection()
    return store
