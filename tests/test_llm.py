import io
import json

import pytest

from trine import llm
from trine.llm import LLMError, OpenAICompatClient


def fake_endpoint(monkeypatch, reply):
    sent = {}

    def urlopen(req, timeout):
        sent.update(json.loads(req.data))
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    return sent


def reply(content, finish="stop", tool_calls=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg, "finish_reason": finish}]}


def test_truncated_answer_is_an_error_not_half_a_reply(monkeypatch):
    fake_endpoint(monkeypatch, reply("Python practice was only 55 minutes total, far", "length"))
    with pytest.raises(LLMError, match="TRINE_REASONING_EFFORT=none"):
        OpenAICompatClient("http://x/v1", "m").chat([{"role": "user", "content": "hi"}])


def test_length_with_tool_calls_still_returns(monkeypatch):
    calls = [{"id": "1", "type": "function", "function": {"name": "list_goals", "arguments": "{}"}}]
    fake_endpoint(monkeypatch, reply("", "length", calls))
    msg = OpenAICompatClient("http://x/v1", "m").chat([{"role": "user", "content": "hi"}])
    assert msg["tool_calls"] == calls


def test_reasoning_effort_sent_only_when_set(monkeypatch):
    sent = fake_endpoint(monkeypatch, reply("ok"))
    OpenAICompatClient("http://x/v1", "m").chat([{"role": "user", "content": "hi"}])
    assert "reasoning_effort" not in sent
    OpenAICompatClient("http://x/v1", "m", reasoning_effort="none").chat(
        [{"role": "user", "content": "hi"}]
    )
    assert sent["reasoning_effort"] == "none"
