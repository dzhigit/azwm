# AZVM — AltynZ Virtual Machine

Experimental Lua execution runtime for AltynZ contracts.

## Status

Prototype only. This service executes isolated Lua snippets and returns JSON results. It has no wallet keys and no direct blockchain integration. Do not use it to execute untrusted production contracts or authorize real asset transfers before an independent security review.

## Branches and work areas

- `main` — AZVM itself: Lua runtime, execution API, sandbox limits, tests, and the dedicated `altynka-azvm` Fly.io deployment. Keep this branch focused on the virtual machine.
- `GPT/infra-logs-mcp` — separate work area for the AltynGroup infrastructure monitoring connector (MCP): read-only access to Fly.io application status, machines, deployments, and logs. This branch is for the monitoring/connector tooling; it must not change AZVM runtime behavior or deploy/reconfigure the `altynka-azvm` app.

Work on the connector branch independently. Merge into `main` only if a change is genuinely part of the AZVM project; otherwise keep the connector separate.

## API

- `GET /health` — service health.
- `POST /execute` — execute one Lua script with JSON input.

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
