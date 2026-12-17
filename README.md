# Refire

Aplicación local de inglés hablado para Python 3.12 o superior. El servidor usa solo la
biblioteca estándar. La [licencia es MIT](LICENSE).

## Practicar con Sam

Abre [Hoy](http://127.0.0.1:8770/) con el servidor en marcha. Elige una de las 24 escenas,
pide una situación propia o habla con Sam. El personaje abre el diálogo. Pulsa Grabar, habla
y pulsa de nuevo. También puedes escribir y pulsar Intro. Cada grabación admite hasta 90 s
y 4 MiB. Activa la revisión previa en Preferencias para corregir la transcripción antes
de enviarla. El reconocimiento está ajustado al inglés. Pide ayuda en español por escrito.

Las conversaciones normales buscan unas 8–12 intervenciones tuyas. Puedes terminar
antes o seguir hablando. Las rápidas y los repasos son más breves.

Al terminar, compara tu frase con la sugerencia y guarda las expresiones útiles. Practica
el mismo objetivo en una situación distinta. Mi inglés programa repasos según tu valoración
a 1, 3, 7, 14 y 30 días. Si necesitas ayuda vuelve a proponer la expresión tras 10 minutos.
Mi inglés guarda una cronología editable de evidencias de cada expresión: reconocimiento
declarado, uso asistido, recuperación solicitada y uso espontáneo observado, con fecha,
sesión, turno, tipo de tarea, pista máxima y origen. Solo cuentan palabras completas y
tus turnos; una repetición del interlocutor queda por confirmar. Los usos y el nivel
antiguos se conservan como datos heredados y el vencimiento se muestra aparte. Hoy
propone la siguiente práctica de forma determinista —sin llamar al modelo para
ordenar prioridades— a partir de la fecha, el historial, las evidencias
vigentes, las tarjetas vencidas, la disponibilidad de audio y el tiempo elegido:
conserva la opción de reanudar, prioriza repasos vencidos, después patrones
repetidos y finalmente variedad. Cada propuesta explica el motivo, su duración
estimada y las evidencias que la justifican; sin audio ofrece práctica escrita y,
si el tiempo no permite ninguna actividad, deja elegir libremente. En Hoy puedes
empezar la propuesta, pedir otra o practicar libremente; la sesión sin terminar
se muestra primero para reanudarla o descartarla, y el borrador en uso no se
pierde cuando llega una revisión. Progreso
explica qué ha cambiado con ejemplos y límites en repertorio, precisión, interacción,
coherencia y fluidez: separa el conteo observado de la lectura cualitativa, compara
ventanas equivalentes del mismo tipo de tarea y la misma modalidad, indica el denominador
de cada tasa y excluye los turnos del interlocutor. La fluidez solo usa audio grabado del
alumno con medición válida, agrega palabras y tiempo en totales ponderados, separa
velocidad y continuidad y muestra unidades, fecha, duración y tamaño de muestra; se
abstiene sin muestra acústica y una práctica escrita o una sesión antigua sin datos
acústicos no cuenta como muestra oral. Puedes filtrar por tipo de tarea y modalidad,
inspeccionar cada turno con su medición y ver qué falta para comparar; una pausa no se
interpreta como bloqueo ni una velocidad alta como C1. Desde cada ejemplo se abre la
evidencia y se vuelve al mismo periodo seleccionado. No asigna niveles oficiales ni
traduce recuentos a porcentajes del C1. Desde Progreso puedes hacer una evaluación
opcional de referencia oral con cinco tareas reproducibles —entrevista, narración,
explicación técnica, negociación y debate—, pausarla, omitirla o reanudarla más tarde
y pasar a práctica libre. Guarda si la respuesta fue hablada y si hubo ayudas; la
rúbrica `rf-36.1` documenta indicadores observables B2/C1 basados en la tabla 3 del
MCER. Cada nivel y juicio enlaza una muestra con cita textual exacta: se rechazan las
citas inventadas o los niveles sin evidencia. Una respuesta escrita deja la fluidez
oral sin medir; la fluidez solo usa mediciones acústicas locales válidas (M8B) y no
se infiere del texto ni certifica nivel. Cuando quieras puedes repetir la evaluación
desde Progreso sin perder la referencia anterior: se combinan una tarea comparable y
otra inédita de la misma función, con la misma dificultad, rúbrica y modalidad. La
comparación por dimensión alinea las citas de ambas evaluaciones, distingue avance,
evidencia contradictoria y falta de comparabilidad, explica las diferencias en el uso
de ayudas y propone un siguiente objetivo orientativo con referencias que abre una
práctica existente. Si cambia la rúbrica o el tipo de actividad, avisa de la limitación
en vez de calcular una diferencia engañosa; el historial queda fechado con la versión
de su rúbrica y sigue disponible aunque una referencia sea parcial, no tenga audio o
el modelo no responda. La invitación no interrumpe una conversación y puedes aplazarla. En cada revisión
puedes ver la cita en contexto —tipo, frase original, turno anterior y propuesta—,
corregir una transcripción, aceptar, descartar o deshacer una sugerencia y marcar un
fallo del reconocimiento. Solo las observaciones válidas y vigentes cuentan para el
perfil; guardar una expresión en Mi inglés sigue siendo un botón explícito. Mi inglés
resume las dificultades recurrentes por patrón estable, separa gramática, selección
léxica y recursos discursivos, compara ventanas equivalentes de sesiones indicando la
muestra y avisa cuando falta evidencia. Desde cada patrón se abren citas fechadas que
llevan al turno de origen y permiten volver al mismo filtro; las sugerencias de estilo
y las citas dudosas no se suman a los errores. En Mi inglés y en el repaso de Hoy
puedes recuperar una tarjeta de memoria por su id: ves la situación sin la expresión,
respondes por voz o teclado y, si lo necesitas, pides pistas graduadas de significado,
primera palabra y solución con ejemplo (en expresiones de una palabra se omite la
primera palabra). Se separan la comunicación eficaz y la recuperación literal, se
guardan primera respuesta, pista máxima y autoevaluación, y el acierto sin ayuda sube
el nivel con los intervalos de siempre mientras el fallo o la ayuda vuelven a 10
minutos; abandonar antes de responder no modifica la tarjeta. En Practicar hay tres
actividades guiadas con voz o texto: Reformular cambia el tono conservando la intención
—desacuerdo con un amigo y con dirección— y guarda ambos intentos vinculados; Explicar
sin palabras indica términos prohibidos y los comprueba como palabras completas, así que
«banking» no invalida «bank», y una transcripción corregida se vuelve a evaluar; Rápidas
propone preguntas independientes en modo breve con preparación opcional y opción de
saltar, que no suma error. Cada intento deja una observación, admite segundo intento y
salida voluntaria; al abandonar se detienen el temporizador y el micrófono. Las tres
aparecen también en el planificador. En Progreso cada revisión enlaza por id un segundo
intento (mismo objetivo y contexto, con sesión nueva para responder otra vez) y una
transferencia (misma función comunicativa en otro interlocutor o situación). La
transferencia pasa la expresión al generador de escenarios pero la mantiene fuera de la
ficha visible y de la apertura; si el escenario la revela se ofrece otra consigna segura.
La comparación muestra las citas lado a lado, la ayuda utilizada y el resultado
comunicativo, separa uso asistido de espontáneo (solo con evidencia suficiente), acepta
alternativas válidas y marca la ausencia de oportunidad sin concluir olvido. Si falla la
generación, la revisión original sigue disponible y se puede reintentar sin duplicar
intentos.

La espera entre que terminas de hablar y empieza a sonar la respuesta se mide en el
navegador por fases —transcripción, generación, síntesis y espera de reproducción— y
excluye el tiempo de revisión o edición manual; el tiempo del modelo que ya se muestra
junto a cada respuesta se conserva aparte con su etiqueta. En Preferencias se ve el
estado de las voces locales, el resumen con muestras, mediana, percentil 95 y fallos, y
la guía de escucha manual. Piper sigue siendo la voz por defecto: Kokoro solo se indica
si ya está instalado, sin descargar motores ni pesos; sin voz local se conserva el modo
escrito. El procedimiento de comparación y el contrato están en
[docs/voice-latency.md](docs/voice-latency.md) y
[docs/voice-listening-guide.md](docs/voice-listening-guide.md).

El estudio guarda tus conversaciones, revisiones, expresiones y preferencias en SQLite
(`REFIRE_DATA/studio.sqlite3`), dentro del equipo. Al abrir la app por primera vez en un
navegador que ya tenga la copia antigua de `refire.studio.1`, muestra un recuento y pide
confirmación antes de importarla; conserva la copia local y permite exportarla. Usa una
pestaña a la vez: si otra pestaña guarda antes, verás las opciones de recuperación y tu
borrador se mantiene. Desde Preferencias puedes exportar la copia del servidor o borrarla.
La exportación contiene las conversaciones. El audio del profesor se procesa localmente
y el texto se envía al proveedor configurado. El personaje recibe hasta 24 intervenciones
y la revisión utiliza las últimas 40. En Preferencias puedes consultar, añadir, editar y
borrar los recuerdos de Sam: metas explícitas, notas autorizadas e inferencias personales
solo tras pedirte confirmación. En modo profesor Sam recibe un contexto acotado por tamaño
y recencia con esos recuerdos y la evidencia relevante recuperada por id, nunca toda la
base; las respuestas que citan evidencia enlazan con el turno original. El personaje de
las escenas no recibe notas ni recuerdos privados. Si preguntas por tu progreso sin una
muestra comparable, Sam lo reconoce sin inventar una tendencia. En la conversación puedes
pedir una práctica o decir cuánto tiempo tienes: Sam propone un plan de actividades
disponibles que caben en ese tiempo, con la respuesta hablada separada de los controles
Iniciar, Cambiar y Posponer. Cambiar una opción conserva el presupuesto y nada se abre
hasta que lo eliges. Al iniciar se guarda el punto de retorno a la conversación; al
terminar o cancelar la actividad vuelves al mismo diálogo con un resumen del resultado y
el siguiente bloque. Solo se aceptan acciones e ids presentes en la lista cerrada de
candidatos del planificador; se rechazan URLs, comandos, acciones desconocidas y cualquier
control del personaje de una simulación.

En Preferencias puedes elegir para conversar entre GLM 5.3 Flash (predeterminado), DeepSeek V4.1 Flash o
Muse Ember 1.1. El estudio se conecta directamente a OpenCode Go con OPENCODE_GO_API_KEY
en el entorno o en `~/.config/refire/env`. Reinicia el servidor si cambias la clave.
Sin clave se utiliza REFIRE_AGENT_CMD si está configurado. Un fallo de Go se muestra
sin cambiar de proveedor. El tiempo junto a cada respuesta mide la petición completa
al modelo y excluye el audio. El consumo depende de tu plan.

Terminar guarda la conversación en el navegador y solicita el análisis en segundo plano
con DeepSeek V4.1 Flash, también al reintentar una sesión anterior. Las revisiones requieren
la clave de OpenCode Go y son independientes del modelo de conversación. Puedes empezar otra sesión de inmediato. Progreso
recibe eventos del servidor y recupera el resultado al recargar. Los resultados permanecen
disponibles en memoria durante una hora. Si el servidor se reinicia o la petición falla,
puedes reintentar desde Progreso usando la conversación guardada.

Para usar la voz local necesitas el entorno de audio descrito abajo. Si falla la síntesis
se intenta utilizar una voz inglesa local del navegador.

[Refire clásico](http://127.0.0.1:8770/index.html) conserva las sesiones con ChatGPT,
el registro, los drills y el shadowing. Sus informes permanecen separados del profesor.
Desde Hoy puedes abrir un drill o una frase de shadowing concretos por su id, volver sin
perder sesión, borrador ni objetivo y, si falta audio o material, ver el catálogo o una
alternativa escrita. El escenario de integración sin red y la guía para juzgar la
continuidad de personaje y las objeciones creíbles están en
[docs/rf39-integracion.md](docs/rf39-integracion.md); ejecútalo con
`python3 scripts/rf39_scenario.py`.

## Arrancar

Tres comandos desde la raíz del repo, sin configurar nada más:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # voz y drills hablados
mkdir -p ~/.config/refire && cp voicekit.example.toml ~/.config/refire/voicekit.toml
REFIRE_DATA=$(mktemp -d) .venv/bin/python app.py                   # http://127.0.0.1:8770
```

Las dos primeras son opcionales. Con `python3 app.py` el servidor arranca igual y los drills se
quedan sin voz (`/api/drill/audio` responde 501). La pestaña Hablar pide algo más: el motor
`voicekit`, que no se distribuye con esta app, y un modelo Piper `.onnx` apuntado en el TOML. Sin
motor, `/api/talk/start` responde 503 `talk_unavailable` y el resto de la app funciona igual.
`ffmpeg` normaliza el audio a WAV mono 16 kHz antes de transcribir, así vale cualquier formato que
grabe el navegador y las pausas se pueden contar (PyAV no se usa).

Tampoco hace falta vault: `REFIRE_DATA` puede ser un directorio vacío. Los informes se guardan ahí
y la fila de la nota del registro solo se escribe si defines `REFIRE_VAULT`. El modelo se enchufa
con `REFIRE_AGENT_CMD` (ver «Enchufar un modelo»).

Para verlo poblado, con datos de ejemplo y sin llamar a nada: `http://127.0.0.1:8770/?mock=1`. Así
se ve el panel:

![Sesión](capturas/sesion.png)

![Registro](capturas/registro.png)

![Drills](capturas/drills.png)

![Shadowing](capturas/shadow.png)

## Variables de entorno

| variable | efecto |
| --- | --- |
| `REFIRE_PORT` | puerto (por defecto 8770) |
| `REFIRE_HOST` | interfaz (por defecto 127.0.0.1) |
| `REFIRE_DATA` | directorio de datos (por defecto `./data`) |
| `REFIRE_VAULT` | ruta de la nota del registro (por defecto `<datos>/vault.md`) |
| `REFIRE_AGENT_CMD` | comando que consulta al modelo (ver «Enchufar un modelo») |
| `REFIRE_AGENT_FIXTURE` | ruta a un fichero: `call_agent` devuelve su contenido (tests) |
| `REFIRE_VOICEKIT` | TOML del motor de voz (por defecto `~/.config/refire/voicekit.toml`) |
| `REFIRE_TTS_ENGINE` | motor de voz local elegido (`piper` por defecto; Kokoro solo si está disponible) |
| `REFIRE_SCENARIO_PROMPT` | prompt del escenario (por defecto `~/.config/refire/scenario.md`) |
| `REFIRE_SHADOW_PYTHON` | intérprete del analizador de shadowing (opcional) |
| `REFIRE_SHADOW_WORKER` | script del analizador de shadowing (opcional) |
| `REFIRE_YTDLP` | ruta alternativa a `yt-dlp` (tests / instalación en otro sitio) |

## Enchufar un modelo

La app no habla con ningún proveedor por su cuenta: todo pasa por
`lib/agent.py::call_agent(prompt)`, que ejecuta el comando de `REFIRE_AGENT_CMD` con un
timeout de 120 s. Si el comando lleva `{prompt}` se sustituye ahí; si no, el prompt va
como último argumento. Vale cualquier CLI que imprima la respuesta por la salida estándar:

```bash
export REFIRE_AGENT_CMD='llm -m gpt-5 {prompt}'
export REFIRE_AGENT_CMD='./mi-modelo.sh'     # recibe el prompt como último argumento
```

Las claves se leen sin pisar lo ya exportado de `~/.config/refire/env` y del `.env` del
repo; hay plantilla en `.env.example`. Sin `REFIRE_AGENT_CMD` la app arranca
igual: `/api/health` responde `"agent": "none"`, el escenario cae a la reserva local y el informe
se guarda con el aviso `drills_pending`.

## Tu prompt de escenario

El escenario se pide con `prompts/scenario.example.md`, que describe a un alumno genérico. El tuyo
—nivel, profesión, qué quieres practicar— vive en `~/.config/refire/scenario.md` y el repo no lo
versiona:

```bash
mkdir -p ~/.config/refire && cp prompts/scenario.example.md ~/.config/refire/scenario.md
$EDITOR ~/.config/refire/scenario.md
```

Si no hay prompt propio, la app usa el de ejemplo sin avisar. `REFIRE_SCENARIO_PROMPT` cambia esa
ruta.

## Qué modelo hace cada cosa

Cada pieza se elige en su sitio. Estas son las que usa esta instalación. La única excepción es la
transcripción de los drills: `lib/audio.py` la fija en `small`, CPU, `int8`.

| pieza | qué hace | dónde se elige | aquí |
| --- | --- | --- | --- |
| escenario y drills | inventa el role-play y saca las tarjetas del informe | `REFIRE_AGENT_CMD` (cualquier CLI) | `deepseek-v4.1-flash` en OpenCode Go |
| conversación de Hablar | contesta en el role-play por voz | `voicekit.toml`, `[llm]` `base_url` y `model` | `glm-5.3-flash` en OpenCode Go |
| transcripción de Hablar | pasa el turno a texto y cuenta pausas | `voicekit.toml`, `[stt] model` | `faster-whisper` `small` |
| voz | lee el turno en inglés | `voicekit.toml`, `[tts] voice` y `model_path` | Piper `en_GB-alba-medium` |
| análisis de shadowing | compara las curvas de melodía | `REFIRE_SHADOW_PYTHON` y `REFIRE_SHADOW_WORKER` | analizador externo con torch y librosa |
| frases de YouTube | baja el tramo del que salen las frases | `REFIRE_YTDLP` | `yt-dlp` |

Cambiar de modelo es cambiar esa línea y reiniciar; el código no distingue proveedores.

## API

Todo JSON UTF-8. Errores: `{"ok": false, "error": "<código>", "detail": "..."}`.

| método | ruta | qué hace |
| --- | --- | --- |
| GET | `/api/state` | sesiones (tabla del vault), patrones, contadores de drills, stats |
| POST | `/api/scenario` | `{difficulty, focus[], minutes}` → escenario + `block_b` listo para pegar |
| POST | `/api/report` | `{raw}` → fila en el vault + drills (409 duplicado, 422 YAML roto) |
| POST | `/api/report/{date}/drills` | regenera los drills de un informe ya guardado |
| POST | `/api/drill/answer` | `{id, correct}` → item actualizado |
| POST | `/api/drill/audio` | multipart `id` + `file`; 501 si no hay faster-whisper |
| GET | `/api/drills` | items del mazo; `?pattern=`, `?due=1`, `?all=1` |
| GET | `/api/export` | descarga la nota del vault en markdown; 409 `vault_missing` si no hay nota |
| GET | `/api/health` | latido y modo de agente (`cmd` / `fixture` / `none`) |
| GET | `/api/shadow/phrases` | banco de frases de shadowing con su referencia |
| POST | `/api/shadow/ingest` | `{url, inicio?, fin?}` → `{ok, id}`; baja, transcribe y añade frases en un hilo |
| GET | `/api/shadow/ingest/{id}` | `{status, paso, añadidas, candidatas}` de la ingesta |
| POST | `/api/shadow/forget` | `{pid}` → quita la frase del banco y borra su WAV |
| POST | `/api/shadow` | multipart `pid` + `file` (o binario con `?pid=`): guarda la toma y la analiza |
| GET | `/api/shadow/{id}` | estado (`pendiente`/`listo`/`error`) y curvas |
| POST | `/api/shadow/{id}/retry` | relanza el análisis de una toma guardada |
| GET | `/media/shadow/{id}` | la toma en WAV 16 kHz mono |
| GET | `/media/shadow/ref/{pid}` | la referencia de la frase |
| POST | `/api/shadow/word` | multipart `word` → audio de una palabra con la voz del TTS |
| GET | `/media/shadow/word/{word}` | ese audio cacheado |
| POST | `/api/talk/start` | abre una sesión de voz; 409 `talk_busy`, 503 `talk_unavailable` |
| POST | `/api/talk/turn` | multipart `file` → turno: transcripción, respuesta y voz |
| POST | `/api/talk/end` | cierra la sesión y devuelve el informe |
| GET | `/api/talk/events?since=N` | instantánea de eventos de la sesión de voz |
| GET | `/api/tts` | `?text=` → WAV leído en inglés |
| GET | `/api/studio/voice` | estado de Piper/Kokoro, última comparación local y resumen de latencia |
| GET | `/api/studio/diagnostics` | lecturas saneadas y resumen (muestras, mediana, p95, fallos) de la espera de voz |
| POST | `/api/studio/diagnostics` | registra una medición de fases (sin audio, texto del alumno ni credenciales) |
| GET | `/api/studio/practice` | catálogo y sesión de las actividades guiadas; `?activity=…&task=…&session_id=…&now=…` |
| POST | `/api/studio/practice` | `{action: start\|answer\|retry\|skip\|next\|correct\|help\|complete\|abandon, session_id, …}` |
| GET | `/api/studio/transfer` | segundo intento y transferencia enlazados; `?review_id=…&session_id=…&attempt_id=…&kind=…` |
| POST | `/api/studio/transfer` | `{action: second_attempt\|transfer\|retry\|start\|answer\|help\|complete\|abandon\|safe_prompt\|correct, review_id/attempt_id, …}` |
| GET | `/api/studio/tutor-plan` | plan activo y resumen de retorno de Sam; `?session_id=…` o `?plan_id=…` |
| POST | `/api/studio/tutor-plan` | `{action: propose\|change\|start\|postpone\|cancel\|resume, plan_id, option_id, session_id, minutes, …}` |

`static/` se sirve tal cual si existe (`/`, `/app.js`, `/static/…`). Sin `static/index.html`,
`GET /` devuelve 404 y la API sigue funcionando.

## Cómo funciona una sesión

1. `POST /api/scenario` → pides escenario y `block_b`. Se copia en ChatGPT y se habla por voz.
2. Al terminar dices *wrap up* y pegas el informe en la app → `POST /api/report`.
   - Se parsea el YAML (bloque `session:` aunque venga con texto alrededor).
   - Se guarda respaldo en `data/reports/<fecha>-raw.txt` y `data/reports/<fecha>.json`.
   - Se añade **una** fila al final de la tabla de `## Registro de sesiones`; el resto de la
     nota queda byte a byte igual.
   - Se piden drills al modelo configurado (`prompts/analyze.md`) y se fusionan en `data/srs.json`.
3. La pestaña Drills sirve las tarjetas que tocan hoy.

## Estructura

```
app.py                 servidor HTTP (http.server, ThreadingHTTPServer) y rutas
lib/config.py          rutas y variables de entorno
lib/agent.py           call_agent(): el comando configurado / fixture; extract_json()
lib/session.py         pipeline del informe, estado, escenario, export, /api/drills
lib/vault.py           tabla del registro: parsear y añadir UNA fila
lib/yamlmini.py        parser YAML mínimo (solo stdlib)
lib/text.py            comparación tolerante (contracciones, puntuación)
lib/patterns.py        enum cerrado de patrones
lib/srs.py             mazo, repetición espaciada, agregados por patrón
lib/planner.py         planificador determinista de la siguiente práctica (RF-27)
lib/planner_policy.py  política de prioridad, duraciones y desempates de RF-27
lib/oral_reference.py  referencia oral inicial, repetición y comparación (RF-36/RF-37)
lib/recall.py          recuperación con pistas graduadas y calendario de Mi inglés (RF-29)
lib/practice.py        reformular, explicar sin palabras y rápidas con evaluación local (RF-30)
lib/transfer.py        segundo intento y transferencia enlazados a una revisión (RF-31)
lib/tutor_plan.py      plan de práctica desde la conversación, lanzamiento y retorno (RF-33)
lib/audio.py           multipart + faster-whisper opcional + pausas en WAV
lib/speech.py          medición local del habla: voz, pausas y ritmo (docs/speech-metrics.md)
lib/voice_metrics.py    estadísticas y reparto de fases de la espera de voz (RF-38)
lib/voice_diagnostics.py registro local privado de duraciones de voz (RF-38)
lib/voice_compare.py   disponibilidad Piper/Kokoro y comparación local en CPU (RF-38)
static/voice-latency.js instrumentación de fases en el navegador (RF-38)
scripts/voice_compare.py comparador local de voces con frases propias (RF-38)
lib/shadow.py          banco de frases, tomas y llamada al analizador (curvas)
lib/shadow_ingest.py   segmentación, filtro de calidad/deduplicado y banco (puro, con tests)
lib/shadow_youtube.py  descarga con yt-dlp + trabajo de ingesta en segundo plano
prompts/               scenario.example.md (la plantilla), blockB.md, analyze.md, wrapup.md
tests/                 unittest + fixtures (ningún test llama al modelo ni a la red)
data/                  srs.json, reports/ (se crea solo)
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

No llaman al modelo: usan `REFIRE_AGENT_FIXTURE` sobre `tests/fixtures/agent-*.json`
y un vault temporal. `tests/test_api.py` arranca el servidor de verdad en un puerto libre.

Sin el venv se saltan 31 tests de `test_talk`, porque necesitan el motor `voicekit`, que no se
distribuye. Con el venv creado desde `requirements.txt` corre todo menos uno:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Datos

- `data/srs.json` — mazo y agregados por patrón (escritura atómica: `.tmp` + `os.replace`).
- `data/reports/<fecha>.json` — informe parseado + hash del texto pegado.
- `data/reports/<fecha>-raw.txt` — lo pegado, tal cual.
- `data/reports/<YYYY-MM-DD-HHMM>-raw.txt` — texto crudo de un informe que no parseó (422).
- `data/shadow/phrases.json` — banco de frases: es texto propio y viaja en el repo. La ingesta de
  YouTube escribe en este mismo fichero, así que si publicas tu copia, no dejes que se cuele texto
  de fuera: `tests/test_repo_hygiene.py` falla si una frase trae `source`, `license` o `speaker`.
- `data/shadow/refs/<pid>.wav` — audio de referencia de cada frase. Es audio: se queda en el
  equipo de cada uno y no se versiona, así que un clon nuevo trae el texto y no el sonido.
- `data/shadow/audio/<id>.wav` y `data/shadow/takes.json` — tomas y sus metadatos (se ignoran en git).
- `data/shadow/downloads/` — audio temporal de `yt-dlp`; se borra al terminar cada ingesta (ignorado).
- `data/shadow/candidates/` — cortes de trabajo de una ingesta (ignorado).

Nada escribe fuera de `data/` y de la nota del registro.

## Shadowing

La cuarta pestaña escucha una frase del banco, graba encima y superpone las dos curvas de melodía.
No hay nota, ni rango en semitonos, ni ritmo: solo la forma de la línea. El análisis se delega a
un analizador externo (`worker.py` con su propio venv, tipo torch + librosa) por subproceso, una
línea JSON de entrada y una de salida; se configura con `REFIRE_SHADOW_PYTHON` y
`REFIRE_SHADOW_WORKER`. Si no está o no existe, `/api/shadow` responde 503 `shadow_unavailable`,
la toma queda guardada con error y la app sigue funcionando. Timeout 60 s y un reintento como
mucho.

El banco viaja como texto: un clon limpio trae cuatro frases sin audio de referencia, y hay que
dárselo grabándolas o con la ingesta de abajo.

Arriba de la pestaña hay una fila discreta para pegar un enlace de YouTube: `POST
/api/shadow/ingest` baja solo el tramo indicado (por defecto del minuto 1 al 6), lo transcribe con
faster-whisper y añade solas las frases de 2–8 s, ≥ 4 palabras, confianza ≥ 0,80 y que no estén ya
en el banco (máximo 20 por vídeo). Cada candidata lleva un botón `quitar`. El servidor necesita
`.venv/bin/python app.py`, `ffmpeg` y `yt-dlp` (en el `PATH` o donde diga `REFIRE_YTDLP`); si falta
`yt-dlp`, la pestaña lo dice en una línea y el banco anterior sigue usable.

Lo que ingieras corre en tu máquina y es cosa tuya: el repo no trae ni audio ni texto de YouTube. Si
publicas tu copia, deja fuera del banco las frases que vengan de un vídeo; `tests/test_repo_hygiene.py`
falla si las hay.
