"""SQLite storage. One local file; no network; no telemetry."""

from __future__ import annotations

import contextlib
import hashlib
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,                -- ISO date the entry refers to
    area TEXT NOT NULL CHECK (area IN ('health','wealth','skill')),
    kind TEXT NOT NULL,               -- sleep | spend | python ...
    value REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    dedupe TEXT UNIQUE,               -- set for imported rows so re-imports are no-ops
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_day ON entries(day);
CREATE INDEX IF NOT EXISTS idx_entries_ak ON entries(area, kind);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY,
    area TEXT NOT NULL CHECK (area IN ('health','wealth','skill')),
    kind TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    target REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    period TEXT NOT NULL CHECK (period IN ('day','week','month')),
    direction TEXT NOT NULL CHECK (direction IN ('at_least','at_most')),
    title TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,               -- a short note the user confirmed
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    due_at TEXT NOT NULL,             -- local wall time, 'YYYY-MM-DD HH:MM'
    repeat TEXT NOT NULL DEFAULT '' CHECK (repeat IN ('','daily','weekly')),
    state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','fired','done')),
    last_fired TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sent_mail (
    id INTEGER PRIMARY KEY,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    status TEXT NOT NULL,             -- sent | failed
    detail TEXT NOT NULL DEFAULT '',
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (    -- every action the agent asked to take, and the answer
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,               -- log_entry | remember | remind | email | mcp
    summary TEXT NOT NULL,
    outcome TEXT NOT NULL             -- approved | declined | allowlisted | sent | failed
);
"""


@dataclass(frozen=True)
class Entry:
    id: int
    day: str
    area: str
    kind: str
    value: float
    unit: str
    category: str
    note: str
    source: str


@dataclass(frozen=True)
class Goal:
    id: int
    area: str
    kind: str
    category: str
    target: float
    unit: str
    period: str
    direction: str
    title: str
    active: bool


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def dedupe_key(*parts: object) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:32]


class DB:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        if self.path != ":memory:":
            with contextlib.suppress(OSError):
                Path(self.path).chmod(0o600)

    def close(self) -> None:
        self.conn.close()

    # ---- meta -------------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        r = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    # ---- memory (short user-confirmed notes) ---------------------------------
    def add_memory(self, text: str) -> int:
        cur = self.conn.execute("INSERT INTO memory(text, created_at) VALUES(?,?)",
                                (text, _now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def memories(self, limit: int = 20) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, text, created_at FROM memory ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def delete_memory(self, memory_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM memory WHERE id=?", (memory_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def search_memory(self, query: str, limit: int = 10) -> list[dict]:
        words = [w for w in query.lower().split() if w][:6]
        rows = self.conn.execute("SELECT id, text, created_at FROM memory ORDER BY id DESC")
        hits = [dict(r) for r in rows
                if not words or any(w in r["text"].lower() for w in words)]
        return hits[:limit]

    # ---- reminders ------------------------------------------------------------
    def add_reminder(self, text: str, due_at: str, repeat: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO reminders(text, due_at, repeat, created_at) VALUES(?,?,?,?)",
            (text, due_at, repeat, _now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def reminders(self, states: Sequence[str] = ("pending", "fired")) -> list[dict]:
        q = ",".join("?" * len(states))
        rows = self.conn.execute(
            f"SELECT * FROM reminders WHERE state IN ({q}) ORDER BY due_at, id", tuple(states))
        return [dict(r) for r in rows]

    def update_reminder(self, rid: int, **fields: str) -> bool:
        allowed = {"due_at", "state", "last_fired"}
        if not fields or not set(fields) <= allowed:
            raise ValueError("bad reminder fields")
        sets = ",".join(f"{k}=?" for k in fields)
        cur = self.conn.execute(f"UPDATE reminders SET {sets} WHERE id=?",  # noqa: S608
                                (*fields.values(), rid))
        self.conn.commit()
        return cur.rowcount > 0

    def delete_reminder(self, rid: int) -> bool:
        cur = self.conn.execute("DELETE FROM reminders WHERE id=?", (rid,))
        self.conn.commit()
        return cur.rowcount > 0

    # ---- sent mail and audit log ------------------------------------------------
    def add_sent(self, to_addr: str, subject: str, status: str, detail: str = "",
                 when: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO sent_mail(to_addr, subject, status, detail, sent_at) VALUES(?,?,?,?,?)",
            (to_addr, subject[:200], status, detail[:200], when or _now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def sent_since(self, since_iso: str) -> int:
        r = self.conn.execute(
            "SELECT COUNT(*) FROM sent_mail WHERE status='sent' AND sent_at>=?", (since_iso,))
        return int(r.fetchone()[0])

    def sent_mail(self, limit: int = 20) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM sent_mail ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def add_audit(self, kind: str, summary: str, outcome: str) -> None:
        self.conn.execute("INSERT INTO audit(at, kind, summary, outcome) VALUES(?,?,?,?)",
                          (_now(), kind, summary[:300], outcome))
        self.conn.commit()

    def audit(self, limit: int = 20) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # ---- entries ----------------------------------------------------------
    def add_entry(
        self,
        day: date | str,
        area: str,
        kind: str,
        value: float,
        unit: str = "",
        category: str = "",
        note: str = "",
        source: str = "manual",
        dedupe: str | None = None,
    ) -> int | None:
        """Insert one entry. Returns its id, or None if ``dedupe`` already exists."""
        cur = self.conn.execute(
            "INSERT INTO entries"
            "(day,area,kind,value,unit,category,note,source,dedupe,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(dedupe) DO NOTHING",
            (str(day), area, kind, value, unit, category, note, source, dedupe, _now()),
        )
        self.conn.commit()
        return cur.lastrowid if cur.rowcount else None

    def add_entries(self, rows: Iterable[dict]) -> tuple[int, int]:
        """Bulk insert in one transaction. Returns (inserted, skipped_duplicates)."""
        ins = skip = 0
        with self.conn:
            for r in rows:
                cur = self.conn.execute(
                    "INSERT INTO entries"
                    "(day,area,kind,value,unit,category,note,source,dedupe,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(dedupe) DO NOTHING",
                    (
                        str(r["day"]), r["area"], r["kind"], r["value"], r.get("unit", ""),
                        r.get("category", ""), r.get("note", ""), r.get("source", "import"),
                        r.get("dedupe"), _now(),
                    ),
                )
                if cur.rowcount:
                    ins += 1
                else:
                    skip += 1
        return ins, skip

    def entries(
        self,
        area: str | None = None,
        kind: str | None = None,
        category: str | None = None,
        since: date | str | None = None,
        until: date | str | None = None,
        limit: int | None = None,
        newest_first: bool = False,
    ) -> list[Entry]:
        where: list[str] = []
        args: list[object] = []
        for col, val in (("area", area), ("kind", kind), ("category", category)):
            if val:
                where.append(f"{col}=?")
                args.append(val)
        if since:
            where.append("day>=?")
            args.append(str(since))
        if until:
            where.append("day<=?")
            args.append(str(until))
        sql = "SELECT * FROM entries"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY day " + ("DESC" if newest_first else "ASC") + ", id ASC"
        if limit:
            sql += " LIMIT ?"
            args.append(int(limit))
        return [
            Entry(r["id"], r["day"], r["area"], r["kind"], r["value"], r["unit"],
                  r["category"], r["note"], r["source"])
            for r in self.conn.execute(sql, args)
        ]

    def delete_entry(self, entry_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM entries WHERE id=?", (entry_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def count_entries(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]

    # ---- goals ------------------------------------------------------------
    def add_goal(
        self, area: str, kind: str, target: float, unit: str, period: str,
        direction: str, category: str = "", title: str = "",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO goals(area,kind,category,target,unit,period,direction,title,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (area, kind, category, target, unit, period, direction, title, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def goals(self, area: str | None = None, active_only: bool = True) -> list[Goal]:
        sql = "SELECT * FROM goals WHERE 1=1"
        args: list[object] = []
        if area:
            sql += " AND area=?"
            args.append(area)
        if active_only:
            sql += " AND active=1"
        sql += " ORDER BY id"
        return [self._goal(r) for r in self.conn.execute(sql, args)]

    @staticmethod
    def _goal(r: sqlite3.Row) -> Goal:
        return Goal(r["id"], r["area"], r["kind"], r["category"], r["target"], r["unit"],
                    r["period"], r["direction"], r["title"], bool(r["active"]))

    def remove_goal(self, goal_id: int) -> bool:
        cur = self.conn.execute("UPDATE goals SET active=0 WHERE id=? AND active=1", (goal_id,))
        self.conn.commit()
        return cur.rowcount > 0


def rows_to_dicts(rows: Sequence[Entry]) -> list[dict]:
    return [e.__dict__.copy() for e in rows]
