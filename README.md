# AZVM — AltynZ Virtual Machine

Experimental Lua execution runtime for AltynZ contracts.

## Status

Prototype only. This service executes isolated Lua snippets and returns JSON results. It has no wallet keys and no direct blockchain integration. Do not use it to execute untrusted production contracts or authorize real asset transfers before an independent security review.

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
