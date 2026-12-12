# Spec 4: The daily nudge (from the Instinct research)

See spec 5 for memory. This spec covers the one idea taken from Instinct that needs no new
power: speaking first, but only locally.

## Problem
Instinct is proactive (it messages first), which is also how it acted before asking. trine can
offer the useful half: a nudge you see when you open the page, never a push.

## Behaviour
- The side panel opens with a "Today" card computed deterministically from the digest: what is
  logged today, goals currently off track (max 3), and at most one pattern note (worded as an
  association). No model call, no timer, no notification, nothing leaves the device.
- "Talk it through" sends the existing check-in prompt to the chat, if the user wants the
  model's view.
- Out of scope on purpose: background agents, outbound messages to a phone, cloud sync,
  reading mail.

## Interfaces
`GET /api/dashboard` field `today_card {logged, goals_short, pattern}`.

## Security
No new write path; rendered via `textContent`.

## Acceptance tests
The card is present and correct after logging; computed with no model client configured
(`test_reminders_memory_and_today_card`).
