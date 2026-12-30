import json

from integrations.zerochain.host_runtime import build_zerochain_host_runtime
from integrations.zerochain.insight_history import InsightCanonicalContractHistoryProvider
from integrations.zerochain.zmq_events import HashBlockNotification


BLOCK_HASH = "ab" * 32
TXID = "11" * 32


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


class FakeSource:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.closed = False
        self.notifications = [HashBlockNotification(BLOCK_HASH, 42)]

    def receive(self):
        return self.notifications.pop(0)

    def close(self):
        self.closed = True


def test_host_runtime_composes_zmq_rpc_azvm_and_submit_callback():
    block_payload = {
        "hash": BLOCK_HASH,
        "height": 100,
        "confirmations": 4,
        "previousblockhash": "cd" * 32,
        "tx": [{
            "txid": TXID,
            "vin": [{"coinbase": "abcd"}],
            "vout": [{
                "n": 0,
                "valueZat": 150,
                "scriptPubKey": {
                    "hex": "76a914" + "22" * 20 + "88ac",
                    "addresses": ["Zcontract"],
                },
            }],
        }],
    }
    rpc_responses = iter([
        {"result": block_payload, "error": None, "id": "azvm-zerochain-host"},
        {"result": BLOCK_HASH, "error": None, "id": "azvm-zerochain-host"},
    ])
    rpc_calls = []

    def rpc_opener(request, timeout):
        body = json.loads(request.data.decode("utf-8"))
        rpc_calls.append((body["method"], body["params"], timeout))
        return FakeResponse(next(rpc_responses))

    prepared = {
        "accepted": True,
        "chain": "ZeroChain",
        "source_address": "Zcontract",
        "outputs": [{"address": "Zrecipient", "amount_units": 135}],
        "metadata": "ALTYN:CONTRACT:PAYOUT:MATRIX_139:1:101",
        "transaction_state": "prepared_for_zerochain",
    }
    azvm_calls = []
    submissions = []
    sources = []

    def source_factory(endpoint):
        source = FakeSource(endpoint)
        sources.append(source)
        return source

    def post_json(url, payload, timeout, headers):
        azvm_calls.append((url, payload, timeout, dict(headers)))
        return {"deliveries": [{"transaction_request": prepared}]}

    runtime = build_zerochain_host_runtime(
        zmq_endpoint="tcp://127.0.0.1:28332",
        rpc_endpoint="http://127.0.0.1:8232",
        rpc_username="rpc-user",
        rpc_password="rpc-password",
        azvm_url="http://127.0.0.1:8000",
        azvm_host_token="test-host-secret",
        submit_prepared=submissions.append,
        sequence_provider=lambda block, index, tx: 101,
        contract_context_provider=lambda block, tx: {
            "MATRIX_139": {
                "confirmed_transactions": [
                    {"txid": "22" * 32, "height": 99, "operation": "MINT", "amount_units": 150}
                ],
                "history_source": "zerochain_canonical",
            }
        },
        min_confirmations=2,
        source_factory=source_factory,
        rpc_opener=rpc_opener,
        post_json=post_json,
    )

    result = runtime.process_next()

    assert result == [prepared]
    assert sources[0].endpoint == "tcp://127.0.0.1:28332"
    assert rpc_calls == [
        ("getblock", [BLOCK_HASH, 2], 10.0),
        ("getblockhash", [100], 10.0),
    ]
    assert azvm_calls == [(
        "http://127.0.0.1:8000/transactions/incoming",
        {
            "txid": TXID,
            "sequence": 101,
            "contract_context_by_id": {
                "MATRIX_139": {
                    "confirmed_transactions": [
                        {"txid": "22" * 32, "height": 99, "operation": "MINT", "amount_units": 150}
                    ],
                    "history_source": "zerochain_canonical",
                }
            },
            "inputs": [{"coinbase": True}],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "22" * 20 + "88ac",
                "address": "Zcontract",
            }],
        },
        10.0,
        {"Authorization": "Bearer test-host-secret"},
    )]
    assert submissions == [prepared]

    runtime.close()
    assert sources[0].closed is True


def test_host_runtime_closes_source_when_configuration_fails():
    sources = []

    def source_factory(endpoint):
        source = FakeSource(endpoint)
        sources.append(source)
        return source

    try:
        build_zerochain_host_runtime(
            zmq_endpoint="tcp://127.0.0.1:28332",
            rpc_endpoint="file:///invalid",
            rpc_username="rpc-user",
            rpc_password="rpc-password",
            azvm_url="http://127.0.0.1:8000",
        azvm_host_token="test-host-secret",
            submit_prepared=lambda _: None,
            sequence_provider=lambda *_: 1,
            source_factory=source_factory,
        )
    except ValueError as error:
        assert "zerochain_rpc_endpoint_invalid" in str(error)
    else:
        raise AssertionError("expected invalid RPC endpoint to fail")

    assert sources[0].closed is True



def test_host_runtime_can_build_canonical_history_provider_from_insight_configuration():
    sources = []

    def source_factory(endpoint):
        source = FakeSource(endpoint)
        sources.append(source)
        return source

    runtime = build_zerochain_host_runtime(
        zmq_endpoint="tcp://127.0.0.1:28332",
        rpc_endpoint="http://127.0.0.1:8232",
        rpc_username="rpc-user",
        rpc_password="rpc-password",
        azvm_url="http://127.0.0.1:8000",
        azvm_host_token="test-host-secret",
        submit_prepared=lambda _: None,
        sequence_provider=lambda *_: 1,
        insight_history_api_url="https://insight.example/insight-api-zero",
        contract_addresses_by_id={"MATRIX_139": "Zcontract"},
        source_factory=source_factory,
    )

    assert isinstance(
        runtime.worker.contract_context_provider,
        InsightCanonicalContractHistoryProvider,
    )
    assert runtime.worker.contract_context_provider.addresses_by_contract_id == {
        "MATRIX_139": "Zcontract"
    }
    runtime.close()
    assert sources[0].closed is True


def test_host_runtime_rejects_partial_history_provider_configuration():
    sources = []

    def source_factory(endpoint):
        source = FakeSource(endpoint)
        sources.append(source)
        return source

    try:
        build_zerochain_host_runtime(
            zmq_endpoint="tcp://127.0.0.1:28332",
            rpc_endpoint="http://127.0.0.1:8232",
            rpc_username="rpc-user",
            rpc_password="rpc-password",
            azvm_url="http://127.0.0.1:8000",
        azvm_host_token="test-host-secret",
            submit_prepared=lambda _: None,
            sequence_provider=lambda *_: 1,
            insight_history_api_url="https://insight.example/insight-api-zero",
            source_factory=source_factory,
        )
    except ValueError as error:
        assert "zerochain_history_provider_configuration_incomplete" in str(error)
    else:
        raise AssertionError("expected incomplete history provider configuration to fail")

    assert sources[0].closed is True
