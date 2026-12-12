# Spec 2: Model providers

## Problem
trine has one endpoint (`base_url`, `model`, `api_key`). The founder wants local or other
models integrated: pick between Ollama, LM Studio, llama.cpp, vLLM, OpenAI, OpenRouter, Groq
and Anthropic, and switch in the UI.

## Behaviour
- Named providers in `config.json`:
  ```json
  {"provider": "ollama", "model": "qwen3.5:4b",
   "providers": {"work": {"type": "openai", "base_url": "https://api.groq.com/openai/v1",
                          "api_key_env": "GROQ_API_KEY", "model": "llama-3.3-70b-versatile"}}}
  ```
- Built-in presets, always known by name: `ollama` (localhost:11434/v1), `lmstudio`
  (localhost:1234/v1), `llamacpp` (localhost:8080/v1), `vllm` (localhost:8000/v1), `openai`,
  `openrouter`, `groq`, `anthropic`. User entries with the same name override a preset.
  Local presets are always listed. Hosted presets are listed only when their key env var is
  set (`OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`) or the user
  defined them.
- `type` is `openai` (chat completions) or `anthropic` (native Messages API, stdlib `urllib`,
  no SDK). The agent keeps speaking OpenAI-shaped messages; the Anthropic client converts
  messages and tools both ways.
- Backwards compatible: with no `provider` set, the old top-level `base_url/model/api_key` and
  `TRINE_*` variables define an implicit provider called `default`. `TRINE_PROVIDER` selects one.
- Model picker: `GET /api/models?provider=NAME`. For Ollama it calls `/api/tags` on the
  server root. Other OpenAI-compatible providers use `GET {base_url}/models`; Anthropic uses
  `/v1/models`. Failure returns the configured model only plus an `error` string.
- `POST /api/model {provider, model}` switches for the running UI session only (memory,
  not persisted). Validated against the registry; model is a short string.
- Keys: `api_key` in the config file you create, or `api_key_env` naming a variable. Never
  written to the DB, never returned by any endpoint (only `has_key: true|false`), masked in
  `trine config`, absent from error text.
- CLI: `trine chat --provider NAME --model M`; `trine providers` lists them.

## Interfaces
`providers.py`: `registry(cfg) -> dict[str, ProviderSpec]`, `make_client(spec, model, cfg)`,
`list_models(spec) -> (models, error)`. `llm.AnthropicClient.chat(messages, tools)`.

## Security
Key only in Authorization / `x-api-key` header; `GET /api/models` runs server-side so the
browser never sees it. Hosted providers send your digest and tool results to that host; the
UI shows a "leaves this device" tag next to non-local providers (base URL host not loopback).

## Acceptance tests
Registry presets, overrides, legacy fallback, env key resolution, no key in `/api/*`,
Anthropic request shape (headers, system, tool_use/tool_result mapping) against a fake HTTP
server, Ollama `/api/tags` listing against a fake server, switching model in the UI API.
