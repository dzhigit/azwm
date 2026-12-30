# AZVM — AltynZ Virtual Machine

Experimental Lua execution runtime for AltynZ contracts.

## Status

Experimental runtime. The address-first contract path accepts an incoming
transaction from the authenticated ZeroChain host, resolves the contract by
its registered output address, executes its ACTIVE Lua version, and returns an
unsigned transaction request with an `ALTYN:CONTRACT` OP_RETURN marker.

A reusable ZeroChain host runtime is now assembled under
`integrations/zerochain/`: ZMQ `hashblock` wake-up → canonical Zero-node RPC
block verification → address-history reconstruction from Insight, with each
transaction rechecked against the canonical block → authenticated AZVM handoff
→ the host's existing transaction-construction callback. The live node endpoint,
credentials, sequence policy, and production submit callback are not configured
or exercised yet. Synthetic CI tests are not proof of live blockchain
connectivity or production payment authorization.

## API

- `POST /contracts/address` — admin-authenticated registration of a contract's ZeroChain address (`AZVM_ADMIN_TOKEN`).
  This protects the local registry write; it does not independently prove
  that the address was assigned by ZeroChain or that a REGISTER transaction
  is canonical. Populate it only from the trusted, chain-verified registration
  flow.
- `POST /transactions/incoming` — host-authenticated delivery using `AZVM_HOST_TOKEN`; returns one prepared transaction request per registered contract output. The incoming OP_RETURN marker is not used to select a contract.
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

Before enabling the service, configure `AZVM_ADMIN_TOKEN` and
`AZVM_HOST_TOKEN` through the Fly secret manager, and attach a persistent
volume at `/data`. The address registry, lifecycle journal, and contract
sources are configured under that mount. No production deployment or secret
mutation is performed by this work.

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

The host-side integration is assembled under `integrations/zerochain/`.
`host_runtime.py` composes the ZMQ hashblock source, authenticated ZeroChain
JSON-RPC client, canonical block reader, history provider, worker, and AZVM
adapter. The host supplies the contract sequence policy, RPC credentials,
`AZVM_HOST_TOKEN`, and its existing `submit_prepared` callback.

The adapter sends a Bearer token to `POST /transactions/incoming`; the service
fails closed when `AZVM_HOST_TOKEN` is missing or mismatched. Address-registry
writes and contract administration separately require `AZVM_ADMIN_TOKEN`.
The callback is the ZeroChain transaction-construction boundary. It—not AZVM—
owns funding, signing, submission, and broadcast. See
[docs/ZEROCHAIN_NODE_HANDOFF.md](docs/ZEROCHAIN_NODE_HANDOFF.md) for source-level
interface findings and remaining live-integration gates, and
[docs/MATRIX_139_CHAIN_MIGRATION.md](docs/MATRIX_139_CHAIN_MIGRATION.md) for
the 1–3–9 production reducer gates.
