"""Configuration: defaults < config.json < environment variables.

No secret is ever written to disk by trine; ``api_key`` is read from the
environment or from a config file you create yourself.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir

APP = "trine"

ENV_MAP = {
    "base_url": "TRINE_BASE_URL",
    "model": "TRINE_MODEL",
    "api_key": "TRINE_API_KEY",
    "timeout": "TRINE_TIMEOUT",
    "reasoning_effort": "TRINE_REASONING_EFFORT",
    "provider": "TRINE_PROVIDER",
}

# config.json key -> Config field, where they differ (Claude Desktop uses "mcpServers")
JSON_KEYS = {"mcpServers": "mcp_servers", "mcpAllow": "mcp_allow",
             "emailContacts": "email_contacts"}


@dataclass
class Config:
    base_url: str = "http://localhost:11434/v1"
    model: str = "llama3.2:3b"
    api_key: str = "ollama"  # Ollama ignores it; hosted endpoints need a real one
    timeout: float = 120.0
    # "none" turns thinking off on Ollama thinking models (qwen3.5, ...); empty = not sent
    reasoning_effort: str = ""
    provider: str = ""  # name of the active provider; empty = the legacy single endpoint above
    providers: dict = field(default_factory=dict)  # name -> {type, base_url, api_key_env, ...}
    mcp_servers: dict = field(default_factory=dict)  # Claude-Desktop-style mcpServers block
    mcp_allow: list = field(default_factory=list)  # namespaced MCP tools that skip the prompt
    smtp: dict = field(default_factory=dict)  # {host, port, user, from, security}; no password
    email_contacts: list = field(default_factory=list)  # addresses the agent may draft to

    def masked(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self)}
        d["api_key"] = _mask(d["api_key"])
        d["providers"] = {
            n: {k: (_mask(v) if k == "api_key" else v) for k, v in p.items()}
            for n, p in self.providers.items() if isinstance(p, dict)
        }
        # server env values often hold secrets
        d["mcp_servers"] = {
            n: {k: ({e: "***" for e in v} if k == "env" and isinstance(v, dict) else v)
                for k, v in s.items()}
            for n, s in self.mcp_servers.items() if isinstance(s, dict)
        }
        return d


def _mask(key: str) -> str:
    return "(unset)" if not key else (key[:2] + "***" if len(key) > 4 else "***")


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
        for jk, fk in JSON_KEYS.items():
            if jk in data:
                data[fk] = data[jk]
        for f in fields(Config):
            if f.name in data:
                kind = type(getattr(cfg, f.name))
                val = data[f.name]
                if kind in (dict, list) and not isinstance(val, kind):
                    raise ValueError(f"config.json: {f.name} must be a {kind.__name__}")
                setattr(cfg, f.name, kind(val))
    for name, var in ENV_MAP.items():
        val = os.environ.get(var)
        if val is not None and val != "":
            setattr(cfg, name, type(getattr(cfg, name))(val))
    return cfg
