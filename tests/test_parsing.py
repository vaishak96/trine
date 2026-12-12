from datetime import date

import pytest

from trine.parsing import (
    ParseError,
    canonical_value,
    clean_area,
    clean_word,
    parse_date,
    parse_minutes,
)


@pytest.mark.parametrize("raw,expected", [
    ("45m", 45), ("1.5h", 90), ("1h30m", 90), ("90", 90), ("2 hours", 120), ("30min", 30),
])
def test_parse_minutes(raw, expected):
    assert parse_minutes(raw) == expected


def test_bare_number_unit_hours():
    assert parse_minutes("7.5", bare_unit="h") == 450


@pytest.mark.parametrize("raw", ["", "abc", "h", "1x"])
def test_parse_minutes_rejects(raw):
    with pytest.raises(ParseError):
        parse_minutes(raw)


def test_canonical_sleep_is_hours():
    assert canonical_value("health", "sleep", "7.5h") == (7.5, "h")
    assert canonical_value("health", "sleep", "450m") == (7.5, "h")
    assert canonical_value("health", "sleep", "7") == (7.0, "h")


def test_canonical_skill_is_minutes():
    assert canonical_value("skill", "python", "1h") == (60.0, "min")
    assert canonical_value("skill", "python", "45") == (45.0, "min")


def test_canonical_wealth_plain_number():
    assert canonical_value("wealth", "spend", "1,250.50") == (1250.5, "")
    with pytest.raises(ParseError):
        canonical_value("wealth", "spend", "lots")


def test_parse_date():
    t = date(2026, 12, 12)
    assert parse_date(None, t) == t
    assert parse_date("yesterday", t) == date(2026, 12, 11)
    assert parse_date("2026-01-05", t) == date(2026, 1, 5)
    assert parse_date("05/01/2026", t) == date(2026, 1, 5)
    with pytest.raises(ParseError):
        parse_date("next week", t)


def test_clean_helpers():
    assert clean_area("Health") == "health"
    with pytest.raises(ParseError):
        clean_area("pets")
    assert clean_word(" Python ", "kind") == "python"
    with pytest.raises(ParseError):
        clean_word("'; DROP TABLE", "kind")


def test_parse_quick():
    from trine.actions import parse_quick

    assert parse_quick("sleep 7.5h") == ("health", "sleep", "7.5h", "")
    assert parse_quick("spend 450 food") == ("wealth", "spend", "450", "food")
    assert parse_quick("python 1h 30m") == ("skill", "python", "1h30m", "")
    assert parse_quick("health mood 4") == ("health", "mood", "4", "")
    assert parse_quick("guitar 20m", "skill")[0] == "skill"
    with pytest.raises(ParseError):
        parse_quick("sleep")
