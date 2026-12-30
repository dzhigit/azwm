import base64
import json

import pytest

from integrations.zerochain.rpc_client import (
    ZeroChainJSONRPCClient,
    ZeroChainRPCError,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


def test_json_rpc_client_sends_authenticated_request_and_returns_result():
    captured = {}

    def opener(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["authorization"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse({"result": {"hash": "a" * 64}, "error": None, "id": "azvm-zerochain-host"})

    client = ZeroChainJSONRPCClient(
        "http://127.0.0.1:8232",
        "rpc-user",
        "rpc-password",
        timeout=4,
        opener=opener,
    )

    result = client("getblockhash", [123])

    assert result == {"hash": "a" * 64}
    assert captured == {
        "url": "http://127.0.0.1:8232",
        "method": "POST",
        "authorization": "Basic " + base64.b64encode(b"rpc-user:rpc-password").decode("ascii"),
        "timeout": 4.0,
        "body": {
            "jsonrpc": "1.0",
            "id": "azvm-zerochain-host",
            "method": "getblockhash",
            "params": [123],
        },
    }


def test_json_rpc_client_maps_node_error_without_exposing_credentials():
    client = ZeroChainJSONRPCClient(
        "http://127.0.0.1:8232",
        "private-user",
        "private-password",
        opener=lambda *_args, **_kwargs: FakeResponse({
            "result": None,
            "error": {"code": -5, "message": "Block not found"},
            "id": "azvm-zerochain-host",
        }),
    )

    with pytest.raises(ZeroChainRPCError, match="zerochain_rpc_method_failed:-5") as error:
        client("getblock", ["f" * 64, 2])

    assert "private-user" not in str(error.value)
    assert "private-password" not in str(error.value)


@pytest.mark.parametrize(
    ("endpoint", "username", "password", "code"),
    [
        ("file:///tmp/node", "u", "p", "zerochain_rpc_endpoint_invalid"),
        ("http://127.0.0.1:8232", "", "p", "zerochain_rpc_username_required"),
        ("http://127.0.0.1:8232", "u", "", "zerochain_rpc_password_required"),
    ],
)
def test_json_rpc_client_rejects_invalid_configuration(endpoint, username, password, code):
    with pytest.raises(ValueError, match=code):
        ZeroChainJSONRPCClient(endpoint, username, password)
