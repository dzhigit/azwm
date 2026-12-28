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

## Initial Matrix Engine

The internal `azvm.matrix` module introduces the first event-processing slice:

1. A trusted adapter supplies an already-verified event and a stable event ID.
2. The Lua contract receives the event, event ID, and a state snapshot.
3. The contract returns `accepted`, integer-unit `allocations`, and optional
   `state_updates`.
4. AZVM validates the result and appends one journal record before applying it
   to in-memory state.
5. Repeated `contract_id + event_id` pairs are ignored, preventing duplicate
   crediting.

The distribution example uses an incoming amount of **135 ALT units** and
splits it into three allocations of 45 units. This is only a familiar test
example: the engine does not hardcode 135, and the contract receives the actual
amount from each event. Tests also exercise other amounts and remainder
handling (for example, 100 becomes 33 + 33 + 34).

Allocation amounts must be positive integers in the smallest asset unit;
floating-point token amounts are deliberately rejected. Contract state updates
are bounded by depth, item count, and string size. Contracts cannot write to
the engine-owned `balance:` state namespace. Journal recovery validates every
record and fails closed on malformed, duplicate, or truncated records.
State updates are applied before engine-owned allocation balances.

The file store is currently single-process/single-writer. Do not run multiple
AZVM worker processes against the same journal file; the current locking is
process-local. A cross-process locking and refresh strategy is required before
multi-worker or horizontally scaled use.

This is an internal foundation only: no public event-ingestion endpoint,
blockchain listener, address verification, wallet key access, signing, or fund
transfer is enabled. A trusted chain adapter and authenticated ingestion
boundary must be designed separately before real incoming transactions can
be processed.
