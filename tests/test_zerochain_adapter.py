import pytest

from azvm.chain import (
    ZeroChainInsightAdapter,
    ZeroChainPendingError,
    ZeroChainVerificationError,
)


TXID = "ab" * 32
BLOCK_HASH = "cd" * 32
ADDRESS = "t1contractaddress"


def make_adapter(responses, *, min_confirmations=6, network="mainnet"):
    calls = []

    def get_json(url, timeout):
        path = url.split("/insight-api-zero/", 1)[-1]
        calls.append(path)
        if path not in responses:
            raise AssertionError(f"unexpected request: {path}")
        return responses[path]

    adapter = ZeroChainInsightAdapter(
        network=network,
        min_confirmations=min_confirmations,
        get_json=get_json,
    )
    return adapter, calls


def fixture_responses():
    return {
        "sync": {"status": "finished"},
        "status?q=getInfo": {"info": {"blocks": 500_010, "testnet": False}},
        f"tx/{TXID}": {
            "txid": TXID,
            "confirmations": 11,
            "blockhash": BLOCK_HASH,
            "blockheight": 500_000,
            "vout": [
                {
                    "value": "0.00001500",
                    "n": 0,
                    "scriptPubKey": {"addresses": [ADDRESS]},
                }
            ],
        },
        f"block/{BLOCK_HASH}": {
            "hash": BLOCK_HASH,
            "height": 500_000,
            "confirmations": 11,
            "isMainChain": True,
        },
        "block-index/500000": {"blockHash": BLOCK_HASH},
    }


def test_verifies_canonical_confirmed_output_and_returns_satoshis():
    adapter, calls = make_adapter(fixture_responses())
    event = adapter.verify_incoming_output(
        tx_id=TXID,
        output_index=0,
        expected_address=ADDRESS,
    )

    assert event.event_id == f"{TXID}:0"
    assert event.amount_units == 1500
    assert event.asset == "ZER"
    assert event.block_hash == BLOCK_HASH
    assert event.block_height == 500_000
    assert event.confirmations == 11
    assert event.finalized is True
    assert calls == [
        "sync",
        "status?q=getInfo",
        f"tx/{TXID}",
        f"block/{BLOCK_HASH}",
        "block-index/500000",
    ]


def test_rejects_unconfirmed_transaction():
    responses = fixture_responses()
    responses[f"tx/{TXID}"]["confirmations"] = 0
    responses[f"tx/{TXID}"]["blockhash"] = None
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainPendingError, match="zerochain_transaction_unconfirmed"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)


def test_waits_for_confirmation_policy():
    responses = fixture_responses()
    responses[f"tx/{TXID}"]["confirmations"] = 5
    responses[f"tx/{TXID}"]["blockheight"] = 500_006
    adapter, _ = make_adapter(responses, min_confirmations=6)

    with pytest.raises(ZeroChainPendingError, match="zerochain_confirmations_insufficient"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)


def test_stream_policy_can_accept_one_confirmation_without_changing_default():
    responses = fixture_responses()
    responses["status?q=getInfo"]["info"]["blocks"] = 500_000
    responses[f"tx/{TXID}"]["confirmations"] = 1
    responses[f"tx/{TXID}"]["blockheight"] = 500_000
    responses[f"block/{BLOCK_HASH}"]["confirmations"] = 1
    adapter, _ = make_adapter(responses, min_confirmations=6)

    with pytest.raises(ZeroChainPendingError, match="zerochain_confirmations_insufficient"):
        adapter.verify_incoming_output(
            tx_id=TXID, output_index=0, expected_address=ADDRESS
        )

    event = adapter.verify_incoming_output(
        tx_id=TXID,
        output_index=0,
        expected_address=ADDRESS,
        min_confirmations=1,
    )
    assert event.confirmations == 1
    assert event.finalized is True


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "1"])
def test_rejects_invalid_per_event_confirmation_threshold(value):
    adapter, _ = make_adapter(fixture_responses())
    with pytest.raises(
        ZeroChainVerificationError, match="zerochain_min_confirmations_invalid"
    ):
        adapter.verify_incoming_output(
            tx_id=TXID,
            output_index=0,
            expected_address=ADDRESS,
            min_confirmations=value,
        )


def test_rejects_wrong_network():
    adapter, _ = make_adapter(fixture_responses(), network="testnet")

    with pytest.raises(ZeroChainVerificationError, match="zerochain_network_mismatch"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)


def test_rejects_noncanonical_or_reorged_block():
    responses = fixture_responses()
    responses[f"block/{BLOCK_HASH}"]["isMainChain"] = False
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainVerificationError, match="zerochain_block_not_main_chain"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)


def test_rejects_block_index_mismatch():
    responses = fixture_responses()
    responses["block-index/500000"]["blockHash"] = "ef" * 32
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainVerificationError, match="zerochain_block_not_canonical"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)


def test_rejects_recipient_or_amount_mismatch():
    responses = fixture_responses()
    responses[f"tx/{TXID}"]["vout"][0]["scriptPubKey"]["addresses"] = ["t1someoneelse"]
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainVerificationError, match="zerochain_recipient_mismatch"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)

    responses = fixture_responses()
    responses[f"tx/{TXID}"]["vout"][0]["value"] = "0.000000001"
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainVerificationError, match="zerochain_output_amount_precision_invalid"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)


def test_rejects_incomplete_index_and_invalid_txid():
    responses = fixture_responses()
    responses["sync"] = {"status": "syncing"}
    adapter, _ = make_adapter(responses)
    with pytest.raises(ZeroChainPendingError, match="zerochain_index_sync_incomplete"):
        adapter.verify_incoming_output(tx_id=TXID, output_index=0, expected_address=ADDRESS)

    adapter, _ = make_adapter(fixture_responses())
    with pytest.raises(ZeroChainVerificationError, match="zerochain_txid_invalid"):
        adapter.verify_incoming_output(tx_id="not-a-txid", output_index=0, expected_address=ADDRESS)


def test_adapter_requires_explicit_finality_policy():
    with pytest.raises(TypeError):
        ZeroChainInsightAdapter(network="mainnet")



@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("blockhash", "z" * 64, "zerochain_block_hash_invalid"),
        ("blockhash", 123, "zerochain_block_hash_invalid"),
    ],
)
def test_rejects_malformed_transaction_block_hash(field, value, error):
    responses = fixture_responses()
    responses[f"tx/{TXID}"][field] = value
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainVerificationError, match=error):
        adapter.verify_incoming_output(
            tx_id=TXID, output_index=0, expected_address=ADDRESS
        )


@pytest.mark.parametrize(
    ("endpoint", "field", "value"),
    [
        (f"block/{BLOCK_HASH}", "hash", None),
        ("block-index/500000", "blockHash", 123),
    ],
)
def test_rejects_malformed_canonical_block_hash(endpoint, field, value):
    responses = fixture_responses()
    responses[endpoint][field] = value
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainVerificationError, match="zerochain_block_hash_invalid"):
        adapter.verify_incoming_output(
            tx_id=TXID, output_index=0, expected_address=ADDRESS
        )


def test_rejects_boolean_output_index_metadata():
    responses = fixture_responses()
    responses[f"tx/{TXID}"]["vout"] = [
        {
            "value": "0.00001500",
            "n": False,
            "scriptPubKey": {"addresses": [ADDRESS]},
        }
    ]
    adapter, _ = make_adapter(responses)

    with pytest.raises(ZeroChainVerificationError, match="zerochain_output_not_found"):
        adapter.verify_incoming_output(
            tx_id=TXID, output_index=0, expected_address=ADDRESS
        )



def test_accepts_case_insensitive_hex_block_hashes():
    responses = fixture_responses()
    responses[f"tx/{TXID}"]["blockhash"] = BLOCK_HASH.upper()
    responses[f"block/{BLOCK_HASH}"]["hash"] = BLOCK_HASH.upper()
    responses["block-index/500000"]["blockHash"] = BLOCK_HASH.upper()
    adapter, _ = make_adapter(responses)

    event = adapter.verify_incoming_output(
        tx_id=TXID, output_index=0, expected_address=ADDRESS
    )
    assert event.block_hash == BLOCK_HASH


@pytest.mark.parametrize(
    ("endpoint", "field", "value", "error"),
    [
        (
            "status?q=getInfo",
            "info",
            {"blocks": 500_010, "testnet": False},
            None,
        ),
        (
            f"tx/{TXID}",
            "confirmations",
            10,
            "zerochain_confirmations_inconsistent",
        ),
        (
            f"block/{BLOCK_HASH}",
            "confirmations",
            10,
            "zerochain_block_confirmations_inconsistent",
        ),
    ],
)
def test_rejects_inconsistent_confirmation_depth(endpoint, field, value, error):
    responses = fixture_responses()
    responses[endpoint][field] = value
    adapter, _ = make_adapter(responses)

    if error is None:
        # A valid tip height must remain strictly above the included block.
        responses[endpoint][field] = {"blocks": 499_999, "testnet": False}
        expected = "zerochain_block_height_ahead_of_tip"
    else:
        expected = error

    with pytest.raises(ZeroChainVerificationError, match=expected):
        adapter.verify_incoming_output(
            tx_id=TXID, output_index=0, expected_address=ADDRESS
        )


def test_insight_adapter_rejects_oversized_http_response(monkeypatch):
    import azvm.chain as chain_module

    class OversizedResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, limit):
            return b"x" * limit

    monkeypatch.setattr(
        chain_module,
        "urlopen",
        lambda request, timeout: OversizedResponse(),
    )

    with pytest.raises(
        ZeroChainVerificationError, match="zerochain_response_too_large"
    ):
        chain_module._default_get_json(
            "https://insight.zerocurrency.io/insight-api-zero/tx/" + TXID,
            1.0,
        )


def test_insight_json_preserves_decimal_output_precision(monkeypatch):
    from decimal import Decimal
    import azvm.chain as chain_module

    class JsonResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, limit):
            return b'{"value":0.00000150}'

    monkeypatch.setattr(
        chain_module,
        "urlopen",
        lambda request, timeout: JsonResponse(),
    )

    payload = chain_module._default_get_json(
        "https://insight.zerocurrency.io/insight-api-zero/example",
        1.0,
    )
    assert payload["value"] == Decimal("0.00000150")
    assert chain_module._amount_to_satoshis(payload["value"]) == 150
