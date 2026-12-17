# Guía de escucha manual de voces locales (RF-38)

Objetivo: elegir una voz agradable para practicar inglés sin empeorar la espera
entre la última palabra del alumno y el primer sonido de la respuesta. Esta
guía es el procedimiento reproducible para puntuar **inteligibilidad,
entonación y fatiga** con Piper y, si está disponible, Kokoro.

> No instales motores ni descargues pesos durante la prueba. Si falta un motor,
> se anota como pendiente y **no se le atribuyen tiempos ni notas de escucha**.

## 1. Preparar el material

1. Usa las mismas cuatro frases propias de `lib/voice_compare.py`
   (`python3 scripts/voice_compare.py --list-phrases`):
   - corta: `Good morning, Sam.`
   - larga: `I would like to compare the response time before choosing a voice for our conversations.`
   - pregunta: `Could you repeat what you just said, please?`
   - cifras: `The meeting starts at 9:45 on March 17th, and it lasts 25 minutes.`
2. Comprueba qué motores hay ya instalados sin tocar el entorno:
   ```bash
   python3 scripts/voice_compare.py --json --no-write
   ```
   Si un motor sale `pending`, no se escucha ni se puntúa: queda documentado
   como pendiente.
3. Genera los audios comparables con los motores disponibles en tu equipo y
   el mismo texto y ajustes de voz. Puedes apoyarte en las pruebas de voz del
   proyecto o en tu proveedor local de Piper; guarda los WAV fuera del repo
   (por ejemplo en `REFIRE_DATA/escucha/`, que no viaja).
4. Anota solo fechas, identificadores de frase, motor y notas; nunca datos
   personales, audio del alumno ni claves.

## 2. Medir tiempos en CPU (antes de escuchar)

1. Cierra otras cargas pesadas y ejecuta:
   ```bash
   python3 scripts/voice_compare.py --repeats 2
   ```
2. Copia el resumen: para cada motor, `load_ms`, `cold` y `warm` con
   `samples`, `median_ms`, `p95_ms` y `failures`. La salida `--simulated` no
   sirve para esta decisión: solo vale como ejemplo ficticio y va etiquetada.
3. Si un motor falta, el informe lo deja en `pending_engines` sin tiempos.

## 3. Escucha manual

Reproduce cada frase en el mismo dispositivo y con el mismo volumen. Después
de cada motor, puntúa de 1 (mal) a 5 (excelente) en una tabla como esta:

| criterio | qué escuchar | 1 | 3 | 5 |
| --- | --- | --- | --- | --- |
| Inteligibilidad | se entiende cada palabra sin mirar el texto, incluidas cifras como `9:45` y `25 minutes` | no se entiende sin texto | se entiende con algún esfuerzo | se entiende a la primera |
| Entonación | acento de frase, pregunta que sube al final y pausas naturales | plana o mecánica | aceptable | natural y expresiva |
| Fatiga | tras escuchar las cuatro frases dos veces seguidas, dan ganas de seguir | cansina | neutra | agradable |

Repite la escucha en dos pasadas: **en frío** (primera reproducción tras
cargar el motor) y **con el motor preparado** (segunda pasada). Anota si
cambia la percepción o el tiempo.

## 4. Decidir y dejar constancia

1. Compara primero los tiempos (`median_ms`, `p95_ms`, `failures`) y la espera
   técnica que muestra Preferencias en Refire.
2. Después compara las notas de escucha. No elijas Kokoro solo porque exista:
   Piper sigue siendo la voz por defecto hasta que haya una comparación real
   con ambos motores y una elección explícita.
3. Guarda la tabla y el JSON de tiempos en tu equipo fuera del índice; en el
   repo solo va el procedimiento y resultados ficticios claramente etiquetados
   como simulados.
4. Si un motor está pendiente, escribe «pendiente» en su fila, deja sus tiempos
   vacíos y no le asignes nota de escucha.

## 5. Repetición rápida

```bash
python3 scripts/voice_compare.py --json --no-write
python3 -m unittest tests.test_rf38 -v
```

El primer comando deja constancia de motores disponibles y tiempos; el segundo
comprueba que la instrumentación, el registro privado y la comparación siguen
cumpliendo el contrato.
