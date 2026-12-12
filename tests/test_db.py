from datetime import date

import pytest

from trine.db import DB, dedupe_key


def test_add_and_query(db):
    eid = db.add_entry(date(2026, 12, 1), "health", "sleep", 7.5, "h")
    assert eid
    rows = db.entries(area="health")
    assert len(rows) == 1 and rows[0].value == 7.5 and rows[0].unit == "h"


def test_filters_and_order(db):
    for d, v in ((1, 10), (2, 20), (3, 30)):
        db.add_entry(date(2026, 12, d), "wealth", "spend", v, "", "food")
    db.add_entry(date(2026, 12, 2), "wealth", "spend", 5, "", "travel")
    assert [e.value for e in db.entries(area="wealth", category="food")] == [10, 20, 30]
    newest = db.entries(area="wealth", newest_first=True, limit=1)
    assert newest[0].day == "2026-12-03"
    assert len(db.entries(since="2026-12-02", until="2026-12-02")) == 2


def test_area_constraint(db):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        db.add_entry(date(2026, 12, 1), "pets", "x", 1)


def test_dedupe(db):
    k = dedupe_key("a", 1)
    assert db.add_entry("2026-12-01", "wealth", "spend", 1, dedupe=k)
    assert db.add_entry("2026-12-01", "wealth", "spend", 1, dedupe=k) is None
    assert db.count_entries() == 1


def test_bulk_counts(db):
    rows = [{"day": "2026-12-01", "area": "wealth", "kind": "spend", "value": 1, "dedupe": "x"}] * 2
    assert db.add_entries(rows) == (1, 1)


def test_delete(db):
    eid = db.add_entry("2026-12-01", "skill", "python", 30, "min")
    assert db.delete_entry(eid) and not db.delete_entry(eid)


def test_goals(db):
    gid = db.add_goal("skill", "python", 300, "min", "week", "at_least")
    assert [g.id for g in db.goals()] == [gid]
    assert db.remove_goal(gid) and db.goals() == []
    assert len(db.goals(active_only=False)) == 1


def test_meta_and_file_permissions(tmp_path):
    p = tmp_path / "sub" / "t.db"
    d = DB(p)
    d.set_meta("k", "v")
    d.set_meta("k", "w")
    assert d.get_meta("k") == "w" and d.get_meta("zz") is None
    assert oct(p.stat().st_mode & 0o777) == "0o600"
    d.close()
