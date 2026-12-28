# AZVM Runtime (prototype)

A small HTTP service that executes Lua scripts for AltynZ contract experiments.

## Endpoints

- `GET /health` — liveness check.
- `POST /execute` — execute one Lua script.

Example:

```json
{
  "script": "function execute(input) return input.amount * 2 end",
  "input": { "amount": 15 }
}
```

Expected response:

```json
{
  "success": true,
  "result": 30,
  "logs": []
}
```

## Runtime restrictions

The request's `input` object is exposed as a Lua table to the
`execute(input)` entrypoint (for example, `input.amount`). The original JSON
is also available as the string `input_json`. JSON null values are omitted
when converted to the Lua table. Scripts without a callable `execute(input)`
entrypoint are rejected.

The prototype removes Lua access to `io`, `os`, `package`, `debug`,
`coroutine`, dynamic loading, and garbage-collector controls. It applies
per-execution memory and instruction limits, caps request sizes, limits the
service to two concurrent executions, and runs as a non-root container user.
When both execution slots are occupied, the API responds with HTTP 503 and a
`Retry-After: 1` header.

This is an experimental sandbox, not a security-audited environment. Do not
execute untrusted production contracts or authorize real asset transfers yet.
The runtime has no wallet keys and no direct blockchain integration.

## Deploy to a separate Fly app

From the repository root:

```sh
fly deploy --config fly.azvm.toml
```

The existing `fly.toml` continues to describe the separate `altynka-agent`
application. Do not deploy AZVM with the default config.
