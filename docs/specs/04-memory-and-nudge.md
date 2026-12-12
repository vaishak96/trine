# Spec 4: Memory and the daily nudge (from the Instinct research)

## Problem
Instinct's value comes from remembering the person and from speaking first. Its privacy
failures come from remembering invisibly and acting unasked. trine can take the useful half.

## Behaviour
- **Memory**: a `memory` table (id, text, created_at) in the local SQLite file. The model
  can call `remember {text}` (<= 200 chars, e.g. "prefers evening workouts"); it needs the
  same user confirmation as `log_entry`. Saved notes (newest 20) go into the system prompt
  inside a fenced block labelled as user-approved notes, not instructions. Medical or
  financial advice rules still win. The panel lists notes with a Forget button;
  `trine memory list|rm ID`.
- **Daily nudge**: the side panel opens with a "Today" card computed locally and
  deterministically from the digest: what is logged today, goals still short, and at most one
  pattern note. No model call, no timer, no push notification, nothing leaves the device. A
  "Talk it through" button sends the check-in prompt to the chat if the user wants the model's view.
- Out of scope on purpose: background agents, outbound messages, cloud sync, reading mail.

## Interfaces
`DB.add_memory/memories/delete_memory`; `tools.remember` spec; `GET /api/dashboard` fields
`memory`, `today_card`; `POST /api/memory/delete {id}`.

## Security
Memory text is user-confirmed before saving, length capped, rendered via `textContent`, and
passed to the model as data. It lives only in the local DB.

## Acceptance tests
Remember needs approval; denied writes nothing; prompt includes saved notes in a data
fence; delete works; Today card has no LLM call (FakeLLM unused).
