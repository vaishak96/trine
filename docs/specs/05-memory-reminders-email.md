# Spec 5: Memory, reminders and email (assistant features)

## Problem
The founder wants trine to act like an assistant: store what the user needs, remind them, and
draft and send email. Each of these writes data or reaches outside the process, so each needs
the same gate as `log_entry`.

## Behaviour
- **One gate.** `Agent` has an `approver` callback. Write and external tools (`log_entry`,
  `remember`, `remind`, `draft_email`, every non-allowlisted MCP tool) build an
  `ApprovalRequest(kind, summary, args)`; no approver or a crashing approver means no.
  Each decision is stored in an `audit` table (kind, summary, outcome) and shown in the UI
  (Activity) and `trine audit`. The UI path: `POST /api/chat` returns `pending`, the user
  answers `POST /api/approve`; a CLI y/N prompt covers `trine chat`.
- **Memory.** `remember {text}` (<= 300 chars) after confirmation -> `memory` table.
  `recall {query}` (read-only) searches by words, newest first, max 10. Notes are not put in
  the system prompt. Panel: list with delete; `trine memory list|rm`. A banner warns when the
  selected provider is not local: recalled notes are sent to it.
- **Reminders.** `remind {text, at, repeat}`, `at` = local `YYYY-MM-DD HH:MM`, not in the
  past; the model converts natural language using the date and time in the system prompt; the
  confirmation shows the exact time. CLI: `trine remind add|list|done|rm|run`. States:
  `pending` -> (`run_due`) -> `fired` (shown as due) -> `done`; repeat daily/weekly moves
  `due_at` forward and stays pending. Snooze 10 min / 1 h from the panel. Delivery: scheduler
  thread in `trine ui` every 30 s and `trine remind run` (launchd/cron; example in
  `docs/launchd.md`, not installed). Notification: `osascript` with the text passed as an
  argument (no script injection), or `notify-send`; failure to notify never loses the reminder.
- **Email.** `draft_email {to, subject, body}` exists only when `smtp` is configured. Checks
  before the user is asked: one address matching a simple pattern, subject one line <= 150,
  body <= 5000, the address appears in what the user typed this session, in `emailContacts`,
  or in a saved note, and the rate limit (default 5/hour, 20/day, counted from `sent_mail`).
  The card shows the full draft; **Send** calls `smtplib`. The result (sent or failed) goes in
  `sent_mail` and the audit log. Alternatively an email MCP server, through the MCP gate.
- **SMTP secrets.** `smtp` in config.json holds host, port, user, from, security
  (`starttls` default, `ssl`, or `none` for localhost only). A `password` key is rejected at
  load. Password source: env var (`TRINE_SMTP_PASSWORD` or `password_env`), else macOS
  Keychain via `security find-generic-password -s <keychain_service> -a <user> -w`. Never in the
  DB, never in errors (replaced with `***`).

## Interfaces
`reminders.py`, `mailer.py`; tables `memory`, `reminders`, `sent_mail`, `audit`; endpoints
`/api/reminder/{done,snooze,delete}`, `/api/memory/delete`.

## Security
No auto-send, no auto-allowlist, no recipients the user did not provide, header injection
rejected, bodies capped, audit visible. Honest limit: the user can approve a bad draft; the
card shows everything so that is a decision, not a surprise.

## Acceptance tests
`tests/test_assistant.py` (reminder parsing, delivery, repeat, snooze; email against a stdlib
socket SMTP stub including declined, unknown address, rate limit, failure, injection, secrets),
`tests/test_approval.py`, `tests/test_server.py` (email and reminders through the UI API).
