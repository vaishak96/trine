"""Parsing of user-typed values and dates. Pure functions, no I/O."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

AREAS = ("health", "wealth", "skill")

# Canonical storage units per (area, kind). Anything else is stored as a plain number.
HOURS_KINDS = {("health", "sleep")}
MINUTES_KINDS = {("health", "workout"), ("health", "meditation")}

_DURATION = re.compile(
    r"^\s*(?:(?P<h>\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?)?\s*(?:(?P<m>\d+(?:\.\d+)?)\s*m(?:in(?:ute)?s?)?)?\s*$",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"^\s*[-+]?\d[\d,]*(?:\.\d+)?\s*$")


class ParseError(ValueError):
    """Raised for input we cannot interpret; message is safe to show the user."""


def parse_minutes(raw: str, bare_unit: str = "m") -> float:
    """'45m', '1.5h', '1h30m', '90' -> minutes. A bare number uses ``bare_unit``."""
    s = raw.strip()
    if _NUMBER.match(s):
        n = float(s.replace(",", ""))
        return n * 60 if bare_unit == "h" else n
    m = _DURATION.match(s)
    if not m or not (m.group("h") or m.group("m")):
        raise ParseError(f"cannot read duration {raw!r} (try 45m, 1.5h or 1h30m)")
    return float(m.group("h") or 0) * 60 + float(m.group("m") or 0)


def parse_number(raw: str) -> float:
    s = raw.strip()
    if not _NUMBER.match(s):
        raise ParseError(f"cannot read number {raw!r}")
    return float(s.replace(",", ""))


def canonical_value(area: str, kind: str, raw: str) -> tuple[float, str]:
    """Return (value, unit) in canonical storage units for a logged raw value."""
    key = (area, kind)
    if key in HOURS_KINDS:
        return round(parse_minutes(raw, bare_unit="h") / 60, 4), "h"
    if area == "skill" or key in MINUTES_KINDS:
        return round(parse_minutes(raw, bare_unit="m"), 4), "min"
    return parse_number(raw), ""


def parse_date(raw: str | None, today: date | None = None) -> date:
    """'today', 'yesterday', or ISO date (also accepts DD/MM/YYYY and DD-MM-YYYY)."""
    today = today or date.today()
    if raw is None or raw.strip().lower() in ("", "today"):
        return today
    s = raw.strip()
    if s.lower() == "yesterday":
        return today - timedelta(days=1)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ParseError(f"cannot read date {raw!r} (use YYYY-MM-DD)")


def clean_word(raw: str, what: str) -> str:
    w = raw.strip().lower()
    if not w or not re.match(r"^[a-z0-9][a-z0-9 _.\-]{0,39}$", w):
        raise ParseError(f"invalid {what} {raw!r} (letters, digits, space, - _ . ; max 40)")
    return w


def clean_area(raw: str) -> str:
    a = raw.strip().lower()
    if a not in AREAS:
        raise ParseError(f"area must be one of {', '.join(AREAS)} (got {raw!r})")
    return a
