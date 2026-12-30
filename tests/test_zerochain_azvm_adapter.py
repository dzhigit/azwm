from __future__ import annotations

import json

import pytest

import integrations.zerochain.azvm_adapter as adapter_module
from integrations.zerochain.azvm_adapter import (
    AZVMDeliveryError,
    ZeroChainAZVMAdapter,
)


TXID = "a" * 64
PREPARED = {
    "accepted": True,
    "chain": "ZeroChain",
    "source_address": "Zcontract",
    "outputs": [{"address": "Zrecipient", "amount_units": 135}],
    "metadata": "ALTYN:CONTRACT:PAYOUT:MATRIX_139:1:23",
    "transaction_state": "prepared_for_zerochain",
}


def test_delivers_confirmed_transaction_and_submits_each_prepared_request():
    calls = []
    submitted = []

    def post_json(url, payload, timeout, headers):
        calls.append((url, payload, timeout, dict(headers)))
        return {
            "deliveries": [
                {"contract_id": "MATRIX_139", "transaction_request": PREPARED},
                {"contract_id": "OTHER", "transaction_request": None},
            ]
        }

    adapter = ZeroChainAZVMAdapter(
        "http://azvm:8000",
        submitted.append,
        host_token="test-host-secret",
        post_json=post_json,
    )
    result = adapter.process_confirmed_transaction(
        txid=TXID,
        sequence=23,
        inputs=[],
        outputs=[{
            "output_index": 0,
            "amount_units": 150,
            "script_hex": "76a914" + "11" * 20 + "88ac",
            "address": "Zcontract",
        }],
    )

    assert calls == [(
        "http://azvm:8000/transactions/incoming",
        {
            "txid": TXID,
            "sequence": 23,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "11" * 20 + "88ac",
                "address": "Zcontract",
            }],
        },
        10.0,
        {"Authorization": "Bearer test-host-secret"},
    )]
    assert result == [PREPARED]
    assert submitted == [PREPARED]


def test_rejects_malformed_azvm_response_without_submitting():
    submitted = []
    adapter = ZeroChainAZVMAdapter(
        "http://azvm:8000",
        submitted.append,
        host_token="test-host-secret",
        post_json=lambda *_: {"unexpected": []},
    )

    with pytest.raises(AZVMDeliveryError, match="azvm_deliveries_missing"):
        adapter.process_confirmed_transaction(
            txid=TXID, sequence=1, inputs=[], outputs=[{"output_index": 0}]
        )
    assert submitted == []


def test_does_not_submit_unprepared_transaction_request():
    submitted = []
    adapter = ZeroChainAZVMAdapter(
        "http://azvm:8000",
        submitted.append,
        host_token="test-host-secret",
        post_json=lambda *_: {
            "deliveries": [{
                "contract_id": "MATRIX_139",
                "transaction_request": {"chain": "ZeroChain", "outputs": []},
            }]
        },
    )

    with pytest.raises(AZVMDeliveryError, match="azvm_prepared_request_invalid"):
        adapter.process_confirmed_transaction(
            txid=TXID, sequence=1, inputs=[], outputs=[{"output_index": 0}]
        )
    assert submitted == []


@pytest.mark.parametrize(
    ("txid", "sequence", "code"),
    [
        ("bad", 1, "zerochain_txid_invalid"),
        (TXID, 0, "zerochain_sequence_invalid"),
    ],
)
def test_rejects_invalid_host_envelope_before_delivery(txid, sequence, code):
    called = []
    adapter = ZeroChainAZVMAdapter(
        "http://azvm:8000",
        lambda _: None,
        host_token="test-host-secret",
        post_json=lambda *_: called.append(True) or {"deliveries": []},
    )

    with pytest.raises(ValueError, match=code):
        adapter.process_confirmed_transaction(
            txid=txid, sequence=sequence, inputs=[], outputs=[{"output_index": 0}]
        )
    assert called == []



def test_default_transport_sends_host_bearer_token(monkeypatch):
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"deliveries": []}).encode("utf-8")

    def opener(request, timeout):
        captured["authorization"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        captured["method"] = request.get_method()
        return Response()

    monkeypatch.setattr(adapter_module, "urlopen", opener)
    adapter = ZeroChainAZVMAdapter(
        "http://azvm:8000",
        lambda _: None,
        host_token="host-secret",
    )

    assert adapter.process_confirmed_transaction(
        txid=TXID,
        sequence=1,
        inputs=[],
        outputs=[{"output_index": 0, "amount_units": 1}],
    ) == []
    assert captured == {
        "authorization": "Bearer host-secret",
        "timeout": 10.0,
        "method": "POST",
    }
