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
write tool calls as plain text instead of emitting them. For those, set
`supports_tools = false`: the model then answers with one fenced SQL block per
table, headed `-- table: <name>`. A run whose failures were all tool calls
written as text stops with the reason `tool_calls_as_text`, which says to
switch modes.

## Budgets

Each run has a budget for tokens, cost and wall time, set under `[budgets]`.

## Locality and sensitive columns

`locality` is `internal` for a model inside your boundary (a local model, or a
gateway you operate) and `external` for a third-party service. Tables with
columns tagged as sensitive can only use internal endpoints. See
[security.md](security.md) for what a model is allowed to see.
