"""Deterministic statistics and cross-area pattern notes.

Everything the agent says about numbers comes from here, not from the LLM.
All functions take an explicit ``today`` so results are reproducible in tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import mean

from .db import DB, Entry, Goal

# Kinds that are levels (averaged per logged day) rather than amounts (summed).
MEAN_KINDS = {"sleep", "weight", "mood", "hr", "resting_hr"}

LOW_SLEEP_H = 6.5
WORKOUT_MIN = 20.0
MIN_DAYS_PER_SIDE = 3
MIN_RELATIVE_DIFF = 0.20
GAP_DAYS = 3

AGGS = ("sum", "avg", "min", "max", "count", "latest")


def default_agg(kind: str) -> str:
    return "avg" if kind in MEAN_KINDS else "sum"


def aggregate(values: list[float], agg: str) -> float | None:
    if not values:
        return None if agg in ("avg", "min", "max", "latest") else 0.0
    if agg == "sum":
        return sum(values)
    if agg == "avg":
        return mean(values)
    if agg == "min":
        return min(values)
    if agg == "max":
        return max(values)
    if agg == "count":
        return float(len(values))
    if agg == "latest":
        return values[-1]
    raise ValueError(f"unknown aggregate {agg!r}")


def period_bounds(period: str, today: date) -> tuple[date, date]:
    if period == "day":
        return today, today
    if period == "week":  # ISO week: Monday to today
        return today - timedelta(days=today.weekday()), today
    if period == "month":
        return today.replace(day=1), today
    raise ValueError(f"unknown period {period!r}")


def daily_series(entries: list[Entry], kind_mean: bool | None = None) -> dict[date, float]:
    """Collapse entries to one number per day (sum, or mean for level-type kinds)."""
    by_day: dict[date, list[float]] = {}
    for e in entries:
        by_day.setdefault(date.fromisoformat(e.day), []).append(e.value)
    out: dict[date, float] = {}
    for d, vals in by_day.items():
        use_mean = kind_mean if kind_mean is not None else False
        out[d] = mean(vals) if use_mean else sum(vals)
    return out


@dataclass
class Summary:
    area: str
    kind: str | None
    since: str
    until: str
    agg: str
    value: float | None
    n_entries: int
    n_days: int
    unit: str

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def summarize(
    db: DB, area: str, kind: str | None, since: date, until: date,
    agg: str | None = None, category: str | None = None,
) -> Summary:
    rows = db.entries(area=area, kind=kind, category=category, since=since, until=until)
    chosen = agg or (default_agg(kind) if kind else "sum")
    if chosen == "avg" and kind in MEAN_KINDS:
        # average of per-day means, so a day logged twice does not count double
        series = daily_series(rows, kind_mean=True)
        value: float | None = aggregate(list(series.values()), "avg")
    else:
        ordered = sorted(rows, key=lambda e: (e.day, e.id))
        value = aggregate([e.value for e in ordered], chosen)
    unit = rows[0].unit if rows else ""
    return Summary(area, kind, str(since), str(until), chosen, _r(value), len(rows),
                   len({e.day for e in rows}), unit)


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


@dataclass
class GoalProgress:
    goal: Goal
    actual: float | None
    target: float
    since: str
    until: str
    on_track: bool | None  # None = nothing logged yet
    pct: float | None

    def line(self) -> str:
        g = self.goal
        label = g.title or f"{g.area}/{g.kind}" + (f"/{g.category}" if g.category else "")
        rel = "at least" if g.direction == "at_least" else "at most"
        unit = g.unit and " " + g.unit
        act = "no data" if self.actual is None else f"{_fmt_vs(self.actual, g.target)}{unit}"
        state = {True: "on track", False: "off track", None: "not started"}[self.on_track]
        return (f"#{g.id} {label}: {act} this {g.period} "
                f"(goal {rel} {_fmt(g.target)}{g.unit and ' ' + g.unit}) - {state}")


def goal_progress(db: DB, goal: Goal, today: date) -> GoalProgress:
    since, until = period_bounds(goal.period, today)
    s = summarize(db, goal.area, goal.kind, since, until, category=goal.category or None)
    actual = s.value if s.n_entries else None
    ok: bool | None
    pct: float | None = None
    if actual is None:
        ok = None
    elif goal.direction == "at_least":
        ok = actual >= goal.target
        pct = round(100 * actual / goal.target, 1) if goal.target else None
    else:
        ok = actual <= goal.target
        pct = round(100 * actual / goal.target, 1) if goal.target else None
    return GoalProgress(goal, actual, goal.target, str(since), str(until), ok, pct)


def _fmt(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x))


def _fmt_vs(actual: float, target: float) -> str:
    """Like _fmt, but never shows 6.96 as "7" next to a goal of 7 (it would read as on track)."""
    s = _fmt(actual)
    return f"{actual:.2f}" if s == _fmt(target) and actual != target else s


# ---- cross-area patterns ---------------------------------------------------


@dataclass
class Note:
    key: str
    text: str
    areas: tuple[str, ...]
    data: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"key": self.key, "text": self.text, "areas": list(self.areas), "data": self.data}


def _day_totals(db: DB, area: str, kind: str, since: date, until: date) -> dict[date, float]:
    rows = db.entries(area=area, kind=kind, since=since, until=until)
    return daily_series(rows, kind_mean=kind in MEAN_KINDS)


def _split_compare(
    key: str, areas: tuple[str, ...], split: dict[date, bool], target: dict[date, float],
    fill_zero: bool, label_true: str, label_false: str, metric: str, unit: str,
) -> Note | None:
    """Compare mean of ``target`` on days where split is True vs False."""
    a: list[float] = []
    b: list[float] = []
    # Days before the first logged value of the target are "not tracking yet", not zeros.
    first = min(target) if target else None
    for d, flag in split.items():
        if fill_zero and (first is None or d < first):
            continue
        if d in target:
            v = target[d]
        elif fill_zero:
            v = 0.0
        else:
            continue
        (a if flag else b).append(v)
    if len(a) < MIN_DAYS_PER_SIDE or len(b) < MIN_DAYS_PER_SIDE:
        return None
    ma, mb = mean(a), mean(b)
    base = max(abs(mb), 1e-9)
    rel = (ma - mb) / base
    if abs(rel) < MIN_RELATIVE_DIFF:
        return None
    direction = "lower" if ma < mb else "higher"
    text = (
        f"On {label_true} days, {metric} averaged {_fmt(ma)}{unit} vs {_fmt(mb)}{unit} on "
        f"{label_false} days ({abs(rel) * 100:.0f}% {direction}; {len(a)} vs {len(b)} days). "
        "This is an association in a small sample, not proof of cause."
    )
    return Note(key, text, areas, {
        "mean_when": round(ma, 2), "mean_otherwise": round(mb, 2), "days_when": len(a),
        "days_otherwise": len(b), "relative_diff": round(rel, 3),
    })


def patterns(db: DB, today: date, days: int = 28) -> list[Note]:
    since = today - timedelta(days=days - 1)
    notes: list[Note] = []

    sleep = _day_totals(db, "health", "sleep", since, today)
    low = {d: v < LOW_SLEEP_H for d, v in sleep.items()}
    skill_rows = db.entries(area="skill", since=since, until=today)
    skill_by_day = daily_series(skill_rows)  # all skills combined, minutes
    spend = _day_totals(db, "wealth", "spend", since, today)
    workout = _day_totals(db, "health", "workout", since, today)

    if skill_rows:
        n = _split_compare(
            "sleep_vs_skill", ("health", "skill"), low, skill_by_day, True,
            f"low-sleep (<{_fmt(LOW_SLEEP_H)}h)", "better-sleep", "skill practice", " min",
        )
        if n:
            notes.append(n)
    if spend:
        n = _split_compare(
            "sleep_vs_spend", ("health", "wealth"), low, spend, True,
            f"low-sleep (<{_fmt(LOW_SLEEP_H)}h)", "better-sleep", "spending", "",
        )
        if n:
            notes.append(n)
    if workout and skill_rows:
        days_all = {d: True for d in workout if workout[d] >= WORKOUT_MIN}
        for d in sleep:
            days_all.setdefault(d, False)
        for d in skill_by_day:
            days_all.setdefault(d, False)
        n = _split_compare(
            "workout_vs_skill", ("health", "skill"), days_all, skill_by_day, True,
            f"workout (>={_fmt(WORKOUT_MIN)} min)", "no-workout", "skill practice", " min",
        )
        if n:
            notes.append(n)

    notes.extend(_week_over_week(db, today))
    notes.extend(_gaps(db, today))
    return notes


def _week_over_week(db: DB, today: date) -> list[Note]:
    out: list[Note] = []
    this_s = today - timedelta(days=6)
    last_s, last_e = today - timedelta(days=13), today - timedelta(days=7)
    for area, kind, label in (
        ("health", "sleep", "average sleep"),
        ("wealth", "spend", "total spending"),
    ):
        a = summarize(db, area, kind, this_s, today)
        b = summarize(db, area, kind, last_s, last_e)
        if a.value is None or b.value is None or not b.value or a.n_days < 3 or b.n_days < 3:
            continue
        rel = (a.value - b.value) / abs(b.value)
        if abs(rel) >= 0.10:
            unit = " h" if kind == "sleep" else ""
            out.append(Note(
                f"wow_{kind}", f"Last 7 days {label} was {_fmt(a.value)}{unit}, "
                f"{'up' if rel > 0 else 'down'} {abs(rel) * 100:.0f}% from {_fmt(b.value)}{unit} "
                "the week before.", (area,), {"this": a.value, "previous": b.value},
            ))
    s_a = db.entries(area="skill", since=this_s, until=today)
    s_b = db.entries(area="skill", since=last_s, until=last_e)
    ta, tb = sum(e.value for e in s_a), sum(e.value for e in s_b)
    if tb and abs(ta - tb) / tb >= 0.10:
        out.append(Note(
            "wow_skill", f"Skill practice was {_fmt(ta)} min in the last 7 days vs {_fmt(tb)} "
            f"the week before ({(ta - tb) / tb * 100:+.0f}%).", ("skill",),
            {"this": ta, "previous": tb},
        ))
    return out


def _gaps(db: DB, today: date) -> list[Note]:
    out: list[Note] = []
    for area in ("health", "wealth", "skill"):
        rows = db.entries(area=area, limit=1, newest_first=True)
        if not rows:
            continue
        gap = (today - date.fromisoformat(rows[0].day)).days
        if gap >= GAP_DAYS:
            out.append(Note(f"gap_{area}", f"Nothing logged for {area} in {gap} days "
                            f"(last entry {rows[0].day}).", (area,), {"days": gap}))
    return out


def digest(db: DB, today: date, days: int = 7) -> str:
    """Plain-text, fully deterministic summary: goals, week stats, pattern notes."""
    lines: list[str] = [f"Date: {today.isoformat()}", ""]
    goals = db.goals()
    lines.append("Goals:")
    if goals:
        lines += ["  " + goal_progress(db, g, today).line() for g in goals]
    else:
        lines.append("  (none set)")
    since = today - timedelta(days=days - 1)
    lines += ["", f"Last {days} days:"]
    any_data = False
    for area in ("health", "wealth", "skill"):
        rows = db.entries(area=area, since=since, until=today)
        kinds = sorted({(e.kind, e.category) if area == "wealth" else (e.kind, "") for e in rows})
        for kind, cat in kinds:
            s = summarize(db, area, kind, since, today, category=cat or None)
            any_data = True
            name = f"{area}/{kind}" + (f"/{cat}" if cat else "")
            unit = f" {s.unit}" if s.unit else ""
            lines.append(f"  {name}: {s.agg} {_fmt(s.value or 0)}{unit} "
                         f"({s.n_entries} entries on {s.n_days} days)")
    if not any_data:
        lines.append("  (no entries)")
    notes = patterns(db, today)
    lines += ["", "Pattern notes:"]
    lines += [f"  - {n.text}" for n in notes] or ["  (none yet; needs more logged days)"]
    return "\n".join(lines)
