# AZVM — AltynZ Virtual Machine

Experimental Lua execution runtime for AltynZ contracts.

## Status

Experimental runtime. The current address-first contract path accepts an incoming
transaction already delivered by a ZeroChain host adapter, resolves the contract
by its registered output address, executes its ACTIVE Lua version, and returns
an unsigned transaction request with an `ALTYN:CONTRACT` OP_RETURN marker.

The ZeroChain host adapter itself is not yet implemented here: this repository
does not currently watch the chain, receive node notifications, sign, submit,
or broadcast the prepared transaction. Those responsibilities remain with
ZeroChain and its adapter. Do not treat the HTTP route or its synthetic tests as
proof of live blockchain connectivity or production payment authorization.

## API

- `POST /contracts/address` — register a contract's ZeroChain address.
- `POST /transactions/incoming` — accept a transaction already delivered by
  the host adapter and return one prepared transaction request per registered
  contract output. The incoming OP_RETURN marker is not used to select a
  contract.
- `GET /health` — service health.
- `POST /execute` — disabled by default; available only for isolated
  development when `AZVM_ENABLE_RAW_EXECUTE=true`.
- Authenticated contract lifecycle and event-injection endpoints are documented
  in [azvm/README.md](azvm/README.md). Event injection is admin-only and is not
  a ZeroChain payment webhook.

Example request:

```json
{
  "script": "return input.amount * 2",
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

## Deploy to Fly.io

The dedicated Fly app is `altynka-azvm`. From the repository root:

```sh
fly auth login
fly apps create altynka-azvm
fly deploy --config fly.azvm.toml
```

If the Fly app already exists, skip `fly apps create`.

## Layout

- `azvm/app.py` — FastAPI service and Lua execution wrapper.
- `azvm/requirements.txt` — pinned Python dependencies.
- `Dockerfile.azvm` — dedicated container image.
- `fly.azvm.toml` — dedicated Fly.io deployment configuration.

This is a prototype sandbox, not a security-audited virtual machine. See [azvm/README.md](azvm/README.md) for runtime details.


## Branches and work areas

- `main` — AZVM Lua runtime, execution API, sandbox limits, tests, and the dedicated `altynka-azvm` Fly.io deployment.
- `GPT/infra-logs-mcp` — separate read-only AltynGroup infrastructure MCP connector. It inspects explicitly allowlisted Fly.io apps (initially `altynka-azvm`): app status, Machines, recent logs, deployments, and deployment diagnosis. It must not expose deploy, stop, restart, secrets, or other mutation operations.
- Keep infrastructure connector work on its own branch. Do not change AZVM runtime behavior or deploy/reconfigure `altynka-azvm` as part of connector work.

See [infra_mcp/README.md](infra_mcp/README.md) for connector setup and required secrets.


## ZeroChain host handoff boundary

A thin host-side handoff module is available at
`integrations/zerochain/azvm_adapter.py`. The trusted ZeroChain node path
calls `process_confirmed_transaction` only after the node has accepted and
confirmed the transaction. The adapter forwards the canonical transaction
fields and ZeroChain-provided sequence to `POST /transactions/incoming`, then
passes each `prepared_for_zerochain` request to the host's existing
`submit_prepared` callback.

The callback is the ZeroChain transaction-construction boundary. It—not AZVM—
owns transaction funding, signing, submission, and broadcast. The adapter does
not watch blocks, verify confirmations, parse incoming OP_RETURN metadata, or
hold keys. A live node event source and concrete ZeroChain submit callback are
still required; this module is the tested handoff seam, not a live node
integration.
