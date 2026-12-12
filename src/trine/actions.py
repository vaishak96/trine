"""Write actions shared by the CLI and the dashboard (one parser, one set of rules)."""

from __future__ import annotations

from datetime import date

from .db import DB
from .parsing import ParseError, canonical_value, clean_area, clean_word, parse_date

HEALTH_KINDS = {"sleep", "steps", "workout", "meditation", "weight", "resting_hr", "mood"}
WEALTH_KINDS = {"spend", "income"}


def preview_entry(area: str, kind: str, raw_value: str, category: str = "",
                  on: str | None = None, note: str = "", today: date | None = None) -> dict:
    """Parse and validate one entry without writing it. Raises ParseError (user-safe text).

    The single place where typed or model-proposed values become canonical, so the
    confirmation card, the CLI and the dashboard can never disagree.
    """
    area = clean_area(area)
    kind = clean_word(kind, "kind")
    value, unit = canonical_value(area, kind, raw_value)
    cat = clean_word(category, "category") if category else ""
    if cat and area != "wealth":
        raise ParseError("a category is only used for wealth entries; use --note instead")
    day = parse_date(on, today)
    return {"day": str(day), "area": area, "kind": kind, "category": cat,
            "value": value, "unit": unit, "note": note[:200]}


def log_entry(db: DB, area: str, kind: str, raw_value: str, category: str = "",
              on: str | None = None, note: str = "", today: date | None = None) -> dict:
    """Validate and store one manual entry. Raises ParseError with a user-safe message."""
    p = preview_entry(area, kind, raw_value, category, on, note, today)
    eid = db.add_entry(date.fromisoformat(p["day"]), p["area"], p["kind"], p["value"],
                       p["unit"], p["category"], p["note"])
    return {"id": eid, **{k: p[k] for k in ("day", "area", "kind", "category", "value", "unit")}}


def describe_entry(p: dict) -> str:
    cat = f"/{p['category']}" if p["category"] else ""
    unit = f" {p['unit']}" if p["unit"] else ""
    note = f' (note: "{p["note"]}")' if p["note"] else ""
    return f"Log {p['area']}/{p['kind']}{cat} {p['value']:g}{unit} on {p['day']}{note}"


def add_goal(db: DB, area: str, kind: str, raw_target: str, period: str = "week",
             direction: str | None = None, category: str = "", title: str = "") -> dict:
    kind = clean_word(kind, "kind")
    target, unit = canonical_value(area, kind, raw_target)
    if period not in ("day", "week", "month"):
        raise ParseError("period must be day, week or month")
    if direction not in (None, "", "at_least", "at_most"):
        raise ParseError("direction must be at_least or at_most")
    if not direction:  # same default as the CLI: spend caps, everything else floors
        direction = "at_most" if (area == "wealth" and kind == "spend") else "at_least"
    cat = clean_word(category, "category") if category else ""
    gid = db.add_goal(area, kind, target, unit, period, direction, cat, title[:80])
    return {"id": gid, "area": area, "kind": kind, "target": target, "unit": unit,
            "period": period, "direction": direction, "category": cat}


def guess_area(kind: str) -> str:
    kind = kind.strip().lower()
    if kind in HEALTH_KINDS:
        return "health"
    if kind in WEALTH_KINDS:
        return "wealth"
    return "skill"


def parse_quick(text: str, area: str | None = None) -> tuple[str, str, str, str]:
    """'sleep 7.5h', 'spend 450 food', 'python 45m' -> (area, kind, value, category).

    A leading area word ('health sleep 7h') is accepted; ``area`` overrides the guess.
    """
    parts = text.split()
    if parts and parts[0].lower() in ("health", "wealth", "skill"):
        area = area or parts[0].lower()
        parts = parts[1:]
    if len(parts) < 2:
        raise ParseError("type something like 'sleep 7.5h', 'spend 450 food' or 'python 45m'")
    area = clean_area(area) if area else guess_area(parts[0])
    kind, value, rest = parts[0], parts[1], parts[2:]
    # tolerate 'sleep 1h 30m' (value split in two words)
    if rest and area != "wealth" and rest[0][:1].isdigit():
        value, rest = value + rest[0], rest[1:]
    if len(rest) > 1:
        raise ParseError("too many words; add notes in the note box")
    return area, kind, value, (rest[0] if rest else "")
