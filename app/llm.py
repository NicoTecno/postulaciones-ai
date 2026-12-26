"""Capa de IA intercambiable: Ollama (local), servidor compatible con OpenAI (LM Studio, vLLM,
OpenAI...) o Anthropic con la API key de quien usa la app. Solo usa la librería estándar."""
import json
import threading
import time
import urllib.error
import urllib.request


class LLMError(RuntimeError):
    """Error mostrable al usuario (conexión, key inválida, modelo inexistente...)."""


def _request(url: str, payload=None, headers=None, timeout: int = 300, method: str = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
        method=method or ("POST" if data is not None else "GET"),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:400]
        raise LLMError(f"El servidor de IA respondió HTTP {e.code} ({url}): {body}") from e
    except json.JSONDecodeError as e:
        raise LLMError(f"Respuesta inválida (no es JSON) desde {url}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LLMError(f"No se pudo conectar con {url}: {e}") from e


class OllamaLLM:
    def __init__(self, base_url, model, num_ctx=4096, timeout=300):
        self.base, self.model, self.num_ctx, self.timeout = base_url.rstrip("/"), model, num_ctx, timeout
        self.label = f"ollama · {model}"

    def chat(self, system, user, json_mode=False, temperature=0.3, max_tokens=700) -> str:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "keep_alive": "30m",
            "options": {"temperature": temperature, "num_ctx": self.num_ctx, "num_predict": max_tokens},
        }
        if json_mode:
            payload["format"] = "json"
        data = _request(self.base + "/api/chat", payload, timeout=self.timeout)
        return ((data.get("message") or {}).get("content") or "").strip()


class OpenAICompatLLM:
    def __init__(self, base_url, model, api_key="", timeout=300):
        self.base, self.model, self.key, self.timeout = base_url.rstrip("/"), model, api_key, timeout
        self.label = f"openai-compatible · {model}"

    def chat(self, system, user, json_mode=False, temperature=0.3, max_tokens=700) -> str:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _request(self.base + "/chat/completions", payload, headers, self.timeout)
        try:
            return (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("Respuesta inesperada del servidor compatible con OpenAI") from e


class AnthropicLLM:
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key, model, timeout=300):
        self.key, self.model, self.timeout = api_key, model, timeout
        self.label = f"anthropic · {model}"

    def chat(self, system, user, json_mode=False, temperature=0.3, max_tokens=700) -> str:
        if not self.key:
            raise LLMError("Falta la API key de Anthropic (Ajustes).")
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        data = _request(self.URL, payload, headers, self.timeout)
        blocks = data.get("content") or []
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()


def make_llm(s: dict):
    provider = s["provider"]
    if provider == "ollama":
        return OllamaLLM(s["ollama_url"], s["model"], s["num_ctx"], s["timeout"])
    if provider == "openai_compat":
        return OpenAICompatLLM(s["openai_base_url"], s["model"], s.get("openai_api_key", ""), s["timeout"])
    if provider == "anthropic":
        return AnthropicLLM(s.get("anthropic_api_key", ""), s["model"], s["timeout"])
    raise LLMError(f"Proveedor desconocido: {provider}")


# ----------------------------------------------------------------- Ollama: modelos
_lock = threading.Lock()
PULL = {"status": "idle", "model": None, "message": "", "completed": 0, "total": 0, "error": None}


def ollama_models(base_url: str, timeout: int = 5) -> list:
    data = _request(base_url.rstrip("/") + "/api/tags", timeout=timeout)
    return [m.get("name", "") for m in data.get("models", [])]


def _has_model(installed: list, model: str) -> bool:
    wanted = model if ":" in model else model + ":latest"
    return wanted in installed or model in installed


def start_pull(base_url: str, model: str) -> bool:
    """Descarga el modelo en segundo plano. False si ya hay una descarga en curso."""
    with _lock:
        if PULL["status"] == "pulling":
            return False
        PULL.update(status="pulling", model=model, message="iniciando", completed=0, total=0, error=None)
    threading.Thread(target=_pull_worker, args=(base_url.rstrip("/"), model), daemon=True).start()
    return True


def _pull_worker(base: str, model: str) -> None:
    try:
        req = urllib.request.Request(
            base + "/api/pull",
            data=json.dumps({"model": model, "name": model, "stream": True}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                msg = json.loads(line)
                if msg.get("error"):
                    raise LLMError(str(msg["error"]))
                with _lock:
                    PULL["message"] = msg.get("status", "")
                    if msg.get("total"):
                        PULL["total"], PULL["completed"] = msg["total"], msg.get("completed", 0)
        with _lock:
            PULL.update(status="done", message="listo", error=None)
    except Exception as e:  # noqa: BLE001 - se informa en la UI
        with _lock:
            PULL.update(status="error", error=str(e))


def pull_state() -> dict:
    with _lock:
        return dict(PULL)


def llm_status(s: dict) -> dict:
    """Estado para el indicador de la UI. No falla: reporta el problema en el resultado."""
    out = {"provider": s["provider"], "model": s["model"], "reachable": None,
           "model_available": None, "message": "", "pull": pull_state()}
    try:
        if s["provider"] == "ollama":
            installed = ollama_models(s["ollama_url"])
            out["reachable"] = True
            out["model_available"] = _has_model(installed, s["model"])
            if not out["model_available"]:
                out["message"] = "Falta descargar el modelo."
        elif s["provider"] == "openai_compat":
            _request(s["openai_base_url"].rstrip("/") + "/models",
                     headers={"Authorization": f"Bearer {s.get('openai_api_key', '')}"}, timeout=5)
            out["reachable"] = True
        else:
            out["message"] = "API key configurada." if s.get("anthropic_api_key") else "Falta la API key."
    except LLMError as e:
        out["reachable"] = False
        out["message"] = str(e)
    return out


def autopull(get_settings, attempts: int = 30) -> None:
    """Al arrancar: si usamos Ollama y falta el modelo, esperar a que el servidor esté y bajarlo."""
    for _ in range(attempts):
        s = get_settings()
        if s["provider"] != "ollama":
            return
        try:
            installed = ollama_models(s["ollama_url"])
        except LLMError:
            time.sleep(2)
            continue
        if not _has_model(installed, s["model"]):
            start_pull(s["ollama_url"], s["model"])
        return
