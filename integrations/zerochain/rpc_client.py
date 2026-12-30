"""Authenticated JSON-RPC transport for the ZeroChain host adapter.

The transport is deliberately read/write-capable at the RPC boundary, but the
AZVM block reader uses it only for read methods. Outgoing transaction methods
remain owned by the ZeroChain wallet/host integration.
"""
from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ZeroChainRPCError(RuntimeError):
    """A ZeroChain JSON-RPC call failed without exposing credentials."""


class ZeroChainJSONRPCClient:
    """Callable JSON-RPC client compatible with ZeroChainBlockReader.

    Configure the endpoint and credentials from the ZeroChain host's secret
    manager/environment. Never commit credentials or place them in logs.
    """

    def __init__(
        self,
        endpoint: str,
        username: str,
        password: str,
        *,
        timeout: float = 10.0,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        if not isinstance(endpoint, str) or not endpoint.startswith(("http://", "https://")):
            raise ValueError("zerochain_rpc_endpoint_invalid")
        if not isinstance(username, str) or not username:
            raise ValueError("zerochain_rpc_username_required")
        if not isinstance(password, str) or not password:
            raise ValueError("zerochain_rpc_password_required")
        if type(timeout) not in (int, float) or timeout <= 0:
            raise ValueError("zerochain_rpc_timeout_invalid")
        if not callable(opener):
            raise ValueError("zerochain_rpc_opener_invalid")

        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        self.endpoint = endpoint
        self._authorization = f"Basic {token}"
        self.timeout = float(timeout)
        self._opener = opener

    def __call__(self, method: str, params: list[Any]) -> Any:
        if not isinstance(method, str) or not method or not isinstance(params, list):
            raise ValueError("zerochain_rpc_request_invalid")

        payload = json.dumps(
            {"jsonrpc": "1.0", "id": "azvm-zerochain-host", "method": method, "params": params},
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        request = Request(
            self.endpoint,
            data=payload,
            headers={
                "Authorization": self._authorization,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener(request, timeout=self.timeout) as response:
                raw = response.read()
            decoded = json.loads(raw.decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ZeroChainRPCError("zerochain_rpc_transport_failed") from exc

        if not isinstance(decoded, dict) or "result" not in decoded or "error" not in decoded:
            raise ZeroChainRPCError("zerochain_rpc_response_invalid")
        if decoded["error"] is not None:
            error = decoded["error"]
            code = error.get("code") if isinstance(error, dict) else None
            raise ZeroChainRPCError(f"zerochain_rpc_method_failed:{code}")
        return decoded["result"]
