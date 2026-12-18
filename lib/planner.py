"""Planificador determinista de la siguiente práctica (RF-27).

Recibe la fecha, el historial, las evidencias vigentes, las tarjetas vencidas,
la disponibilidad de audio y el tiempo elegido (si existe). Devuelve una acción
disponible con objetivo, duración estimada, motivo legible, referencias de
evidencia y alternativas. No llama al modelo ni ordena prioridades con él.

Toda la política de prioridad (orden, duraciones, margen de repetición y
desempates) vive en ``lib/planner_policy.py`` y puede sustituirse pasando otra
``Policy`` a ``build``.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from . import classic as classic_module
from . import evidence as evidence_module
from . import observations, practice, recurrence
from .planner_policy import DEFAULT_POLICY, PRIORITY_LABELS, Policy

DAY_MS = 86_400_000
CATALOG_PATH = Path(__file__).resolve().parent.parent / "static" / "scenes.json"


def load_catalog(path=None) -> list[dict]:
    """Carga el catálogo de escenas; vacío si falta o no es válido."""
    target = Path(path) if path is not None else CATALOG_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [dict(item) for item in data if isinstance(item, dict)]


def _slug(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "escena"


def _phrase_key(value) -> str:
    return evidence_module.phrase_key(value)


def _timestamp(value, *, default=None):
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError("La fecha debe ser un entero en milisegundos o una fecha ISO.")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("La fecha debe ser un entero en milisegundos o una fecha ISO.")
        if value < 0:
            raise ValueError("La fecha no puede ser negativa.")
        return int(value)
    return evidence_module.parse_time(value)


def _moment(record) -> int:
    if not isinstance(record, dict):
        return 0
    for key in ("updated_at", "created_at", "occurred_at", "time"):
        value = record.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    return 0


def _normalize_minutes(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("El tiempo disponible debe ser un entero de minutos.")
    if isinstance(value, str):
        stripped = value.strip().lower()
        if stripped in ("", "all", "todo", "todos", "any", "sin-limite", "sin limite"):
            return None
        if stripped.endswith("min"):
            stripped = stripped[:-3].strip()
        try:
            number = int(stripped)
        except ValueError as exc:
            raise ValueError("El tiempo disponible debe ser un entero de minutos.") from exc
    elif isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("El tiempo disponible debe ser un entero de minutos.")
        number = int(value)
    else:
        raise ValueError("El tiempo disponible debe ser un entero de minutos.")
    if number < 0 or number > 600:
        raise ValueError("El tiempo disponible debe estar entre 0 y 600 minutos.")
    return number


def _normalize_audio(value, default=True) -> bool:
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        key = value.strip().casefold()
        if key in ("0", "false", "no", "off", "sin", "sin_audio", "muted", "escrita"):
            return False
        if key in ("1", "true", "yes", "on", "si", "sí", "con", "audio", "oral"):
            return True
    return bool(default)


def _date_text(moment) -> str:
    try:
        return datetime.fromtimestamp(int(moment) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return "—"


def _plural(count: int, one: str, many: str) -> str:
    return one if count == 1 else many


def _with_audio(reason: str, audio_available: bool) -> str:
    if audio_available:
        return reason
    return reason + " Sin audio: puedes responder por escrito."


def _ref_from_recovery(record) -> dict:
    return {
        "id": record.get("id"),
        "source": "recovery",
        "kind": record.get("kind"),
        "phrase": record.get("phrase") or "",
        "occurred_at": int(record.get("occurred_at") or 0),
        "session_id": record.get("session_id"),
        "turn": record.get("turn"),
        "quote": record.get("quote") or "",
        "note": record.get("note") or "",
        "task_type": record.get("task_type") or "",
        "max_clue": int(record.get("max_clue") or 0),
        "origin": record.get("origin") or "",
        "outcome": record.get("outcome"),
        "status": "confirmed",
    }


def _ref_from_observation(occurrence) -> dict:
    return {
        "id": occurrence.get("evidence_id") or occurrence.get("id") or occurrence.get("observation_id"),
        "source": "observation",
        "kind": occurrence.get("category") or "observation",
        "category": occurrence.get("category"),
        "phrase": occurrence.get("phrase"),
        "occurred_at": int(occurrence.get("occurred_at") or 0),
        "session_id": occurrence.get("session_id"),
        "review_id": occurrence.get("review_id"),
        "turn": occurrence.get("turn"),
        "quote": occurrence.get("quote") or occurrence.get("original") or "",
        "better": occurrence.get("better") or "",
        "why": occurrence.get("why") or "",
        "pattern": occurrence.get("pattern_key") or occurrence.get("pattern"),
        "decision": occurrence.get("decision"),
        "status": "valid",
    }


def _dedupe_refs(refs, limit) -> list[dict]:
    seen = set()
    clean = []
    for ref in refs:
        key = (ref.get("source"), ref.get("id"))
        if key in seen:
            continue
        seen.add(key)
        clean.append(ref)
    clean.sort(key=lambda row: (-int(row.get("occurred_at") or 0), str(row.get("id") or "")))
    return clean[:limit]


def _valid_recovery(records, policy: Policy):
    by_card = {}
    all_valid = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        status = record.get("status", "confirmed")
        kind = record.get("kind")
        if status != "confirmed":
            continue
        if kind is not None and kind not in evidence_module.KINDS:
            continue
        item = dict(record)
        if not item.get("id"):
            continue
        item["occurred_at"] = int(item.get("occurred_at") or 0)
        all_valid.append(item)
        card_id = item.get("card_id")
        if card_id:
            by_card.setdefault(card_id, []).append(item)
    return by_card, all_valid


def _practice_records(reviews, sessions):
    """Sesiones cerradas una sola vez, combinando sesión y revisión si existen."""
    by_key = {}
    for session in sessions or []:
        if not isinstance(session, dict) or not session.get("id"):
            continue
        if session.get("status") == "open":
            continue
        key = str(session["id"])
        by_key[key] = {
            "id": key,
            "title": session.get("title") or "",
            "kind": session.get("kind") or "",
            "target": session.get("target") or "",
            "moment": _moment(session),
            "outcome": session.get("outcome") or "",
            "focus": session.get("focus") or "",
            "next": session.get("next") or "",
            "strength": session.get("strength") or "",
            "session_id": key,
        }
    for review in reviews or []:
        if not isinstance(review, dict):
            continue
        if review.get("status") not in (None, "done"):
            continue
        key = str(review.get("session_id") or review.get("id") or "")
        if not key:
            continue
        moment = _moment(review)
        if key in by_key:
            existing = by_key[key]
            existing["moment"] = max(existing["moment"], moment)
            if not existing["title"]:
                existing["title"] = review.get("title") or ""
            if not existing["kind"]:
                existing["kind"] = review.get("kind") or ""
            for field_name in ("focus", "next", "strength"):
                if not existing.get(field_name):
                    existing[field_name] = review.get(field_name) or ""
        else:
            by_key[key] = {
                "id": key,
                "title": review.get("title") or "",
                "kind": review.get("kind") or "",
                "target": "",
                "moment": moment,
                "outcome": "",
                "focus": review.get("focus") or "",
                "next": review.get("next") or "",
                "strength": review.get("strength") or "",
                "session_id": review.get("session_id") or key,
            }
    return list(by_key.values())


EVIDENCE_KIND_LABELS = {
    "recognition": "reconocimiento declarado",
    "assisted": "uso asistido",
    "recall": "recuperación solicitada",
    "spontaneous": "uso espontáneo",
}
OUTCOME_LABELS = {
    "remembered": "lo recordaste",
    "review": "necesita repaso",
    "completed": "completada",
}


def _previous_result(ctx):
    """Resumen legible del último resultado para explicar la recomendación siguiente."""
    last = ctx.get("last_completed")
    evidence_rows = ctx.get("all_recovery") or []
    latest_evidence = None
    for record in evidence_rows:
        if not isinstance(record, dict):
            continue
        if latest_evidence is None or (
            int(record.get("occurred_at") or 0), str(record.get("id") or "")
        ) > (
            int(latest_evidence.get("occurred_at") or 0), str(latest_evidence.get("id") or "")
        ):
            latest_evidence = record
    if last is None and latest_evidence is None:
        return None
    parts = []
    data = {
        "available": True,
        "session_id": None,
        "title": "",
        "kind": "",
        "outcome": "",
        "focus": "",
        "next": "",
        "completed_at": 0,
        "evidence": None,
    }
    if last is not None:
        data.update({
            "session_id": last.get("session_id") or last.get("id"),
            "title": last.get("title") or "",
            "kind": last.get("kind") or "",
            "outcome": last.get("outcome") or "",
            "focus": last.get("focus") or "",
            "next": last.get("next") or "",
            "completed_at": int(last.get("moment") or 0),
        })
        title = data["title"] or "tu última práctica"
        details = []
        if data["outcome"]:
            details.append(OUTCOME_LABELS.get(data["outcome"], data["outcome"]))
        if data["focus"]:
            details.append("objetivo: %s" % data["focus"])
        if data["next"]:
            details.append("siguiente reto: %s" % data["next"])
        head = "Resultado anterior de «%s»" % title
        if details:
            head += " (%s)" % "; ".join(details)
        parts.append(head + ".")
    if latest_evidence is not None:
        kind = latest_evidence.get("kind") or ""
        label = EVIDENCE_KIND_LABELS.get(kind, kind or "práctica")
        phrase = latest_evidence.get("phrase") or latest_evidence.get("quote") or "expresión"
        data["evidence"] = {
            "id": latest_evidence.get("id"),
            "card_id": latest_evidence.get("card_id"),
            "phrase": phrase,
            "kind": kind,
            "occurred_at": int(latest_evidence.get("occurred_at") or 0),
            "session_id": latest_evidence.get("session_id"),
            "turn": latest_evidence.get("turn"),
            "origin": latest_evidence.get("origin") or "",
        }
        parts.append("Última evidencia: «%s» (%s)." % (phrase, label))
    data["summary"] = " ".join(parts)
    return data


def _classic_target(ctx):
    """Expresión o foco más reciente para emparejar drills y shadowing."""
    for record in ctx.get("all_recovery") or []:
        if isinstance(record, dict) and record.get("phrase"):
            return str(record.get("phrase"))
    last = ctx.get("last_completed")
    if isinstance(last, dict) and last.get("target"):
        return str(last.get("target"))
    if isinstance(last, dict) and last.get("focus"):
        return str(last.get("focus"))
    cards = [card for card in (ctx.get("cards") or []) if isinstance(card, dict)]
    if cards:
        due_cards = [card for card in cards
                     if isinstance(card.get("due"), (int, float))
                     and card.get("due") <= ctx.get("now", 0)]
        chosen = sorted(due_cards or cards,
                        key=lambda card: (card.get("due") if isinstance(card.get("due"), (int, float))
                                          else float("inf"), str(card.get("id") or "")))[0]
        if chosen.get("phrase"):
            return str(chosen.get("phrase"))
    return ""


def _build_context(now, history, sessions, evidence, cards, audio_available, policy):
    reviews = [
        review for review in (history or [])
        if isinstance(review, dict) and review.get("status") in (None, "done")
    ]
    # Compatibilidad: si llega una sesión mezclada en el historial, se separa.
    for item in history or []:
        if isinstance(item, dict) and item.get("turns") is not None and item.get("status") in ("open", "closed"):
            if item not in sessions:
                sessions = list(sessions or []) + [item]
    sessions = [session for session in (sessions or []) if isinstance(session, dict)]
    cards = [card for card in (cards or []) if isinstance(card, dict)]
    practice = _practice_records(reviews, sessions)
    last_completed = max(practice, key=lambda row: (row["moment"], row["id"])) if practice else None
    cutoff = now - max(0, int(policy.recent_cooldown_ms))
    recent_activity = bool(last_completed and cutoff <= last_completed["moment"] <= now)
    recent_titles = {
        _phrase_key(row.get("title")) for row in practice
        if cutoff <= row["moment"] <= now and _phrase_key(row.get("title"))
    }
    recent_targets = {
        _phrase_key(row.get("target")) for row in practice
        if cutoff <= row["moment"] <= now and _phrase_key(row.get("target"))
    }
    recent_activity_moment = last_completed["moment"] if recent_activity else None
    recovery_by_card, all_recovery = _valid_recovery(evidence, policy)
    obs_doc = observations.evidence(reviews)
    valid_observations = obs_doc["observations"]
    valid_obs_ids = {obs.get("evidence_id") for obs in valid_observations}
    observations_by_phrase = {}
    for obs in valid_observations:
        key = _phrase_key(obs.get("phrase"))
        if key:
            observations_by_phrase.setdefault(key, []).append(obs)
    recurring = recurrence.build(reviews, sessions)
    ctx = {
        "now": now,
        "reviews": reviews,
        "sessions": sessions,
        "cards": cards,
        "policy": policy,
        "audio_available": audio_available,
        "practice": practice,
        "last_completed": last_completed,
        "recent_activity": recent_activity,
        "recent_activity_moment": recent_activity_moment,
        "recent_titles": recent_titles,
        "recent_targets": recent_targets,
        "recovery_by_card": recovery_by_card,
        "all_recovery": all_recovery,
        "valid_observations": valid_observations,
        "valid_obs_ids": valid_obs_ids,
        "observations_by_phrase": observations_by_phrase,
        "recurring": recurring,
    }
    ctx["previous_result"] = _previous_result(ctx)
    return ctx


def _action_base(policy, kind, action_id, title, objective, reason, audio_available,
                 evidence_refs=None, **extra):
    minutes = policy.duration(kind)
    action = {
        "id": action_id,
        "kind": kind,
        "category": kind,
        "priority": policy.priority(kind),
        "priority_label": PRIORITY_LABELS.get(kind, kind),
        "title": title,
        "objective": objective,
        "estimated_minutes": minutes,
        "duration_minutes": minutes,
        "reason": _with_audio(reason, audio_available),
        "evidence_refs": list(evidence_refs or []),
        "audio_required": False,
        "written_available": True,
        "written": True,
        "mode": "spoken" if audio_available else "written",
        "modes": ["spoken", "written"] if audio_available else ["written"],
        "recently_completed": False,
    }
    action.update(extra)
    return action


def _resume_actions(ctx):
    policy = ctx["policy"]
    current = None
    for session in ctx["sessions"]:
        if session.get("status") == "open":
            if current is None or (_moment(session), str(session.get("id"))) > (
                _moment(current), str(current.get("id"))
            ):
                current = session
    if current is None:
        return []
    session_id = str(current.get("id"))
    title = current.get("title") or "Conversación en curso"
    goal = current.get("goal") or "Termina la conversación que tienes en curso."
    reason = "Tienes una conversación en curso: «%s». Puedes continuarla antes de empezar otra actividad." % title
    return [_action_base(
        policy, "resume", "resume:" + session_id,
        "Continuar: «%s»" % title,
        goal,
        reason,
        ctx["audio_available"],
        session_id=session_id,
        session_title=title,
        last_practiced_at=_moment(current),
    )]


def _card_reason(card, now, refs, audio_available):
    phrase = card.get("phrase") or "expresión"
    due = card.get("due")
    if isinstance(due, (int, float)):
        overdue = max(0, int((now - due) // DAY_MS))
        if overdue >= 1:
            reason = "Repaso vencido: «%s» tocaba repasarla el %s (hace %d %s)." % (
                phrase, _date_text(due), overdue, _plural(overdue, "día", "días"))
        else:
            reason = "Repaso vencido: «%s» vence ahora." % phrase
    else:
        reason = "Repaso vencido: «%s» está pendiente." % phrase
    if refs:
        last = refs[0]
        reason += " Última evidencia: %s (%s)." % (
            _date_text(last.get("occurred_at")), last.get("kind") or "práctica")
    else:
        reason += " Aún no tiene evidencias confirmadas."
    return reason


def _review_actions(ctx):
    policy = ctx["policy"]
    now = ctx["now"]
    actions = []
    for card in ctx["cards"]:
        card_id = card.get("id")
        phrase = card.get("phrase")
        if not card_id or not isinstance(phrase, str) or not phrase.strip():
            continue
        try:
            due = _timestamp(card.get("due"), default=None)
        except ValueError:
            continue
        if due is None or due > now:
            continue
        key = _phrase_key(phrase)
        refs = [
            _ref_from_recovery(record)
            for record in ctx["recovery_by_card"].get(card_id, [])
        ]
        refs.extend(
            _ref_from_observation(obs)
            for obs in ctx["observations_by_phrase"].get(key, [])
        )
        refs = _dedupe_refs(refs, policy.max_evidence_refs)
        last_practiced = max((int(ref.get("occurred_at") or 0) for ref in refs), default=0)
        recent = bool(
            (last_practiced and now - int(policy.recent_cooldown_ms) <= last_practiced <= now)
            or (ctx["recent_activity"] and key in ctx["recent_targets"])
        )
        reason = _card_reason(card, now, refs, ctx["audio_available"])
        action = _action_base(
            policy, "review", "review:" + str(card_id),
            "Repaso: «%s»" % phrase,
            "Recuperar de memoria «%s»" % phrase,
            reason,
            ctx["audio_available"],
            evidence_refs=refs,
            card_id=card_id,
            phrase=phrase,
            cue=card.get("cue") or "",
            due=due,
            last_practiced_at=last_practiced,
            recently_completed=recent,
        )
        actions.append(action)
    return actions


def _pattern_reason(group, refs, audio_available):
    label = group.get("label") or group.get("pattern") or "patrón"
    sessions = int(group.get("sessions") or 0)
    occurrences = int(group.get("occurrences") or len(refs))
    return "Patrón repetido: %s aparece en %d %s con %d %s vigente%s." % (
        label, sessions, _plural(sessions, "sesión", "sesiones"),
        occurrences, _plural(occurrences, "cita", "citas"),
        "" if occurrences == 1 else "s",
    )


def _pattern_actions(ctx):
    policy = ctx["policy"]
    valid_ids = ctx["valid_obs_ids"]
    actions = []
    for group in ctx["recurring"].get("errors") or []:
        if not isinstance(group, dict):
            continue
        if not (group.get("is_recurring") or group.get("status") == "recurring"):
            continue
        if int(group.get("occurrences") or 0) < 2 and not group.get("is_recurring"):
            continue
        items = [
            item for item in (group.get("items") or [])
            if isinstance(item, dict) and item.get("evidence_id") in valid_ids
        ]
        if not items:
            # Sin citas vigentes no se recomienda el patrón.
            continue
        refs = _dedupe_refs(
            [_ref_from_observation(item) for item in items],
            policy.max_evidence_refs,
        )
        latest = max(
            max(int(item.get("occurred_at") or 0), int(item.get("reviewed_at") or 0))
            for item in items
        )
        latest_occurred = max(int(item.get("occurred_at") or 0) for item in items)
        label = group.get("label") or group.get("pattern") or "Patrón"
        family = group.get("family_label") or group.get("family") or ""
        reason = _pattern_reason(group, refs, ctx["audio_available"])
        if family:
            reason += " Familia: %s." % family
        recent = bool(ctx["now"] - int(policy.recent_cooldown_ms) <= latest <= ctx["now"])
        key = group.get("key") or group.get("pattern") or label
        action = _action_base(
            policy, "pattern", "pattern:" + str(key),
            "Patrón: %s" % label,
            "Practicar %s en una conversación corta" % label,
            reason,
            ctx["audio_available"],
            evidence_refs=refs,
            pattern_key=key,
            pattern=group.get("pattern") or "",
            pattern_label=label,
            family=group.get("family") or "other",
            occurrences=int(group.get("occurrences") or len(items)),
            sessions=int(group.get("sessions") or 0),
            last_practiced_at=latest_occurred,
            recently_completed=recent,
            opener="Let's practise a short, natural situation focused on this pattern. Give me one sentence to improve.",
        )
        actions.append(action)
    return actions


def _scene_reason(scene, ctx, kind_count, kind_last):
    now = ctx["now"]
    title = scene.get("title") or "escena"
    kind = scene.get("kind") or "práctica"
    if not ctx["practice"] and not ctx["valid_observations"] and not ctx["reviews"]:
        return "Primera práctica: empieza con una escena accesible de %d min." % ctx["policy"].duration("scene")
    if kind_count <= 0:
        return "Variedad: aún no has practicado «%s». Empieza con «%s»." % (kind, title)
    days = max(0, int((now - kind_last) // DAY_MS)) if kind_last else 0
    if days >= 1:
        return "Variedad: retomas «%s» tras %d %s con «%s»." % (
            kind, days, _plural(days, "día", "días"), title)
    return "Variedad: prueba «%s» para cambiar de tipo de práctica." % title


def _scene_actions(ctx, catalog):
    policy = ctx["policy"]
    now = ctx["now"]
    title_last = {}
    kind_last = {}
    kind_count = {}
    for row in ctx["practice"]:
        title_key = _phrase_key(row.get("title"))
        kind_key = (row.get("kind") or "").strip().casefold()
        moment = int(row.get("moment") or 0)
        if title_key:
            title_last[title_key] = max(title_last.get(title_key, 0), moment)
        if kind_key:
            kind_last[kind_key] = max(kind_last.get(kind_key, 0), moment)
            kind_count[kind_key] = kind_count.get(kind_key, 0) + 1
    actions = []
    seen_ids = set()
    for index, scene in enumerate(catalog or []):
        if not isinstance(scene, dict):
            continue
        title = scene.get("title") or ""
        if not title.strip():
            continue
        base_id = "scene:" + _slug(title)
        action_id = base_id
        suffix = 2
        while action_id in seen_ids:
            action_id = "%s-%d" % (base_id, suffix)
            suffix += 1
        seen_ids.add(action_id)
        title_key = _phrase_key(title)
        kind_key = (scene.get("kind") or "").strip().casefold()
        scene_last = title_last.get(title_key, 0)
        kind_time = kind_last.get(kind_key, 0)
        last_practiced = max(scene_last, kind_time)
        recent = bool(title_key and title_key in ctx["recent_titles"])
        refs = []
        reason = _scene_reason(scene, ctx, kind_count.get(kind_key, 0), kind_time)
        action = _action_base(
            policy, "scene", action_id,
            "Escena: %s" % title,
            scene.get("goal") or "Practica inglés en una situación cotidiana.",
            reason,
            ctx["audio_available"],
            evidence_refs=refs,
            scene_id=base_id,
            scene_index=index,
            scene_title=title,
            scene_kind=scene.get("kind") or "",
            scene_goal=scene.get("goal") or "",
            last_practiced_at=last_practiced,
            recently_completed=recent,
        )
        actions.append(action)
    return actions


def _guided_actions(ctx):
    """Tres actividades guiadas de Practicar (RF-30), disponibles con voz o texto."""
    policy = ctx["policy"]
    actions = []
    for item in practice.planner_activities():
        kind = item["kind"]
        action = _action_base(
            policy, kind, "activity:" + kind,
            item["title"],
            item["objective"],
            "Flexibilidad y espontaneidad: %s" % item["description"],
            ctx["audio_available"],
            activity_id=kind,
            task_id=item["task_id"],
            task_title=item["task_title"],
            practice_route="#practice?activity=%s&task=%s" % (kind, item["task_id"]),
            brief_mode=True,
            last_practiced_at=0,
        )
        actions.append(action)
    return actions


def _free_action(ctx, minutes):
    policy = ctx["policy"]
    audio_available = ctx["audio_available"]
    minutes_value = 0 if minutes is None else int(minutes)
    if minutes is None:
        reason = "No hay una actividad concreta disponible ahora; elige libremente una escena o escribe qué quieres practicar."
    else:
        reason = (
            "Ninguna actividad propuesta encaja en %d %s. Puedes elegir libremente "
            "una escena o escribir la práctica que quieras." % (
                minutes_value, _plural(minutes_value, "minuto", "minutos"))
        )
    return _action_base(
        policy, "free", "free",
        "Elige tu propia práctica",
        "Elige libremente una escena o escribe lo que quieras practicar.",
        reason,
        audio_available,
        free_choice=True,
        minutes=minutes,
    )


def _classic_actions(ctx, classic_doc):
    """Acciones candidatas para drills y shadowing clásicos (RF-39)."""
    policy = ctx["policy"]
    audio_available = ctx["audio_available"]
    actions = []
    drill = classic_doc.get("drills") if isinstance(classic_doc, dict) else None
    if isinstance(drill, dict) and drill.get("available"):
        drill_id = str(drill.get("id") or "")
        action = _action_base(
            policy, "drill", "drill:" + drill_id,
            drill.get("title") or "Drill clásico",
            "Practicar el hueco del drill y comprobar la respuesta clásica.",
            drill.get("reason") or "Drill clásico disponible.",
            audio_available,
            drill_id=drill_id,
            pattern=drill.get("pattern") or "",
            prompt=drill.get("prompt") or "",
            classic_url=drill.get("url") or ("index.html#drills?id=" + drill_id),
            catalog_url=drill.get("catalog_url") or "index.html#drills",
            route="classic",
        )
        actions.append(action)
    shadow = classic_doc.get("shadow") if isinstance(classic_doc, dict) else None
    if isinstance(shadow, dict) and shadow.get("available"):
        phrase_id = str(shadow.get("id") or "")
        action = _action_base(
            policy, "shadow", "shadow:" + phrase_id,
            shadow.get("title") or "Shadowing clásico",
            "Repetir la frase sobre la referencia y comparar la melodía.",
            shadow.get("reason") or "Shadowing clásico disponible.",
            audio_available,
            phrase_id=phrase_id,
            phrase_text=shadow.get("text") or "",
            has_ref=True,
            classic_url=shadow.get("url") or ("index.html#shadow?phrase=" + phrase_id),
            catalog_url=shadow.get("catalog_url") or "index.html#shadow",
            route="classic",
        )
        actions.append(action)
    return actions


def build(*, now=None, date=None, history=None, evidence=None, cards=None,
          audio_available=None, audio=None, minutes=None, time_available=None,
          sessions=None, current=None, catalog=None, preferences=None,
          policy=None, drills=None, shadow_phrases=None, classic=None,
          return_hash="#home") -> dict:
    """Construye la propuesta determinista de siguiente práctica.

    Acepta ``now`` (ms o ISO) o su alias ``date``; ``history`` son revisiones
    (con sus observaciones), ``sessions`` las sesiones del estudio, ``evidence``
    las evidencias de recuperación y ``cards`` las tarjetas (se filtran las
    vencidas). ``minutes`` es el tiempo elegido o ``None`` si no hay límite.
    """
    selected = policy or DEFAULT_POLICY
    if not isinstance(selected, Policy):
        raise ValueError("La política debe ser una instancia de planner_policy.Policy.")
    if audio_available is None:
        audio_available = True if audio is None else audio
    if minutes is None and time_available is not None:
        minutes = time_available
    raw_now = now if now is not None else date
    now_ms = _timestamp(raw_now, default=int(time.time() * 1000))
    minutes_value = _normalize_minutes(minutes)
    if preferences and audio_available is True and "audio" in preferences:
        audio_available = _normalize_audio(preferences.get("audio"), True)
    audio = _normalize_audio(audio_available, True)
    if current is not None:
        sessions = list(sessions or [])
        current_id = current.get("id")
        if not any(
            isinstance(row, dict) and row.get("id") == current_id for row in sessions
        ):
            sessions.append(current)
    if not isinstance(history, (list, tuple)):
        history = []
    if not isinstance(evidence, (list, tuple)):
        evidence = []
    if not isinstance(cards, (list, tuple)):
        cards = []
    if catalog is None:
        catalog = load_catalog()
    ctx = _build_context(
        now_ms, list(history), sessions, list(evidence), list(cards), audio, selected
    )
    classic_doc = None
    if isinstance(classic, dict):
        classic_doc = classic
    elif drills is not None or shadow_phrases is not None:
        classic_doc = classic_module.recommendations(
            drills=drills,
            shadow_phrases=shadow_phrases,
            target=_classic_target(ctx),
            audio_available=audio,
            now=now_ms,
            return_hash=return_hash,
        )
    # La última revisión también aporta objetivo/next si la sesión no los tenía.
    if ctx.get("previous_result") and classic_doc is not None:
        target = classic_doc.get("target") or _classic_target(ctx)
        if target and not classic_doc.get("target"):
            classic_doc["target"] = target
    candidates = []
    candidates.extend(_resume_actions(ctx))
    candidates.extend(_review_actions(ctx))
    candidates.extend(_pattern_actions(ctx))
    if classic_doc is not None:
        candidates.extend(_classic_actions(ctx, classic_doc))
    candidates.extend(_scene_actions(ctx, catalog))
    candidates.extend(_guided_actions(ctx))
    # Las acciones recién completadas se colocan detrás de sus alternativas si
    # existen; la política decide el resto del orden y los desempates.
    previous = ctx.get("previous_result")
    if previous:
        for action in candidates:
            action["previous_result"] = previous
            summary = previous.get("summary") or ""
            if summary and summary not in (action.get("reason") or ""):
                action["reason"] = (action.get("reason") or "") + " " + summary
    candidates.sort(key=selected.sort_key)
    for action in candidates:
        action["fits"] = selected.fits(action, minutes_value)
    fitting = [action for action in candidates if action["fits"]]
    filtered = [action for action in candidates if not action["fits"]]
    activities = [
        action for action in candidates
        if action.get("kind") in practice.ACTIVITY_ORDER
    ]
    if fitting:
        primary = fitting[0]
        alternatives = fitting[1:1 + max(0, int(selected.max_alternatives))]
        free_choice = False
    else:
        primary = _free_action(ctx, minutes_value)
        primary["fits"] = True
        alternatives = []
        free_choice = True
    document = {
        "now": now_ms,
        "date": _date_text(now_ms),
        "minutes": minutes_value,
        "audio_available": audio,
        "mode": "spoken" if audio else "written",
        "written_available": True,
        "free_choice": free_choice,
        "action": primary,
        "primary": primary,
        "alternatives": alternatives,
        "candidates": candidates,
        "activities": activities,
        "filtered": filtered,
        "order": [action["id"] for action in candidates],
        "time_options": list(selected.time_options),
        "policy": {
            "name": type(selected).__name__,
            "order": list(selected.order),
            "durations": dict(selected.durations),
            "recent_cooldown_ms": selected.recent_cooldown_ms,
            "max_alternatives": selected.max_alternatives,
        },
        "reason": primary["reason"],
        "objective": primary["objective"],
        "estimated_minutes": primary["estimated_minutes"],
        "evidence_refs": primary["evidence_refs"],
        "previous_result": previous,
        "classic": classic_doc,
    }
    return document


# Alias breve para quien prefiera llamarlo plan.
plan = build
