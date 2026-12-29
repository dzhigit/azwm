# AZVM — AltynZ Virtual Machine

Experimental Lua execution runtime for AltynZ contracts.

## Status

Prototype only. This service executes isolated Lua snippets and returns JSON results. It has no wallet keys and no direct blockchain integration. Do not use it to execute untrusted production contracts or authorize real asset transfers before an independent security review.

## API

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
