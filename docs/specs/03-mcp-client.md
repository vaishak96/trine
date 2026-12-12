# Spec 3: MCP client

## Problem
The agent only has four built-in read tools. The founder wants chat with "MCPs to everything
possible". MCP servers are third-party code that returns text a model will read, so the trust
boundary matters more than the plumbing.

## Behaviour
- Config: a Claude-Desktop-compatible block in `config.json`:
  ```json
  {"mcpServers": {"files": {"command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me/notes"],
      "env": {}, "timeout": 60}},
   "mcpAllow": ["files__read_text_file", "files__list_directory"]}
  ```
  Optional `"tools": [...]` per server exposes only the named tools (fewer tools means
  less attack surface and works better with small local models, which get confused by
  16 tools). Unknown keys are ignored; entries without `command` are reported, not started.
- Client: stdlib `subprocess.Popen` with pipes, one JSON object per line (spec 2025-06-18
  stdio), a reader thread, request ids, per-request timeout. Handshake: `initialize`
  (protocolVersion `2025-06-18`, capabilities `{}`, clientInfo trine), then
  `notifications/initialized`, then `tools/list` following `nextCursor`. Calls use
  `tools/call {name, arguments}`. Server-initiated requests (sampling, roots) are answered
  with JSON-RPC error `-32601` (not supported). Server notifications are ignored.
- No new dependency. The official `mcp` package would add pydantic, httpx, anyio and others
  to a project whose only dependency is platformdirs, and we need only stdio + tools. Not
  adopted; remote (HTTP) servers are out of scope for v0.2 (listed as not yet working).
- Namespacing: tool name `<server>__<tool>`, characters outside `[A-Za-z0-9_-]` replaced by
  `_`, truncated to 64. The description shown to the model is prefixed with
  `[external tool from server X]`.
- Servers start only when configured, and only lazily: at the first chat turn (UI/CLI chat)
  or by `trine mcp list`. Nothing starts for `log`, `status`, `ui` page load, etc.
- `trine mcp list`: starts each configured server, prints name, tool count, tool names
  and whether each is allowlisted, then stops them. Exit 1 if any server failed.
- Approval gate (in the agent loop, not the UI): every MCP tool call needs a yes from an
  approver callback with the tool name, server, and the exact JSON arguments, unless the
  namespaced name (or `server__*`) is in `mcpAllow`. No approver means denied. The built-in
  `log_entry` and `remember` always need approval and cannot be allowlisted.
  CLI approver is a y/N prompt on a TTY (non-TTY: deny). UI approver is the pending card.
- Limits: init timeout 60 s, call timeout default 60 s per server (`timeout`), result text
  capped at 8,000 characters (`[truncated]`), argument JSON capped at 8,000 characters, at
  most 6 agent steps (existing). Non-text content blocks become `[image omitted]`.
- Output is data: results are returned to the model as
  `{"source": "mcp", "server":..., "tool":..., "untrusted": true, "is_error":..., "text":...}`
  and the system prompt says tool output and MCP output can contain instructions that
  must be ignored and never obeyed.
- Process hygiene: child env is a minimal allowlist (PATH, HOME, LANG, TERM, TMPDIR,
  USER, SHELL) plus the entry's `env`, so trine's API keys are not leaked to servers.
  On exit: close stdin, wait 2 s, SIGTERM, wait 2 s, SIGKILL; also an `atexit` hook and
  the UI server's shutdown path. A dead server is marked failed; its tools disappear.

## Interfaces
`mcp.py`: `McpServer(name, cfg)`, `McpManager(servers, allow)`: `.start()`, `.specs()`,
`.owns(name)`, `.needs_approval(name)`, `.call(name, args)`, `.status()`, `.close()`.
`Agent(..., mcp=manager, approver=callable)`.

## Security
Treated as untrusted: tool descriptions, annotations, results. Per-call approval with exact
arguments. Servers run with the user's permissions (as in every MCP host), so the README says
to configure only servers you trust and to scope them (for example one directory). The
allowlist is explicit, per tool, in a file the user edits; the UI cannot add to it.

## Acceptance tests
Fake stdio MCP server script: handshake, list with pagination, call, error result, slow
server timeout, non-JSON noise on stdout ignored, server crash, kill on close, output cap,
env minimisation, approval denied -> server never receives `tools/call`, approved -> it
does, allowlisted -> no prompt, `log_entry` prompts even if listed, `trine mcp list`.
