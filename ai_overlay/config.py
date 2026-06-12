from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import tomllib

logger = logging.getLogger(__name__)
CONFIG_PATH = Path("config.toml")

DEFAULTS: dict[str, Any] = {
    "provider": "anthropic",
    "hotkey": "ctrl+shift+space",
    "model": "claude-opus-4-5",
    "ollama_model": "llama3.1",
    "ollama_base_url": "http://localhost:11434",
    "max_tokens": 4096,
    "min_uia_chars": 100,
    "max_text_length": 8000,
    "clipboard_restore_delay_ms": 500,
    "show_notifications": True,
    "paste_method": "ctrl_v",
    "log_model_payload": False,
    "prompt_log_file": "model_prompts.log",
}


@dataclass(slots=True)
class AppConfig:
    provider: str = DEFAULTS["provider"]
    hotkey: str = DEFAULTS["hotkey"]
    model: str = DEFAULTS["model"]
    ollama_model: str = DEFAULTS["ollama_model"]
    ollama_base_url: str = DEFAULTS["ollama_base_url"]
    max_tokens: int = DEFAULTS["max_tokens"]
    min_uia_chars: int = DEFAULTS["min_uia_chars"]
    max_text_length: int = DEFAULTS["max_text_length"]
    clipboard_restore_delay_ms: int = DEFAULTS["clipboard_restore_delay_ms"]
    show_notifications: bool = DEFAULTS["show_notifications"]
    paste_method: str = DEFAULTS["paste_method"]
    log_model_payload: bool = DEFAULTS["log_model_payload"]
    prompt_log_file: str = DEFAULTS["prompt_log_file"]
    api_key: str = ""


def _serialize_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if value is None:
        return '""'
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def _write_default_config(path: Path) -> None:
    lines = [f"{key} = {_serialize_value(value)}" for key, value in DEFAULTS.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_config() -> AppConfig:
    if not CONFIG_PATH.exists():
        _write_default_config(CONFIG_PATH)
        logger.info("Created default config: %s", CONFIG_PATH)

    with CONFIG_PATH.open("rb") as f:
        raw = tomllib.load(f)

    cfg = AppConfig()
    for field_obj in fields(AppConfig):
        field_name = field_obj.name
        if field_name in raw:
            setattr(cfg, field_name, raw[field_name])

    cfg.provider = str(raw.get("provider", cfg.provider)).strip().lower() or "anthropic"
    if cfg.provider not in {"anthropic", "ollama"}:
        logger.warning("Unknown provider %r in config.toml; defaulting to anthropic", cfg.provider)
        cfg.provider = "anthropic"

    cfg.api_key = os.environ.get("ANTHROPIC_API_KEY", raw.get("api_key", ""))
    if cfg.provider == "anthropic" and not cfg.api_key:
        logger.error("No ANTHROPIC_API_KEY found. Set env var or add api_key to config.toml.")
        sys.exit(1)

    return cfg


