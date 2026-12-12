import json

from conftest import TODAY, FakeLLM, tool_call
from trine.agent import SYSTEM_PROMPT, Agent
from trine.llm import LLMError
from trine.tools import run_tool


def test_plain_answer(seeded):
    llm = FakeLLM([{"content": "Looks steady. Next: 10 min of python."}])
    r = Agent(llm, seeded, TODAY).ask("hi")
    assert r.text.startswith("Looks steady") and r.tool_calls == []
    first = llm.calls[0]
    assert first["messages"][0]["role"] == "system" and first["tools"]


def test_tool_loop_executes_and_feeds_back(seeded):
    llm = FakeLLM([
        {"content": "", "tool_calls": [tool_call("compute_stats", {
            "area": "skill", "kind": "python", "days": 7})]},
        {"content": "You did 7 sessions this week."},
    ])
    a = Agent(llm, seeded, TODAY)
    r = a.ask("how is my python practice?")
    assert r.tool_calls == [("compute_stats", {"area": "skill", "kind": "python", "days": 7})]
    tool_msg = [m for m in llm.calls[1]["messages"] if m["role"] == "tool"][0]
    result = json.loads(tool_msg["content"])
    assert result["value"] == 4 * 15 + 3 * 50  # days 0..6: i even low (4), odd ok (3)
    assert r.text == "You did 7 sessions this week."


def test_bad_tool_args_become_errors_not_crashes(seeded):
    llm = FakeLLM([
        {"content": "", "tool_calls": [
            tool_call("query_logs", "{not json", "a"),
            tool_call("nope", {}, "b"),
            tool_call("query_logs", {"area": "pets"}, "c"),
        ]},
        {"content": "Sorry, I could not read that."},
    ])
    r = Agent(llm, seeded, TODAY).ask("x")
    outs = [json.loads(m["content"]) for m in llm.calls[1]["messages"] if m["role"] == "tool"]
    assert all("error" in o for o in outs) and len(outs) == 3
    assert r.text


def test_step_budget_forces_answer(seeded):
    looping = {"content": "", "tool_calls": [tool_call("list_goals", {})]}
    llm = FakeLLM([looping] * 6 + [{"content": "final"}])
    r = Agent(llm, seeded, TODAY).ask("x")
    assert r.text == "final" and llm.calls[-1]["tools"] is None


def test_tool_unsupported_falls_back_with_digest(seeded):
    llm = FakeLLM([{"content": "ok no tools"}], reject_tools=True)
    a = Agent(llm, seeded, TODAY)
    r = a.ask("how am I doing?")
    assert r.text == "ok no tools" and a.tools_ok is False
    last_user = [m for m in llm.calls[-1]["messages"] if m["role"] == "user"][-1]
    assert "digest (computed locally)" in last_user["content"] and llm.calls[-1]["tools"] is None


def test_checkin_and_review_include_digest(seeded):
    llm = FakeLLM([{"content": "a"}, {"content": "b"}])
    a = Agent(llm, seeded, TODAY)
    a.checkin()
    a.review()
    for c in llm.calls:
        assert "Pattern notes:" in c["messages"][-1]["content"]
    assert "Weekly review" in llm.calls[1]["messages"][-1]["content"]


def test_llm_error_propagates(seeded):
    class Boom:
        def chat(self, m, t=None):
            raise LLMError("down")

    import pytest

    with pytest.raises(LLMError):
        Agent(Boom(), seeded, TODAY).ask("x")


def test_tools_are_read_only_and_bounded(seeded):
    before = seeded.count_entries()
    out = run_tool(seeded, "query_logs", {"area": "skill", "limit": 9999, "days": 9999}, TODAY)
    assert len(out["entries"]) == 28 and seeded.count_entries() == before
    unknown = run_tool(seeded, "delete_everything", {}, TODAY)
    assert unknown == {"error": "unknown tool 'delete_everything'"}
    assert "error" in run_tool(seeded, "query_logs", {"area": "skill", "days": "ten"}, TODAY)
    assert run_tool(seeded, "get_patterns", {}, TODAY)["notes"]
    assert run_tool(seeded, "list_goals", {}, TODAY) == {"goals": []}


def test_system_prompt_safety_rules():
    s = SYSTEM_PROMPT.lower()
    for needle in ("never diagnose", "medication", "specific stocks", "cannot move money",
                   "not medical or financial advice"):
        assert needle in s


def test_long_history_is_trimmed_and_never_starts_on_a_tool_result(seeded):
    from trine.agent import MAX_HISTORY, trim_history

    hist = []
    for i in range(30):
        hist += [{"role": "user", "content": f"q{i}"},
                 {"role": "assistant", "content": "", "tool_calls": [tool_call("list_goals", {})]},
                 {"role": "tool", "tool_call_id": "c1", "content": "{}"},
                 {"role": "assistant", "content": f"a{i}"}]
    t = trim_history(hist)
    assert len(t) <= MAX_HISTORY and t[0]["role"] == "user" and t[-1]["content"] == "a29"
    llm = FakeLLM([{"content": "ok"}])
    a = Agent(llm, seeded, TODAY)
    a.history = hist
    a.ask("new")
    sent = llm.calls[0]["messages"]
    assert len(sent) <= MAX_HISTORY + 2 and sent[1]["role"] == "user"
