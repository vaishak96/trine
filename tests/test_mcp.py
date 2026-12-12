import json
import os
import sys
import time
from pathlib import Path

import pytest

from trine.mcp import MAX_RESULT_CHARS, McpError, McpManager, McpServer, namespaced

FAKE = str(Path(__file__).with_name("fake_mcp_server.py"))


def conf(mode="", extra_env=None, **kw):
    env = {"FAKE_MCP_MODE": mode, **(extra_env or {})}
    return {"command": sys.executable, "args": [FAKE], "env": env, **kw}


@pytest.fixture
def server():
    made = []

    def make(mode="", **kw):
        s = McpServer("fake", conf(mode, **kw))
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def test_handshake_list_and_call(server):
    s = server()
    s.start()
    assert [t.name for t in s.tools] == ["echo", "env", "boom"]
    assert s.tools[0].full == "fake__echo"
    assert s.tools[0].spec()["function"]["description"].startswith("[external tool")
    r = s.call("echo", {"text": "hello"})
    assert r["text"] == "hello\n[image omitted]" and r["is_error"] is False
    assert s.call("boom", {}) == {"text": "it broke", "is_error": True}


def test_pagination_and_noise_on_stdout_is_ignored(server):
    s = server("pages,noise")
    s.start()
    assert [t.name for t in s.tools] == ["echo", "env", "boom"]


def test_output_is_capped(server):
    s = server("big")
    s.start()
    text = s.call("echo", {"text": "a"})["text"]
    assert len(text) <= MAX_RESULT_CHARS + 20 and text.endswith("[truncated]")


def test_timeout_then_process_killed(server):
    s = server("slow", timeout=0.5)
    s.start()
    pid = s.proc.pid
    t0 = time.monotonic()
    with pytest.raises(McpError, match="timed out"):
        s.call("echo", {"text": "x"})
    assert time.monotonic() - t0 < 5
    s.close()
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_crash_is_reported_not_hung(server):
    s = server("crash")
    s.start()
    with pytest.raises(McpError, match="exited"):
        s.call("echo", {"text": "x"})


def test_bad_command_and_missing_command():
    with pytest.raises(McpError, match="cannot start"):
        McpServer("x", {"command": "/no/such/binary"}).start()
    with pytest.raises(McpError, match="no 'command'"):
        McpServer("x", {}).start()


def test_child_env_does_not_inherit_trine_keys(monkeypatch, server):
    monkeypatch.setenv("TRINE_API_KEY", "sk-do-not-leak")
    s = server(extra_env={"EXTRA": "yes"})
    s.start()
    out = s.call("env", {})["text"]
    assert out == "secret=None extra=yes"


def test_namespacing():
    assert namespaced("my server", "read.file") == "my_server__read_file"
    assert len(namespaced("s" * 50, "t" * 50)) == 64


def test_manager_starts_lazily_and_closes(tmp_path):
    log = tmp_path / "calls.jsonl"
    m = McpManager({"fake": conf(extra_env={"FAKE_MCP_LOG": str(log)}), "bad": {"args": []},
                    "gone": {"command": "/no/such/binary"}}, ["fake__echo"])
    assert m.configured() and m.servers == {} and not m.started  # nothing runs until start()
    m.start()
    assert set(m.servers) == {"fake"} and set(m.failed) == {"bad", "gone"}
    assert {s["function"]["name"] for s in m.specs()} == {"fake__echo", "fake__env", "fake__boom"}
    assert m.is_allowed("fake__echo") and not m.is_allowed("fake__env")
    out = m.call("fake__echo", {"text": "hi"})
    assert out["untrusted"] is True and out["server"] == "fake" and out["text"].startswith("hi")
    assert m.call("fake__nope", {})["error"].startswith("unknown tool")
    status = {s["name"]: s for s in m.status()}
    assert status["fake"]["running"] and status["bad"]["error"]
    pid = m.servers["fake"].proc.pid
    m.close()
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_server_wildcard_allow():
    m = McpManager({"fake": conf()}, ["fake__*"])
    m.start()
    try:
        assert all(m.is_allowed(t) for t in ("fake__echo", "fake__boom"))
    finally:
        m.close()


def test_unconfigured_manager_starts_nothing():
    m = McpManager({}, [])
    m.start()
    assert m.specs() == [] and not m.configured()


def test_oversized_arguments_refused_without_calling_server(tmp_path):
    log = tmp_path / "calls.jsonl"
    m = McpManager({"fake": conf(extra_env={"FAKE_MCP_LOG": str(log)})}, [])
    m.start()
    try:
        r = m.call("fake__echo", {"text": "x" * 9000})
        assert r["error"] == "arguments too large" and not log.exists()
    finally:
        m.close()


def test_json_config_roundtrip():
    assert json.loads(json.dumps(conf()))["command"] == sys.executable


def test_tools_include_list_hides_the_rest(server):
    s = server()
    s.conf["tools"] = ["echo"]
    s.start()
    assert [t.name for t in s.tools] == ["echo"]
