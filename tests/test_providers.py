import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from trine.config import Config, load_config
from trine.llm import AnthropicClient, LLMError, ToolsUnsupported, to_anthropic
from trine.providers import (
    LEGACY,
    active_name,
    list_models,
    listed,
    make_client,
    pick,
    public_info,
    registry,
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY",
              "TRINE_PROVIDER", "TRINE_MODEL"):
        monkeypatch.delenv(k, raising=False)


def test_presets_exist_and_local_ones_are_always_listed():
    reg = registry(Config())
    assert {"ollama", "lmstudio", "llamacpp", "vllm", "openai", "openrouter", "groq",
            "anthropic"} <= set(reg)
    names = [s.name for s in listed(Config())]
    assert names[0] == LEGACY and "ollama" in names and "lmstudio" in names
    assert "openai" not in names and "anthropic" not in names  # no key, so not offered


def test_hosted_provider_listed_once_key_env_is_set(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-secret")
    assert "groq" in [s.name for s in listed(Config())]
    spec = pick(Config(), "groq", "llama-x")
    assert spec.model == "llama-x" and spec.api_key == "gsk-secret" and not spec.local
    assert spec.base_url == "https://api.groq.com/openai/v1"


def test_legacy_single_endpoint_still_works():
    cfg = Config(base_url="http://localhost:9/v1", model="m1", api_key="k")
    spec = pick(cfg)
    assert (spec.name, spec.base_url, spec.model, spec.api_key) == (LEGACY, cfg.base_url, "m1", "k")
    assert active_name(cfg) == LEGACY


def test_named_provider_override_and_model_fallback(monkeypatch):
    monkeypatch.setenv("MYKEY", "abc")
    cfg = Config(provider="work", model="top-model", providers={
        "work": {"type": "openai", "base_url": "https://llm.example/v1", "api_key_env": "MYKEY"},
        "ollama": {"base_url": "http://localhost:11500/v1", "model": "q"}})
    spec = pick(cfg)
    assert spec.name == "work" and spec.api_key == "abc" and spec.model == "top-model"
    assert pick(cfg, "ollama").base_url == "http://localhost:11500/v1"
    with pytest.raises(LLMError, match="unknown provider"):
        pick(cfg, "nope")
    with pytest.raises(ValueError, match="type"):
        registry(Config(providers={"x": {"type": "weird"}}))


def test_make_client_types():
    from trine.llm import OpenAICompatClient

    assert isinstance(make_client(pick(Config(), "ollama", "m")), OpenAICompatClient)
    assert isinstance(make_client(pick(Config(), "anthropic", "claude-x")), AnthropicClient)


def test_public_info_and_masked_config_never_show_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-live-123456")
    cfg = Config(providers={"p": {"base_url": "https://x/v1", "api_key": "sk-inline-9999"}})
    infos = [public_info(s) for s in listed(cfg)] + [public_info(registry(cfg)["p"])]
    blob = json.dumps(infos) + json.dumps(cfg.masked())
    assert "sk-live-123456" not in blob and "sk-inline-9999" not in blob
    assert any(i["has_key"] for i in infos)


def test_config_json_reads_mcp_block_and_providers(tmp_path, monkeypatch):
    monkeypatch.setenv("TRINE_HOME", str(tmp_path))
    (tmp_path / "config.json").write_text(json.dumps({
        "provider": "lmstudio", "providers": {"lmstudio": {"model": "qwen"}},
        "mcpServers": {"fs": {"command": "npx", "args": ["-y", "x"], "env": {"A": "secret"}}},
        "mcpAllow": ["fs__read"]}))
    cfg = load_config()
    assert cfg.provider == "lmstudio" and cfg.mcp_allow == ["fs__read"]
    assert cfg.mcp_servers["fs"]["command"] == "npx"
    assert "secret" not in json.dumps(cfg.masked())
    (tmp_path / "config.json").write_text('{"providers": []}')
    with pytest.raises(ValueError, match="providers must be a dict"):
        load_config()


# ---- Anthropic against a fake server -------------------------------------------------
class FakeAnthropic:
    def __init__(self, replies):
        outer = self
        self.requests: list[dict] = []
        self.replies = list(replies)

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                n = int(self.headers["Content-Length"])
                hdrs = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append({"path": self.path, "headers": hdrs,
                                       "body": json.loads(self.rfile.read(n))})
                status, payload = outer.replies.pop(0)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


def test_anthropic_request_shape_and_tool_use_roundtrip():
    fake = FakeAnthropic([
        (200, {"content": [{"type": "text", "text": "Checking."},
                           {"type": "tool_use", "id": "tu_1", "name": "compute_stats",
                            "input": {"area": "skill", "kind": "python"}}],
               "stop_reason": "tool_use"}),
        (200, {"content": [{"type": "text", "text": "Done."}], "stop_reason": "end_turn"}),
    ])
    try:
        c = AnthropicClient("claude-test", "sk-ant-secret", fake.url)
        tools = [{"type": "function", "function": {
            "name": "compute_stats", "description": "d",
            "parameters": {"type": "object", "properties": {}}}}]
        msg = c.chat([{"role": "system", "content": "SYS"},
                      {"role": "user", "content": "hi"}], tools)
        r = fake.requests[0]
        assert r["path"] == "/v1/messages"
        assert r["headers"]["x-api-key"] == "sk-ant-secret"
        assert r["headers"]["anthropic-version"] == "2023-06-01"
        assert r["body"]["system"] == "SYS" and r["body"]["max_tokens"] > 0
        assert r["body"]["messages"] == [{"role": "user", "content": "hi"}]
        assert r["body"]["tools"][0] == {"name": "compute_stats", "description": "d",
                                         "input_schema": {"type": "object", "properties": {}}}
        call = msg["tool_calls"][0]
        assert call["id"] == "tu_1" and json.loads(call["function"]["arguments"]) == {
            "area": "skill", "kind": "python"}
        history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Checking.",
                                                        "tool_calls": [call]},
                   {"role": "tool", "tool_call_id": "tu_1", "content": "{\"value\": 3}"}]
        assert c.chat(history, tools)["content"] == "Done."
        sent = fake.requests[1]["body"]["messages"]
        assert sent[1]["content"][1]["type"] == "tool_use"
        assert sent[2] == {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "tu_1", "content": "{\"value\": 3}"}]}
    finally:
        fake.stop()


def test_anthropic_errors_do_not_leak_the_key():
    fake = FakeAnthropic([(401, {"error": {"message": "invalid x-api-key"}}),
                          (400, {"error": {"message": "tools not supported"}}),
                          (200, {"content": [{"type": "text", "text": "cut"}],
                                 "stop_reason": "max_tokens"})])
    try:
        c = AnthropicClient("m", "sk-ant-SECRET", fake.url)
        with pytest.raises(LLMError) as e:
            c.chat([{"role": "user", "content": "x"}])
        assert "401" in str(e.value) and "SECRET" not in str(e.value)
        with pytest.raises(ToolsUnsupported):
            c.chat([{"role": "user", "content": "x"}], [{"type": "function", "function": {
                "name": "t", "parameters": {}}}])
        with pytest.raises(LLMError, match="output limit"):
            c.chat([{"role": "user", "content": "x"}])
    finally:
        fake.stop()


def test_consecutive_tool_results_share_one_user_message():
    msgs = [{"role": "assistant", "content": "", "tool_calls": [
        {"id": "a", "function": {"name": "x", "arguments": "{}"}},
        {"id": "b", "function": {"name": "y", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "a", "content": "1"},
        {"role": "tool", "tool_call_id": "b", "content": "2"}]
    _, out, _ = to_anthropic(msgs, None)
    assert len(out) == 2 and [b["tool_use_id"] for b in out[1]["content"]] == ["a", "b"]


# ---- model listing ---------------------------------------------------------------------
def test_ollama_models_come_from_api_tags():
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            seen.append(self.path)
            data = json.dumps({"models": [{"name": "gemma3:4b"}, {"name": "qwen3.5:4b"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = Config(providers={"ollama": {"base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1"}})
        names, err = list_models(pick(cfg, "ollama", "mine"))
        assert seen == ["/api/tags"] and err == ""
        assert names == ["mine", "gemma3:4b", "qwen3.5:4b"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_model_listing_failure_falls_back_to_configured_model():
    cfg = Config(providers={"ollama": {"base_url": "http://127.0.0.1:1/v1", "model": "m"}})
    names, err = list_models(pick(cfg, "ollama"))
    assert names == ["m"] and "cannot list models" in err
