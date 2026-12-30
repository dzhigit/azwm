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
The AZVM service has no wallet keys and does not connect to a ZeroChain node.
A separate reusable ZeroChain host runtime is assembled under
`integrations/zerochain/`; its live node endpoint, credentials, sequence
policy, and submission callback have not yet been configured or exercised.

## Deploy to a separate Fly app

From the repository root:

```sh
fly deploy --config fly.azvm.toml
```

The existing `fly.toml` continues to describe the separate `altynka-agent`
application. Do not deploy AZVM with the default config.

## Immutable contract source and lifecycle-gated execution

Contract source is uploaded through the authenticated `POST /contracts/source`
endpoint. AZVM stores the exact UTF-8 bytes under their SHA-256 digest and never
overwrites an existing digest path. The returned `source_sha` is then supplied
to `POST /contracts/register`; registration is rejected until that source is
present.

The lifecycle-gated event endpoint is
`POST /contracts/{contract_id}/events`. It requires the AZVM admin bearer
token in this prototype and accepts an event ID, event object, and optional
allocation budget. It resolves the single `ACTIVE` version, loads source by
its registered SHA-256, verifies the bytes again, and invokes the MatrixEngine.
A per-contract guard serializes this execution against PAUSE/REVOKE transitions.
Missing, paused, revoked, or corrupted source fails closed. The endpoint creates
journaled state and review-only payout intents; it does not sign or transfer
funds.

**Important: this endpoint is manual/admin event injection, not a blockchain
payment webhook.** It trusts the authenticated administrator's event payload
and does not call the ZeroChain adapter. Do not treat a successful call as
proof that a Mint or deposit exists on-chain. The read-only `ZeroChainInsightAdapter` and internal `IncomingEventProcessor`
are legacy building blocks and are not called by the address-first route.
`POST /contracts/address` and `POST /transactions/incoming` provide the
AZVM-side registration and execution API. Address writes require
`AZVM_ADMIN_TOKEN`; incoming deliveries require the separate
`AZVM_HOST_TOKEN` Bearer credential. The host runtime is implemented and
covered by mocked end-to-end tests, but real incoming-payment processing is
not yet operational against a configured production node.

Contract source upload, registration and status transitions are currently
admin-driven. There is no GitHub Actions webhook/runner integration or
automated static-verification pipeline yet. In particular, `APPROVED` is a
lifecycle state set through the admin API; it is not evidence that an
independent verifier or security audit has accepted the code.

The legacy `POST /execute` endpoint is disabled by default and returns
`404 raw_execute_disabled`. It can be enabled only for isolated development
and runtime tests by explicitly setting `AZVM_ENABLE_RAW_EXECUTE=true`. It is
not the lifecycle-gated contract execution path. Production deployments should
leave this flag unset.

Container paths default to temporary local paths for development. The
container image configures source files, lifecycle journal, matrix state, and
the contract-address registry under `/data`; durable operation still requires
a persistent volume mounted there. Losing the address registry would break
address-first routing after restart. All current file stores remain
single-process/single-writer.

## ZeroChain address-first contract execution

The current runtime route is `POST /transactions/incoming`. It requires
`Authorization: Bearer <AZVM_HOST_TOKEN>` and accepts a transaction already
validated and delivered by the trusted ZeroChain host. AZVM does not fetch
blocks, scan transaction history, decide confirmations, or use incoming
OP_RETURN data to choose a contract. The separate host runtime performs the
ZMQ/RPC/history work before calling this endpoint.

The route:
1. Checks each delivered output address against the registered
   `(chain, network, address) -> contract_id` mapping.
2. For each matching output, loads the exact ACTIVE contract source and runs
   its Lua `execute(input)` entrypoint with the transaction and matched output.
3. Uses the sequence supplied by ZeroChain unchanged in Lua input and in the
   outgoing marker.
4. Returns an unsigned `transaction_request` containing Lua-produced outputs
   and `ALTYN:CONTRACT:<OP>:<CONTRACT_ID>:<VERSION>:<SEQUENCE>` as OP_RETURN.

Example incoming request:

```json
{
  "txid": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "sequence": 23,
  "inputs": [],
  "outputs": [
    {
      "output_index": 0,
      "amount_units": 150,
      "script_hex": "76a914111111111111111111111111111111111111111188ac",
      "address": "ZcontractAddress"
    }
  ]
}
```

A successful authenticated delivery returns `deliveries[]`; each item contains the Lua
`result` and its `transaction_request`. The request is marked
`prepared_for_zerochain`. AZVM does not create or control addresses, sign,
submit, or broadcast it. ZeroChain remains responsible for validating incoming
transactions and for signing/submitting/broadcasting outgoing transactions.

The HTTP route and current tests exercise the AZVM side with synthetic
transactions. The ZeroChain host pipeline is assembled and mocked end to end,
but no real-node round trip has been configured or exercised; do not describe
this as live blockchain integration.

## Initial Matrix Engine

The legacy internal `azvm.matrix` module provides a separate event-processing
slice for the older admin-injected Matrix flow. It is not used by the new
address-first `/transactions/incoming` route:

1. A trusted adapter supplies an already-verified event and a stable event ID.
2. The Lua contract receives the event, event ID, and a state snapshot.
3. The contract returns `accepted`, integer-unit `allocations`, and optional
   `state_updates`.
4. AZVM validates the result and appends one journal record before applying it
   to in-memory state.
5. Repeated `contract_id + event_id` pairs are ignored, preventing duplicate
   crediting.

The current 1–3–9 matrix policy in `contracts/matrix_139.lua` defines
40 payout positions: 1 at 5 ZER satoshis, 3 at 10, 9 at 15, and 27 at
35 ZER satoshis. Completing all 40 positions totals 1,115 ZER satoshis.
One Mint is 150 ZER satoshis: 15 to the referrer and up to 135 to the matrix.
After the 40th payout,
the participant is permanently removed from the active matrix queue and is
recorded in `completed_addresses`; later Mints cannot re-enroll that address.
The engine itself does not hardcode these matrix values; they are contract
policy. One Mint currently services at most the first four existing queue
positions, subject to the 135-satoshi matrix allocation budget; any unused
matrix portion remains in `system_retained`.

The current Lua policy implements a flat FIFO queue, not a tree-based
parent/child slot-placement engine. On each Mint it examines at most the first
four active queue entries in order, pays each eligible participant once if the
next allocation fits within the 135-unit matrix budget, and stops at the first
allocation that does not fit; it never skips ahead. Participants retain their
queue order while progressing through the four payout levels, and are removed
only after all 40 positions are paid. Tests cover single- and multi-participant
cycles, FIFO order, the budget stop condition, completion, and prevention of
re-entry. This is the currently implemented first-pass FIFO distribution
policy, not an independently audited final matrix protocol or a production
payment system.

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

## ZeroChain verification boundary

The read-only ZeroChain Insight adapter lives in `azvm.chain`. It checks node
index sync, mainnet/testnet identity, transaction details, mined block,
main-chain membership, confirmation depth, canonical block hash at the
transaction height, exact transparent recipient output, and integer satoshi
amount. The minimum confirmation count is mandatory configuration; it is an
AZVM risk policy, not a consensus constant.

When an incoming event is committed, the journal stores the source transaction
metadata (txid, output index, address, asset, amount, network, block hash,
height and confirmations) beside the Lua result and payout intents. Older
journal records remain readable.

This is still not production authorization for real transfers. The current
adapter queries one Insight service only; before payouts, the same transaction
and canonical block must also be checked against a second independently
operated ZeroChain full node or direct node RPC. The `/transactions/incoming` endpoint accepts transactions already delivered
by the authenticated host adapter; the Bearer token authenticates the host
service, not the chain transaction itself. Canonical chain inclusion must be
verified by the ZeroChain host before delivery. AZVM still does not sign
transactions or transfer funds. See
`docs/zerochain-transaction-verification.md`.


## ALTYN Contract Protocol

AZVM uses the canonical contract-operation namespace `ALTYN:CONTRACT:<OPERATION>`.
The labels and their semantics are fixed in [ALTYN Contract Protocol (ACP)](https://github.com/dzhigit/zerominer/blob/ObsidianRTS/docs/altyn-contract-protocol.md).
ACP 0.1 is currently a project-level naming/semantics specification; it does not
change ZeroChain consensus or define a byte-level OP_RETURN encoding.
