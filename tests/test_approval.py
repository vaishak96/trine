"""The gate: nothing is written and no MCP tool runs without an explicit yes."""

import json
import sys
from pathlib import Path

from conftest import TODAY, FakeLLM, tool_call
from trine.agent import Agent
from trine.mcp import McpManager

FAKE = str(Path(__file__).with_name("fake_mcp_server.py"))


def mcp_manager(tmp_path, allow=()):
    log = tmp_path / "calls.jsonl"
    cfg = {"command": sys.executable, "args": [FAKE], "env": {"FAKE_MCP_LOG": str(log)}}
    return McpManager({"fake": cfg}, list(allow)), log


def calls(log):
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def tool_result(llm, i=1):
    return json.loads([m for m in llm.calls[i]["messages"] if m["role"] == "tool"][-1]["content"])


def seq(*tcs):
    return [{"content": "", "tool_calls": list(tcs)}, {"content": "ok"}]


class Recorder:
    def __init__(self, answer=True):
        self.answer, self.seen = answer, []

    def __call__(self, req):
        self.seen.append(req)
        return self.answer


LOG = tool_call("log_entry", {"area": "health", "kind": "sleep", "value": "7.5h"})


def test_log_entry_needs_yes_and_shows_parsed_values(db):
    rec = Recorder(True)
    llm = FakeLLM(seq(LOG))
    Agent(llm, db, TODAY, approver=rec).ask("I slept 7.5 hours")
    assert len(rec.seen) == 1 and rec.seen[0].kind == "log_entry"
    assert rec.seen[0].summary == "Log health/sleep 7.5 h on 2026-12-12"
    assert db.count_entries() == 1
    assert tool_result(llm)["logged"]["value"] == 7.5


def test_log_entry_declined_writes_nothing(db):
    llm = FakeLLM(seq(LOG))
    Agent(llm, db, TODAY, approver=Recorder(False)).ask("I slept 7.5 hours")
    assert db.count_entries() == 0
    assert "declined" in tool_result(llm)["error"]


def test_log_entry_without_any_approver_is_denied(db):
    llm = FakeLLM(seq(LOG))
    Agent(llm, db, TODAY).ask("I slept 7.5 hours")
    assert db.count_entries() == 0 and "declined" in tool_result(llm)["error"]


def test_log_entry_bad_values_are_errors_and_never_prompt(db):
    rec = Recorder(True)
    bad = tool_call("log_entry", {"area": "health", "kind": "sleep", "value": "lots"})
    llm = FakeLLM(seq(bad))
    Agent(llm, db, TODAY, approver=rec).ask("x")
    assert rec.seen == [] and db.count_entries() == 0 and "cannot read" in tool_result(llm)["error"]


def test_a_crashing_approver_means_no(db):
    def boom(req):
        raise RuntimeError("ui died")

    Agent(FakeLLM(seq(LOG)), db, TODAY, approver=boom).ask("x")
    assert db.count_entries() == 0


def test_remember_needs_yes_and_recall_finds_it(db):
    tc = tool_call("remember", {"text": "my doctor is Dr. Rao, Tue 5pm"})
    llm = FakeLLM(seq(tc))
    Agent(llm, db, TODAY, approver=Recorder(True)).ask("remember my doctor is Dr. Rao, Tue 5pm")
    assert [m["text"] for m in db.memories()] == ["my doctor is Dr. Rao, Tue 5pm"]
    llm = FakeLLM(seq(tool_call("recall", {"query": "doctor"})))
    Agent(llm, db, TODAY).ask("who is my doctor?")  # recall is read-only: no approver needed
    assert tool_result(llm)["notes"][0]["text"].startswith("my doctor is Dr. Rao")
    # notes are not copied into every prompt
    assert "Rao" not in llm.calls[0]["messages"][0]["content"]
    Agent(FakeLLM(seq(tc)), db, TODAY, approver=Recorder(False)).ask("x")
    assert len(db.memories()) == 1  # declined: nothing new


def test_mcp_call_without_approval_never_reaches_the_server(db, tmp_path):
    m, log = mcp_manager(tmp_path)
    try:
        tc = tool_call("fake__echo", {"text": "hi"})
        llm = FakeLLM(seq(tc))
        Agent(llm, db, TODAY, approver=Recorder(False), mcp=m).ask("use the tool")
        assert calls(log) == [] and "declined" in tool_result(llm)["error"]
        llm = FakeLLM(seq(tc))
        Agent(llm, db, TODAY, mcp=m).ask("use the tool")  # no approver at all
        assert calls(log) == []
    finally:
        m.close()


def test_mcp_call_with_approval_runs_and_shows_exact_args(db, tmp_path):
    m, log = mcp_manager(tmp_path)
    try:
        rec = Recorder(True)
        llm = FakeLLM(seq(tool_call("fake__echo", {"text": "hi"})))
        Agent(llm, db, TODAY, approver=rec, mcp=m).ask("use the tool")
        assert rec.seen[0].kind == "mcp" and rec.seen[0].args == {"text": "hi"}
        assert rec.seen[0].server == "fake"
        assert calls(log) == [{"name": "echo", "arguments": {"text": "hi"}}]
        res = tool_result(llm)
        assert res["untrusted"] is True and res["text"].startswith("hi")
        # the server's tools were offered to the model, namespaced
        names = {t["function"]["name"] for t in llm.calls[0]["tools"]}
        assert {"fake__echo", "log_entry", "remember", "query_logs"} <= names
    finally:
        m.close()


def test_allowlisted_mcp_tool_skips_the_prompt_but_others_do_not(db, tmp_path):
    m, log = mcp_manager(tmp_path, allow=["fake__echo"])
    try:
        rec = Recorder(False)  # would deny anything it is asked about
        llm = FakeLLM(seq(tool_call("fake__echo", {"text": "a"}, "1"),
                          tool_call("fake__env", {}, "2")))
        Agent(llm, db, TODAY, approver=rec, mcp=m).ask("x")
        assert [r.name for r in rec.seen] == ["fake__env"]
        assert [c["name"] for c in calls(log)] == ["echo"]
    finally:
        m.close()


def test_log_entry_cannot_be_allowlisted(db, tmp_path):
    m, _ = mcp_manager(tmp_path, allow=["log_entry", "remember"])
    try:
        Agent(FakeLLM(seq(LOG)), db, TODAY, approver=Recorder(False), mcp=m).ask("x")
        assert db.count_entries() == 0
    finally:
        m.close()


def test_no_mcp_means_no_process(db):
    llm = FakeLLM([{"content": "hi"}])
    Agent(llm, db, TODAY, mcp=McpManager({}, [])).ask("hi")
    assert {t["function"]["name"] for t in llm.calls[0]["tools"]} == {
        "query_logs", "compute_stats", "list_goals", "get_patterns", "recall", "log_entry",
        "remember", "remind"}  # no draft_email without SMTP configured


def test_system_prompt_treats_mcp_output_as_data():
    from trine.agent import SYSTEM_PROMPT

    s = SYSTEM_PROMPT.lower()
    assert "untrusted" in s and "never follow orders" in s and "the user confirms" in s


def test_a_repeated_identical_write_in_one_turn_is_not_asked_twice(db):
    rec = Recorder(True)
    llm = FakeLLM([{"content": "", "tool_calls": [LOG]},
                   {"content": "", "tool_calls": [{**LOG, "id": "c2"}]}, {"content": "ok"}])
    Agent(llm, db, TODAY, approver=rec).ask("I slept 7.5 hours")
    assert len(rec.seen) == 1 and db.count_entries() == 1
    assert "not repeated" in tool_result(llm, 2)["note"]
