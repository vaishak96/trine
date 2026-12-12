"""Chat clients (standard library only).

``OpenAICompatClient`` works with Ollama (default), llama.cpp server, vLLM, LM Studio, or
any hosted endpoint that speaks ``POST {base_url}/chat/completions``. ``AnthropicClient``
speaks the native Anthropic Messages API. Both take and return OpenAI-shaped messages, so
the agent loop does not care which one it has. API keys are only ever sent in a request
header and never appear in error messages or logs.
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


ANTHROPIC_VERSION = "2023-06-01"


def to_anthropic(messages: list[dict], tools: list[dict] | None) -> tuple[str, list[dict], list]:
    """OpenAI-shaped messages/tools -> (system, anthropic messages, anthropic tools)."""
    system: list[str] = []
    out: list[dict] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            system.append(str(m.get("content") or ""))
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""),
                     "content": str(m.get("content") or "")}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list) \
                    and out[-1]["content"] and out[-1]["content"][0].get("type") == "tool_result":
                out[-1]["content"].append(block)  # results of one assistant turn share a message
            else:
                out.append({"role": "user", "content": [block]})
        elif role == "assistant" and m.get("tool_calls"):
            blocks: list[dict] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for c in m["tool_calls"]:
                fn = c.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                blocks.append({"type": "tool_use", "id": c.get("id", ""),
                               "name": fn.get("name", ""), "input": args})
            out.append({"role": "assistant", "content": blocks})
        else:
            text = str(m.get("content") or "") or "(empty)"
            out.append({"role": "assistant" if role == "assistant" else "user", "content": text})
    tspecs = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
               "input_schema": t["function"].get("parameters") or {"type": "object"}}
              for t in tools or []]
    return "\n\n".join(system), out, tspecs


def from_anthropic(data: dict) -> dict:
    """Anthropic response -> OpenAI-shaped assistant message."""
    texts, calls = [], []
    for b in data.get("content") or []:
        if b.get("type") == "text":
            texts.append(b.get("text", ""))
        elif b.get("type") == "tool_use":
            calls.append({"id": b.get("id", ""), "type": "function", "function": {
                "name": b.get("name", ""), "arguments": json.dumps(b.get("input") or {})}})
    msg: dict = {"role": "assistant", "content": "".join(texts)}
    if calls:
        msg["tool_calls"] = calls
    return msg


class AnthropicClient:
    def __init__(self, model: str, api_key: str = "", base_url: str = "https://api.anthropic.com",
                 timeout: float = 120.0, max_tokens: int = 2048):
        self.url = base_url.rstrip("/") + "/v1/messages"
        self.model, self._key, self.timeout, self.max_tokens = model, api_key, timeout, max_tokens

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        system, conv, tspecs = to_anthropic(messages, tools)
        body: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens,
                                "messages": conv, "temperature": 0.3}
        if system:
            body["system"] = system
        if tspecs:
            body["tools"] = tspecs
        req = urllib.request.Request(
            self.url, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "x-api-key": self._key,
                     "anthropic-version": ANTHROPIC_VERSION},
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
        if not isinstance(data, dict) or "content" not in data:
            raise LLMError("unexpected response shape from endpoint")
        msg = from_anthropic(data)
        if data.get("stop_reason") == "max_tokens" and not msg.get("tool_calls"):
            raise LLMError("the model hit its output limit before finishing its answer")
        return msg
