# Connecting models

Amigo talks to models through one adapter for the OpenAI-compatible chat
completions API. Endpoints are defined in `configs/models.toml`:

```toml
[endpoints.local-ollama]
base_url = "http://localhost:11434/v1"
model = "qwen2.5-coder:7b"
api_key_env = ""          # the name of an environment variable, never the key
locality = "internal"     # "internal" or "external"
context_window = 16384
supports_tools = false
```

- **Ollama** (the default). Install Ollama, run
  `ollama pull qwen2.5-coder:7b`, and start it with
  `OLLAMA_CONTEXT_LENGTH=16384`.
- **vLLM, LM Studio, llama.cpp server** or any other server that speaks the
  OpenAI-compatible API: set `base_url` and `model`.
- **Hosted models on Bedrock, Vertex AI or Azure OpenAI**: put a gateway such
  as LiteLLM in front of them and point an endpoint at the gateway. Mark it
  `external` unless you operate it inside your own boundary.

API keys are read from the named environment variable at call time and are
never written to a file.

## Tool calls or fenced SQL

With `supports_tools = true` the model uses two tools, `read_schema` and
`submit_transform`. Some models, including `qwen2.5-coder:7b` through Ollama,
write tool calls as plain text instead of emitting them. There are two ways to
use such a model.

- Set `tool_call_format = "text_json"`. Amigo then reads calls written as
  `{"name": ..., "arguments": ...}` out of the reply text (bare, in a code
  fence, or between `<tool_call>` tags), and validates them exactly like
  native calls: an unknown tool or bad arguments still count as malformed
  calls. `arguments` may be an object or a string that holds JSON. Native
  calls in the same reply take precedence, and nothing is parsed from text
  when the request offered no tools. The default is `native`.
- Set `supports_tools = false`: the model then answers with one fenced SQL
  block per table, headed `-- table: <name>`.

A run whose failures were all tool calls written as text stops with the
reason `tool_calls_as_text`, which names both settings.

## Budgets

Each run has a budget for tokens, cost and wall time, set under `[budgets]`.

## Rate limits

Hosted free tiers limit tokens and requests per minute and per day. Three
per-endpoint settings handle this:

```toml
tokens_per_minute = 8000      # the provider's per-minute token limit
min_request_interval_s = 6    # at least this long between two requests
max_rate_limit_retries = 8    # retries of one call after HTTP 429 or 503 (default 8)
```

- With `tokens_per_minute` set, a prompt may use at most 7/8 of it (7,000 of
  8,000), so older attempts are summarized before a prompt gets near the
  limit. A prompt larger than the whole limit can never be sent: the attempt
  fails with `request_too_large`, without retrying. An endpoint that answers
  "request too large" (HTTP 413) gets the same treatment.
- HTTP 429 and 503 are retried with exponential backoff and jitter (2 s, 4 s,
  8 s, ... up to 60 s). A wait the endpoint asks for, through `Retry-After`, a
  retry delay in the error body or an `x-ratelimit-reset-*` header, is used
  instead. Between calls, Amigo also waits for the token window to reset when
  the last response said the next prompt wouldn't fit.
- Retries are not malformed calls and not failed attempts, but the time spent
  waiting counts toward the run's wall-clock budget. A wait that would run
  past it fails the run with `budget_wall_clock` instead of sleeping. Each
  retry is recorded as a `model_retry` event with the provider, status and
  wait; each pacing wait as `model_paced`.
- A used-up daily quota fails the run with `quota_exhausted`; retrying the
  same day can't help.
- Only a request that is larger than the whole per-minute limit fails without
  a retry (HTTP 413, or a 429 whose own request size is over the limit). Other
  per-minute 429s, including ones worded "request too large" for an
  output-token limit, are retried.
- HTTP 503 has its own cap and backoff, because some free tiers count a 503
  toward the daily request quota:

  ```toml
  max_unavailable_retries = 2   # default: max_rate_limit_retries
  unavailable_backoff_s = 60    # 30-60 s, then 60-120 s
  ```

## Provider errors

Provider error bodies can carry account details (organization IDs, billing
links). They never leave `amigo/models/`: errors become a category and the
HTTP status, such as `HTTP 429 rate_limited`, `HTTP 503 unavailable` or
`HTTP 500 server_error`, in prompts, events, the UI and the API.

A tool call the endpoint rejects itself (for example HTTP 400
`tool_use_failed`, an unknown tool name) counts as one malformed call: the
model is told the call was invalid and the attempt goes on, up to
`max_malformed_calls_per_attempt`.

## Locality and sensitive columns

`locality` is `internal` for a model inside your boundary (a local model, or a
gateway you operate) and `external` for a third-party service. Tables with
columns tagged as sensitive can only use internal endpoints. See
[security.md](security.md) for what a model is allowed to see.
