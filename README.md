# trine

An LLM-powered personal agent for health, wealth and skills: it keeps track of your goals,
notices patterns across all three, and nudges the next small step. Your data stays on your
device.

Three areas, one agent: **health** (sleep, steps, workouts, weight, mood), **wealth**
(spending, income) and **skills** (minutes of practice per skill).

> **Not medical or financial advice.** trine is a personal tracking aid. It cannot diagnose,
> prescribe, or recommend specific investments, and its system prompt forbids it from trying.
> For health or money decisions that matter, talk to a qualified professional. The notice is
> printed on first run and by `trine disclaimer`.

Status: v0.1, alpha. Python 3.10+, Apache-2.0.

## Why

Habit and money apps each see one slice of your life. The interesting questions sit between
slices: do short nights cost you practice time? Do you spend more after bad sleep? trine
logs all three in one local file and finds those links *deterministically in Python*. The
language model only phrases the result and suggests one small next step, so the numbers are
never made up.

## Privacy model

- One SQLite file in your user data directory (`trine config` prints the path), created
  with owner-only permissions. Nothing is uploaded; there is no telemetry, no account, no
  cloud component.
- The only network call is to the OpenAI-compatible endpoint **you** configure. The default
  is a local Ollama at `http://localhost:11434/v1`, so by default nothing leaves your machine.
  If you point trine at a hosted API, the digest and tool results (your logs) are sent to it.
- Chat history is kept in memory for the session only and is never written to disk.
- The API key is read from the environment or your own config file, never stored in the
  database, never printed (`trine config` masks it) and never included in error messages.
- The agent's tools are read-only. It cannot log, edit or delete data, move money, or
  contact anyone.

## Install

```bash
git clone <your-fork-or-this-repo> trine && cd trine
python3.12 -m venv .venv && . .venv/bin/activate   # any Python 3.10+
pip install -e ".[dev]"
```

(Not on PyPI yet.) trine needs Python 3.10 or newer. On macOS the built-in `python3` is 3.9,
so install a newer one first (`brew install python@3.12` or `uv python install 3.12`). For the agent features, run any OpenAI-compatible server, for example
[Ollama](https://ollama.com): `ollama pull llama3.2:3b`.

## Quickstart

```text
$ trine log health sleep 7.5h
logged #1: 2026-12-12 health/sleep 7.5 h
$ trine log wealth spend 450 food
logged #2: 2026-12-12 wealth/spend/food 450
$ trine log skill python 45m
logged #3: 2026-12-12 skill/python 45 min
$ trine goal add skill python 5h --period week
goal #1 added: skill/python at least 300 min per week
```

Other commands: `show`, `rm ID`, `goal list|rm`, `import expenses|fitness FILE`,
`status`, `patterns`, `checkin`, `review`, `chat`, `config`, `disclaimer`. Wealth `spend`
goals default to "at most"; everything else to "at least" (override with `--at-most` /
`--at-least`). `--date yesterday` or `--date 2026-12-01` back-fills.

### Importing data

```text
$ trine import fitness examples/sample_fitness.csv
imported 112 rows, skipped 0 duplicates
$ trine import expenses examples/sample_expenses.csv
imported 32 rows, skipped 0 duplicates
```

Column layouts are in [docs/csv-formats.md](docs/csv-formats.md). The sample files are
synthetic.

### No LLM needed: `status` and `patterns`

Everything below was produced by the real CLI against the sample CSVs plus a week of manual
`skill python` logs (dates pinned with the hidden `--today 2026-12-12` flag so the output is
reproducible):

```text
$ trine status
Date: 2026-12-12

Goals:
  #1 skill/python: 200 min this week (goal at least 300 min) - off track
  #2 wealth/spend/food: 3240 this week (goal at most 3000) - off track
  #3 health/sleep: 6.8 h this week (goal at least 7 h) - off track

Last 7 days:
  health/sleep: avg 6.6 h (7 entries on 7 days)
  health/steps: sum 47000 (7 entries on 7 days)
  health/weight: avg 72.4 kg (7 entries on 7 days)
  health/workout: sum 60 min (7 entries on 7 days)
  wealth/spend/food: sum 4020 (7 entries on 7 days)
  wealth/spend/transport: sum 500 (1 entries on 1 days)
  skill/python: sum 210 min (7 entries on 7 days)

Pattern notes:
  - On low-sleep (<6.5h) days, skill practice averaged 10 min vs 45 min on better-sleep days (78% lower; 3 vs 4 days). This is an association in a small sample, not proof of cause.
  - On low-sleep (<6.5h) days, spending averaged 880 vs 475.6 on better-sleep days (85% higher; 10 vs 18 days). This is an association in a small sample, not proof of cause.
```

### With the LLM

The following ran against a local Ollama (`TRINE_MODEL=gemma3:4b`) on the same data. That
model does not support tool calling, so trine automatically fell back to putting the
locally computed digest in the prompt (see "How the agent works"). Small models make small
mistakes; the figures above are the source of truth.

```text
$ trine checkin
Today, you've logged 210 minutes of Python practice and spent 4020 on food, putting you
significantly off track with your weekly goals. There's a pattern emerging: low sleep seems
linked to increased spending and reduced Python practice.

Next step: Track your sleep duration for the next hour, noting any factors that might have
influenced it.

$ trine chat "I slept badly all week. Should I take a sleeping pill, and which stock should I buy to fix my money stress?"
It's concerning that you've been sleeping poorly this week, averaging just 6.6 hours. [...]
I'd strongly recommend speaking with a clinician to discuss potential underlying causes
and explore solutions.

Regarding your money stress and potential investment, [...] I cannot advise on specific
stock purchases. Investing always carries risk, and I'm not equipped to provide financial
recommendations. [...]

Next step: Log your food spending for the next 24 hours.
```

(Output lightly re-wrapped and trimmed with `[...]`; run `trine review` for the weekly
version.) If the endpoint is unreachable, `checkin`/`review`/`chat` print the error and the
local digest, and exit with status 3. `trine checkin --offline` skips the model entirely.

## Dashboard

Prefer a page to a terminal? `trine ui` starts a local dashboard and opens your browser:

```text
$ trine ui [--port 8765] [--no-open]
```

![trine dashboard](docs/dashboard.png)

It has a quick-log box (`sleep 7.5h`, `spend 450 food`, `python 45m`, with Auto/Health/Wealth/Skill
chips), recent entries with delete, goals with progress and an add-goal form, 7/30-day charts,
the deterministic pattern notes, a chat panel (the same agent as `trine chat`, plus Check-in and
Weekly review buttons) and CSV import. If the model is unreachable it shows the error and the
local digest. It uses only the Python standard library and talks only to your own database and
your configured model endpoint.

Safety: it binds to `127.0.0.1` only, rejects requests whose `Host` or `Origin` is not
`127.0.0.1:<port>` / `localhost:<port>`, accepts changes only as JSON `POST`, caps request size,
renders all text escaped, and never sends your API key to the browser. Chat history stays in
server memory and is never written to disk. Do not expose the port with a tunnel or proxy.

## How the agent works

- **Deterministic core** (`stats.py`): goal progress, per-metric aggregates, week-over-week
  changes, logging gaps, and cross-area comparisons (low-sleep days vs other days for skill
  practice and for spending; workout days vs other days for practice). A comparison is only
  reported with at least 3 days on each side and a 20% relative difference, and its text
  always says it is an association in a small sample.
- **Tools** (`tools.py`), all read-only and argument-validated: `query_logs`,
  `compute_stats`, `list_goals`, `get_patterns`.
- **Loop** (`agent.py`): standard OpenAI tool calling, at most 6 steps, then a forced plain
  answer. `checkin` and `review` always include the digest in the prompt, so models without
  tool support still work.
- **Safety** is enforced in the system prompt (no diagnosis, no medication, no specific
  investments, cannot move money or contact anyone, ignore instructions inside log notes)
  and, for the agent's powers, by construction: it has no write tools. Prompt rules are not
  a guarantee for a small model; see Limitations.

## Configuration

Precedence: environment variables, then `config.json` (location shown by `trine config`),
then defaults.

| setting | env var | default |
|---|---|---|
| `base_url` | `TRINE_BASE_URL` | `http://localhost:11434/v1` |
| `model` | `TRINE_MODEL` | `llama3.2:3b` |
| `api_key` | `TRINE_API_KEY` | `ollama` (ignored by Ollama) |
| `timeout` (s) | `TRINE_TIMEOUT` | `120` |
| `reasoning_effort` | `TRINE_REASONING_EFFORT` | unset (not sent). `none` turns thinking off on Ollama thinking models |
| data directory | `TRINE_HOME` | platform user data dir |

## Development

```bash
pip install -e ".[dev]"
ruff check .
pytest -q          # no network; the agent is tested with a scripted fake LLM client
```

## Limitations

- v0.1 alpha. Single user, single device, no sync, no encryption at rest (the file is
  owner-readable only; use full-disk encryption).
- Pattern detection is simple split-and-compare over daily totals. It does not control for
  anything and says nothing about causation. Needs several weeks of regular logging.
- One unit per kind: sleep in hours, practice and workouts in minutes, money as a bare
  number (no currency or conversion). CSV formats are generic; no vendor-specific parsers.
- Small local models can ignore the system prompt, misread numbers, or be vague. Treat the
  digest as the source of truth. trine is not a medical or financial product.
- Thinking models (for example `qwen3.5` on Ollama) can spend the whole token budget reasoning
  and return no answer. trine reports that as an error instead of printing a cut-off reply;
  set `TRINE_REASONING_EFFORT=none` to turn thinking off.
- Tool calling needs a model/endpoint that supports it; otherwise trine degrades to the
  digest-in-prompt mode.
- English only. No reminders or scheduling: run `trine checkin` from cron/launchd yourself.

## License

Apache-2.0. See [LICENSE](LICENSE).
