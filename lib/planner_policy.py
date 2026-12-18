"""Política de prioridad de la siguiente práctica (RF-27).

La política vive aparte del motor para poder cambiarla sin tocar cómo se
construyen las acciones candidatas. El orden inicial es: reanudar, repasos
vencidos, patrones repetidos y variedad (escenas). Los empates se resuelven por
vencimiento, práctica menos reciente e id estable.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PRIORITY_ORDER = (
    "resume", "review", "pattern", "drill", "scene",
    "reformulate", "explain", "quick", "shadow",
)

PRIORITY_LABELS = {
    "resume": "Reanudar",
    "review": "Repaso vencido",
    "pattern": "Patrón repetido",
    "scene": "Variedad",
    "drill": "Drill clásico",
    "shadow": "Shadowing clásico",
    "reformulate": "Reformular",
    "explain": "Explicar sin palabras",
    "quick": "Rápidas",
    "free": "Elección libre",
}

# Decisiones pedagógicas sin criterio acordado: duraciones orientativas en
# minutos y margen para no repetir de inmediato una actividad recién hecha.
DURATIONS = {
    "resume": 5,
    "review": 3,
    "pattern": 10,
    "scene": 10,
    "drill": 3,
    "shadow": 8,
    "reformulate": 8,
    "explain": 8,
    "quick": 7,
    "free": 0,
}
TIME_OPTIONS = (5, 10, 15, 20, 30)
RECENT_COOLDOWN_MS = 30 * 60 * 1000
MAX_ALTERNATIVES = 8
MAX_EVIDENCE_REFS = 3


@dataclass(frozen=True)
class Policy:
    """Orden, duraciones y reglas de desempate inyectables en el planificador."""

    order: tuple[str, ...] = PRIORITY_ORDER
    durations: dict = field(default_factory=lambda: dict(DURATIONS))
    time_options: tuple[int, ...] = TIME_OPTIONS
    recent_cooldown_ms: int = RECENT_COOLDOWN_MS
    max_alternatives: int = MAX_ALTERNATIVES
    max_evidence_refs: int = MAX_EVIDENCE_REFS

    def priority(self, kind: str) -> int:
        try:
            return self.order.index(kind)
        except ValueError:
            return len(self.order)

    def duration(self, kind: str) -> int:
        value = self.durations.get(kind, 10)
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 10

    def sort_key(self, action: dict):
        """Clave determinista: evita lo recién completado y aplica los empates."""
        recent = 1 if action.get("recently_completed") else 0
        due = action.get("due")
        if not isinstance(due, (int, float)) or isinstance(due, bool):
            due = float("inf")
        last = action.get("last_practiced_at")
        if not isinstance(last, (int, float)) or isinstance(last, bool):
            last = 0
        return (
            recent,
            self.priority(action.get("kind", "")),
            due,
            last,
            str(action.get("id") or ""),
        )

    def fits(self, action: dict, minutes) -> bool:
        if minutes is None:
            return True
        try:
            available = int(minutes)
        except (TypeError, ValueError):
            return False
        return self.duration(action.get("kind", "")) <= available


DEFAULT_POLICY = Policy()
