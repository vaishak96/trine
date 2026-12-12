# Research: Instinct, and how local agents connect to MCP

Written 2026-12-12, before any v0.2 code. Every claim links to the page it came from. Where I
only have a secondary source, I say so. I did not use Instinct itself (it is invite-only).

## Which "Instinct"

Searching "Instinct personal AI agent" returns one dominant product: **Instinct**
(instinct.com, operated by Spear Street Technology, Inc., San Francisco; founder Noah Shinn,
ex-Sierra). Its own tagline is "a personal assistant that understands what's important to
you" ([instinct.com](https://instinct.com/)). It is a consumer personal agent you text or call,
so it is the closest match to what trine is. I found no competing product with the same
name in the personal-agent category (the other hits are mentions of this one), so I did not
need to choose between candidates.

## What Instinct is and how it is built

- **Chat-first, no new app.** "Just text Instinct", also call it; it works over iMessage,
  WhatsApp, Signal, Telegram, RCS, with iOS/Android apps as an option
  ([instinct.com](https://instinct.com/); [Plaid](https://plaid.com/blog/plaid-powers-instinct-ai-assistant/)).
  There is no dashboard; everything happens in one continuous thread. Early users like the
  zero friction and complain the single thread gets noisy and has no workspaces
  ([Vellum breakdown](https://www.vellum.ai/blog/official-instinct-breakdown)).
- **Agent with its own computer.** Per Vellum, the agent runs on a persistent cloud computer with
  a browser and cached credentials, so it keeps working between messages; an investor
  describes it as persistent agents, recurring loops and a top-level agent that dispatches
  work ([Vellum](https://www.vellum.ai/blog/official-instinct-breakdown)). This is a secondary
  summary; Instinct publishes no architecture document.
- **Proactive by design.** It messages first: "let you know if your flight has been delayed. And
  proactively reschedule your ride" ([instinct.com](https://instinct.com/)); with Plaid it "reads
  balances and transactions to spot patterns ... and proactively flag what needs
  attention", for example a duplicate hotel charge, where it drafts a dispute but "asks for
  approval before taking any next steps" ([Plaid](https://plaid.com/blog/plaid-powers-instinct-ai-assistant/)).
- **Memory.** It remembers things such as your mailing address to speed up later requests
  ([TechCrunch](https://techcrunch.com/2026/08/24/instincts-powerful-ai-assistant-is-raising-privacy-and-security-concerns/)),
  and keeps multi-day state on its cloud machine. Details of its memory store are not public.
- **Integrations by sign-in.** Email, calendar, docs, shopping accounts, bank data via Plaid
  (read-only) ([instinct.com](https://instinct.com/); [Plaid](https://plaid.com/blog/plaid-powers-instinct-ai-assistant/)).
- **Approval for money.** The site says it "checks with you before making purchases" and shows
  an approval prompt before paying a bill ([instinct.com](https://instinct.com/)).
- **Its documented failures are the design lesson.** In launch week (a) a user disconnected
  Google access and still got an inbox summary because full message text was retained and
  was hard to delete, (b) a prompt-injection test through email was followed, (c) it sent an
  email without asking, (d) the terms grant a broad training licence and authority to enter
  binding commitments ([TechCrunch](https://techcrunch.com/2026/08/24/instincts-powerful-ai-assistant-is-raising-privacy-and-security-concerns/);
  [Vellum](https://www.vellum.ai/blog/official-instinct-breakdown)). No self-hosting, no
  model choice (Vellum).

## Reference designs: MCP in local agent apps

- **Claude Desktop** config: a JSON file with `mcpServers`, each entry `command`, `args`
  (and optional `env`); the app starts the server as a child process, needs restart to
  reload, and shows an approval prompt for tool use. The docs warn that a server runs with
  your user permissions ([MCP: connect local servers](https://modelcontextprotocol.io/docs/develop/connect-local-servers)).
- **LM Studio** is an MCP host since 0.3.17; configured via `mcp.json` in Cursor's
  `mcpServers` notation; warns "never install MCPs from untrusted sources" because servers
  can run arbitrary code ([LM Studio docs](https://lmstudio.ai/docs/app/mcp)).
- **Goose** runs stdio extensions from a command with env vars and a per-extension timeout;
  it is autonomous by default, with an opt-in permission mode and per-tool permissions
  ([Goose: using extensions](https://goose-docs.ai/docs/getting-started/using-extensions/)).
  The default (no approval) is what trine should not copy.
- **Open WebUI**: I could not retrieve its MCP page (404 at the URL I tried), so I make no
  claim about it.
- **MCP spec (2025-06-18), stdio**: client launches the server as a subprocess; messages are
  JSON-RPC, one per line, no embedded newlines; server stdout carries only MCP messages,
  stderr is for logs ([transports](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)).
  Lifecycle: client sends `initialize` (with `protocolVersion`, `capabilities`,
  `clientInfo`), then `notifications/initialized`; shutdown is closing stdin, waiting, then
  SIGTERM, then SIGKILL; implementations should set timeouts ([lifecycle](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle)).
  Tools: `tools/list` (paginated with `nextCursor`), `tools/call` with `name` and
  `arguments`, results carry `content` blocks and `isError`. The spec says there SHOULD be a
  human in the loop able to deny tool calls, tool annotations must be treated as untrusted
  unless the server is trusted, and clients should confirm sensitive operations
  ([tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools)).
- **Anthropic Messages API** (for the native client): `POST /v1/messages` with `x-api-key` and
  `anthropic-version` headers, top-level `system`, required `max_tokens`, tools as
  `{name, description, input_schema}`, replies with `tool_use` blocks that are answered by
  `tool_result` blocks carrying `tool_use_id`
  ([API reference](https://platform.claude.com/docs/en/api/messages); header names are from my
  knowledge of the API and are checked against a live request shape in the tests only
  against a fake server, not against Anthropic itself).

## What trine copies, adapts, avoids

| From | Decision |
|---|---|
| Instinct: chat as the main surface, logging by talking | **Copy.** Chat-first UI; typing "slept 6h" makes the agent propose an entry. |
| Instinct: asks approval before money moves | **Adapt, stricter.** Every write and every MCP tool call asks first, with the exact arguments shown. |
| Instinct: proactive nudges | **Adapt.** A deterministic "Today" card computed locally when you open the app. No push, no background process, no outbound message. |
| Instinct: persistent memory | **Adapt.** Small list of user-approved notes in the local SQLite file, visible and deletable, never sent anywhere except to the model you chose. |
| Instinct: one cloud computer, stored credentials, broad access | **Avoid.** trine runs on your device, keeps no credentials of third parties, only sees what you log or connect. |
| Instinct: retained data after disconnect, training licence, no model choice | **Avoid.** Local file you can delete; no telemetry; named providers including fully local. |
| Instinct: acts before asking (email sent unasked, injection followed) | **Avoid.** Tool output is data; the system prompt says so; untrusted tools always need approval. |
| Claude Desktop / LM Studio: `mcpServers` JSON | **Copy** the format so existing configs paste in. |
| Goose: autonomous by default | **Avoid.** Default is deny-until-approved; allowlist is opt-in per tool. |
| MCP spec: line-delimited JSON-RPC over stdio, initialize, tools/list, tools/call, SIGTERM/SIGKILL | **Copy**, stdlib only. |
| Instinct: single endless thread | **Adapt.** Chat history is in memory per session and clearable; the dashboard stays a calm second panel. |

## How trine is different (honestly)

- **Where it is better for a privacy-minded person.** One local file, no account, no cloud
  computer holding your credentials, no training licence, any model including a fully local
  one, and a confirmation plus an audit line for every action. Instinct's reported incidents
  (retained mail after disconnect, an injection followed, an email sent unasked) are the
  failure modes this design is built to avoid.
- **Where it is worse.** Instinct finishes real-world jobs (calls, bookings, payments, inbox
  and calendar) on its own computer; trine does none of that. It has no phone surface, no
  proactive push, no browser agent, and its integrations are whatever MCP servers you wire up.
  A 4B local model is far weaker than the hosted model behind Instinct: in testing it
  mis-reads, repeats itself, and misreports why a tool call did not run. Confirmation on every
  action is slow by design. Instinct is a funded team's product; trine is a small open-source
  tool for one person.
- **What stays unproven.** I could not use Instinct; everything about it comes from its
  site, its partners and press. I do not claim trine is "safer" than Instinct in general, only
  that its defaults deny actions until the user says yes and keep data on the device.
