"""Configuration: defaults < config.json < environment variables.

No secret is ever written to disk by trine; ``api_key`` is read from the
environment or from a config file you create yourself.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, fields
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir

APP = "trine"

ENV_MAP = {
    "base_url": "TRINE_BASE_URL",
    "model": "TRINE_MODEL",
    "api_key": "TRINE_API_KEY",
    "timeout": "TRINE_TIMEOUT",
    "reasoning_effort": "TRINE_REASONING_EFFORT",
}


@dataclass
class Config:
    base_url: str = "http://localhost:11434/v1"
    model: str = "llama3.2:3b"
    api_key: str = "ollama"  # Ollama ignores it; hosted endpoints need a real one
    timeout: float = 120.0
    # "none" turns thinking off on Ollama thinking models (qwen3.5, ...); empty = not sent
    reasoning_effort: str = ""

    def masked(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self)}
        key = d["api_key"]
        d["api_key"] = "(unset)" if not key else (key[:2] + "***" if len(key) > 4 else "***")
        return d


def home_dir() -> Path:
    """Directory holding the database. ``TRINE_HOME`` overrides the default."""
    env = os.environ.get("TRINE_HOME")
    return Path(env).expanduser() if env else Path(user_data_dir(APP))


def config_path() -> Path:
    env = os.environ.get("TRINE_HOME")
    base = Path(env).expanduser() if env else Path(user_config_dir(APP))
    return base / "config.json"


def db_path() -> Path:
    return home_dir() / "trine.db"


def load_config() -> Config:
    cfg = Config()
    path = config_path()
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        for f in fields(Config):
            if f.name in data:
                setattr(cfg, f.name, type(getattr(cfg, f.name))(data[f.name]))
    for name, var in ENV_MAP.items():
        val = os.environ.get(var)
        if val is not None and val != "":
            setattr(cfg, name, type(getattr(cfg, name))(val))
    return cfg
