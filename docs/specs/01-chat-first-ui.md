# Spec 1: Chat-first UI

## Problem
`trine ui` is a dashboard with a chat box at the bottom, in a dark neon style. The founder
wants a chat-first, white-or-black minimal surface. Logging should work by talking, without
letting a language model write to the database unseen.

## Behaviour
- Look: white background, near-black text, one hairline grey (`#e5e5e5`) for every border,
  system font stack, no gradients, shadows, blur or neon, no web fonts (so no outside
  request). One accent: black. Errors are plain text, not red panels.
- Layout: header (wordmark, model picker, tab buttons). Main column is the chat (max 720 px).
  A side panel (320 px, right) holds Today, Goals, Trends, Patterns, Memory, Recent entries,
  Import. Under 820 px wide the panel is a second tab ("Overview") instead of a column.
- A plain quick-log input (`sleep 7.5h`, `spend 450 food`) sits above the chat and uses the
  existing `/api/log` parser. It writes immediately: it is the user's own typing.
- Logging by chat: the agent has a `log_entry` tool. When the model calls it, the server does
  not write. It validates the arguments with the same parser the CLI uses, then the UI
  shows a confirmation card: "Log health/sleep 7.5 h on 2026-12-12?" with **Log** and
  **Discard**. Only **Log** writes. Discard returns `declined by user` to the model.
- Streaming of approvals: `POST /api/chat` returns either the final answer or a
  `pending` object `{turn, id, kind, name, summary, args}`; the UI answers with
  `POST /api/approve {turn, id, approve}`, which returns the next state. An unanswered
  request is denied after 300 s.
- Check-in and weekly review buttons remain (same turn mechanism).

## Interfaces
- `GET /api/dashboard` adds `providers`, `current {provider, model}`, `mcp` summary, `memory`, `today`.
- `POST /api/chat {message|action}` -> `{ok, done: true, text, tools}` or `{ok, done: false, pending, turn}`.
- `POST /api/approve {turn, id, approve}` -> same shape as chat.
- `POST /api/model {provider, model}` (see spec 2).

## Security
- Content-Security-Policy tightened: no external font or style hosts; `connect-src 'self'`.
- All user, model and tool text rendered with `textContent` (no `innerHTML`).
- Approval ids are single-use and bound to a turn; a stale id is a 409.
- Same Host/Origin/JSON-only/size rules as today.

## Acceptance tests
- Page contains no `innerHTML`, no `fonts.googleapis`, no neon colour values.
- A fake model calling `log_entry` yields `pending` and the DB is unchanged; `approve:true`
  writes exactly one row; `approve:false` writes none; a wrong id is 409; timeout denies.
- Quick log still works and rejects bad input with 400.
- Playwright screenshots at 1440x900 and 390x844 (manual, in the report).
