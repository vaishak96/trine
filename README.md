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

Status: v0.2, alpha. Python 3.10+, Apache-2.0.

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
- The only network calls are to the model provider **you** pick, to MCP servers **you**
  configure, and to the SMTP server **you** configure (only when you press Send). The default
  is a local Ollama at `http://localhost:11434/v1`, so by default nothing leaves your machine.
  If you pick a hosted provider, the digest, tool results and any notes the model recalls
  (your logs and memory) are sent to it; the UI says "leaves this device" next to it.
- Chat history is kept in memory for the session only and is never written to disk.
- API keys are read from the environment or your own config file, never stored in the
  database, never printed (`trine config` masks them), never sent to the browser and never
  included in error messages. The SMTP password is read from an environment variable or the
  macOS Keychain only.
- The agent reads your data freely but **cannot write, set, send or run anything outside the
  database without your confirmation**, shown in the UI (or a y/N prompt in the CLI) with the
  exact values. Every decision goes in an audit log you can see (`trine audit`, Activity panel).
  It cannot edit or delete data and cannot move money.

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

## Dashboard: chat first

`trine ui` starts a local, black-and-white page and opens your browser:

```text
$ trine ui [--port 8765] [--no-open]
```

![trine dashboard](docs/dashboard.png)

Chat is the main surface. Type what you did ("I slept 6 hours last night") and the agent
proposes a `log_entry`; a confirmation card shows the parsed entry and nothing is written
until you press **Log**. The same gate covers notes (`remember`), reminders (`remind`), email
drafts (**Send** is yours to press) and every MCP tool call, which shows the exact arguments.
A plain quick-log box (`sleep 7.5h`, `spend 450 food`) stays above the chat. The side panel
(a second tab on a phone) holds today's local nudge, reminders, goals, 30-day trends, pattern
notes, saved memory (with delete), the activity log, MCP server status and recent entries; CSV
import is there too. A model picker in the header switches provider and model for the session.
If the model is unreachable it shows the error and the local digest.

Safety: it binds to `127.0.0.1` only, rejects requests whose `Host` or `Origin` is not
`127.0.0.1:<port>` / `localhost:<port>`, accepts changes only as JSON `POST`, caps request size,
renders all text via `textContent`, loads nothing from other hosts (CSP), and never sends your
keys to the browser. Chat history stays in server memory and is never written to disk. An
unanswered confirmation counts as "no" after 5 minutes. Do not expose the port with a tunnel
or proxy.

## Providers (local or hosted)

Built-in names: `ollama`, `lmstudio`, `llamacpp`, `vllm` (all local), `openai`, `openrouter`,
`groq` (key from `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`) and `anthropic`
(native Messages API, `ANTHROPIC_API_KEY`, standard library only). Hosted ones appear in the
picker once their key variable is set. `trine providers` lists them; `trine chat --provider
anthropic --model <id>` picks one; for Ollama the picker lists your installed models from
`/api/tags`. Define your own in `config.json`:

```json
{
  "provider": "ollama",
  "providers": {
    "ollama": {"model": "qwen3.5:4b", "reasoning_effort": "none"},
    "work": {"type": "openai", "base_url": "https://llm.example.com/v1",
             "api_key_env": "WORK_LLM_KEY", "model": "some-model"}
  }
}
```

With no `provider` set, the old `base_url` / `model` / `api_key` and `TRINE_*` variables keep
working.

## MCP servers

trine can connect to MCP servers (stdio) using the same `mcpServers` block as Claude Desktop
and LM Studio, so existing entries paste in:

```json
{
  "mcpServers": {
    "files": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me/notes"],
      "tools": ["read_text_file", "list_directory"],
      "timeout": 60
    }
  },
  "mcpAllow": ["files__read_text_file"]
}
```

`trine mcp list` starts each server, prints its tools and which skip the prompt. Tools reach
the model as `<server>__<tool>`. `tools` (optional) exposes only the ones you name; small
local models cope badly with sixteen tools. Servers start only when a chat needs them, never
for `log`, `status` or just opening the page, and are killed on exit (close stdin, SIGTERM,
SIGKILL). The client is about 300 lines of standard library; it supports stdio and tools
only (no HTTP servers, resources, prompts or sampling yet).

## Security

- **MCP tools are untrusted.** Each call needs your approval, showing the server, the tool and
  the exact JSON arguments, unless you list that tool in `mcpAllow` (or `"server__*"`). There
  is no way to allowlist from the UI, and `log_entry`, `remember`, `remind` and email can never
  be allowlisted. With no approver (for example `trine chat` without a terminal) the answer is no.
- **Tool output is data.** Results are labelled `untrusted`, capped at 8,000 characters, and the
  system prompt tells the model never to follow instructions found in them. This lowers the
  risk of prompt injection; it does not remove it, so keep servers few and scoped.
- MCP servers run as you. Scope them (one directory, read-only tools) and install only ones you
  trust. They get a minimal environment (`PATH`, `HOME`, ...) plus the `env` you set, not
  trine's keys. Calls time out (default 60 s).
- **Email is draft-only.** You read the full draft (to, subject, body) and press Send. The
  address must be one you typed in the chat or listed in `emailContacts`; one recipient, no
  header injection, 5 per hour and 20 per day by default, every attempt logged in the local DB.
  Configure SMTP in `config.json` (`"smtp": {"host", "port", "user", "from", "security"}`).
  The password is **not** allowed in that file: use the `TRINE_SMTP_PASSWORD` environment
  variable (or `password_env`) or the macOS Keychain (`"keychain_service"`, read with
  `security find-generic-password`). Gmail needs an app password. You can instead connect an
  email MCP server; it goes through the same approval gate.
- Reminders and memory are stored only in the local SQLite file. Hosted models see whatever
  notes they recall in a chat.

## Memory, reminders and email

- **Memory**: "remember my doctor is Dr. Rao, Tue 5pm" proposes a note; you confirm; it is
  saved locally. The agent finds notes with `recall` (notes are not pasted into every prompt).
  The panel lists all of them with a delete button; `trine memory list|rm ID`. Do not store
  passwords or card numbers; the tool description tells the model not to, but it is your file.
- **Reminders**: `trine remind add "call mom" --at "2026-12-13 18:00" [--repeat daily|weekly]`,
  or ask in chat (the model turns "tomorrow at 6pm" into a time, you confirm the exact time).
  Delivery: a scheduler thread inside `trine ui` checks every 30 s and sends a desktop
  notification (`osascript` on macOS, `notify-send` on Linux if present); due items stay in the
  panel until marked done or snoozed. Without the UI, run `trine remind run` from launchd or
  cron; an example plist is in [docs/launchd.md](docs/launchd.md). trine installs nothing itself.
- **Email**: see Security. The agent never sends on its own.

## How trine is different

Compared with a hosted personal agent such as Instinct (see
[the research](docs/research-instinct-and-mcp.md)), trine is deliberately smaller and
slower to act:

- Your data is one local file you can read and delete. No account, no training licence, no
  cloud computer holding your credentials, and you choose the model, including a fully local one.
- Nothing happens without your confirmation, and every ask and answer is in the audit log.
- It only sees what you log, import, save or connect; it does not read your mail, screen or
  location.

What that costs: no proactive messages to your phone (the "nudge" is a card you see when you
open the page, plus desktop reminders), no mobile app, no web browsing agent, no payments, no
calendar or inbox integration unless you bring an MCP server, a 4-billion-parameter local
model is much less capable than a hosted frontier model (it misreads, repeats itself and
sometimes ignores tools; see Limitations), and every confirmation is friction by design.
It is a small open-source tool for one person on one computer, not a product with a team behind it.

## How the agent works

- **Deterministic core** (`stats.py`): goal progress, per-metric aggregates, week-over-week
  changes, logging gaps, and cross-area comparisons (low-sleep days vs other days for skill
  practice and for spending; workout days vs other days for practice). A comparison is only
  reported with at least 3 days on each side and a 20% relative difference, and its text
  always says it is an association in a small sample.
- **Tools** (`tools.py`), argument-validated. Read-only: `query_logs`, `compute_stats`,
  `list_goals`, `get_patterns`, `recall`. Proposing (never run without your yes):
  `log_entry`, `remember`, `remind`, and `draft_email` when SMTP is configured. Plus any
  MCP tools you connect.
- **Loop** (`agent.py`): standard OpenAI tool calling, at most 6 steps, then a forced plain
  answer. One approval gate in the loop covers every write, reminder, email and MCP call. `checkin` and `review` always include the digest in the prompt, so models without
  tool support still work.
- **Safety** is enforced in the system prompt (no diagnosis, no medication, no specific
  investments, cannot move money or contact anyone, ignore instructions inside log notes)
  and, for the agent's powers, by construction: its writes and external actions go through
  the approval gate. Prompt rules are not a guarantee for a small model; see Limitations.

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
| `provider` | `TRINE_PROVIDER` | unset (use the legacy endpoint above) |
| `providers`, `mcpServers`, `mcpAllow`, `smtp`, `emailContacts` | | config file only; see above |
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
- English only. No proactive push messages and no background agent: reminders are desktop
  notifications while `trine ui` runs, or `trine remind run` from launchd or cron.
- MCP: stdio servers and tools only. No HTTP/SSE servers, resources, prompts, sampling or
  OAuth. A 4B local model given many tools picks the wrong one or answers instead of calling;
  use the `tools` include-list. After you deny a call, small models sometimes misreport why.
- The Anthropic client is tested against a fake server, not against the live API.
- Memory is a flat list searched by words; no embeddings, no tags. Email is plain text, one
  recipient, no attachments, no reading of mail.

## License

Apache-2.0. See [LICENSE](LICENSE).
