# Medición local del habla (RF-34)

`lib/speech.py` mide lo que ocurre dentro de una grabación del alumno y devuelve
agregados asociados al turno. Es un analizador local: no llama al proveedor de
conversación, al modelo ni a la red. Solo necesita el audio del turno y su
transcripción aceptada.

## Entrada, normalización y límites

- La normalización reutiliza `lib/audio.py` (`normalize_wav`): ffmpeg convierte
  cualquier formato grabado por el navegador a WAV mono 16 kHz PCM de 16 bits.
  Si ffmpeg no está y la entrada ya es un WAV válido, se lee tal cual.
- Un WAV truncado se detecta por su contenedor RIFF antes de decodificar. Los
  ficheros temporales de normalización se borran siempre; el analizador no
  guarda audio ni rutas de audio en sus resultados.
- Solo entran **turnos grabados del alumno**: un turno del interlocutor (Sam) o
  un turno escrito no tienen audio de alumno y no crean medición.

## Umbrales y unidades

| parámetro | valor | unidad / significado |
| --- | --- | --- |
| ventana de medición | 20 | ms por frame no solapado |
| umbral de voz | 500 | pico absoluto mínimo en PCM 16 bits (≈ -36 dBFS) |
| pausa interna mínima | 700 | ms de silencio entre dos tramos de voz |
| muestra mínima útil | 0.35 | s de duración útil con texto para considerar la muestra válida |
| duraciones | segundos | `total_duration_s`, `useful_duration_s`, `speech_duration_s`, pausas y segmentos |
| tasas | palabras/minuto | `words_per_minute` y `articulation_rate` |

La tolerancia de las duraciones de pausa es una ventana de medición (20 ms).

## Definiciones

- **Márgenes excluidos**: se recortan las muestras iniciales y finales por debajo
  del umbral de voz. Añadir silencio a ambos extremos no cambia las pausas
  internas ni la duración útil.
- **`total_duration_s`**: duración del audio decodificado, con márgenes.
- **`useful_duration_s`**: de la primera a la última muestra de voz, sin los
  márgenes inicial y final.
- **`speech_duration_s`**: suma de los frames con voz dentro del tramo útil.
- **Pausa interna**: tramo de frames silenciosos entre dos tramos de voz cuya
  duración es `>= 700 ms`. Se informa de `pause_count`,
  `pause_duration_s` y `pause_durations_s`. No se etiqueta el motivo de una pausa.
- **Segmento**: tramo de voz delimitado por pausas internas (los silencios más
  cortos que una pausa quedan dentro del segmento). `segment_count` es el número
  de segmentos y `mean_segment_duration_s` su media; para una medición válida
  equivale a `pause_count + 1`.
- **Palabras**: tokens de la transcripción aceptada con
  `[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*` (una contracción cuenta como una palabra).
- **Ritmo con denominadores explícitos**:
  - `words_per_minute = word_count / useful_duration_s * 60` (incluye las pausas
    internas; el denominador es `useful_duration_s`).
  - `articulation_rate = word_count / speech_duration_s * 60` (excluye las
    pausas y también los silencios cortos; el denominador es
    `speech_duration_s`).
  - `denominators_s` repite ambos denominadores en el propio resultado.

## Resultado y calidad

Cada resultado incluye `turn_id`, `algorithm_version` (`1`) y `quality` (con
`valid` booleano). Un código por causa:

| `quality` | `valid` | causa |
| --- | --- | --- |
| `ok` | `true` | audio y texto utilizables |
| `silence` | `false` | audio legible sin ninguna muestra de voz |
| `truncated` | `false` | WAV o audio truncado / no decodificable |
| `empty_text` | `false` | transcripción vacía o sin palabras |
| `zero_duration` | `false` | audio de duración cero |
| `insufficient` | `false` | tramo útil menor que la muestra mínima |
| `unreadable` | `false` | formato no legible sin decodificador |

En una medición no válida las tasas son `null` y nunca se divide por cero. Los
campos acústicos se conservan cuando el audio es legible aunque falte el texto.

## Uso en el flujo de voz

- `POST /api/coach/listen` devuelve la transcripción y, si la medición se pudo
  hacer, el objeto `speech`. Un fallo del analizador nunca tumba la
  transcripción ni la conversación.
- Al aceptar el turno (enviarlo a la conversación) el texto definitivo manda:
  `speech.accepted` recalcula palabras y tasas conservando los silencios.
- Los agregados se guardan en `speech_measurements` de `studio.sqlite3`,
  enlazados a `session_id` + `position` (id del turno), sin audio bruto. Un
  turno de Sam o escrito no deja fila.


## Agregación y comparación por situación (RF-35)

`lib/fluency.py` agrega las muestras válidas de turnos grabados del alumno y las
expone en la dimensión `fluency` de Progreso. No guarda estado: se recalcula en
cada lectura a partir de las mediciones vigentes.

- **Totales ponderados**: `words_per_minute = total_palabras / total_useful_duration_s * 60`
  y `articulation_rate = total_palabras / total_speech_duration_s * 60`. Nunca se
  promedian tasas por sesión ni se mezclan palabras del interlocutor en el numerador.
- **Velocidad y continuidad separadas**: `speed` lleva palabras/minuto y tasa de
  articulación con sus denominadores; `continuity` lleva pausas, segmentos,
  duración media de segmento y proporción de habla. Una pausa no identifica su
  causa ni demuestra un bloqueo (`blockage_inferred = false`). La velocidad no se
  convierte en calificación de nivel: `speed.level`, `speed.c1_equivalent` y el
  `score` de la dimensión son `null`.
- **Unidades, fecha, duración y muestra**: `units`, `dates`/`from`/`to`,
  `duration` y `fluency_sample_size` (`turns`, `sessions`, `words`, duraciones)
  acompañan a los totales; cada ejemplo conserva `session_id`, `turn`/`turn_id`,
  fecha, `task_type`, `modality`, duración, palabras y pausas.
- **Tipo de tarea y modalidad**: cada sesión toma su tipo de `task_type` o `kind`
  (con la revisión como respaldo). Progreso acepta `task_type`/`kind` como filtro
  abierto y devuelve `task_type_comparisons`/`by_task_type` y
  `modality_comparisons`/`by_modality` con los mismos totales ponderados.
- **Exclusiones**: quedan fuera de la muestra acústica los turnos escritos (sin
  medición), el audio del interlocutor, las mediciones con `quality != ok` o
  `valid = false` (silencios sin señal, truncados, etc.) y los turnos deshechos.
  `missing_acoustic` enumera las sesiones sin muestra válida y qué falta para
  comparar; `excluded` resume los recuentos descartados.
- **Edición y deshacer**: `speech.accepted` recalcula el numerador desde el texto
  aceptado actual conservando duraciones y silencios; si se edita el texto de un
  turno no se vuelve a medir el sonido. Al deshacer un turno su medición se
  elimina y deja de sumar en totales y tasas.
- **Incertidumbre**: `uncertainty` marca la estimación como orientativa cuando
  hay menos de 2 turnos, menos de 10 s útiles o versiones de algoritmo mezcladas.
  El umbral es una decisión operativa mientras no haya criterio pedagógico
  acordado (ver Spec notes de la entrega).
