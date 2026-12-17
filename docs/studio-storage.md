# Almacén del estudio (RF-19)

Contrato del módulo `lib/store.py` para los hitos siguientes. Esta entrega deja el
almacén en Python; **los endpoints HTTP y la migración de `localStorage` quedan para M1B
y no se tocan aquí**.

## Fichero y esquema

`config.studio_path()` resuelve `REFIRE_DATA/studio.sqlite3`. La base se crea al abrir el
estudio y no guarda nada fuera de ese fichero: la nota del registro y `srs.json`
mantienen su ruta y su contenido.

El esquema está versionado en `schema_migrations(version, applied_at)` y en
`PRAGMA user_version`. `SCHEMA_VERSION` es `1`. Abrir dos veces un directorio vacío aplica
la migración una sola vez; las conexiones llevan `PRAGMA foreign_keys = ON`.

Tablas:

- `sessions`: sesión de conversación (`id`, `title`, `kind`, `goal`, `role`, `tutor`,
  `target`, `hint`, `draft`, `aids`, `status` `open|closed`, `created_at`, `updated_at`,
  `version`). `id` es el id de sesión que usa el navegador en `current.session`.
- `turns`: turnos de una sesión (`session_id` FK con borrado en cascada, `position`
  entero desde 0 y único por sesión, `author` `assistant|user`, `content`, `model`, `ms`,
  `created_at`). El orden del diálogo es siempre `ORDER BY position ASC`; `position`
  coincide con el índice de la lista recibida.
- `preferences`: fila única (`id = 1`) con `data` JSON, `updated_at` y `version`.
- `cards`: tarjetas de vocabulario (`id`, `phrase`, `cue`, `level`, `uses`, `due`,
  `created_at`, `updated_at`, `version`).
- `reviews`: revisión asociada a una sesión (`id`, `session_id` FK, `status`
  `pending|done|failed`, `goal`, `kind`, `title`, `model`, `turns_count`, `aids`,
  `strength`, `focus`, `next`, `items` JSON, `error_code`, `error_detail`, `created_at`,
  `updated_at`, `version`).
- `jobs`: intento de análisis (`id`, `review_id` FK, `session_id` FK, `attempt`, `kind`,
  `state` `queued|running|done|failed`, `model`, `error_code`, `error_detail`,
  `created_at`, `updated_at`, `started_at`, `finished_at`, `version`, único por
  `(review_id, attempt)`). El `id` del trabajo es el id del intento de análisis y **no**
  puede coincidir con el `session_id`; reintentar una revisión crea otro trabajo con
  `attempt` siguiente sin cambiar ni el id de sesión ni el de la revisión.

Todas las marcas de tiempo son enteros en **milisegundos** (`Date.now()`). Las fechas de
creación no cambian al actualizar; `updated_at` se guarda tal cual si viene en el registro
y, si no, se pone el reloj actual.

## Operaciones

```python
from lib import store

estudio = store.open_studio()          # o store.open_studio(ruta_explicita)
estado = estudio.load_state()          # lectura consistente
resultado = estudio.save_state(estado) # varias tablas en una transacción
estudio.close()                        # cierra la conexión del hilo actual
```

`open_studio()` crea el fichero y aplica las migraciones pendientes. Cada hilo tiene su
propia conexión (`threading.local`); cada hilo debe cerrar la suya. Todas las escrituras
usan `BEGIN IMMEDIATE` y hacen `ROLLBACK` completo si falla cualquier paso.

Operaciones de dominio (misma semántica de versión y transacciones):

- `save_session(data, expected_version=None)`, `get_session(id)`,
  `list_sessions(status=None)`, `delete_session(id)`.
- `save_preferences(values, expected_version=None)`, `load_preferences()`,
  `preferences_version()`.
- `save_card(data, expected_version=None)`, `get_card(id)`, `list_cards()`,
  `delete_card(id)`.
- `save_review(data, expected_version=None)`, `get_review(id)`,
  `list_reviews(status=None)`, `delete_review(id)`.
- `save_job(data, expected_version=None)`, `get_job(id)`, `list_jobs(review_id=None)`,
  `delete_job(id)`.

`save_session` acepta `turns` como lista de objetos `{author, content, model?, ms?,
created_at?}` o `lines` como lista de textos (paridad: índice par `assistant`, impar
`user`). Si la lista viene, reemplaza los turnos de esa sesión dentro de la misma
transacción. Si falta el `id` de una entidad, el almacén genera uno y lo devuelve.

### Creación, actualización y conflicto de versión

`save_*` distingue tres resultados:

- Si el registro no existe, lo inserta con `version = 1` y devuelve
  `{"id": ..., "status": "created", "version": 1}` (preferencias devuelve
  `{"status": "created", "version": 1}`). Pasar `expected_version=0` exige creación.
- Si existe y la versión esperada coincide (o no se pasa `expected_version`), actualiza,
  sube la versión y devuelve `status = "updated"`.
- Si existe y `expected_version` no coincide con la versión guardada, lanza
  `store.VersionConflict` (`code = "version_conflict"`) sin escribir nada. Dos escrituras
  con la misma versión esperada: la primera gana y la segunda conflictúa.

`save_state(state, expected_versions=None)` hace upsert de las claves presentes en una
única transacción; las claves ausentes no borran datos. `expected_versions` es un mapa
opcional `{"sessions": {id: version}, "cards": {...}, "reviews": {...}, "jobs": {...},
"preferences": version}`; también se acepta `expected_version` dentro de cada registro.
Orden de escritura: sesiones (`current` y `sessions`), revisiones (`history` y `pending`),
trabajos (anidados en revisiones y en `jobs`), tarjetas y preferencias.

## Forma de `load_state()`

```python
{
  "current": sesion | None,   # última sesión con status "open", con "turns"
  "history": [revision...],   # revisiones con status "done"
  "cards": [tarjeta...],
  "preferences": {...},       # dict vacío si aún no hay fila
  "pending": [revision...],   # revisiones pending o failed
}
```

Cada revisión devuelta incluye todos sus campos, `items` ya decodificado, `dialogue`
(texto de los turnos de su sesión en orden) y `job` con el último intento de análisis
(o `None`). Las tarjetas salen ordenadas por `due` ascendente; el historial y las
pendientes, de más reciente a más antigua. Un estudio recién abierto devuelve
`current=None`, listas vacías y `preferences={}`.

## Errores y límites

`StoreError` es la base; `VersionConflict` (`version_conflict`) e `InvalidRecord`
(`invalid_record`) cubren los fallos esperables. M1B decidirá el mapeo HTTP (por ejemplo
conflicto → 409), expondrá los endpoints y migrará `localStorage` (`current.session` →
`sessions.id`, `lines` → `turns`, `pending[].id` → `jobs.id`, `pending[].session` →
`sessions.id`). El flujo de `/api/report` no se toca: este módulo no escribe la nota del
registro ni `srs.json`.
