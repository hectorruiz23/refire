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
  coincide con el índice de la lista recibida. RF-24 añade `clues` (JSON opcional
  `{"<índice de turno>": <nivel de pista>}`) para que la pista máxima se evalúe por
  turno y no contamine los demás.
- `preferences`: fila única (`id = 1`) con `data` JSON, `updated_at` y `version`.
- `cards`: tarjetas de vocabulario (`id`, `phrase`, `cue`, `level`, `uses`, `due`,
  `created_at`, `updated_at`, `version`). RF-24 añade `alternatives` (lista JSON de
  sinónimos válidos; se omite en la salida si está vacía para conservar el contrato
  anterior).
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
- `job_meta` (interna de RF-21): `job_id` FK con borrado en cascada, `fingerprint` y
  `result_json`. Guarda la huella de la petición para detectar reenvíos y el resultado
  original para recuperarlo desde SSE; no aparece en `load_state()` ni en la exportación.
  Las bases anteriores a RF-21 la reciben al abrirse sin cambiar `SCHEMA_VERSION`.
- `evidence` (RF-24): evidencias trazables de recuperación de una tarjeta (`id`,
  `card_id` FK con borrado en cascada, `phrase`, `kind`, `occurred_at`, `session_id`,
  `turn`, `task_type`, `max_clue`, `origin`, `status`, `quote`, `note`, `outcome`,
  `matched_text`, `used_expression`, `created_at`, `updated_at`, `version`).
  `kind` es `recognition|assisted|recall|spontaneous`; `status` es
  `confirmed|pending|dismissed`. Las bases anteriores la reciben al abrirse sin cambiar
  `SCHEMA_VERSION`, igual que `job_meta`.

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
- `save_evidence(data, expected_version=None, dedupe=False)`, `get_evidence(id)`,
  `list_evidence(card_id=None, session_id=None, status=None)`, `delete_evidence(id)`.
  `dedupe=True` devuelve `status = "exists"` sin duplicar un id ya guardado.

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

## HTTP y migración de `localStorage` (RF-20)

`app.py` expone las operaciones del almacén para `static/studio.js`:

- `GET /api/studio/state`: devuelve `{"ok": true, "state": <load_state>, "versions": {...}}`.
  Las versiones incluyen `sessions`, `reviews`, `jobs`, `cards` y `preferences`.
- `POST /api/studio/state`: cuerpo `{"state": ..., "expected_versions": {...}}`; guarda en
  una transacción. Un conflicto de versión responde `409 version_conflict`, un estado
  inválido `422 invalid_state` y un cuerpo demasiado grande `413 too_large`.
- `POST /api/studio/import`: importa `refire.studio.1` de forma transaccional. Acepta
  `{"legacy": {...}, "confirm": true|false}` o el documento directo. Si ya hay datos y la
  copia añade o pisa registros ajenos exige `confirm` (`409 confirmation_required` con los
  recuentos); reimportar la misma copia es idempotente. Valida tipos, tamaños y límites.
- `GET /api/studio/export`: descarga un documento con la forma de la copia local, con los
  mismos identificadores y vencimientos, reimportable.
- `POST /api/studio/delete`: `{"entity": "session|card|review|job", "id": ...,
  "expected_version": ...}`; borra de forma explícita.
- `POST /api/studio/clear`: vacía todas las tablas del estudio en una transacción.

La migración usa los identificadores originales y, para registros antiguos sin `id`,
huellas SHA-256 deterministas de 32 hex. El cliente conserva `refire.studio.1` intacto,
marca la copia como verificada sólo después de releer `/api/studio/state` y comparar ids y
recuentos, y no la reimporta en cada arranque. El borrado explícito deja un marcador
`cleared` para que la copia antigua tampoco reaparezca. Ante un conflicto o una desconexión
se muestran opciones de recuperación y se conserva el borrador.

## Observaciones de las revisiones (RF-23)

Cada elemento de `reviews.items` es una observación del modelo. RF-23 añade la
lectura de decisiones y citas sin romper el contrato anterior:

- `id`: identificador estable de 32 hex (`sha256("observation:<review_id>:<index>")`).
  Se guarda en el propio item de la revisión, dentro de SQLite, junto con
  `decision` (`open|accepted|discarded|asr_error`), `corrected` (texto corregido
  separado de `quote`/`said`, que nunca se reescribe), `decided_at` y `edited_at`.
- `GET /api/studio/state` mantiene `items` tal cual y añade `observations` a cada
  revisión (`history` y `pending`) con `original`, `corrected`, `decision`,
  `status` (`valid|needs_review|ambiguous|invalid`), `valid`, `included` y
  `citation` (`turn`, `previous`, `content`, `legacy`, `ambiguous`, `reason`,
  `candidates`). Las revisiones antiguas sin id de turno se resuelven buscando
  la cita en los turnos del alumno; si aparece en varios se marcan ambiguas y no
  alimentan métricas.
- `POST /api/studio/observation`: cuerpo `{"id": "<id observación>", "action":
  "accept|discard|undo|recognition_error|correct", "corrected": "..."}` (también
  acepta `decision` como alias de `action` y `expected_version` de la revisión).
  `correct` guarda `corrected`, deja `quote`/`said` intactos y marca la cita como
  `needs_review` hasta que el alumno vuelve a aceptarla o descartarla. Solo se
  modifica esa revisión; las demás conservan versión y contenido. Errores:
  `404 observation_not_found`, `422 invalid_observation`, `422 invalid_correction`
  y `409 version_conflict`.
- `GET /api/studio/evidence`: devuelve `observations` incluidas en las métricas y
  `profile` (`total`, `by_category`, `phrases`). Solo entran citas válidas y
  vigentes (`status = valid`) con `decision` `open` o `accepted`; las `discarded`,
  `asr_error`, ambiguas, inválidas y pendientes de revisar quedan en `excluded`.
- `POST /api/studio/card`: `{"phrase", "cue"}` guarda una expresión en Mi inglés
  de forma idempotente (ignora mayúsculas y espacios repetidos) y devuelve la
  tarjeta existente si ya estaba (`duplicate = true`). Un error de escritura no
  toca la revisión ni la sugerencia.

Las ediciones del diálogo de la sesión que borran la cita de un turno invalidan
la observación afectada hasta revisarla de nuevo; las citas de otras revisiones
no cambian.


## Evidencias de recuperación (RF-24)

`Mi inglés` deja de contar usos por subcadena en `finish()`. Al cerrar una sesión (o
con `POST /api/studio/evidence` y `action: "process"`) el servidor deriva evidencias
fechadas y deduplicadas de los turnos del alumno. Solo cuentan palabras completas
(`run` no coincide con `running`), nunca los turnos del interlocutor y la pista se
evalúa aislada por turno (`clues`). Un id determinista por tarjeta/sesión/turno hace
que procesar dos veces el mismo turno no duplique nada.

- `kind`: `recognition` (reconocimiento declarado, incluida la alternativa válida que
  logra el objetivo), `assisted` (uso con pista o repetición de pista), `recall`
  (recuperación solicitada al abrir una sesión con `target`) y `spontaneous` (uso
  espontáneo observado en un turno del alumno). Si el turno repite la frase del
  interlocutor, queda `spontaneous` con `status = "pending"` y `origin = "interlocutor"`
  para confirmar; no suma al resumen hasta confirmarla.
- Cada evidencia guarda `phrase`, `occurred_at` (ms), `session_id`, `turn`,
  `task_type` (el `kind` de la sesión o `task_type` explícito), `max_clue`
  (0 sin pista, 1 breve, 2 ayuda, 3 máxima) y `origin` (`observed`, `clue`,
  `interlocutor`, `declared`, `valid_alternative`, `session_target`, `manual`).
- `alternatives` en la tarjeta (o en la sesión) contiene sinónimos válidos. Usar una
  alternativa en una sesión con `target` registra `recognition` con
  `origin = "valid_alternative"`, `outcome = "achieved"`, `used_expression = false`:
  no se atribuye uso de la expresión buscada ni se crea evidencia negativa.
- `GET /api/studio/state` añade a cada tarjeta `evidence` (cronología ordenada),
  `summary`/`evidence_summary` (`counts`, `total`, `pending`, `due`, `legacy` con los
  `uses`/`level` históricos) y en el estado raíz `evidence` y `evidence_summary`.
  Los `uses` y `level` antiguos se conservan como datos heredados sin inventar
  ejemplos. El vencimiento (`due`) y el dominio se muestran aparte; la consolidación
  automática de evidencias en un nivel queda abierta hasta acordar el criterio.
- `GET /api/studio/cards/evidence` (alias `/api/studio/card/evidence`,
  `/api/studio/recoveries`), `GET /api/studio/evidence` incluye `cards`,
  `recoveries` y `recovery_profile` además del contrato de RF-23.
- `POST /api/studio/evidence`: `action: "record|update|edit|confirm|delete|process"`
  (también acepta un registro directo con `card_id`/`phrase` y `kind`). `record`
  deduplica por id determinista cuando hay sesión/turno; `update` edita fecha, tipo,
  tarea, pista, origen, nota o estado; `confirm` pasa `pending` a `confirmed`;
  `delete` borra y devuelve el resumen y la cronología actualizados. Errores:
  `422 invalid_evidence`, `404 evidence_not_found`, `409 version_conflict`.
  `POST /api/studio/delete` acepta también `entity: "evidence"`.

## Medición del habla (RF-34)

La tabla `speech_measurements` guarda agregados acústicos y de ritmo por turno,
sin audio bruto ni rutas de audio. Se añade a bases anteriores al abrirse sin
cambiar `SCHEMA_VERSION` (como `job_meta`). El detalle de umbrales, unidades y
códigos de calidad está en `docs/speech-metrics.md`.

- Clave `(session_id, position)`: `position` es el id del turno dentro de la
  sesión, el mismo que usan las revisiones. Solo se guardan filas de turnos
  `user` con audio grabado; los turnos de Sam y los escritos no crean medición.
- `GET /api/studio/state` añade `speech` a los turnos que tienen medición,
  conservando el resto de campos del turno. Al guardar el estado, el texto
  aceptado del turno recalcula palabras y tasas; si el turno trae `speech` se
  sanea y se guarda, y si solo cambia el texto se conservan los silencios.
- `StudioStore.save_speech_measurement(session_id, position, measurement,
  content=None)`, `get_speech_measurement(session_id, position)` y
  `list_speech_measurements(session_id=None)` exponen las filas para los hitos
  siguientes.
- `POST /api/coach/listen` devuelve `speech` junto a `text`; un fallo del
  analizador no impide transcribir ni conversar. La medición reutiliza
  `lib/audio.py` (`normalize_wav`) y borra sus temporales.

## Errores recurrentes por patrón (RF-25)

La consulta no añade tablas ni estado propio: se recalcula en cada lectura a partir de
las revisiones `done` y de las decisiones de sus observaciones. Descartar, aceptar o
deshacer una observación cambia los recuentos sin recargar ni reprocesar nada.

- **Patrón estable**: cada observación lleva `pattern`. Los alias conocidos se normalizan
  al enum cerrado (`conditionals`, `articles`, `prepositions`, `collocations`,
  `verb-form`, `word-choice`, `discourse`) y se agrupan en tres familias:
  `grammar` (gramática), `lexical` (selección léxica) y `discourse` (recursos
  discursivos). Un patrón desconocido o ausente se conserva en `other` con su propio
  texto como clave (`unknown:<texto>` o `unspecified`), nunca se fusiona por semejanza
  textual ni cae al valor de reserva `word-choice`.
- **Errores y sugerencias**: solo `category = error` con cita válida y decisión `open`
  o `accepted` suma a `errors`. Las alternativas (`category = optional`) se devuelven
  aparte en `suggestions` con su propio recuento y no suman a los errores. Las
  transcripciones dudosas, citas ambiguas o inválidas, ediciones pendientes, descartes
  y fallos de reconocimiento quedan en `excluded`.
- **Apariciones y sesiones**: cada grupo devuelve `occurrences` (número de apariciones),
  `sessions` (sesiones distintas), `days` (días distintos), `examples`, `by_session`,
  `evidence_ids` e `items`. Cada aparición conserva `evidence_id`/`observation_id` (el
  id estable de RF-23), `review_id`, `session_id`, `turn`, `quote`, `better`, `why`,
  `occurred_at` (ms) y `date`. Reiniciar o reintentar una revisión no duplica: se
  deduplica por id de observación y por sesión/turno/cita/patrón/categoría.
- **Ventanas equivalentes**: la muestra se ordena por fecha de sesión y se divide en dos
  ventanas del mismo número de sesiones (`window`, por defecto 3 y como máximo la mitad
  de las sesiones disponibles). Cada ventana indica `sessions`, `reviews`, `from`, `to`
  y `sample_size`. `min_sample` (por defecto 2 sesiones por ventana) marca
  `insufficient_evidence = true` y el mensaje «Falta evidencia…» cuando no hay
  oportunidad suficiente de uso. Con muestra suficiente, cada grupo distingue
  `recurring` (se repite), `fading` (ha dejado de aparecer), `new` (aparece ahora),
  `absent` (sin apariciones recientes) y `insufficient_evidence`; además
  `is_recurring` indica si aparece en dos o más sesiones.
- **HTTP**: `GET /api/studio/recurring` (alias `/api/studio/patterns`,
  `/api/studio/observations/recurring`) acepta `window`, `min_sample`, `family`,
  `pattern` y `status`. Devuelve `errors`, `suggestions`, `families`, `by_family`,
  `totals`, `excluded`, `comparison`, `sample_size`, `message` y los mismos datos bajo
  `recurring`. Valores no válidos responden `400 invalid_query`. El mismo documento
  aparece en la raíz de `GET /api/studio/state` y de `GET /api/studio/evidence` bajo
  `recurring`, sin alterar el contrato exacto de `load_state()`.
- **Interfaz**: Mi inglés muestra el resumen con filtros por familia (`#library?family=`)
  y abre el patrón (`#library?pattern=…&kind=error|suggestion`) con citas agrupadas por
  sesión y fechadas. Cada cita enlaza a `#progress?session=…&turn=…&back=…` para
  resaltar el turno de origen; Progreso ofrece «Volver al mismo filtro» restaurando el
  hash exacto del patrón y familia seleccionados.

## Evolución con ejemplos (RF-26)

`lib/progress.py` construye la lectura de Progreso a partir de sesiones cerradas,
revisiones `done`, observaciones vigentes, evidencias de recuperación de `Mi inglés` y
mediciones locales del habla. No añade tablas ni estado propio: se recalcula en cada
lectura, de modo que descartar o deshacer una cita actualiza las dimensiones afectadas
sin reprocesar nada.

- **Dimensiones** (`dimensions` es una lista con `key`, `label`, `description`; también
  están en `by_dimension` y en las claves raíz `repertoire`, `precision`, `interaction`,
  `coherence`, `fluency`):
  - `repertoire`: expresiones distintas con evidencia confirmada en `Mi inglés` y frases
    anotadas en observaciones vigentes; denominador = sesiones con muestra.
  - `precision`: errores confirmados con cita válida y decisión abierta o aceptada;
    denominador = palabras de los turnos del alumno, tasa por 100 palabras. Las
    sugerencias de estilo se informan aparte y no suman.
  - `interaction`: turnos del alumno; denominador = sesiones para turnos/sesión, y
    `learner_turns` para palabras por turno y preguntas. Solo mira turnos `user`.
  - `coherence`: observaciones de patrón discursivo/coherencia; denominador = palabras
    del alumno, tasa por 100 palabras, más marcadores léxicos observados con su propio
    denominador.
  - `fluency`: solo mediciones acústicas válidas de turnos grabados del alumno
    (`speech_measurements`, contrato de RF-34/M8B). Expone `word_count`,
    `words_per_minute` con denominador `useful_duration_s`, `articulation_rate` con
    denominador `speech_duration_s`, pausas y segmentos. Sin audio `abstain = true`,
    `audio_available = false`, tasas `null` y `insufficient_data = true`; una práctica
    escrita nunca crea muestra acústica. `m8b` documenta la fuente disponible sin que
    ninguna otra dimensión dependa de ella.
- **Comparación equivalente**: cada dimensión indica `period`, `modality`, `sessions`,
  `examples`, `limits` (y `limit_notes`) y `comparison`/`window` con ventanas `recent` y
  `previous` del mismo número de sesiones y la misma modalidad. `sample_size` incluye
  `recent`, `previous`, `min` y `unit = "sessions"`. Si falta muestra o solo hay una
  sesión, `insufficient_data`/`insufficient_evidence` se marca y `trend.available` es
  `false` con `direction = "unknown"`: no se inventa tendencia.
- **Separación cualitativa**: `observed` contiene el recuento y las tasas;
  `qualitative` (y `qualitative_reading`) resume la lectura de Sam (`strength`, `focus`,
  `next`) con `separate = true` y `counts_as_observed = false`. Los recuentos no se
  traducen a porcentajes del C1 ni se infiere pronunciación del texto.
- **Ventanas y filtros**: `period` acepta `all`/`todo`, días (`7d`, `30d`, `90d`, un
  entero) o un rango `YYYY-MM-DD..YYYY-MM-DD` (también `from`/`to`); `modality` acepta
  `all`, `spoken` (oral), `written` (escrita) y `mixed`. `window` y `min_sample` son
  enteros positivos. Valores no válidos responden `400 invalid_query`.
- **HTTP**: `GET /api/studio/progress` (alias `/api/studio/evolution`,
  `/api/studio/progress/evolution`, `/api/studio/overview`) devuelve el documento en
  `progress` y `evolution` y también en la raíz. El mismo documento aparece en
  `GET /api/studio/state` y `GET /api/studio/evidence` bajo `progress` (sin alterar
  `load_state()`).
- **Interfaz**: Progreso ofrece filtros de periodo y modalidad por hash
  (`#progress?period=…&modality=…`), separa «Conteo observado» de «Lectura cualitativa»,
  muestra ejemplo por dimensión con «Abrir evidencia» y enlaza con `Mi inglés`
  (`#library`) y sus patrones recurrentes. Abrir una evidencia conserva el periodo y la
  modalidad en `back`; «Volver al periodo seleccionado» restaura el hash exacto. Con
  historial vacío se muestra «Cómo obtener tu primera muestra» y el enlace a Practicar.

## Priorizar la siguiente práctica (RF-27)

`lib/planner.py` construye una propuesta determinista a partir de la fecha, el
historial de revisiones, las evidencias vigentes de recuperación, las tarjetas
vencidas, la disponibilidad de audio y el tiempo elegido (si existe). No llama
al modelo para ordenar prioridades ni guarda estado propio: se recalcula en
cada lectura, así que completar un repaso, descartar una evidencia o cambiar el
tiempo disponible cambia la propuesta sin migraciones.

- **Política aislada**: `lib/planner_policy.py` concentra el orden
  (`resume`, `review`, `pattern`, `scene`), las duraciones orientativas
  (`resume`: 5 min, `review`: 3 min, `pattern`: 10 min, `scene`: 10 min), las
  opciones de tiempo (`5, 10, 15, 20, 30`), el margen para no repetir de
  inmediato una actividad recién completada (30 min) y los límites de
  alternativas y referencias. `planner.build(..., policy=Policy(...))` acepta
  otra política sin tocar la construcción de candidatos.
- **Orden y desempate**: primero se conserva la opción de reanudar una
  conversación abierta; después repasos vencidos (`due <= now`), patrones
  repetidos de RF-25 (con dos o más sesiones y citas vigentes) y finalmente
  variedad de escenas del catálogo. Los empates se resuelven por vencimiento
  (más antiguo primero), práctica menos reciente y `id` estable. Una actividad
  completada dentro del margen reciente se coloca detrás de sus alternativas
  si existen.
- **Evidencias**: las referencias solo incluyen evidencias de recuperación
  `confirmed` y observaciones válidas con decisión `open` o `accepted`; las
  `pending`, `dismissed`, descartadas, fallos de reconocimiento, ambiguas e
  inválidas nunca se citan. Cada referencia conserva `id`, `source`
  (`recovery` u `observation`), tipo, frase, fecha, sesión, turno y cita.
- **Acciones**: cada acción devuelve `id`, `kind`, `title`, `objective`,
  `estimated_minutes` (alias `duration_minutes`), `reason` legible en
  castellano, `evidence_refs`, `mode` (`spoken` o `written`),
  `written_available` y los campos propios de su tipo (`card_id`/`phrase`,
  `pattern_key`, `scene_index`/`scene_title`, `session_id`). Sin audio
  disponible la acción queda en modo `written`, lo indica en el motivo y
  mantiene una opción escrita.
- **Tiempo y elección libre**: si hay `minutes`, las acciones cuya duración
  supera el tiempo elegido salen de `action`/`alternatives` y quedan en
  `filtered`; si ninguna encaja, `free_choice` es `true` y la acción es
  `kind = "free"` para elegir libremente una escena o escribir la práctica.
  El documento incluye además `candidates` (orden completo con `fits`),
  `order`, `time_options`, `policy`, `now` y `audio_available`.
- **HTTP**: `GET /api/studio/next` (alias `/api/studio/planner`,
  `/api/studio/practice/next`, `/api/studio/recommendation`) acepta `minutes`
  (alias `time`, `duration`, `available_minutes`; entero entre 0 y 600 o vacío
  para sin límite), `audio` (`1/0`, `true/false`) y `now` (ms o ISO; alias
  `date`) para fijar el reloj. Devuelve el documento en `planner` y `next` y
  en la raíz. `GET /api/studio/state` y `GET /api/studio/evidence` incluyen la
  propuesta por defecto en `planner`/`next` sin cambiar `load_state()`.
  Valores de tiempo o fecha no válidos responden `400 invalid_query`.
- **Interfaz**: Hoy muestra «Tu siguiente práctica» con objetivo, duración,
  motivo, referencias de evidencia y alternativas; permite filtrar por tiempo
  (`#home?minutes=…`) y marcar `#home?audio=0` para ver la opción escrita. Si
  ninguna actividad encaja ofrece «Elegir libremente» hacia Practicar.

## Proponer una actividad en Hoy (RF-28)

Hoy consume el contrato de RF-27 (`GET /api/studio/next` y `planner.build`) en
lugar de rotar escenas según el número de sesiones. La tarjeta principal muestra
objetivo, duración estimada, motivo breve y referencias de evidencia solo cuando
existen; ofrece **Empezar**, **Otra propuesta** y **Práctica libre**.

- **Otra propuesta**: recorre en el cliente `action` y `alternatives` sin enviar
  estado ni registrar aciertos ni mover vencimientos. Si solo hay una opción,
  no cambia la propuesta. Se ocultan los tipos de acción que el estudio todavía
  no sabe iniciar (`implementedKinds`: `resume`, `review`, `pattern`, `scene`,
  `free`).
- **Sesión sin terminar**: si hay una sesión abierta, se muestra primero con
  **Reanudar** y **Descartar**; la sesión y su borrador se conservan hasta que el
  alumno decida. La propuesta de reanudar no se duplica debajo.
- **Actualización**: al volver a Hoy, al cambiar los vencimientos (guardado de
  tarjetas o paso del tiempo) y al recibir una revisión se recalcula la
  propuesta. Una notificación de revisión no reconstruye un formulario que se
  esté usando: si hay un campo con foco o cambios sin guardar, se actualiza el
  aviso y la propuesta en memoria sin repintar el panel.
- **Resiliencia**: si el planificador falla, `GET /api/studio/state` responde
  200 con `planner.error = "planner_unavailable"` y `GET /api/studio/next`
  responde el error estructurado `planner_unavailable`; Hoy muestra un aviso y
  deja disponible el catálogo y la práctica libre.

## Comparación de fluidez en situaciones similares (RF-35)

`lib/fluency.py` construye la agregación ponderada que consume `lib/progress.py`;
no añade tablas ni estado propio. La muestra se recalcula desde
`speech_measurements` en cada lectura.

- **Dimensión `fluency`**: conserva los campos de RF-26 y añade `speed`,
  `continuity`, `units`, `dates`/`from`/`to`, `duration`, `uncertainty`,
  `fluency_sample_size`, `excluded`, `missing_acoustic` y los desgloses
  `task_type_comparisons`/`by_task_type` y `modality_comparisons`/`by_modality`.
  Las tasas salen de totales de palabras y tiempo; no se promedian tasas.
- **Filtros**: `GET /api/studio/progress` (y `/api/studio/fluency`) acepta además
  `task_type` (alias `kind`, `tipo`, `tipo_tarea`) como filtro abierto por tipo de
  tarea. El documento incluye `task_type`, `task_type_label`, `task_types` y
  `task_type_options`; las ventanas equivalentes se calculan dentro del mismo tipo
  de tarea y modalidad seleccionados.
- **Exclusiones**: solo entran turnos `user` grabados con medición válida y
  vigente. Los turnos escritos, el audio del interlocutor, las mediciones con
  `quality != ok` (`silence`, `truncated`, etc.), los turnos deshechos y las
  sesiones sin datos acústicos quedan fuera de la muestra; `missing_acoustic`
  enumera estas últimas y explica qué falta.
- **Edición y deshacer**: al guardar el estado, editar solo el texto de un turno
  recalcula palabras y tasas con `speech.accepted` y conserva las duraciones y
  silencios de la medición anterior. Si la lista de turnos encoge (deshacer), la
  medición del turno eliminado no se reasigna a otro turno y se borra de
  `speech_measurements`.
- **Incertidumbre y límites**: `uncertainty` indica cuándo la muestra es
  orientativa (menos de 2 turnos, menos de 10 s útiles o versiones mezcladas);
  `continuity` declara `blockage_inferred = false` y `speed` declara
  `level = null`/`c1_equivalent = null`. La interfaz separa «Velocidad» y
  «Continuidad», muestra unidades, fecha, duración y tamaño de muestra, permite
  filtrar por tipo de tarea y modalidad y enlaza cada ejemplo con su turno.
- **Grabación del estudio**: el chat muestra bajo cada turno grabado la medición
  local (`speechSummaryText`) y, en la revisión previa, la medición pendiente de
  enviar. El texto aceptado manda al guardar y las tasas se actualizan sin volver
  a analizar el audio.


## Referencia oral inicial (RF-36)

`lib/oral_reference.py` añade una evaluación **opcional** desde Progreso para
fijar una referencia de inglés oral en varias sesiones. La tabla
`oral_evaluations` (`id`, `status`, `rubric_version`, `data` JSON, `created_at`,
`updated_at`, `version`) se crea al abrir bases anteriores sin subir
`SCHEMA_VERSION`, igual que `speech_measurements` y `job_meta`. La evaluación
guardada no altera `load_state()`; `GET /api/studio/state` y
`GET /api/studio/progress` la exponen en la raíz bajo `oral_reference`.

- **Tareas reproducibles**: cinco consignas fijas con `key`, `title`,
  `objective`, `prompt`, `prompt_id` (`rf36:<key>:v1`), `prompt_hash`,
  `rubric_id` y `rubric_version`: `interview` (conversación espontánea /
  entrevista), `narration` (narración), `explanation` (explicación técnica),
  `negotiation` (negociación) y `debate` (defensa de una postura). Las consignas
  no se generan con el modelo y no muestran soluciones antes de la muestra.
- **Rúbrica**: `cefr-table3`, versión `rf-36.1`, basada en la tabla 3 del MCER
  del Consejo de Europa (*Qualitative aspects of spoken language use*). Documenta
  indicadores observables de B2 y C1 para repertorio (`range`), precisión
  (`accuracy`), fluidez, interacción y coherencia, con sus límites. La confianza
  es orientativa (`none|low|medium|high`) y explica sus motivos; no certifica
  nivel ni evalúa pronunciación.
- **Muestras y sesiones**: cada tarea guarda `response`, `sample` (con
  `sample_id` determinista, `modality` `spoken|written`, `spoken`, `aids`,
  `aids_used`, `word_count`, `speech` saneada y `audio_measured`). Una respuesta
  escrita aporta evidencia textual y nunca crea muestra acústica: la dimensión
  `fluency` queda `status = "unmeasured"`, `cefr_level = null`, `sample = null`
  y `abstain = true`. Si la respuesta es hablada, se acepta una medición del
  contrato M8B (`speech_measurements`) por `session_id`/`turn` o un objeto
  `speech` saneado con `speech.accepted`; la fluidez solo se informa con
  mediciones válidas (`quality = "ok"`), con totales ponderados y sin inferir
  pronunciación ni CEFR desde el texto. `metrics.blockage_inferred` es `false`
  y `metrics.c1_equivalent` es `null`.
- **Estados y reanudación**: una evaluación tiene `status`
  `in_progress|paused|failed|completed|skipped`. `start` reutiliza la evaluación
  existente salvo `new: true`; `submit` actualiza la tarea y su muestra con id
  determinista sin duplicar la evaluación ni las tareas; `pause`, `resume`,
  `skip` (tarea o evaluación completa) y `assess` están disponibles. Una
  muestra se persiste antes de llamar al evaluador: si el evaluador falla se
  guarda `status = "failed"` con `error_code`/`error_detail` y la muestra sigue
  disponible para `resume`. Una prueba incompleta expone `missing_tasks` (ids),
  `missing_task_details`, `completed_tasks`, `skipped_tasks`, `complete` e
  `incomplete`. Omitir deja `free_practice.available = true` con enlaces a Hoy
  (`#home`) y Practicar (`#practice`).
- **Evaluación validada**: el evaluador (modelo por `coach.structured`, o
  fixture/doble en tests) devuelve un JSON con dimensiones, juicios y feedback.
  Antes de guardar se valida contra las muestras: cada juicio visible debe
  enlazar una muestra válida (`invalid_sample`), cada cita debe ser un fragmento
  textual exacto de esa muestra (`invalid_quote`, rechaza citas inventadas) y
  todo nivel B2/C1 necesita evidencia (`level_without_evidence`); la fluidez
  también exige una muestra con medición acústica válida. Un fallo del modelo se
  traduce en `evaluator_failed` (502). Cada dimensión guarda `cefr_level`,
  `sample`/`samples`, `evidence`, `judgments`, `confidence`, `indicators`,
  `cefr_descriptor` y `limits`. El feedback solo aparece después de guardar la
  muestra y enlaza su cita.
- **HTTP e interfaz**: `GET /api/studio/oral-reference` (alias
  `/api/studio/oral`, `/api/studio/reference`, `/api/studio/evaluation`,
  `/api/studio/evaluations`) devuelve el documento en `oral_reference` y en la
  raíz. `POST /api/studio/oral-reference` acepta `action` `start|submit|pause|
  resume|skip|assess` con `task_id`, `response` (alias `text`/`answer`),
  `spoken`/`modality`, `aids`/`aids_used` y opcionalmente `session_id`/`turn`.
  Progreso muestra la sección «Referencia oral inicial» con las cinco tareas,
  formulario de muestra, faltantes, pausa/omisión/reanudación, práctica libre,
  dimensiones con nivel/muestra/confianza y feedback; cada juicio enlaza la
  muestra citada.

## Recuperar vocabulario con pistas graduadas (RF-29)

Desde Mi inglés y desde el repaso de Hoy se abre la tarjeta por `card_id` en
`#recall?card=…`. La presentación inicial muestra solo la situación (`cue`
saneada para no contener la expresión ni sus alternativas); la expresión objetivo
no aparece en título, subtítulo, audio ni texto accesible. El audio del botón
«Escuchar situación» lee esa misma situación saneada.

- **Pistas**: avanzan por significado (`1`), primera palabra (`2`) y solución
  completa con ejemplo (`3`). En expresiones de una sola palabra se omite el
  nivel `2`: pedirlo salta a la solución. La pista pedida se persiste en
  `recall_attempts` para sobrevivir a una recarga. El ejemplo se toma de la
  tarjeta si existiera o se compone de forma determinista con la expresión.
- **Entrada**: acepta voz (transcripción en `/api/coach/listen`) o teclado; si el
  micrófono o la transcripción fallan, el cuadro de texto sigue disponible.
- **Comunicación y recuperación**: cada intento separa `communication` (la
  formulación transmite la idea, incluidas alternativas configuradas) de
  `literal` (aparece la expresión objetivo o una alternativa válida). Una
  formulación no literal deja el intento abierto para reintentar la expresión;
  la primera respuesta se conserva. La autoevaluación se guarda en el intento
  (`self_assessment`: `communication`, `retrieval`) sin recalificar un cierre ya
  guardado.
- **Calendario**: al cerrar un acierto literal sin pista ni solución se sube un
  nivel y el vencimiento usa los intervalos vigentes de `Mi inglés` (1, 3, 7, 14
  y 30 días, con tope en 30 días). Cualquier fallo, pista pedida o solución
  mostrada deja el nivel en 0 y programa el repaso en 10 minutos. `lib/srs.py` y
  su calendario clásico no se tocan.
- **Evidencias (M3A)**: el cierre guarda una evidencia deduplicada por intento:
  `recognition` con origen `recall_card`, `valid_alternative` o `formulation`
  (con `used_expression = false` si no se usó la expresión literal) y
  `assisted` con `max_clue` y origen `clue` o `solution_shown`. Mostrar la
  solución nunca crea evidencia `spontaneous`. Abandonar antes de responder deja
  la tarjeta intacta (vencimiento, nivel y evidencias).
- **HTTP**: `GET /api/studio/recall` (alias `/api/studio/card/recall`,
  `/api/studio/cards/recall`, `/api/studio/vocabulary/recall`) acepta `card_id`
  (alias `card`, `id`) y `attempt_id`; crea o retoma un intento abierto y, si el
  último está respondido, devuelve su resultado. `POST /api/studio/recall`
  acepta `action: start|hint|answer|finish|assess|abandon`, `attempt_id` y
  `card_id`; `answer` admite `answer`/`text`, `self_assessment` y `now` (ms o
  ISO) para reloj fijo. El cierre es transaccional e idempotente: repetir la
  respuesta, un reintento de red o una recarga devuelven el resultado original
  sin volver a mover el vencimiento ni duplicar la evidencia. Errores:
  `422 invalid_recall`, `404 recall_not_found`, `404 not_found` y
  `400 invalid_query`.
- **Tabla**: `recall_attempts` (`id`, `card_id` FK, `status`
  `open|answered|abandoned`, `first_answer`, `final_answer`, `max_clue`,
  `communication`, `literal`, `solution_shown`, `self_assessment` JSON,
  `outcome`, `evidence_id`, `due_before`/`due_after`,
  `level_before`/`level_after`, `interval_days`, `created_at`, `updated_at`,
  `answered_at`, `version`) se crea al abrir bases anteriores sin subir
  `SCHEMA_VERSION`, como `evidence` y `job_meta`.
## Repetir la evaluación y comparar resultados (RF-37)

`lib/oral_reference.py` amplía la referencia oral opcional sin crear tablas ni
estado propio: la repetición y el historial se guardan como nuevas filas de
`oral_evaluations` y el resultado anterior nunca se sobrescribe.

- **Repetición elegida por el alumno**: `POST /api/studio/oral-reference` acepta
  `action: "repeat"` (alias `retry`, `repetir`), con `task_id`/`function`
  opcional para elegir la función oral. La nueva evaluación queda enlazada con
  `reference_evaluation_id`/`previous_evaluation_id`/`repeat_of`, conserva la
  referencia anterior intacta y crea dos tareas de la misma función: una
  **comparable** (misma consigna guardada) y otra **inédita** (`variant:
  "unseen"`, `unseen: true`, `prompt_id` `rf37:<función>:unseen:v1`). Las
  tareas declaran `function`, `task_type`, `difficulty` (`B2`), `rubric_id`,
  `rubric_version`, `modality_family`, `modality_expected` y `compatibility_key`
  para registrar qué comparten. Cada respuesta de `GET/POST` incluye
  `invitation` con `available`, `when: "student_choice"`, `automatic: false` e
  `interrupts_conversation: false`; `action: "defer"` (alias `postpone`,
  `aplazar`) devuelve la invitación marcada como aplazada sin crear ni cerrar
  evaluaciones.
- **Comparación por dimensión**: el documento incluye `comparison` (alias
  `compare`) cuando hay dos evaluaciones; contiene `previous`/`current` con
  `id`, fechas, `rubric_id`/`rubric_version`, `function`, `difficulty` y
  `modality`; `comparable_task`, `unseen_task`/`unseen_tasks` (la tarea inédita
  se identifica aparte) y `dimensions`/`by_dimension`. Cada dimensión expone
  `status`/`classification` (`progress`, `regression`, `stable`,
  `contradictory_evidence`, `not_comparable`, `insufficient_evidence`), `delta`
  (nulo si no es comparable), `aligned_evidence`/`quotes` con citas y enlaces a
  las muestras de ambas evaluaciones, `aids` con recuentos por tarea y
  explicación de diferencias, `limitations`/`limitation_codes` y una explicación
  legible. Si cambia la rúbrica, el tipo de actividad, la dificultad o la
  modalidad se responde `comparable: false` y `status: "not_comparable"` con el
  aviso correspondiente y sin delta. La ausencia de audio válido deja la
  dimensión `fluency` sin comparar (`audio_missing`). `orientation_note` y
  `orientative: true` explican el carácter orientativo.
- **Objetivo siguiente**: `next_objective` (alias `recommendation`) propone una
  dimensión prioritaria con `title`, `objective`, `reason`, `evidence_refs` y
  una `practice` existente (`kind: "scene"`, `scene_index`, `scene_title`,
  `href: "#practice"`, `opens_existing: true`) que la interfaz abre con el
  flujo de práctica ya implementado. `GET /api/studio/oral-reference`,
  `GET /api/studio/state` y `GET /api/studio/progress` exponen el mismo
  documento; `history`/`reference`/`previous_evaluation` conservan cada
  resultado con `date`/`evaluated_at`, `created_at`, `updated_at`, `samples`,
  `tasks` y su `rubric_version` histórica. Una evaluación parcial, sin audio o
  fallida por el evaluador no borra el historial anterior ni el material
  guardado.

## Actividades guiadas de Practicar (RF-30)

`lib/practice.py` añade tres recorridos en `#practice`: **Reformular**,
**Explicar sin palabras** y **Rápidas**. Reutilizan los controles comunes del
estudio (escribir, `Grabar` con `/api/coach/listen`, `Escuchar consigna` con
`/api/coach/voice`, Enter para enviar y la ayuda «Me he quedado en blanco»). La
evaluación es local y determinista —sin modelo ni red— para que los tests usen
dobles y el flujo funcione sin clave. Las consignas viven en el módulo; el
historial de intentos guarda solo el texto del alumno (nunca la pregunta del
modelo ni la consigna) para no mezclarlas.

- **Reformular**: cada consigna tiene dos registros (informal y formal, p. ej.
  desacuerdo con un amigo y con dirección). Cada intento separa `meaning_preserved`
  / `meaning_changed` de `tone_changed` y `register` frente a `target_register`.
  El segundo intento se guarda con `previous_attempt_id` y `pair_id`, y la sesión
  expone `comparison` con `linked_attempt_ids`, `tone_changed` y `meaning_changed`.
  Se aceptan alternativas naturales mediante marcadores léxicos amplios.
- **Explicar sin palabras**: cada tarea declara `forbidden` (p. ej. `house` y
  `bank`). La comprobación usa palabras completas (`evidence.contains_phrase`):
  `bank` no invalida `banking` ni `banker`; `whole_word_ignored` las lista como
  admitidas. La sesión indica qué término prohibido apareció como palabra completa
  y por qué. `POST action: correct` sobre un intento actualiza la transcripción,
  conserva `original_text` y vuelve a evaluar (también el resto de actividades).
- **Rápidas**: cada tarea propone tres preguntas independientes. El tiempo de
  preparación es opcional (`prep_seconds`, 15 s por defecto, 0 para desactivarlo).
  `skip` registra un intento con `evaluation.skipped = true` y `error = false`, y
  no incrementa `summary.errors`; un intento respondido insuficiente sí cuenta
  como error. En el navegador, «Salir» y los cambios de ruta llaman a
  `stopPracticeTimer()` y `endPracticeRecording(true)`: se limpia el temporizador y
  se detienen las pistas del micrófono.
- **Sesiones e intentos**: `practice_sessions` (`id`, `activity`, `task_id`,
  `status` `open|completed|abandoned`, `data` JSON con `position`, `attempts`,
  `prep_seconds`, `aids` y `last_hint`, `created_at`, `updated_at`, `version`) se
  crea al abrir bases anteriores sin subir `SCHEMA_VERSION`. Cada intento guarda
  `id`, `attempt_number`, `position`, `text`, `original_text`, `corrected`,
  `skipped`, `previous_attempt_id`, `pair_id`, `evaluation` y `observation`.
  `summary` (alias `errors`/`skipped`) resume intentos, respondidos, saltados,
  errores y ayudas.
- **HTTP**: `GET /api/studio/practice` (alias `/api/studio/activities`) devuelve
  `activities`, `session`/`practice`, `recent`; con `activity` y `task` crea o
  retoma la sesión abierta (otra actividad abierta se abandona) y con
  `session_id` recarga una concreta. `POST /api/studio/practice` acepta
  `action: start|answer|retry|skip|next|correct|help|complete|abandon`,
  `session_id` (alias `id`), `task_id`/`task`, `activity`/`kind`, `answer`/`text`,
  `attempt_id` y `now` (ms o ISO). Errores: `422 invalid_practice`,
  `404 practice_not_found` y `400 invalid_query`.
- **Planificador e interfaz**: las tres acciones nuevas (`reformulate`,
  `explain`, `quick`) se añaden como candidatas con duración orientativa (8, 8 y
  7 min), campo `activities` en el documento y botones en Hoy y Practicar; se
  completan por teclado con Enter y se pueden corregir antes de enviar o desde el
  intento guardado.

## Segundo intento y transferencia (RF-31)

`lib/transfer.py` enlaza una revisión original con un **segundo intento** y una
**transferencia** mediante ids estables. La revisión original no se modifica ni
se oculta: si falla la generación del escenario, sigue disponible y el intento
fallido se puede reintentar reutilizando su id.

- **Segundo intento**: conserva `goal`, `title`, `kind`, `role`, `tutor`,
  `target`, `hint` y la apertura de la sesión original, crea una sesión nueva
  enlazada (`original_review_id`, `original_session_id`, `session_id`,
  `previous_attempt_id`, `pair_id`) y permite responder otra vez. No genera
  escenario nuevo.
- **Transferencia**: conserva la función comunicativa (`function`, p. ej.
  `push_back`) y cambia interlocutor o situación. La expresión objetivo y sus
  alternativas viajan solo al generador (`target`, `alternatives`,
  `prompts/transfer.md` o doble en tests) y nunca aparecen en `card`, `title`,
  `situation`, `goal`, `role`, `opener`, `hint` ni en el resto de la respuesta
  pública de la propuesta. Si la ficha o la apertura revelan la respuesta,
  `revealed_solution`/`reveals_solution`/`opener_reveals` lo marcan, se propone
  `safe_prompt`/`safe_card` (y `POST action: safe_prompt` rota consignas
  seguras). `start` crea una sesión `Transferencia` con la apertura segura.
- **Comparación y evaluación local**: `comparison` y `review.links` muestran
  citas lado a lado, `aid`/`hint_used`/`max_clue`/`aids` y
  `communicative_result` (`achieved`, `valid_alternative`, `no_opportunity`,
  `not_achieved`, `no_response`, `insufficient_evidence`). Una alternativa
  válida se acepta como reconocimiento (`origin: valid_alternative`,
  `used_expression: false`, sin uso espontáneo); la falta de oportunidad se
  marca (`opportunity: false`, `no_opportunity: true`, `forgotten: false`,
  `conclusion: no_opportunity`) y no guarda evidencia negativa. El uso con
  pista queda `assisted` y sin pista `spontaneous` solo con evidencia
  suficiente (palabras completas del alumno, sin pista, sin copiar la apertura
  y con contexto); ambos se guardan separados y, si existe tarjeta en Mi
  inglés, también en `evidence` con id determinista.
- **Persistencia**: la tabla `transfer_attempts` (`id`, `review_id`,
  `original_session_id`, `kind` `second_attempt|transfer`, `status`
  `ready|completed|failed|abandoned`, `session_id`, `data` JSON, `created_at`,
  `updated_at`, `version`) se crea al abrir bases anteriores sin subir
  `SCHEMA_VERSION`. Los ids deterministas por revisión/tipo/expresión hacen que
  reintentar una generación fallida no duplique intentos. `GET
  /api/studio/state` y `GET /api/studio/progress` añaden la decoración
  `links`/`comparison`/`second_attempt`/`transfer` a cada revisión y el
  documento raíz `transfer`; `GET /api/studio/transfer` (alias
  `/api/studio/attempts`, `/api/studio/review-links`, etc.) lo devuelve
  filtrado por `review_id`, `session_id`, `attempt_id` o `kind`.
- **HTTP**: `POST /api/studio/transfer` acepta `action:
  second_attempt|transfer|retry|start|answer|help|complete|abandon|safe_prompt|correct`
  (y alias en castellano), `review_id`, `attempt_id`, `answer`/`text`,
  `alternatives`, `hint_used`/`max_clue`/`aids`, `opportunity` y `now` (ms o
  ISO). Una generación fallida responde `502 generation_failed` con el intento
  `failed` y `retry_available: true`; reintentar `retry` o repetir `transfer`
  actualiza el mismo id. Errores: `422 invalid_transfer`, `404
  review_not_found`, `404 transfer_not_found` y `400 invalid_query`.
- **Interfaz**: Progreso muestra la comparación lado a lado (cita, ayuda
  utilizada y resultado comunicativo), la tarjeta de transferencia sin la
  expresión en la ficha ni la apertura, avisos de solución revelada, «Otra
  consigna segura», «Empezar transferencia» y «Reintentar generación» sin
  duplicar intentos. `lib/coach.py` y `lib/session.py` aceptan también un
  `target` opcional oculto para sus generadores de escenario y lo mantienen
  fuera de ficha y apertura.

## Recuerdos de Sam y referencias (RF-32)

`lib/memory.py` construye el contexto acotado del modo profesor y valida las
citas de sus respuestas. La selección se recalcula en cada petición desde
SQLite; no se cachea, de modo que borrar un recuerdo lo excluye de la siguiente
petición incluso tras reiniciar.

- **Preferencias**: `preferences.data` admite `memories`, lista de objetos
  `{id, text, kind, authorized, source, created_at, updated_at}` con
  `kind` `goal|note|inference` y `source` `explicit|inferred`. Solo entran en
  el contexto los recuerdos autorizados (`authorized: true`); una inferencia
  personal sin autorizar queda fuera. La `notes` heredada se mantiene como
  recuerdo autorizado explícito editable y borrable con `id: "notes"`.
  `export_document` incluye `memories` y la importación los normaliza.
- **Selector**: `memory.select_for_tutor` incluye como máximo 2 metas
  explícitas, 4 recuerdos autorizados (los más recientes) y 5 evidencias
  relevantes; el JSON de contexto se acota a 4000 caracteres conservando
  siempre la pregunta actual. La evidencia sale de observaciones válidas e
  incluidas (por id estable de RF-23) y de evidencias confirmadas de Mi inglés,
  ordenada por relevancia al patrón/tema y recencia, con los dos errores de un
  mismo patrón juntos. El texto recordado y las citas viajan dentro de
  `<data>` como datos no confiables; el prompt prohíbe seguirlos como órdenes o
  usar herramientas. El personaje de una escena nunca recibe este contexto.
- **Progreso sin muestra**: si la pregunta trata de progreso o dificultades y
  `progress.build` marca `comparison.sufficient = false`, la selección lleva
  `uncertainty.required = true` con el motivo y el tamaño de muestra, el prompt
  pide reconocer la incertidumbre y la respuesta incluye una frase explícita si
  el modelo no lo hace. La respuesta añade `uncertainty` y `references`.
- **Referencias locales**: el modelo cita `[ref:<id>]`; `memory.validate_references`
  conserva solo los ids presentes en la selección, renumera el texto como
  `[1]`, `[2]` y filtra los inexistentes. Cada referencia devuelta lleva
  `session_id`, `turn`, `review_id`, `quote`, `pattern`/`category` y `href`
  `#progress?session=…&turn=…` para abrir el turno original. El cliente guarda
  `references` (y `uncertainty`) en el turno asistente; SQLite los conserva en
  la columna `turns.refs` (JSON opcional, añadida al abrir bases anteriores sin
  subir `SCHEMA_VERSION`) y `GET /api/studio/state` los devuelve en el turno.
- **HTTP**: `GET /api/studio/memory` (alias `/api/studio/memories`) devuelve
  `memories`, `notes`, `preferences` y `version`. `POST /api/studio/memory`
  acepta `action: add|edit|delete|propose|confirm` con `text`, `kind`,
  `source`, `id`, `confirm` y `expected_version`. Guardar una inferencia sin
  `confirm: true` responde `409 confirmation_required`; `propose` devuelve la
  propuesta sin guardarla. Errores: `422 invalid_memory`, `404 memory_not_found`.
  En Preferencias se listan los recuerdos con editar/borrar, se añaden metas o
  notas y la inferencia pide confirmación antes de guardarse.


## Planes de práctica desde la conversación (RF-33)

`lib/tutor_plan.py` interpreta peticiones de actividad o tiempo del último turno del
alumno y construye un plan validado con `planner.build` (M5A) y el contexto acotado de
`memory.select_for_tutor` (M7A). La respuesta hablada de Sam (`text`) viaja separada de
los `controls` del plan; una charla normal no crea plan ni abre nada.

- **Acciones permitidas del modelo**: `propose_plan` (con `minutes` e `items`),
  `open_practice` y `recover_evidence`. El servidor solo acepta ids presentes en la
  lista cerrada `<actions>` de candidatos disponibles que caben en el tiempo; descarta
  tipos desconocidos, URLs, rutas, comandos y claves prohibidas. Ninguna acción del
  modelo se ejecuta al responder: como máximo crea un plan en estado `offered`.
  El personaje de una simulación (`tutor: false`) no recibe esta lista ni controles.
- **Presupuesto y disponibilidad**: `minutes` se valida como entero entre 0 y 600
  (también acepta `15 min`, `media hora` o `cuarto de hora` en el texto). Las opciones
  del plan son acciones `scene`, `review` o actividades guiadas (`reformulate`,
  `explain`, `quick`) cuya duración estimada no supera el presupuesto y cuya tarjeta,
  escena o tarea existe en ese momento. `change` recorre las opciones disponibles y
  conserva `minutes`/`budget_minutes`; si una opción desaparece, se refresca el plan
  y se propone otra antes de iniciar.
- **Almacén**: tablas `tutor_plans` (`id`, `session_id`, `status`, `data` JSON con
  `minutes`, `topic`, `request`, `option_ids`, `selected_id`) y `tutor_launches`
  (`id` determinista por `plan_id` + `option_id`, `plan_id`, `session_id`,
  `action_id`, `status`, `data` JSON con punto de retorno, opción y destino). Se crean
  con `CREATE TABLE IF NOT EXISTS` sin subir `SCHEMA_VERSION`; `clear_state` las vacía.
- **Retorno idempotente**: `start` guarda primero el lanzamiento con el punto de
  retorno a la sesión de Sam y solo después abre la actividad: práctica guiada con
  sesión reutilizada, repaso con `attempt_id` determinista o escena con sesión
  determinista. Repetir `start` o recargar devuelve el mismo lanzamiento y el mismo
  recurso sin duplicar sesiones ni intentos. `postpone`/`cancel` solo cambian el estado
  del plan; no tocan tarjetas, evidencias ni revisiones. `resume` vuelve a poner la
  sesión de tutor como abierta más reciente y devuelve el resumen derivado del
  resultado (`completed`, `cancelled`, `missing`) más el `next_block` disponible.
- **HTTP**: `GET /api/studio/tutor-plan?session_id=…` (alias `/api/studio/plan`)
  devuelve `plan`, `resume`, `controls`, `session_id`. `POST /api/studio/tutor-plan`
  acepta `action: propose|change|start|postpone|cancel|resume` con
  `plan_id`/`option_id`/`session_id`/`minutes`/`topic`/`request`/`option_ids`.
  Errores: `400 invalid_plan_action`/`invalid_query`, `404 plan_not_found`/
  `session_not_found`, `409 plan_closed`, `422 invalid_plan`/`invalid_plan_option`/
  `activity_unavailable`/`invalid_plan_action`. `GET /api/studio/state` incluye
  `tutor` con el plan activo y el resumen de retorno de la conversación abierta.
- **Interfaz**: el chat de Sam muestra el plan como tarjeta separada del diálogo con
  Iniciar, Cambiar y Posponer, opciones con su duración y presupuesto visible, y el
  resumen «Al volver con Sam» con Siguiente bloque. En Hoy aparece «Volver a Sam» si
  la conversación quedó en pausa; Progreso/Practicar conservan el diálogo. Las pruebas
  están en `tests/test_rf33.py`.

## Unir práctica, drills y shadowing clásicos (RF-39)

`lib/classic.py` conecta el estudio con el mazo clásico (`srs.json`) y el banco
de shadowing sin escribir el registro ni tocar `lib/srs.py`. Las recomendaciones
de Hoy incluyen `classic.drills` y `classic.shadow` con `id`, URL profunda
(`index.html#drills?id=…`, `index.html#shadow?phrase=…`), `from=studio`,
`return` saneado y una alternativa (`#practice`) cuando falta audio o material.
`GET /api/studio/classic?kind=drill|shadow&id=…` resuelve por id y devuelve
`found: false`, `fallback: true` y el catálogo si el elemento ya no existe.
El documento del planificador añade `previous_result` (resumen legible de la
última sesión/evidencia) y lo cita en el motivo de la siguiente práctica.
La interfaz conserva el borrador antes de salir al clásico, restaura el foco al
volver y el clásico interpreta los parámetros de id para seleccionar el control
o mostrar su catálogo con un aviso accesible. El escenario reproducible está
en `scripts/rf39_scenario.py` y la guía de juicio manual en
`docs/rf39-integracion.md`.
