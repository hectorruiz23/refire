"""Medición local del habla: voz, silencios internos y ritmo.

No conoce proveedores de conversación ni llama al modelo: recibe audio y la
transcripción aceptada del turno y devuelve agregados. La normalización del audio
es la de ``lib.audio`` (ffmpeg a WAV mono 16 kHz; si no hay ffmpeg, un WAV válido
se lee tal cual). El contrato de umbrales, unidades y campos está en
``docs/speech-metrics.md``.

Umbrales y unidades
-------------------
- Ventana de medición: 20 ms.
- Un frame es voz si su pico absoluto en PCM 16 bits alcanza 500 (≈ -36 dBFS).
- Una pausa interna es un tramo de silencio de al menos 700 ms entre dos frames
  de voz. Los márgenes inicial y final se excluyen siempre.
- Duraciones en segundos; «palabras por minuto» y «tasa de articulación» en
  palabras/minuto. Estas tasas se calculan con denominadores explícitos:
  ``words_per_minute = palabras / useful_duration_s * 60`` y
  ``articulation_rate = palabras / speech_duration_s * 60``.
- Cada causa de muestra no válida tiene su propio código en ``quality``; no se
  infiere el motivo de una pausa.
"""
from __future__ import annotations

import array
import math
import re
import struct
import sys
import tempfile
import wave
from pathlib import Path

from . import audio

__all__ = [
    "ALGORITHM_VERSION",
    "WINDOW_MS",
    "VOICE_THRESHOLD",
    "PAUSE_MIN_MS",
    "MIN_USEFUL_SECONDS",
    "QUALITY_CODES",
    "LEARNER_ROLES",
    "analyze",
    "accepted",
    "word_count",
    "measure_turns",
]

ALGORITHM_VERSION = 1
SAMPLE_RATE = audio.SAMPLE_RATE
WINDOW_MS = 20
VOICE_THRESHOLD = 500
PAUSE_MIN_MS = audio.PAUSE_MS
MIN_USEFUL_SECONDS = audio.MIN_SECONDS

LEARNER_ROLES = ("user", "learner")
QUALITY_OK = "ok"
QUALITY_CODES = (
    QUALITY_OK,
    "silence",
    "truncated",
    "empty_text",
    "zero_duration",
    "insufficient",
    "unreadable",
)
_STRUCTURAL_BAD = ("silence", "truncated", "zero_duration", "insufficient", "unreadable")
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['\u2019][A-Za-z0-9]+)*")
_MAX_PAUSES = 10000


class _AudioProblem(Exception):
    def __init__(self, quality: str):
        super().__init__(quality)
        self.quality = quality


def _guess_suffix(raw: bytes) -> str:
    if raw[:4] == b"RIFF":
        return ".wav"
    if raw[:4] == b"OggS":
        return ".ogg"
    if raw[:4] == b"\x1aE\xdf\xa3":
        return ".webm"
    if raw[:4] == b"fLaC":
        return ".flac"
    if raw[:3] == b"ID3" or raw[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return ".mp3"
    if raw[4:8] == b"ftyp":
        return ".m4a"
    return ".webm"


def _looks_like_audio(raw: bytes) -> bool:
    if not raw:
        return False
    if raw[:4] in (b"RIFF", b"OggS", b"fLaC"):
        return True
    if raw[:4] == b"\x1aE\xdf\xa3":
        return True
    if raw[:3] == b"ID3" or raw[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return True
    return raw[4:8] == b"ftyp"


def _wav_container_problem(raw: bytes):
    """Detecta WAV truncado (cabecera o chunks) antes de pasarlo por ffmpeg."""
    if not raw:
        return "unreadable"
    if raw[:4] != b"RIFF":
        return None
    if len(raw) < 12 or raw[8:12] != b"WAVE":
        return "truncated"
    offset = 12
    seen_data = False
    data_size = None
    while offset < len(raw):
        if len(raw) - offset < 8:
            return "truncated"
        chunk_id = raw[offset:offset + 4]
        size = struct.unpack("<I", raw[offset + 4:offset + 8])[0]
        payload_start = offset + 8
        payload_end = payload_start + size
        if payload_end > len(raw):
            return "truncated"
        if chunk_id == b"data":
            seen_data = True
            data_size = size
        offset = payload_end + (size & 1)
    if not seen_data:
        return "truncated"
    if data_size == 0:
        return "zero_duration"
    return None


def _read_pcm16(path: Path):
    """Lee PCM 16 bits mono y devuelve (muestras, rate). Lanza _AudioProblem."""
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate <= 0 or channels <= 0 or width <= 0:
                raise _AudioProblem("unreadable")
            if width != 2:
                raise _AudioProblem("unreadable")
            expected = frames * channels * width
            raw = wf.readframes(frames)
    except _AudioProblem:
        raise
    except EOFError as exc:
        raise _AudioProblem("truncated") from exc
    except (wave.Error, OSError) as exc:
        raise _AudioProblem("unreadable") from exc
    if len(raw) < expected:
        raise _AudioProblem("truncated")
    if frames == 0 or not raw:
        return array.array("h"), rate
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    if sys.byteorder == "big":
        samples.byteswap()
    if channels > 1:
        samples = samples[::channels]
    return samples, rate


def word_count(transcript) -> int:
    """Palabras de la transcripción aceptada (contracciones cuentan como una)."""
    if not isinstance(transcript, str):
        return 0
    return len(_WORD_RE.findall(transcript))


def _number(value, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return default
    return number


def _integer(value, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if not math.isfinite(float(value)) or value < 0:
        return default
    return int(value)


def _duration_list(value) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) > _MAX_PAUSES:
        return []
    return [round(_number(item), 3) for item in value]


def accepted(measurement, transcript, turn_id=None):
    """Recalcula la parte textual de una medición con la transcripción aceptada.

    Conserva los agregados acústicos (duraciones, pausas y segmentos) y vuelve a
    derivar palabras y tasas. Devuelve ``None`` si el objeto no tiene forma de
    medición; nunca guarda audio ni campos ajenos al contrato.
    """
    if not isinstance(measurement, dict):
        return None
    version = measurement.get("algorithm_version", ALGORITHM_VERSION)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        version = ALGORITHM_VERSION
    quality = measurement.get("quality")
    if quality not in QUALITY_CODES:
        quality = "unreadable"
    total = round(_number(measurement.get("total_duration_s")), 3)
    useful = round(_number(measurement.get("useful_duration_s")), 3)
    speech_duration = round(_number(measurement.get("speech_duration_s")), 3)
    pauses = _duration_list(measurement.get("pause_durations_s"))
    if "pause_durations_s" in measurement and isinstance(
        measurement.get("pause_durations_s"), (list, tuple)
    ):
        pause_total = round(sum(pauses), 3)
        pause_count = len(pauses)
    else:
        pause_total = round(_number(measurement.get("pause_duration_s")), 3)
        pause_count = _integer(measurement.get("pause_count"))
    segment_count = _integer(measurement.get("segment_count"))
    if segment_count == 0 and (useful > 0 or pause_count):
        segment_count = pause_count + 1
    mean_segment = measurement.get("mean_segment_duration_s")
    if isinstance(mean_segment, bool) or not isinstance(mean_segment, (int, float)):
        mean_segment = None
    else:
        mean_segment = round(_number(mean_segment), 3)
    if mean_segment is None and segment_count > 0:
        mean_segment = round(max(0.0, useful - pause_total) / segment_count, 3)
    words = word_count(transcript)

    words_per_minute = None
    articulation_rate = None
    if quality in _STRUCTURAL_BAD:
        valid = False
    elif useful <= 0 or speech_duration <= 0:
        quality = "zero_duration" if total <= 0 else "silence"
        valid = False
    elif useful < MIN_USEFUL_SECONDS:
        quality = "insufficient"
        valid = False
    elif words == 0:
        quality = "empty_text"
        valid = False
    else:
        quality = QUALITY_OK
        valid = True
        words_per_minute = round(words / useful * 60.0, 2)
        articulation_rate = round(words / speech_duration * 60.0, 2)

    stored_turn = measurement.get("turn_id")
    return {
        "turn_id": turn_id if turn_id is not None else stored_turn,
        "algorithm_version": version,
        "quality": quality,
        "valid": bool(valid),
        "total_duration_s": total,
        "useful_duration_s": useful,
        "speech_duration_s": speech_duration,
        "pause_count": pause_count,
        "pause_duration_s": pause_total,
        "pause_durations_s": pauses,
        "segment_count": segment_count,
        "mean_segment_duration_s": mean_segment,
        "word_count": words,
        "words_per_minute": words_per_minute,
        "articulation_rate": articulation_rate,
        "denominators_s": {
            "words_per_minute": useful,
            "articulation_rate": speech_duration,
        },
    }


def _invalid(turn_id, quality, transcript, total_duration_s=0.0):
    base = {
        "turn_id": turn_id,
        "algorithm_version": ALGORITHM_VERSION,
        "quality": quality,
        "valid": False,
        "total_duration_s": round(total_duration_s, 3),
        "useful_duration_s": 0.0,
        "speech_duration_s": 0.0,
        "pause_count": 0,
        "pause_duration_s": 0.0,
        "pause_durations_s": [],
        "segment_count": 0,
        "mean_segment_duration_s": None,
        "word_count": word_count(transcript),
        "words_per_minute": None,
        "articulation_rate": None,
        "denominators_s": {"words_per_minute": 0.0, "articulation_rate": 0.0},
    }
    return accepted(base, transcript, turn_id=turn_id)


def _measure_samples(samples, rate: int, transcript, turn_id, pause_ms: int):
    total = len(samples) / float(rate)
    if len(samples) == 0 or total <= 0:
        return _invalid(turn_id, "zero_duration", transcript, 0.0)

    # Recortar márgenes exactos de silencio: así añadir silencio a los extremos no
    # desplaza la rejilla de ventanas ni cambia las pausas internas.
    first = None
    last = None
    for index, value in enumerate(samples):
        if abs(value) >= VOICE_THRESHOLD:
            if first is None:
                first = index
            last = index
    if first is None:
        return _invalid(turn_id, "silence", transcript, total)
    trimmed = samples[first:last + 1]
    useful = len(trimmed) / float(rate)
    window = max(1, int(round(rate * WINDOW_MS / 1000.0)))

    runs = []
    cursor = 0
    while cursor < len(trimmed):
        block = trimmed[cursor:cursor + window]
        peak = max(abs(value) for value in block)
        active = peak >= VOICE_THRESHOLD
        start = cursor / float(rate)
        end = (cursor + len(block)) / float(rate)
        if runs and runs[-1]["active"] == active:
            runs[-1]["end"] = end
        else:
            runs.append({"active": active, "start": start, "end": end})
        cursor += len(block)

    speech_duration = sum(run["end"] - run["start"] for run in runs if run["active"])
    pause_threshold = pause_ms / 1000.0
    pauses = []
    segments = []
    segment_start = runs[0]["start"]
    for run in runs[1:]:
        if run["active"]:
            if segment_start is None:
                segment_start = run["start"]
            continue
        length = run["end"] - run["start"]
        if length + 1e-9 >= pause_threshold:
            pauses.append(round(length, 3))
            segments.append(round(run["start"] - segment_start, 3))
            segment_start = None
        # Un silencio corto (< pausa) sigue dentro del mismo segmento.
    # El último tramo de voz cierra el segmento abierto. Como los extremos están
    # recortados, runs[0] y runs[-1] son de voz.
    if runs[-1]["active"]:
        if segment_start is None:
            segment_start = runs[-1]["start"]
        segments.append(round(runs[-1]["end"] - segment_start, 3))

    pause_total = round(sum(pauses), 3)
    segment_count = len(segments)
    mean_segment = round(sum(segments) / segment_count, 3) if segment_count else None
    base = {
        "turn_id": turn_id,
        "algorithm_version": ALGORITHM_VERSION,
        "quality": QUALITY_OK,
        "valid": True,
        "total_duration_s": round(total, 3),
        "useful_duration_s": round(useful, 3),
        "speech_duration_s": round(speech_duration, 3),
        "pause_count": len(pauses),
        "pause_duration_s": pause_total,
        "pause_durations_s": pauses,
        "segment_count": segment_count,
        "mean_segment_duration_s": mean_segment,
        "word_count": word_count(transcript),
        "words_per_minute": None,
        "articulation_rate": None,
        "denominators_s": {
            "words_per_minute": round(useful, 3),
            "articulation_rate": round(speech_duration, 3),
        },
    }
    return accepted(base, transcript, turn_id=turn_id)


def analyze(audio_source, transcript, *, turn_id=None, pause_ms: int = PAUSE_MIN_MS):
    """Mide un turno grabado con su transcripción aceptada.

    ``audio_source`` puede ser una ruta o bytes (WAV, webm/opus...). Nunca deja
    ficheros de audio nuevos: los temporales de normalización se borran siempre.
    Los errores de audio se devuelven como medición no válida con su ``quality``.
    """
    temporary_dir = None
    normalized = None
    temporary_normalized = False
    source_path = None
    try:
        if isinstance(audio_source, (bytes, bytearray, memoryview)):
            raw = bytes(audio_source)
            problem = _wav_container_problem(raw)
            if problem is not None:
                return _invalid(turn_id, problem, transcript,
                                audio_container_duration(raw))
            if not _looks_like_audio(raw):
                return _invalid(turn_id, "unreadable", transcript)
            temporary_dir = tempfile.TemporaryDirectory(prefix="refire-speech-")
            source_path = Path(temporary_dir.name) / ("input" + _guess_suffix(raw))
            source_path.write_bytes(raw)
        else:
            source_path = Path(audio_source)
            try:
                raw = source_path.read_bytes()
            except OSError:
                return _invalid(turn_id, "unreadable", transcript)
            problem = _wav_container_problem(raw)
            if problem is not None:
                return _invalid(turn_id, problem, transcript,
                                audio_container_duration(raw))
        try:
            normalized, temporary_normalized = audio.normalize_wav(source_path)
            samples, rate = _read_pcm16(normalized)
        except _AudioProblem as problem:
            return _invalid(turn_id, problem.quality, transcript)
        except audio.AudioUnavailable:
            return _invalid(turn_id, "unreadable", transcript)
        except audio.AudioInvalid:
            return _invalid(turn_id, "truncated", transcript)
        except (OSError, EOFError, wave.Error):
            return _invalid(turn_id, "unreadable", transcript)
        return _measure_samples(samples, rate, transcript, turn_id, pause_ms)
    finally:
        if temporary_normalized and normalized is not None and source_path != normalized:
            try:
                normalized.unlink()
            except OSError:
                pass
        if temporary_dir is not None:
            temporary_dir.cleanup()


def audio_container_duration(raw: bytes) -> float:
    """Duración declarada de un WAV truncado, para no inventar medidas útiles."""
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return 0.0
    offset = 12
    byte_rate = None
    data_size = None
    while offset + 8 <= len(raw):
        chunk_id = raw[offset:offset + 4]
        size = struct.unpack("<I", raw[offset + 4:offset + 8])[0]
        payload_start = offset + 8
        if chunk_id == b"fmt " and len(raw) >= payload_start + 16:
            _format, channels, rate, rate_bytes, _align, bits = struct.unpack(
                "<HHIIHH", raw[payload_start:payload_start + 16]
            )
            byte_rate = rate_bytes or (rate * channels * bits // 8)
        if chunk_id == b"data":
            data_size = size
            break
        payload_end = payload_start + size
        if payload_end > len(raw):
            break
        offset = payload_end + (size & 1)
    if byte_rate and data_size is not None:
        return data_size / float(byte_rate)
    return 0.0


def _turn_field(turn, names, default=None):
    if isinstance(turn, dict):
        for name in names:
            if name in turn and turn[name] is not None:
                return turn[name]
        return default
    for name in names:
        value = getattr(turn, name, None)
        if value is not None:
            return value
    return default


def measure_turns(turns, *, base_dir=None):
    """Mide solo los turnos grabados del alumno; ignora los de Sam y los escritos.

    Acepta diccionarios (``role``/``author``, ``wav``/``audio``, ``text``/``content``)
    y objetos con atributos como ``TurnRecord``. Si una ruta es relativa y se pasa
    ``base_dir``, se resuelve contra él.
    """
    results = []
    for turn in turns or []:
        role = str(_turn_field(turn, ("role", "author"), "") or "").strip().lower()
        if role not in LEARNER_ROLES:
            continue
        wav = _turn_field(turn, ("wav", "audio"))
        if not wav:
            continue
        path = Path(wav)
        if base_dir is not None and not path.is_absolute():
            path = Path(base_dir) / path
        transcript = _turn_field(turn, ("text", "content"), "")
        turn_id = _turn_field(turn, ("number", "id", "turn_id", "position"))
        results.append(
            analyze(path, transcript if isinstance(transcript, str) else "",
                    turn_id=turn_id)
        )
    return results
