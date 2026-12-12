import pytest

from trine.csvio import import_expenses, import_fitness
from trine.parsing import ParseError


def test_expenses_basic(db, tmp_path):
    f = tmp_path / "s.csv"
    f.write_text(
        "Date,Narration,Amount,Category\n"
        "2026-12-01,Cafe,120,Food\n"
        "2026-12-01,Cafe,120,Food\n"          # genuine second purchase, kept
        "02/12/2026,Salary,50000,\n"          # positive = spend unless type says otherwise
        "bad-date,X,1,Food\n"
        "2026-12-03,Taxi,abc,Travel\n"
    )
    res = import_expenses(db, f)
    assert res.inserted == 3 and len(res.errors) == 2
    rows = db.entries(area="wealth")
    assert rows[0].category == "food" and rows[0].note == "Cafe"
    assert {r.kind for r in rows} == {"spend"}


def test_expenses_reimport_is_noop(db, tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("date,amount,description\n2026-12-01,10,a\n2026-12-01,10,a\n")
    assert import_expenses(db, f).inserted == 2
    again = import_expenses(db, f)
    assert again.inserted == 0 and again.duplicates == 2


def test_expenses_type_and_negative(db, tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("date,amount,type\n2026-12-01,100,credit\n2026-12-01,50,debit\n")
    import_expenses(db, f)
    assert {(r.kind, r.value) for r in db.entries()} == {("income", 100), ("spend", 50)}
    g = tmp_path / "n.csv"
    g.write_text("date,amount\n2026-12-02,-75\n2026-12-02,20\n")
    import_expenses(db, g, negative_is_spend=True)
    got = {(r.kind, r.value) for r in db.entries(since="2026-12-02")}
    assert got == {("spend", 75), ("income", 20)}


def test_expenses_missing_columns(db, tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("foo,bar\n1,2\n")
    with pytest.raises(ParseError):
        import_expenses(db, f)


def test_fitness(db, tmp_path):
    f = tmp_path / "fit.csv"
    f.write_text(
        "date,sleep_hours,steps,workout_minutes\n"
        "2026-12-01,7.2,8000,30\n2026-12-02,6,,\n2026-12-03,,,\n"
    )
    res = import_fitness(db, f)
    assert res.inserted == 4 and len(res.errors) == 1
    sleep = db.entries(kind="sleep")
    assert [s.value for s in sleep] == [7.2, 6.0] and sleep[0].unit == "h"
    assert import_fitness(db, f).inserted == 0


def test_fitness_needs_known_columns(db, tmp_path):
    f = tmp_path / "x.csv"
    f.write_text("date,mystery\n2026-12-01,1\n")
    with pytest.raises(ParseError):
        import_fitness(db, f)
