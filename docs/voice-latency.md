# Voces y tiempos de respuesta (RF-38)

La espera que percibe el alumno es el intervalo entre **terminar de grabar** y
**empezar a oír** la respuesta. El navegador lo instrumenta en `studio.js` con
`static/voice-latency.js` y separa cuatro fases; el tiempo de edición manual
del cuadro de texto queda fuera de la espera técnica. El registro local de
diagnóstico solo guarda duraciones y metadatos acotados: **nunca audio, texto
del alumno ni credenciales**.

## Contrato de la medición en el navegador

El reloj es inyectable (`performance.now` en la app; un reloj simulado en las
pruebas). Marcas de una vuelta:

```
record_end ──► stt_done ──(edición manual, excluida)──► llm_start
           ──► llm_done ──► tts_done ──► play_start
```

| fase | desde → hasta | campo |
| --- | --- | --- |
| transcripción | `record_end` → `stt_done` | `transcription` |
| generación | `llm_start` → `llm_done` | `generation` |
| síntesis | `llm_done` → `tts_done` | `synthesis` |
| espera de reproducción | `tts_done` → `play_start` | `playback_wait` |
| edición manual (excluida) | `stt_done` → `llm_start` | `manual_edit_ms` |

- `technical_wait_ms = transcription + generation + synthesis + playback_wait`.
- `total_wall_ms = technical_wait_ms + manual_edit_ms` (se conserva para
  auditoría, pero no es la espera técnica).
- Cuando la revisión previa está desactivada, `llm_start` se marca en el mismo
  instante que `stt_done`, así que el hueco manual es 0. Con revisión previa,
  el hueco hasta pulsar Enviar se excluye de la espera técnica; editar el texto
  no infla la espera.
- El tiempo del modelo que ya mostraba cada respuesta (`reply.ms` con su
  etiqueta de modelo) se conserva intacto en el globo y se guarda aparte como
  `model_ms`, sin sumarse a las fases.
- Una vuelta con fallo (transcripción, generación, voz local ausente,
  reproducción bloqueada) se registra con `status: "failed"` y un código de
  `failure`, sin texto ni audio.

Las pruebas de este contrato están en `tests/test_rf38.py`; usan reloj,
micrófono y reproductor simulados con una secuencia conocida.

## Registro de diagnóstico

Fichero local: `REFIRE_DATA/voice-diagnostics.jsonl` (una línea JSON por
vuelta). La lista de campos es cerrada; cualquier otra clave del cuerpo se
descarta antes de escribir.

```json
{
  "schema_version": 1,
  "recorded_at": "2026-01-01T10:00:00.000Z",
  "source": "real",
  "origin": "browser",
  "engine": "piper",
  "cold": false,
  "status": "ok",
  "failure": null,
  "stages_ms": {
    "transcription": 900.0,
    "generation": 1200.0,
    "synthesis": 350.0,
    "playback_wait": 80.0
  },
  "manual_edit_ms": 0.0,
  "technical_wait_ms": 2530.0,
  "total_wall_ms": 2530.0,
  "manual_edit_excluded": true,
  "model_ms": 1100.0
}
```

- `source`: `real` o `simulated`. Las mediciones reales y simuladas nunca se
  mezclan en la misma mediana.
- `engine`: `piper`, `kokoro`, `browser`, `browser_fallback` o `unknown`.
- `stages_ms`: solo las cuatro fases; se ignora cualquier otra clave.
- `manual_edit_ms` se guarda aparte y no suma en `technical_wait_ms`.
- Los campos de texto del alumno, audio, claves y credenciales no existen en
  el esquema y se descartan antes de escribir.
- La espera técnica se recalcula en el servidor con las fases cuando están las
  cuatro, de modo que un cliente no pueda colar la edición en el total.

### Estadísticas

`lib/voice_metrics.py` define la mediana habitual y el percentil 95 por rango
más cercano (`ceil(0.95 * n)`). Todos los resúmenes incluyen `samples`
(mediciones válidas), `median_ms`, `p95_ms` y `failures`; `attempts` = muestras
+ fallos. Se separan `cold` (primera carga o primera vuelta en frío) y `warm`
(motor preparado), las cuatro fases y las fuentes `real`/`simulated`.

### HTTP

- `POST /api/studio/diagnostics` (alias `/api/studio/voice/diagnostics`,
  `/api/voice/diagnostics`): acepta un registro o marcas; lo sanea, lo escribe
  y devuelve `record` y `summary`. Un cuerpo sin duraciones responde
  `422 invalid_diagnostics`.
- `GET /api/studio/diagnostics`: devuelve `records` saneados y `summary` con
  muestras, mediana, p95, fallos, fases, frío/preparado y fuentes.
- `GET /api/studio/voice` (alias `/api/studio/voices`): estado de Piper y
  Kokoro, voz seleccionada, última comparación local (`voice-comparison.json`)
  y resumen de latencia.

## Comparación local de Piper y Kokoro

`lib/voice_compare.py` y `scripts/voice_compare.py` preparan la comparación
sin instalar motores ni descargar pesos:

```bash
python3 scripts/voice_compare.py             # mide lo que ya esté instalado
python3 scripts/voice_compare.py --json      # informe completo
python3 scripts/voice_compare.py --simulated # ejemplo ficticio y etiquetado
```

- Frases propias y genéricas, las mismas para ambos motores, en cuatro formas:
  corta, larga, pregunta y cifras (`PHRASES` en `lib/voice_compare.py`).
- Medición en CPU con `time.perf_counter()`: se carga el motor una vez
  (`load_ms`) y se separa la pasada en frío de las pasadas con el motor
  preparado (`warm`, `--repeats`).
- Cada motor informa `samples`, `median_ms`, `p95_ms` y `failures` en frío y
  preparado, más el desglose por frase.
- Si un motor falta, su estado es `pending`, con `median_ms`, `p95_ms` y
  `load_ms` a `null` y sin tiempos atribuidos; queda en `pending_engines` y en
  `warnings`. Nunca se ejecuta `pip`, no se llama a la red y no se descargan
  pesos.
- `source` distingue `real` de `simulated`. El modo simulado se marca en el
  informe, en la salida de texto y en la interfaz; no vale para elegir voz.
- Piper sigue siendo la voz por defecto (`default` y `selected` = `piper`)
  hasta disponer de una comparación real y una elección explícita con
  `REFIRE_TTS_ENGINE`. Si el motor elegido no está disponible, se avisa y se
  mantiene Piper. Sin voz local, la conversación sigue en modo escrito.
- Informe local: `REFIRE_DATA/voice-comparison.json` (se puede cambiar con
  `--output`; `--no-write` no lo escribe).

El procedimiento de escucha manual reproducible (inteligibilidad, entonación
y fatiga) está en `docs/voice-listening-guide.md`.
