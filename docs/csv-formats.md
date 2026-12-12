# CSV formats

Both importers read UTF-8 CSV with a header row. Header names are case-insensitive.
Dates may be `YYYY-MM-DD`, `DD/MM/YYYY` or `DD-MM-YYYY`. Unreadable rows are reported with
their line number and skipped; the rest of the file is still imported. Importing the same
file twice is a no-op (rows are de-duplicated by content; two identical rows *within* one
file count as two purchases).

## Expenses (`trine import expenses FILE`)

| column | required | notes |
|---|---|---|
| `date` (or `day`, `transaction date`, `txn date`, `posted`) | yes | |
| `amount` (or `value`) | yes | plain number; `1,250.50` and `(250)` accepted |
| `description` (or `narration`, `details`, `memo`, `payee`) | no | stored as the note, first 200 chars |
| `category` | no | default `uncategorised` |
| `type` | no | `spend`/`debit`/`dr`/`expense`/`withdrawal` or `income`/`credit`/`cr`/`deposit` |

Without a `type` column, positive amounts are **spend** and negative amounts are **income**.
For statements that write spending as negative numbers, pass `--negative-is-spend`.
Amounts are stored as plain numbers; trine does not track currency.

## Fitness export (`trine import fitness FILE`)

One row per day, plus any of these columns:

| column | stored as | unit |
|---|---|---|
| `sleep_hours` | health/sleep | h |
| `steps` | health/steps | |
| `workout_minutes` | health/workout | min |
| `weight_kg` | health/weight | kg |
| `resting_hr` | health/resting_hr | bpm |
| `mood` | health/mood | |

Empty cells are skipped. A row with no values at all is reported as unreadable. Rename
columns in a spreadsheet to match; there is no vendor-specific parsing in v1.

See `examples/sample_expenses.csv` and `examples/sample_fitness.csv` (synthetic data).
