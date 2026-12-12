"""Minimal OpenAI-compatible chat client (standard library only).

Works with Ollama (default), llama.cpp server, vLLM, LM Studio, or any hosted
endpoint that speaks ``POST {base_url}/chat/completions``. The API key is only ever
sent in the Authorization header and never appears in error messages or logs.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Protocol


class LLMError(RuntimeError):
    """Endpoint unreachable or returned an error."""


class ToolsUnsupported(LLMError):
    """The model/endpoint rejected the ``tools`` parameter."""


class LLMClient(Protocol):
    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """Return the assistant message dict (``content`` and/or ``tool_calls``)."""


class OpenAICompatClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: float = 120.0,
        reasoning_effort: str = "",
    ):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self._key = api_key
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0.3,
                                "stream": False}
        if tools:
            body["tools"] = tools
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        req = urllib.request.Request(
            self.url, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:  # noqa: S310
                data = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            if e.code == 400 and tools and "tool" in detail.lower():
                raise ToolsUnsupported(f"model {self.model!r} does not support tools") from None
            raise LLMError(f"endpoint returned HTTP {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LLMError(f"cannot reach {self.url}: {getattr(e, 'reason', e)}") from None
        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("unexpected response shape from endpoint") from None
        if choice.get("finish_reason") == "length" and not msg.get("tool_calls"):
            # A cut-off answer reads as complete; say so instead of printing half of it.
            raise LLMError(
                "the model ran out of tokens before finishing its answer. Thinking models "
                "(for example qwen3.5) can spend the whole budget reasoning: set "
                "TRINE_REASONING_EFFORT=none or use a non-thinking model"
            )
        return msg
