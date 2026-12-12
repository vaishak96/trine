"""CSV import. Two generic layouts, documented in docs/csv-formats.md.

Expenses (bank-statement-like), header names are case-insensitive:
    date, amount, [description|narration|details], [category], [type]
    ``type`` may be spend/debit or income/credit. Without it, positive amounts are
    spend (override with negative_is_spend=True for statements that use -450).
Fitness export, one row per day:
    date, and any of: sleep_hours, steps, workout_minutes, weight_kg, resting_hr, mood

Rows that cannot be read are reported, never silently dropped. Re-importing the same
file is a no-op (rows are de-duplicated by content hash).
"""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .db import DB, dedupe_key
from .parsing import ParseError, parse_date, parse_number

DESC_COLS = ("description", "narration", "details", "memo", "payee")
DATE_COLS = ("date", "day", "transaction date", "txn date", "posted")
AMOUNT_COLS = ("amount", "value")
FITNESS_COLS = {
    "sleep_hours": ("sleep", "h"),
    "steps": ("steps", ""),
    "workout_minutes": ("workout", "min"),
    "weight_kg": ("weight", "kg"),
    "resting_hr": ("resting_hr", "bpm"),
    "mood": ("mood", ""),
}
SPEND_WORDS = {"spend", "debit", "dr", "expense", "withdrawal"}
INCOME_WORDS = {"income", "credit", "cr", "deposit"}


@dataclass
class ImportResult:
    inserted: int = 0
    duplicates: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        s = f"imported {self.inserted} rows, skipped {self.duplicates} duplicates"
        return s + (f", {len(self.errors)} unreadable" if self.errors else "")


def _first(row: dict[str, str], names: tuple[str, ...]) -> str | None:
    for n in names:
        if n in row and row[n].strip() != "":
            return row[n].strip()
    return None


def _read(path: Path):
    f = path.open(newline="", encoding="utf-8-sig")
    reader = csv.DictReader(f)
    if reader.fieldnames is None:
        f.close()
        raise ParseError(f"{path} is empty")
    reader.fieldnames = [(h or "").strip().lower() for h in reader.fieldnames]
    return f, reader


def import_expenses(db: DB, path: Path, negative_is_spend: bool = False,
                    default_category: str = "uncategorised") -> ImportResult:
    res = ImportResult()
    f, reader = _read(path)
    with f:
        if not any(c in reader.fieldnames for c in DATE_COLS) or not any(
            c in reader.fieldnames for c in AMOUNT_COLS
        ):
            raise ParseError("expenses CSV needs a date column and an amount column")
        rows = []
        seen: Counter = Counter()
        for i, row in enumerate(reader, start=2):
            try:
                day = parse_date(_first(row, DATE_COLS))
                raw = _first(row, AMOUNT_COLS)
                if raw is None:
                    raise ParseError("missing amount")
                amount = parse_number(raw.replace("(", "-").replace(")", ""))
                kind_word = (_first(row, ("type",)) or "").lower()
                if kind_word in INCOME_WORDS:
                    kind = "income"
                elif kind_word in SPEND_WORDS:
                    kind = "spend"
                elif negative_is_spend:
                    kind = "spend" if amount < 0 else "income"
                else:
                    kind = "spend" if amount >= 0 else "income"
                desc = (_first(row, DESC_COLS) or "")[:200]
                cat = (_first(row, ("category",)) or default_category).lower()[:40]
                base = ("exp", day, kind, abs(amount), desc, cat)
                seen[base] += 1  # identical rows in one file are distinct purchases
                rows.append({
                    "day": day, "area": "wealth", "kind": kind, "value": abs(amount),
                    "category": cat, "note": desc, "source": f"csv:{path.name}",
                    "dedupe": dedupe_key(*base, seen[base]),
                })
            except ParseError as e:
                res.errors.append(f"line {i}: {e}")
    res.inserted, res.duplicates = db.add_entries(rows)
    return res


def import_fitness(db: DB, path: Path) -> ImportResult:
    res = ImportResult()
    f, reader = _read(path)
    with f:
        if not any(c in reader.fieldnames for c in DATE_COLS):
            raise ParseError("fitness CSV needs a date column")
        if not any(c in reader.fieldnames for c in FITNESS_COLS):
            raise ParseError("fitness CSV has none of: " + ", ".join(FITNESS_COLS))
        rows = []
        for i, row in enumerate(reader, start=2):
            try:
                day = parse_date(_first(row, DATE_COLS))
                found = False
                for col, (kind, unit) in FITNESS_COLS.items():
                    raw = _first(row, (col,))
                    if raw is None:
                        continue
                    found = True
                    rows.append({
                        "day": day, "area": "health", "kind": kind, "value": parse_number(raw),
                        "unit": unit, "source": f"csv:{path.name}",
                        "dedupe": dedupe_key("fit", day, kind, parse_number(raw)),
                    })
                if not found:
                    raise ParseError("no metric values on this row")
            except ParseError as e:
                res.errors.append(f"line {i}: {e}")
    res.inserted, res.duplicates = db.add_entries(rows)
    return res
