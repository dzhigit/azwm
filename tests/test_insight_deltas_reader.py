import pytest

from azvm.insight_deltas_reader import (
    ZeroChainInsightDeltasError,
    ZeroChainInsightDeltasReader,
)


BLOCK_HASH = "aa" * 32
TXID = "11" * 32
PREV_TXID = "22" * 32


def block_deltas():
    return {
        "hash": BLOCK_HASH,
        "confirmations": 8,
        "height": 321,
        "previousblockhash": "bb" * 32,
        "deltas": [
            {
                "txid": TXID,
                "index": 2,
                "inputs": [
                    {
                        "address": "t1Signer",
                        "satoshis": -150,
                        "index": 0,
                        "prevtxid": PREV_TXID,
                        "prevout": 3,
                    }
                ],
                "outputs": [],
            }
        ],
    }


def reader_for(payload=None, canonical_hash=BLOCK_HASH):
    payload = block_deltas() if payload is None else payload

    def rpc(method, params):
        if method == "getblockdeltas":
            assert params == [BLOCK_HASH]
            return payload
        if method == "getblockhash":
            assert params == [321]
            return canonical_hash
        raise AssertionError(method)

    return ZeroChainInsightDeltasReader(rpc)


def test_reader_parses_spent_index_input_authority_and_binds_canonical_block():
    calls = []

    def rpc(method, params):
        calls.append((method, params))
        if method == "getblockdeltas":
            return block_deltas()
        if method == "getblockhash":
            return BLOCK_HASH
        raise AssertionError(method)

    block = ZeroChainInsightDeltasReader(rpc).get_block_deltas(BLOCK_HASH)

    assert calls == [
        ("getblockdeltas", [BLOCK_HASH]),
        ("getblockhash", [321]),
    ]
    assert block.height == 321
    assert block.confirmations == 8
    assert block.transactions[0].txid == TXID
    assert block.transactions[0].transaction_index == 2
    assert block.transactions[0].inputs[0].address == "t1Signer"
    assert block.transactions[0].inputs[0].previous_txid == PREV_TXID
    assert block.transactions[0].inputs[0].previous_output_index == 3
    assert block.transactions[0].inputs[0].amount_units == 150


def test_reader_rejects_noncanonical_block():
    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_block_not_canonical",
    ):
        reader_for(canonical_hash="cc" * 32).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_input_without_address_fail_closed():
    payload = block_deltas()
    del payload["deltas"][0]["inputs"][0]["address"]

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_input_address_missing",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_duplicate_input_index():
    payload = block_deltas()
    payload["deltas"][0]["inputs"].append(
        {
            "address": "t1Other",
            "satoshis": -10,
            "index": 0,
            "prevtxid": "33" * 32,
            "prevout": 0,
        }
    )

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_duplicate_input_index",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_missing_input_index():
    payload = block_deltas()
    payload["deltas"][0]["inputs"][0]["index"] = 1

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_input_indexes_incomplete",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_duplicate_prevout():
    payload = block_deltas()
    payload["deltas"][0]["inputs"].append(
        {
            "address": "t1Signer",
            "satoshis": -10,
            "index": 1,
            "prevtxid": PREV_TXID,
            "prevout": 3,
        }
    )

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_duplicate_prevout",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_nonnegative_input_delta():
    payload = block_deltas()
    payload["deltas"][0]["inputs"][0]["satoshis"] = 150

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_input_amount_invalid",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_duplicate_transaction_id():
    payload = block_deltas()
    payload["deltas"].append(dict(payload["deltas"][0]))

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_duplicate_txid",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_block_hash_mismatch():
    payload = block_deltas()
    payload["hash"] = "cc" * 32

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_hash_mismatch",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)


def test_reader_rejects_unconfirmed_block():
    payload = block_deltas()
    payload["confirmations"] = 0

    with pytest.raises(
        ZeroChainInsightDeltasError,
        match="zerochain_insight_deltas_confirmations_invalid",
    ):
        reader_for(payload).get_block_deltas(BLOCK_HASH)
