from __future__ import annotations

from datetime import date, timedelta

import pytest

from trine.db import DB

TODAY = date(2026, 12, 12)


class FakeLLM:
    """Scripted stand-in for an OpenAI-compatible endpoint. No network."""

    def __init__(self, script: list[dict], reject_tools: bool = False):
        self.script = list(script)
        self.calls: list[dict] = []
        self.reject_tools = reject_tools

    def chat(self, messages, tools=None):
        from trine.llm import ToolsUnsupported

        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        if tools and self.reject_tools:
            raise ToolsUnsupported("no tools")
        return self.script.pop(0)


def tool_call(name: str, args: dict | str, cid: str = "c1") -> dict:
    import json

    a = args if isinstance(args, str) else json.dumps(args)
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": a}}


@pytest.fixture
def db():
    d = DB(":memory:")
    yield d
    d.close()


@pytest.fixture
def seeded(db):
    """28 days: sleep alternates low/ok; skill practice is lower on low-sleep days."""
    for i in range(28):
        day = TODAY - timedelta(days=i)
        low = i % 2 == 0
        db.add_entry(day, "health", "sleep", 5.5 if low else 7.5, "h")
        db.add_entry(day, "skill", "python", 15 if low else 50, "min")
        db.add_entry(day, "wealth", "spend", 900 if low else 400, "", "food")
    return db
