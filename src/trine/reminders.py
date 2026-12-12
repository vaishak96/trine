"""Reminders: parse times, deliver due ones, repeat daily or weekly.

Delivery is a desktop notification (``osascript`` on macOS, ``notify-send`` on Linux when
present) plus the list in the dashboard. Nothing is sent to any server. The same
``run_due`` is used by the dashboard's scheduler thread and by ``trine remind run``.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta

from .db import DB
from .parsing import ParseError

FMT = "%Y-%m-%d %H:%M"
REPEATS = {"": None, "none": None, "daily": timedelta(days=1), "weekly": timedelta(weeks=1)}
Notifier = Callable[[str], bool]


def parse_at(raw: str, now: datetime) -> datetime:
    """'2026-12-13 18:00' or '2026-12-13T18:00' (local time). Must not be in the past."""
    s = (raw or "").strip().replace("T", " ")
    for fmt in (FMT, "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt).replace(second=0)
            break
        except ValueError:
            continue
    else:
        raise ParseError(f"cannot read time {raw!r} (use YYYY-MM-DD HH:MM, local time)")
    if dt < now - timedelta(minutes=1):
        raise ParseError(f"{dt.strftime(FMT)} is in the past")
    return dt


def clean_repeat(raw: str | None) -> str:
    r = (raw or "").strip().lower()
    if r not in REPEATS:
        raise ParseError("repeat must be none, daily or weekly")
    return "" if r == "none" else r


def preview_reminder(text: str, at: str, repeat: str | None, now: datetime) -> dict:
    text = " ".join(str(text).split())
    if not text or len(text) > 200:
        raise ParseError("reminder text must be 1-200 characters")
    return {"text": text, "at": parse_at(at, now).strftime(FMT), "repeat": clean_repeat(repeat)}


def describe_reminder(p: dict) -> str:
    rep = f", repeats {p['repeat']}" if p["repeat"] else ""
    return f"Remind you: \"{p['text']}\" at {p['at']}{rep}"


def notify(text: str) -> bool:
    """Best-effort desktop notification. Text is passed as an argument, never as script."""
    try:
        if sys.platform == "darwin" and shutil.which("osascript"):
            script = ["-e", "on run argv", "-e",
                      'display notification (item 1 of argv) with title "trine"', "-e", "end run"]
            return subprocess.run(["osascript", *script, text], timeout=10,
                                  capture_output=True).returncode == 0
        if shutil.which("notify-send"):
            return subprocess.run(["notify-send", "trine", text], timeout=10,
                                  capture_output=True).returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def run_due(db: DB, now: datetime, notifier: Notifier = notify) -> list[dict]:
    """Deliver every pending reminder that is due. Returns the ones delivered."""
    fired = []
    for r in db.reminders(("pending",)):
        due = datetime.strptime(r["due_at"], FMT)
        if due > now:
            continue
        notifier(r["text"])
        step = REPEATS[r["repeat"]]
        if step:
            while due <= now:
                due += step
            db.update_reminder(r["id"], due_at=due.strftime(FMT), last_fired=now.strftime(FMT))
        else:
            db.update_reminder(r["id"], state="fired", last_fired=now.strftime(FMT))
        fired.append(r)
    return fired


def snooze(db: DB, rid: int, minutes: int, now: datetime) -> bool:
    minutes = max(1, min(int(minutes), 7 * 24 * 60))
    return db.update_reminder(rid, due_at=(now + timedelta(minutes=minutes)).strftime(FMT),
                              state="pending")
