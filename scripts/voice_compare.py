#!/usr/bin/env python3
"""Comparación local de voces Piper y Kokoro (RF-38).

Mide la síntesis en CPU con las mismas frases cortas, largas, preguntas y
cifras, separando carga en frío y ejecuciones con el motor preparado. No
instala motores ni descarga pesos: si un motor falta, lo marca pendiente sin
atribuirle tiempos.

Uso:
    python3 scripts/voice_compare.py                # mide lo instalado en local
    python3 scripts/voice_compare.py --simulated    # ejemplo ficticio, etiquetado
    python3 scripts/voice_compare.py --json --no-write
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib import voice_compare  # noqa: E402


def _ms(value) -> str:
    if value is None:
        return "—"
    return "%.1f ms" % float(value)


def describe(report: dict) -> str:
    lines = []
    origin = "DATOS SIMULADOS (ejemplo, no válidos para elegir voz)" \
        if report.get("source") == "simulated" else "mediciones reales en CPU"
    lines.append("Comparación de voces · %s" % origin)
    lines.append("Frases: " + ", ".join(
        "%s (%s)" % (item["id"], item["category"]) for item in report["phrases"]
    ))
    for name in voice_compare.ENGINES:
        engine = report["engines"][name]
        if engine["status"] == "pending":
            lines.append("- %s: PENDIENTE (%s); sin tiempos atribuidos"
                         % (name, engine.get("reason") or "no disponible"))
            continue
        if engine["status"] == "failed":
            lines.append("- %s: FALLO AL MEDIR (%s); sin tiempos atribuidos"
                         % (name, engine.get("reason") or "error"))
            continue
        cold, warm = engine["cold"], engine["warm"]
        lines.append(
            "- %s: fuente=%s · dispositivo=%s · carga=%s"
            % (name, engine["source"], engine["device"], _ms(engine.get("load_ms")))
        )
        lines.append(
            "  frío: muestras=%d mediana=%s p95=%s fallos=%d"
            % (cold["samples"], _ms(cold["median_ms"]), _ms(cold["p95_ms"]),
               cold["failures"])
        )
        lines.append(
            "  preparado: muestras=%d mediana=%s p95=%s fallos=%d"
            % (warm["samples"], _ms(warm["median_ms"]), _ms(warm["p95_ms"]),
               warm["failures"])
        )
    if report.get("pending_engines"):
        lines.append("Pendiente documentado: " + ", ".join(report["pending_engines"]))
    if report.get("warnings"):
        for warning in report["warnings"]:
            lines.append("Aviso: " + warning)
    lines.append("Guía de escucha manual: " + report["manual_listening_guide"])
    lines.append("Voz por defecto: Piper (no cambia sin comparación real y elección explícita).")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--engine", choices=("piper", "kokoro", "all"), default="all",
                        help="limita la comparación a un motor (el otro queda pendiente)")
    parser.add_argument("--repeats", type=int, default=2,
                        help="pasadas con el motor preparado (por defecto 2)")
    parser.add_argument("--simulated", action="store_true",
                        help="genera una comparación simulada y claramente etiquetada")
    parser.add_argument("--output", help="ruta del JSON de salida")
    parser.add_argument("--no-write", action="store_true",
                        help="no escribe data/voice-comparison.json")
    parser.add_argument("--json", action="store_true", help="imprime el JSON completo")
    parser.add_argument("--list-phrases", action="store_true",
                        help="muestra las frases usadas y termina")
    args = parser.parse_args(argv)

    if args.list_phrases:
        print(json.dumps(list(voice_compare.PHRASES), ensure_ascii=False, indent=2))
        return 0

    adapters = None
    clock = None
    if args.simulated:
        clock = voice_compare.SimulatedClock()
        adapters = voice_compare.simulated_adapters(clock)
    else:
        adapters = voice_compare.real_adapters()
    if args.engine != "all":
        chosen = args.engine
        adapters = {
            name: (adapter if name == chosen else {
                "available": False,
                "reason": "not_requested",
            })
            for name, adapter in adapters.items()
        }
    report = voice_compare.run_comparison(
        source="simulated" if args.simulated else "real",
        adapters=adapters,
        repeats=max(0, args.repeats),
        clock=clock,
    )
    wrote = None
    if not args.no_write:
        target = Path(args.output).expanduser() if args.output else None
        wrote = voice_compare.save_report(report, target)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(describe(report))
        if wrote is not None:
            print("Informe guardado en %s" % wrote.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
