# Integración de práctica, drills y shadowing (RF-39)

Desde **Hoy** se puede hacer una sesión completa, guardar una expresión,
practicarla con pista, transferirla sin pista y abrir la evidencia en
**Progreso**, además de abrir un drill o una frase de shadowing del Refire
clásico y volver al estudio sin perder sesión, borrador ni objetivo.

## Comando de integración desde un clon limpio

Solo requiere Python 3 y la biblioteca estándar. No usa red, claves ni datos
personales: crea un `REFIRE_DATA` temporal, copia el vault de pruebas, fabrica
un WAV de referencia y levanta el servidor real con un doble local del modelo
y de la revisión.

```bash
python3 scripts/rf39_scenario.py
```

Al terminar imprime un JSON con `"ok": true` y la lista de pasos. Para
inspeccionar el directorio temporal antes de que se borre:

```bash
python3 scripts/rf39_scenario.py --keep
```

Y las dos suites del proyecto:

```bash
python3 -m unittest discover -s tests -v
.venv/bin/python -m unittest discover -s tests -v
```

## Recorrido principal

1. **Recuperar sesión importada**: `POST /api/studio/import` con una copia
   `refire.studio.1` ficticia que trae una sesión abierta con borrador. Se
   conserva el borrador y el objetivo.
2. **Conversar**: `POST /api/coach/reply` con el doble local; se guardan los
   turnos del alumno y del interlocutor.
3. **Terminar y empezar otra durante la revisión**: se guarda la sesión cerrada
   y la revisión pendiente; se envía `/api/coach/reviews`. El doble de revisión
   tarda lo justo para guardar una segunda sesión abierta con su propio
   borrador. La revisión termina sin tocar la sesión nueva.
4. **Guardar una expresión**: `POST /api/studio/card` con `push back`; repetir
   el envío es idempotente y no duplica la tarjeta.
5. **Practicarla con pista**: `POST /api/studio/recall` (`start`, `hint`,
   `answer`); queda como uso asistido.
6. **Transferirla sin pista**: `POST /api/studio/transfer` (`transfer`, `start`,
   `answer`); la ficha visible y la apertura no revelan la expresión y la
   respuesta válida queda como uso espontáneo.
7. **Abrir la evidencia en Progreso**: `GET /api/studio/progress` incluye la
   evidencia y la sesión de transferencia para el enlace `#progress?evidence=…`.
8. **Reiniciar**: se para y se arranca el servidor sobre el mismo
   `REFIRE_DATA`. Las sesiones, la revisión, la tarjeta y las evidencias siguen
   sin duplicarse; la siguiente recomendación incluye el resumen del resultado
   anterior (`previous_result.summary`) y su motivo lo cita.

## Recorrido alternativo de fallo y reintento

El mismo comando cubre el fallo de generación de la transferencia: la primera
llamada al doble devuelve algo que no es JSON, el servidor responde
`502 generation_failed` con `retry_available: true` y conserva la revisión
original. `action: "retry"` reutiliza el mismo id de intento y la segunda
generación queda lista; no se crea un intento ni una evidencia duplicada.

La interfaz muestra la tarjeta fallida con **Reintentar generación** y conserva
**Otra consigna segura** y la revisión original (criterios ya cubiertos por
RF-31, recorridos aquí de extremo a extremo).

## Actividades clásicas desde Hoy

- El planificador recibe el mazo clásico y el banco de shadowing mediante
  `lib/classic.py` y añade `classic.drills` y `classic.shadow` al documento de
  `/api/studio/next` y `/api/studio/state`.
- Cada recomendación incluye un id (`drill_id`/`phrase_id`), la URL profunda
  `index.html#drills?id=…` o `index.html#shadow?phrase=…` y los parámetros
  `from=studio` y `return=<hash del estudio>`.
- `GET /api/studio/classic?kind=drill|shadow&id=…` resuelve el elemento por
  id. Si no existe devuelve `found: false`, `fallback: true` y el catálogo
  completo; si no hay material o audio, `reason` es `no_material` o `no_audio`
  y se ofrece una alternativa (`#practice` o el catálogo).
- `static/studio.js` muestra la tarjeta **Práctica clásica** con los estados de
  carga, vacío, error y alternativa. Antes de salir guarda el borrador y la
  sesión; al volver enfoca la tarjeta clásica en Hoy, el borrador en la
  conversación o el campo de respuesta en la práctica, y conserva el hash de
  vuelta.
- `static/app.js` interpreta `#drills?id=…&return=…` y
  `#shadow?phrase=…&return=…`: selecciona el drill o la frase, enfoca su
  control, y si falta el id muestra el catálogo con un aviso accesible. El
  enlace **Volver al estudio** restaura `return`, nunca acepta URLs externas.
  El calendario (`lib/srs.py`) y el registro clásico (`lib/vault.py`,
  `docs/studio-storage.md`) no se tocan.

## Cómo juzgar manualmente (pendiente de validación humana)

Lo automatizado usa dobles y comprueba contratos, persistencia y ausencia de
duplicados; **no** valida la calidad improvisada del modelo. Para esa parte,
abre la app con datos ficticios (`REFIRE_DATA=$(mktemp -d)` o `?mock=1` en el
clásico) y juzga:

### Continuidad de personaje

- El personaje mantiene el mismo rol, nombre y objetivo durante toda la
  conversación y tras recargar o volver del drill/shadowing.
- Reacciona al último turno del alumno y no cambia de bando, no habla por el
  alumno y no actúa como profesor salvo que el rol lo sea.
- No inventa datos que el alumno no dijo ni olvida un dato ya establecido.
- La apertura del escenario de transferencia es coherente con la situación
  nueva y no delata la expresión objetivo.
- En una segunda sesión iniciada durante la revisión, el personaje no mezcla
  turnos ni el borrador de la otra conversación.

### Objeciones creíbles

- La objeción nace del rol y del problema concreto (plazo, coste, riesgo,
  cliente), no es una pregunta genérica de manual.
- Añade un coste o alternativa realista y cede cuando el alumno responde con
  un argumento concreto; no repite la misma objeción ya resuelta.
- Una objeción no contradice hechos ya aceptados en la conversación ni pide
  revelar la expresión objetivo.
- Si no hay objeción natural en el turno, es preferible una consecuencia o
  pregunta abierta antes que inventar conflicto.

## Verificación de navegador y teclado

Pasos reproducibles con datos ficticios:

1. Arranca `REFIRE_DATA=$(mktemp -d) python3 app.py` y abre
   `http://127.0.0.1:8770/`.
2. Importa/crea una sesión, escribe un borrador en la conversación y vuelve a
   Hoy. Tabula hasta **Práctica clásica**, pulsa Intro en **Abrir drill**;
   comprueba que el foco entra en el drill por su id. Pulsa **Volver al
   estudio** y comprueba que el foco y el borrador siguen en su sitio.
3. Repite con **Abrir shadowing** y una frase sin audio o un id inexistente:
   debe aparecer el catálogo o la alternativa escrita, con el aviso en
   `role="status"`.
4. Recorre Hoy, conversación, revisión y Progreso con Tab/Shift+Tab e Intro;
   no debe haber trampas de foco ni controles nuevos fuera del orden.
5. Capturas de evidencia visual (datos ficticios):
   - `capturas/rf-39-hoy-1280.png` y `capturas/rf-39-hoy-375.png`
   - `capturas/rf-39-conversacion-1280.png` y `capturas/rf-39-conversacion-375.png`
   - `capturas/rf-39-revision-1280.png` y `capturas/rf-39-revision-375.png`
   - `capturas/rf-39-progreso-1280.png` y `capturas/rf-39-progreso-375.png`

## Lo comprobado con dobles y lo pendiente

- **Comprobado automáticamente con dobles/fixtures**: recorrido completo,
  reinicio sin duplicados, recomendación que explica el resultado anterior,
  resolución por id y caída al catálogo, alternativa sin audio/material,
  conservación de estado al guardar antes de salir del estudio, foco de vuelta
  y rutas clásicas de drills/registro.
- **Pendiente de validación manual**: calidad real de las respuestas del
  modelo (continuidad de personaje y objeciones creíbles), escucha real de la
  voz Piper y permiso de micrófono del navegador. Las capturas se tomaron con
  datos ficticios y no sustituyen esa escucha.
