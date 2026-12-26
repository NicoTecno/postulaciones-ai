"""Configuración: variables de entorno como valores por defecto, ajustes de la UI como override."""
import os
from dataclasses import dataclass

# Claves que se pueden cambiar desde la pantalla de Ajustes.
SETTING_KEYS = (
    "provider",
    "model",
    "ollama_url",
    "openai_base_url",
    "openai_api_key",
    "anthropic_api_key",
    "num_ctx",
    "timeout",
    "english_level",
    "context_chars",
)
SECRET_KEYS = ("openai_api_key", "anthropic_api_key")
PROVIDERS = ("ollama", "openai_compat", "anthropic")


@dataclass(frozen=True)
class Config:
    data_dir: str
    defaults: dict


def load_config() -> Config:
    env = os.environ.get
    defaults = {
        "provider": env("LLM_PROVIDER", "ollama"),
        # Modelo chico por defecto: corre en CPU con ~8 GB de RAM. Cambialo desde Ajustes.
        "model": env("LLM_MODEL", "qwen2.5:3b"),
        "ollama_url": env("OLLAMA_URL", "http://localhost:11434"),
        "openai_base_url": env("OPENAI_BASE_URL", "http://localhost:1234/v1"),
        "openai_api_key": env("OPENAI_API_KEY", ""),
        "anthropic_api_key": env("ANTHROPIC_API_KEY", ""),
        "num_ctx": env("LLM_NUM_CTX", "4096"),
        "timeout": env("LLM_TIMEOUT", "300"),
        "english_level": env("ENGLISH_LEVEL", "B1"),
        "context_chars": env("CONTEXT_CHARS", "9000"),
    }
    return Config(data_dir=env("DATA_DIR", "./data"), defaults=defaults)


def _to_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def effective_settings(cfg: Config, stored: dict) -> dict:
    """Mezcla defaults (entorno) con lo guardado desde la UI. Devuelve valores ya tipados."""
    s = dict(cfg.defaults)
    for key, value in (stored or {}).items():
        if key in SETTING_KEYS and value not in (None, ""):
            s[key] = value
    if s["provider"] not in PROVIDERS:
        s["provider"] = "ollama"
    s["num_ctx"] = max(1024, _to_int(s["num_ctx"], 4096))
    s["timeout"] = max(10, _to_int(s["timeout"], 300))
    s["context_chars"] = max(2000, _to_int(s["context_chars"], 9000))
    return s


def public_settings(s: dict) -> dict:
    """Versión para mandar al navegador: nunca expone las API keys."""
    out = {k: v for k, v in s.items() if k not in SECRET_KEYS}
    for k in SECRET_KEYS:
        out[k + "_set"] = bool(s.get(k))
    return out
