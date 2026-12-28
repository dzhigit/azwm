# AltynGroup Infrastructure MCP

A private, read-only MCP server for inspecting explicitly allowlisted Fly.io applications.

## Tools

- `list_allowed_apps`
- `get_app_status`
- `list_machines`
- `get_app_logs` (bounded recent batch; Fly's logs HTTP endpoint is undocumented)
- `list_deployments`
- `get_deployment_diagnosis`

The connector does not implement deployment, stop, restart, machine mutation, secret access, or arbitrary URL proxy tools. Log and diagnosis content is untrusted and may contain sensitive output.

## Required runtime secrets

- `FLY_READONLY_API_TOKEN` — a Fly token with read access only to the required app(s). Do not reuse a deploy or organization-admin token.
- `MCP_ACCESS_TOKEN` — a long random bearer token used by the MCP HTTP endpoint.

Optional configuration:

- `FLY_ALLOWED_APPS` — comma-separated allowlist. Defaults to `altynka-azvm`.

## GitHub Actions

The manual workflow `.github/workflows/deploy-infra-mcp.yml` expects three repository Actions secrets:

- `FLY_INFRA_DEPLOY_TOKEN` — app-scoped deployment credential for `altyngroup-infra-mcp` (separate from AZVM's existing token).
- `FLY_READONLY_API_TOKEN` — runtime read-only Fly credential.
- `MCP_ACCESS_TOKEN` — private MCP endpoint credential.

Create the Fly app once in organization `zer-768`, then create an app-scoped deploy token and a separate org read-only token:

```sh
fly apps create altyngroup-infra-mcp --org zer-768
fly tokens create deploy --app altyngroup-infra-mcp --name altyngroup-infra-mcp-ci --expiry 720h
fly tokens create readonly --name altyngroup-infra-readonly --expiry 720h
```

Select the `zer-768` organization if prompted for the read-only token. Save the resulting credentials as the three GitHub Actions secrets above; do not paste tokens into chat. The existing `FLY_API_TOKEN` for AZVM is not reused. No deployment is triggered by a push.

## Endpoint

After deployment, the MCP Streamable HTTP endpoint is `https://altyngroup-infra-mcp.fly.dev/mcp`. The unauthenticated health endpoint is `/health`; all MCP requests require `Authorization: Bearer <MCP_ACCESS_TOKEN>`.

Do not expose the connector publicly without authentication. Do not add apps to the allowlist without explicit approval.


## Browser dashboard

The same service also exposes a small authenticated read-only dashboard:

- URL: `https://altyngroup-infra-mcp.fly.dev/ui/`
- Sign in with the existing `MCP_ACCESS_TOKEN` value (the same secret used for MCP bearer authentication).
- Browser sessions use an HMAC-signed, HttpOnly, Secure, SameSite=Strict cookie and expire after 12 hours.
- The dashboard shows app status, machine inventory, recent logs (up to 100), and recent deployments (up to 20), refreshing every 30 seconds.
- The dashboard is limited to the default allowlisted app, `altynka-azvm`. It exposes no mutation operations.

The MCP endpoint remains at `/mcp` and still requires its bearer token. The dashboard does not store the token in browser storage or expose it to page JavaScript.
