"""Named model providers: presets, user config, key lookup, model listing.

An API key is resolved from the config file (``api_key``) or an environment variable
(``api_key_env``). It is never returned by :func:`public_info` and never stored in the DB.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from .config import Config
from .llm import AnthropicClient, LLMClient, LLMError, OpenAICompatClient

# name -> (type, base_url, api_key_env, local?)
PRESETS: dict[str, tuple[str, str, str, bool]] = {
    "ollama": ("openai", "http://localhost:11434/v1", "", True),
    "lmstudio": ("openai", "http://localhost:1234/v1", "", True),
    "llamacpp": ("openai", "http://localhost:8080/v1", "", True),
    "vllm": ("openai", "http://localhost:8000/v1", "", True),
    "openai": ("openai", "https://api.openai.com/v1", "OPENAI_API_KEY", False),
    "openrouter": ("openai", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", False),
    "groq": ("openai", "https://api.groq.com/openai/v1", "GROQ_API_KEY", False),
    "anthropic": ("anthropic", "https://api.anthropic.com", "ANTHROPIC_API_KEY", False),
}
LEGACY = "default"  # the old top-level base_url / model / api_key
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


@dataclass
class ProviderSpec:
    name: str
    type: str  # "openai" | "anthropic"
    base_url: str
    model: str
    api_key: str
    key_env: str = ""
    reasoning_effort: str = ""
    timeout: float = 120.0

    @property
    def local(self) -> bool:
        return (urlparse(self.base_url).hostname or "") in LOOPBACK

    @property
    def usable(self) -> bool:
        """Local ones always; hosted ones only once a key is available."""
        return self.local or bool(self.api_key)


def registry(cfg: Config) -> dict[str, ProviderSpec]:
    """All known providers by name. The legacy single endpoint is ``default``."""
    reg: dict[str, ProviderSpec] = {}
    for name, (typ, url, env, _local) in PRESETS.items():
        reg[name] = ProviderSpec(name, typ, url, "", os.environ.get(env, "") if env else "ollama",
                                 env, cfg.reasoning_effort, cfg.timeout)
    for name, raw in cfg.providers.items():
        if not isinstance(raw, dict):
            continue
        base = reg.get(name)
        typ = raw.get("type") or (base.type if base else "openai")
        if typ not in ("openai", "anthropic"):
            raise ValueError(f"provider {name!r}: type must be 'openai' or 'anthropic'")
        env = raw.get("api_key_env") or (base.key_env if base else "")
        key = raw.get("api_key") or (os.environ.get(env, "") if env else "")
        reg[name] = ProviderSpec(
            name, typ, str(raw.get("base_url") or (base.base_url if base else "")),
            str(raw.get("model") or ""), key or ("ollama" if not env else ""), env,
            str(raw.get("reasoning_effort", cfg.reasoning_effort)),
            float(raw.get("timeout", cfg.timeout)))
    reg[LEGACY] = ProviderSpec(LEGACY, "openai", cfg.base_url, cfg.model, cfg.api_key, "",
                               cfg.reasoning_effort, cfg.timeout)
    top = cfg.model if cfg.provider else ""  # a top-level model applies to the chosen provider
    if cfg.provider in reg and top and not reg[cfg.provider].model:
        reg[cfg.provider].model = top
    return reg


def active_name(cfg: Config) -> str:
    return cfg.provider or LEGACY


def pick(cfg: Config, name: str | None = None, model: str | None = None) -> ProviderSpec:
    reg = registry(cfg)
    name = name or active_name(cfg)
    if name not in reg:
        raise LLMError(f"unknown provider {name!r}; known: {', '.join(sorted(reg))}")
    spec = reg[name]
    if model:
        spec.model = model
    if not spec.model:
        spec.model = cfg.model  # last resort: the top-level model setting
    return spec


def make_client(spec: ProviderSpec) -> LLMClient:
    if spec.type == "anthropic":
        return AnthropicClient(spec.model, spec.api_key, spec.base_url, spec.timeout)
    return OpenAICompatClient(spec.base_url, spec.model, spec.api_key, spec.timeout,
                              spec.reasoning_effort)


def listed(cfg: Config) -> list[ProviderSpec]:
    """Providers worth showing in a picker: usable ones, the active one, the legacy one if used."""
    reg = registry(cfg)
    act = active_name(cfg)
    out = [s for n, s in reg.items()
           if n != LEGACY and (s.usable or n == act or n in cfg.providers)]
    if act == LEGACY:
        out.insert(0, reg[LEGACY])
    return out


def public_info(spec: ProviderSpec) -> dict:
    return {"name": spec.name, "type": spec.type, "base_url": spec.base_url,
            "model": spec.model, "has_key": bool(spec.api_key) and spec.api_key != "ollama",
            "local": spec.local}


def _get_json(url: str, headers: dict, timeout: float = 4.0) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read().decode())


def list_models(spec: ProviderSpec) -> tuple[list[str], str]:
    """(model names, error). On failure the configured model alone is returned."""
    fallback = [spec.model] if spec.model else []
    try:
        if spec.type == "anthropic":
            data = _get_json(spec.base_url.rstrip("/") + "/v1/models",
                             {"x-api-key": spec.api_key, "anthropic-version": "2023-06-01"})
            names = [m["id"] for m in data.get("data", [])]
        elif spec.name == "ollama" or ":11434" in spec.base_url:
            root = spec.base_url.rstrip("/")
            root = root[:-3] if root.endswith("/v1") else root
            names = [m["name"] for m in _get_json(root + "/api/tags", {}).get("models", [])]
        else:
            data = _get_json(spec.base_url.rstrip("/") + "/models",
                             {"Authorization": f"Bearer {spec.api_key}"})
            names = [m["id"] for m in data.get("data", [])]
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
        return fallback, f"cannot list models: {getattr(e, 'reason', e)}"
    names = sorted(set(names))
    if spec.model and spec.model not in names:
        names.insert(0, spec.model)
    return names, ""
