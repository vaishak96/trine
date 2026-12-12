from datetime import date, timedelta

from conftest import TODAY
from trine import stats


def test_period_bounds():
    d = date(2026, 12, 12)  # a Saturday
    assert stats.period_bounds("week", d) == (date(2026, 12, 7), d)
    assert stats.period_bounds("month", d)[0] == date(2026, 12, 1)
    assert stats.period_bounds("day", d) == (d, d)


def test_summarize_sum_and_mean(db):
    db.add_entry(TODAY, "health", "sleep", 6, "h")
    db.add_entry(TODAY, "health", "sleep", 8, "h")  # same day: mean 7, counted once
    db.add_entry(TODAY - timedelta(days=1), "health", "sleep", 5, "h")
    s = stats.summarize(db, "health", "sleep", TODAY - timedelta(days=6), TODAY)
    assert s.agg == "avg" and s.value == 6.0 and s.n_days == 2 and s.n_entries == 3
    db.add_entry(TODAY, "wealth", "spend", 100, "", "food")
    db.add_entry(TODAY, "wealth", "spend", 50, "", "travel")
    t = stats.summarize(db, "wealth", "spend", TODAY, TODAY)
    assert t.value == 150
    assert stats.summarize(db, "wealth", "spend", TODAY, TODAY, category="food").value == 100


def test_summarize_empty(db):
    s = stats.summarize(db, "health", "sleep", TODAY, TODAY)
    assert s.value is None and s.n_entries == 0
    assert stats.summarize(db, "wealth", "spend", TODAY, TODAY).value == 0.0


def test_goal_progress(db):
    g1 = db.add_goal("skill", "python", 300, "min", "week", "at_least")
    g2 = db.add_goal("wealth", "spend", 1000, "", "week", "at_most")
    goals = {g.id: g for g in db.goals()}
    assert stats.goal_progress(db, goals[g1], TODAY).on_track is None
    db.add_entry(TODAY, "skill", "python", 120, "min")
    p = stats.goal_progress(db, goals[g1], TODAY)
    assert p.on_track is False and p.actual == 120 and p.pct == 40.0
    db.add_entry(TODAY, "wealth", "spend", 1200)
    assert stats.goal_progress(db, goals[g2], TODAY).on_track is False
    assert "off track" in stats.goal_progress(db, goals[g2], TODAY).line()


def test_sleep_vs_skill_pattern(seeded):
    notes = {n.key: n for n in stats.patterns(seeded, TODAY)}
    n = notes["sleep_vs_skill"]
    assert n.data["mean_when"] == 15 and n.data["mean_otherwise"] == 50
    assert n.data["days_when"] == 14 and "not proof of cause" in n.text
    s = notes["sleep_vs_spend"]
    assert s.data["mean_when"] == 900 and s.data["mean_otherwise"] == 400


def test_no_pattern_when_sample_small(db):
    for i in range(2):
        d = TODAY - timedelta(days=i)
        db.add_entry(d, "health", "sleep", 5, "h")
        db.add_entry(d, "skill", "python", 10, "min")
    assert not [n for n in stats.patterns(db, TODAY) if n.key.startswith("sleep_vs")]


def test_no_pattern_when_difference_tiny(db):
    for i in range(20):
        d = TODAY - timedelta(days=i)
        db.add_entry(d, "health", "sleep", 5.5 if i % 2 else 7.5, "h")
        db.add_entry(d, "skill", "python", 30, "min")
    assert not [n for n in stats.patterns(db, TODAY) if n.key == "sleep_vs_skill"]


def test_gap_note(db):
    db.add_entry(TODAY - timedelta(days=5), "skill", "python", 30, "min")
    assert any(n.key == "gap_skill" for n in stats.patterns(db, TODAY))


def test_week_over_week(db):
    for i in range(7):
        db.add_entry(TODAY - timedelta(days=i), "wealth", "spend", 200)
        db.add_entry(TODAY - timedelta(days=7 + i), "wealth", "spend", 100)
    n = {x.key: x for x in stats.patterns(db, TODAY)}["wow_spend"]
    assert n.data == {"this": 1400, "previous": 700}


def test_digest_deterministic_and_complete(seeded):
    seeded.add_goal("skill", "python", 300, "min", "week", "at_least")
    a, b = stats.digest(seeded, TODAY), stats.digest(seeded, TODAY)
    assert a == b
    assert "Goals:" in a and "skill/python" in a and "Pattern notes:" in a


def test_digest_empty(db):
    out = stats.digest(db, TODAY)
    assert "(none set)" in out and "(no entries)" in out


def test_days_before_tracking_started_are_not_zeros(db):
    # sleep logged for 20 days, but skill practice only for the last 8 days at a constant 30
    for i in range(20):
        db.add_entry(TODAY - timedelta(days=i), "health", "sleep", 5 if i % 2 else 7.5, "h")
    for i in range(8):
        db.add_entry(TODAY - timedelta(days=i), "skill", "python", 30, "min")
    assert not [n for n in stats.patterns(db, TODAY) if n.key == "sleep_vs_skill"]


def test_goal_line_does_not_round_a_miss_up_to_the_target():
    from trine.stats import _fmt_vs

    assert _fmt_vs(6.96, 7) == "6.96"
    assert _fmt_vs(7, 7) == "7"
    assert _fmt_vs(6.5, 7) == "6.5"
