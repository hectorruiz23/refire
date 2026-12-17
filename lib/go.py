"""Cliente directo de OpenCode Go para el estudio."""
import json
import os
import re
import uuid
import urllib.error
import urllib.request

BASE = "https://opencode.ai/inference/go/openai/v1"
DEFAULT = "glm-5.3-flash"
REVIEW_MODEL = "deepseek-v4.1-flash"
MODELS = {
    DEFAULT: "GLM 5.3 Flash",
    REVIEW_MODEL: "DeepSeek V4.1 Flash",
    "muse-ember-1.1": "Muse Ember 1.1",
}


class Problem(Exception):
    def __init__(self, code, message, status=422):
        self.code, self.status = code, status
        super().__init__(message)


def key():
    return os.getenv("OPENCODE_GO_API_KEY", "").strip()


def select(model):
    if not isinstance(model, str) or model not in MODELS:
        raise Problem("unknown_model", "Selecciona un modelo disponible en Preferencias.")
    return model


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def complete(messages, model, session=None):
    if session is None:
        session = uuid.uuid4().hex
    if not isinstance(session, str) or not re.fullmatch("[a-f0-9]{32}", session):
        raise Problem("invalid_session", "Identificador de conversación inválido.")
    select(model)
    if not key():
        raise Problem("go_unconfigured", "Falta OPENCODE_GO_API_KEY. Reinicia tras configurarla.", 503)
    responses = model == "muse-ember-1.1"
    if responses:
        path = "/responses"
        body = {"instructions": messages[0]["content"], "input": messages[1:], "store": False}
    else:
        path = "/chat/completions"
        body = {"messages": messages}
    body.update(model=model, stream=False)
    request = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(),
        headers={"User-Agent": "refire/2.0", "X-Opencode-Session": session,
                  "Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=90) as response:
            result = json.load(response)
        if responses:
            text = "".join(part["text"] for item in result["output"] if item.get("type") == "message"
                           for part in item["content"] if part.get("type") == "output_text")
        else:
            text = result["choices"][0]["message"]["content"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError
        return text.strip()
    except urllib.error.HTTPError as exc:
        with exc:
            body = exc.read(4096)
        if exc.code == 400 and b"MissingSessionID" in body:
            raise Problem("go_session", "OpenCode Go no recibió el identificador de sesión.", 502) from exc
        if exc.code == 401:
            raise Problem("go_auth", "OpenCode Go rechazó la clave.", 502) from exc
        if exc.code in (402, 429):
            raise Problem("go_limit", "Revisa los límites de tu plan de OpenCode Go.", 429) from exc
        raise Problem("go_rejected", f"OpenCode Go rechazó {model} (HTTP {exc.code}).", 502) from exc
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise Problem("go_format", "OpenCode Go no devolvió texto utilizable.", 502) from exc
    except OSError as exc:
        raise Problem("go_connection", "No se pudo completar la conexión con OpenCode Go.", 503) from exc
