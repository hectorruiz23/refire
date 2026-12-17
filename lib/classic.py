"""Puente entre el estudio y las actividades clásicas (RF-39).

Las recomendaciones de Hoy pueden abrir un drill o una frase de shadowing del
Refire clásico usando sus rutas y controles existentes. Este módulo solo lee el
mazo clásico (`srs.json`) y el banco de frases; no escribe el registro, no toca
el calendario de `lib/srs.py` y no llama al modelo ni a la red.

La resolución por id es explícita: si el elemento existe se devuelve con su URL
profunda; si falta se marca `fallback` y se ofrece el catálogo completo para que
la interfaz nunca deje al alumno en una pantalla vacía.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from urllib.parse import quote, urlencode

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
STUDIO_RETURN_RE = re.compile(r"^#(?:home|practice|library|progress|settings|chat|recall)(?:\?[^\s#]*)?$")
SHADOW_LABELS = {"drill": "drill", "shadow": "shadowing"}


def _safe_return(return_hash: str | None) -> str:
    value = return_hash if isinstance(return_hash, str) and return_hash.strip() else "#home"
    value = value.strip()
    if not value.startswith("#"):
        value = "#" + value
    if not STUDIO_RETURN_RE.match(value):
        return "#home"
    return value


def _append_return(hash_value: str, return_hash: str | None) -> str:
    """Añade `return` a la query del hash sin romper el parámetro que ya hubiera."""
    params = []
    if "?" in hash_value:
        head, query = hash_value.split("?", 1)
        if query:
            params = [part for part in query.split("&") if part]
    else:
        head = hash_value
    params = [part for part in params if not part.startswith("return=")]
    params.append("return=" + quote(_safe_return(return_hash), safe=""))
    return head + "?" + "&".join(params)


def classic_url(kind: str, item_id: str | None = None, *, return_hash: str | None = "#home",
                pattern: str | None = None, catalog: bool = False) -> str:
    """URL relativa al clásico que conserva la vuelta al estudio."""
    kind_key = "shadow" if kind in ("shadow", "shadowing") else "drills"
    base = "index.html#" + kind_key
    if catalog:
        return base
    params = {}
    if item_id:
        key = "phrase" if kind_key == "shadow" else "id"
        params[key] = str(item_id)
    if pattern:
        params["pattern"] = str(pattern)
    text = base
    if params:
        text += "?" + urlencode(params)
    return _append_return(text, return_hash)


def return_hash_from(url: str | None) -> str:
    """Extrae `return` de una URL/hash del clásico y lo sanea."""
    if not isinstance(url, str) or "return=" not in url:
        return "#home"
    raw = url.split("return=", 1)[1].split("&", 1)[0]
    from urllib.parse import unquote
    return _safe_return(unquote(raw))


def _today_iso(now=None) -> str:
    if now is None:
        return date.today().isoformat()
    if isinstance(now, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", now.strip()):
        return now.strip()
    if isinstance(now, (int, float)) and not isinstance(now, bool):
        try:
            return datetime.fromtimestamp(int(now) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            return date.today().isoformat()
    return date.today().isoformat()


def drills_catalog() -> dict:
    """Mazo clásico sin efectos secundarios. Nunca lanza por un fichero roto."""
    try:
        from . import session

        doc = session.drills_list()
        if not isinstance(doc, dict):
            raise ValueError("respuesta inesperada")
        items = doc.get("items") if isinstance(doc.get("items"), list) else []
        return {
            "ok": True,
            "items": [item for item in items if isinstance(item, dict)],
            "due_now": int(doc.get("due_now") or 0),
            "total": int(doc.get("total") or len(items)),
            "retired": int(doc.get("retired") or 0),
            "models": doc.get("models") or {},
            "today": doc.get("today") or date.today().isoformat(),
        }
    except Exception as exc:  # noqa: BLE001 - el estudio sigue disponible
        return {"ok": False, "error": "classic_unavailable", "detail": str(exc)[:200],
                "items": [], "due_now": 0, "total": 0, "retired": 0,
                "models": {}, "today": date.today().isoformat()}


def shadow_phrases() -> list[dict]:
    """Frases del banco clásico; lista vacía si falta el banco o está dañado."""
    try:
        from . import shadow

        phrases = shadow.phrases()
        return [item for item in phrases if isinstance(item, dict) and item.get("id")]
    except Exception:  # noqa: BLE001
        return []


def shadow_catalog() -> dict:
    items = shadow_phrases()
    return {"ok": True, "items": items, "total": len(items),
            "with_ref": sum(1 for item in items if item.get("has_ref"))}


def _catalog_items(container):
    if isinstance(container, dict):
        raw = container.get("items")
        return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    if isinstance(container, list):
        return [item for item in container if isinstance(item, dict)]
    return []


def resolve_drill(item_id: str | None, *, items=None, catalog=None) -> dict:
    """Resuelve un drill por id; si no existe devuelve el catálogo completo."""
    doc = catalog if isinstance(catalog, dict) else drills_catalog()
    source = _catalog_items(items if items is not None else doc)
    wanted = str(item_id or "").strip()
    found = None
    if wanted:
        found = next((item for item in source if str(item.get("id")) == wanted), None)
        if found is None:
            found = next((item for item in source
                          if str(item.get("id") or "").casefold() == wanted.casefold()), None)
    result = {
        "ok": True,
        "kind": "drill",
        "id": wanted,
        "found": found is not None,
        "item": found,
        "fallback": bool(wanted and found is None),
        "catalog": source,
        "catalog_url": "index.html#drills",
        "message": "",
    }
    if not source:
        result["reason"] = "no_material"
        result["message"] = "No hay drills en el mazo clásico."
    elif found is not None:
        result["message"] = "Drill abierto desde la recomendación."
    elif wanted:
        result["message"] = ("El drill indicado ya no está disponible; "
                             "se muestra el catálogo de drills.")
    else:
        result["message"] = ""
    result["url"] = classic_url("drill", found.get("id") if found else None)
    return result


def resolve_shadow(phrase_id: str | None, *, phrases=None, catalog=None) -> dict:
    """Resuelve una frase de shadowing por id; si falta ofrece el catálogo."""
    doc = catalog if isinstance(catalog, dict) else shadow_catalog()
    source = _catalog_items(phrases if phrases is not None else doc)
    wanted = str(phrase_id or "").strip()
    found = None
    if wanted:
        found = next((item for item in source if str(item.get("id")) == wanted), None)
    result = {
        "ok": True,
        "kind": "shadow",
        "id": wanted,
        "found": found is not None,
        "item": found,
        "fallback": bool(wanted and found is None),
        "catalog": source,
        "catalog_url": "index.html#shadow",
        "message": "",
    }
    if not source:
        result["reason"] = "no_material"
        result["message"] = "No hay frases en el banco de shadowing."
    elif found is not None:
        result["message"] = "Frase de shadowing abierta desde la recomendación."
    elif wanted:
        result["message"] = ("La frase indicada ya no está disponible; "
                             "se muestra el catálogo de shadowing.")
    result["url"] = classic_url("shadow", found.get("id") if found else None)
    return result


def resolve(kind: str, item_id: str | None = None, **kwargs) -> dict:
    key = str(kind or "").strip().casefold()
    if key in ("drill", "drills"):
        return resolve_drill(item_id, **kwargs)
    if key in ("shadow", "shadowing", "shadow_phrase"):
        return resolve_shadow(item_id, **kwargs)
    raise ValueError("kind debe ser drill o shadow.")


def _token_overlap(target: str, text: str) -> int:
    stop = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "is", "it",
            "that", "this", "with", "be", "we", "you", "i", "my", "your"}
    left = {word for word in re.findall(r"[a-z0-9]+", str(target or "").casefold())
            if word not in stop and len(word) > 2}
    right = {word for word in re.findall(r"[a-z0-9]+", str(text or "").casefold())
             if word not in stop and len(word) > 2}
    return len(left & right)


def _written_alternative(return_hash: str) -> dict:
    return {
        "kind": "written",
        "label": "Practicar por escrito en una escena",
        "href": "#practice",
        "return_hash": _safe_return(return_hash),
    }


def select_drill(items, *, pattern: str | None = None, now=None,
                  return_hash: str | None = "#home") -> dict:
    source = [item for item in _catalog_items(items) if not item.get("retired")]
    today = _today_iso(now)
    catalog_url = classic_url("drill", return_hash=return_hash, catalog=True)
    if not source:
        return {
            "available": False,
            "kind": "drill",
            "reason": "no_material",
            "message": "No hay drills en el mazo clásico. Puedes practicar una escena.",
            "catalog_url": catalog_url,
            "alternative": {
                "kind": "scene",
                "label": "Practicar una escena",
                "href": "#practice",
            },
        }
    due = [item for item in source if not item.get("due") or str(item.get("due")) <= today]
    pool = due or source
    wanted_pattern = str(pattern or "").strip()
    if wanted_pattern:
        matched = [item for item in pool if item.get("pattern") == wanted_pattern]
        if matched:
            pool = matched
    chosen = sorted(pool, key=lambda item: (str(item.get("due") or "9999-99-99"),
                                            str(item.get("id") or "")))[0]
    item_id = str(chosen.get("id") or "")
    pattern_name = str(chosen.get("pattern") or "")
    prompt = str(chosen.get("prompt") or "")
    reason = ("Drill vencido del mazo clásico" if due else
              "Sin drills vencidos; práctica libre del mazo clásico")
    if pattern_name:
        reason += " · patrón " + pattern_name
    if prompt:
        reason += ": «%s»" % prompt
    return {
        "available": True,
        "kind": "drill",
        "id": item_id,
        "drill_id": item_id,
        "title": "Drill clásico" + (" · " + pattern_name if pattern_name else ""),
        "pattern": pattern_name,
        "prompt": prompt,
        "reason": reason,
        "due_now": bool(due),
        "estimated_minutes": 3,
        "url": classic_url("drill", item_id, return_hash=return_hash),
        "catalog_url": catalog_url,
        "item": chosen,
    }


def select_shadow(phrases, *, target: str = "", audio_available: bool = True,
                  return_hash: str | None = "#home") -> dict:
    source = _catalog_items(phrases)
    catalog_url = classic_url("shadow", return_hash=return_hash, catalog=True)
    written = _written_alternative(return_hash)
    if not source:
        return {
            "available": False,
            "kind": "shadow",
            "reason": "no_material",
            "message": ("No hay frases en el banco de shadowing. "
                        "Se ofrece una alternativa escrita o un drill."),
            "catalog_url": catalog_url,
            "alternative": written,
        }
    with_ref = [item for item in source if item.get("has_ref")]
    if not audio_available:
        return {
            "available": False,
            "kind": "shadow",
            "reason": "no_audio",
            "message": ("Sin audio disponible no se puede comparar la melodía. "
                        "Se ofrece el catálogo y una alternativa escrita."),
            "catalog_url": catalog_url,
            "alternative": written,
        }
    if not with_ref:
        return {
            "available": False,
            "kind": "shadow",
            "reason": "no_audio",
            "message": ("Las frases del banco no tienen audio de referencia. "
                        "Se ofrece el catálogo y una alternativa escrita."),
            "catalog_url": catalog_url,
            "alternative": written,
        }
    ranked = sorted(
        with_ref,
        key=lambda item: (-_token_overlap(target, item.get("text", "")),
                          str(item.get("id") or "")),
    )
    chosen = ranked[0]
    phrase_id = str(chosen.get("id") or "")
    text = str(chosen.get("text") or "")
    reason = "Shadowing clásico: escucha la referencia y compara la melodía"
    if target and _token_overlap(target, text):
        reason += " de una frase relacionada con «%s»" % target
    reason += "."
    return {
        "available": True,
        "kind": "shadow",
        "id": phrase_id,
        "phrase_id": phrase_id,
        "title": "Shadowing: «%s»" % text,
        "text": text,
        "reason": reason,
        "has_ref": True,
        "estimated_minutes": 8,
        "url": classic_url("shadow", phrase_id, return_hash=return_hash),
        "catalog_url": catalog_url,
        "item": chosen,
    }


def recommendations(*, drills=None, shadow_phrases=None, target: str = "",
                    audio_available: bool = True, now=None,
                    return_hash: str | None = "#home", pattern: str | None = None) -> dict:
    """Recomendaciones clásicas y su alternativa cuando falta material o audio."""
    drill_catalog = drills if isinstance(drills, dict) else {"items": _catalog_items(drills)}
    shadow_doc = shadow_phrases if isinstance(shadow_phrases, dict) else {"items": _catalog_items(shadow_phrases)}
    drill_rec = select_drill(_catalog_items(drill_catalog), pattern=pattern, now=now,
                             return_hash=return_hash)
    shadow_rec = select_shadow(_catalog_items(shadow_doc), target=target,
                               audio_available=audio_available, return_hash=return_hash)
    alternatives = []
    if not drill_rec.get("available"):
        alternatives.append({"kind": "drill_catalog", "label": "Ver catálogo de drills",
                             "href": drill_rec.get("catalog_url") or "index.html#drills"})
    if not shadow_rec.get("available"):
        alternatives.append({"kind": "shadow_catalog", "label": "Ver catálogo de shadowing",
                             "href": shadow_rec.get("catalog_url") or "index.html#shadow"})
        alternatives.append(shadow_rec.get("alternative") or _written_alternative(return_hash))
    if drill_rec.get("available"):
        drill_rec["alternative"] = {
            "kind": "shadow" if shadow_rec.get("available") else "written",
            "label": ("Abrir shadowing" if shadow_rec.get("available")
                      else "Practicar por escrito en una escena"),
            "href": (shadow_rec.get("url") if shadow_rec.get("available") else "#practice"),
        }
    if shadow_rec.get("available"):
        shadow_rec["alternative"] = {
            "kind": "drill",
            "label": "Abrir drill clásico" if drill_rec.get("available") else "Practicar una escena",
            "href": drill_rec.get("url") if drill_rec.get("available") else "#practice",
        }
    return {
        "ok": True,
        "drills": drill_rec,
        "shadow": shadow_rec,
        "alternatives": alternatives,
        "catalog": {
            "drills": len(_catalog_items(drill_catalog)),
            "shadow": len(_catalog_items(shadow_doc)),
            "drills_url": classic_url("drill", return_hash=return_hash, catalog=True),
            "shadow_url": classic_url("shadow", return_hash=return_hash, catalog=True),
        },
        "target": target,
        "audio_available": bool(audio_available),
    }
