"""The few typed, read-only tools the agent may call over the local database.

There is deliberately no write tool: the agent cannot log, edit, delete, move money
or contact anyone. Arguments are validated and clamped before touching SQLite.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import stats
from .db import DB
from .parsing import AREAS

AREA_ENUM = {"type": "string", "enum": list(AREAS)}

TOOL_SPECS: list[dict] = [
    {"type": "function", "function": {
        "name": "query_logs",
        "description": "List recent log entries, newest first.",
        "parameters": {"type": "object", "properties": {
            "area": AREA_ENUM,
            "kind": {"type": "string", "description": "e.g. sleep, spend, python"},
            "category": {"type": "string", "description": "wealth category, e.g. food"},
            "days": {"type": "integer", "description": "look-back window, 1-365 (default 14)"},
            "limit": {"type": "integer", "description": "max rows, 1-100 (default 30)"},
        }, "required": ["area"]},
    }},
    {"type": "function", "function": {
        "name": "compute_stats",
        "description": "Aggregate one metric over the last N days (sum, avg, min, max, count).",
        "parameters": {"type": "object", "properties": {
            "area": AREA_ENUM,
            "kind": {"type": "string"},
            "days": {"type": "integer", "description": "1-365 (default 7)"},
            "agg": {"type": "string", "enum": list(stats.AGGS)},
            "category": {"type": "string"},
        }, "required": ["area", "kind"]},
    }},
    {"type": "function", "function": {
        "name": "list_goals",
        "description": "Active goals with progress for the current day/week/month.",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "get_patterns",
        "description": "Deterministic cross-area pattern notes (e.g. sleep vs practice).",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "integer", "description": "7-90 (default 28)"}}},
    }},
]


class ToolError(ValueError):
    pass


def _int(args: dict, name: str, default: int, lo: int, hi: int) -> int:
    v = args.get(name, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
        raise ToolError(f"{name} must be an integer")
    return max(lo, min(hi, int(v)))


def _str(args: dict, name: str, required: bool = False) -> str | None:
    v = args.get(name)
    if v is None or v == "":
        if required:
            raise ToolError(f"{name} is required")
        return None
    if not isinstance(v, str) or len(v) > 40:
        raise ToolError(f"{name} must be a short string")
    return v.strip().lower()


def _area(args: dict) -> str:
    a = _str(args, "area", required=True)
    if a not in AREAS:
        raise ToolError(f"area must be one of {', '.join(AREAS)}")
    return a


def run_tool(db: DB, name: str, args: dict[str, Any], today: date) -> dict:
    """Execute a tool; always returns a JSON-serialisable dict (errors included)."""
    try:
        if not isinstance(args, dict):
            raise ToolError("arguments must be an object")
        if name == "query_logs":
            days = _int(args, "days", 14, 1, 365)
            rows = db.entries(
                area=_area(args), kind=_str(args, "kind"), category=_str(args, "category"),
                since=today - timedelta(days=days - 1), until=today,
                limit=_int(args, "limit", 30, 1, 100), newest_first=True,
            )
            return {"entries": [
                {"id": e.id, "day": e.day, "kind": e.kind, "value": e.value, "unit": e.unit,
                 "category": e.category, "note": e.note[:80]} for e in rows]}
        if name == "compute_stats":
            days = _int(args, "days", 7, 1, 365)
            agg = _str(args, "agg")
            if agg and agg not in stats.AGGS:
                raise ToolError(f"agg must be one of {', '.join(stats.AGGS)}")
            s = stats.summarize(db, _area(args), _str(args, "kind", required=True),
                                today - timedelta(days=days - 1), today, agg,
                                _str(args, "category"))
            return s.as_dict()
        if name == "list_goals":
            return {"goals": [
                {"id": p.goal.id, "text": p.line(), "actual": p.actual, "target": p.target,
                 "on_track": p.on_track}
                for p in (stats.goal_progress(db, g, today) for g in db.goals())]}
        if name == "get_patterns":
            return {"notes": [n.as_dict() for n in
                              stats.patterns(db, today, _int(args, "days", 28, 7, 90))]}
        raise ToolError(f"unknown tool {name!r}")
    except ToolError as e:
        return {"error": str(e)}
