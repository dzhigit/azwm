import pytest

from azvm.insight_reader import (
    ZeroChainInsightBlockReader,
    ZeroChainInsightReadError,
)


BLOCK_HASH = "ab" * 32
TXID = "11" * 32
SOURCE_TXID = "22" * 32


def block_data():
    return {
        "hash": BLOCK_HASH,
        "height": 123,
        "confirmations": 9,
        "isMainChain": True,
        "previousblockhash": "cd" * 32,
        "tx": [TXID],
    }


def tx_data():
    return {
        "txid": TXID,
        "blockhash": BLOCK_HASH,
        "confirmations": 9,
        "vin": [{"txid": SOURCE_TXID, "vout": 3}],
        "vout": [
            {
                "value": "0.00000150",
                "n": 0,
                "scriptPubKey": {"hex": "76a914" + "44" * 20 + "88ac", "addresses": ["t1recipient"]},
            },
            {
                "value": "0",
                "n": 1,
                "scriptPubKey": {"hex": "6a01ab", "addresses": []},
            },
        ],
    }


def test_insight_reader_assembles_block_and_converts_decimal_zer_amount_exactly():
    calls = []
    reader = ZeroChainInsightBlockReader(
        lambda block_hash: block_data(),
        lambda txid: calls.append(txid) or tx_data(),
    )

    block = reader.get_block(BLOCK_HASH)

    assert calls == [TXID]
    assert block.height == 123
    assert block.confirmations == 9
    assert block.transactions[0].outputs[0].amount_units == 150
    assert block.transactions[0].outputs[0].address == "t1recipient"
    assert block.transactions[0].outputs[1].is_op_return


def test_insight_reader_rejects_non_main_chain_block():
    payload = block_data()
    payload["isMainChain"] = False
    reader = ZeroChainInsightBlockReader(lambda _: payload, lambda _: tx_data())
    with pytest.raises(ZeroChainInsightReadError, match="zerochain_insight_block_not_main_chain"):
        reader.get_block(BLOCK_HASH)


def test_insight_reader_rejects_transaction_from_another_block():
    payload = tx_data()
    payload["blockhash"] = "ef" * 32
    reader = ZeroChainInsightBlockReader(lambda _: block_data(), lambda _: payload)
    with pytest.raises(ZeroChainInsightReadError, match="zerochain_insight_transaction_block_mismatch"):
        reader.get_block(BLOCK_HASH)


def test_insight_reader_rejects_non_exact_satoshi_decimal():
    payload = tx_data()
    payload["vout"][0]["value"] = "0.000000001"
    reader = ZeroChainInsightBlockReader(lambda _: block_data(), lambda _: payload)
    with pytest.raises(ZeroChainInsightReadError, match="zerochain_insight_output_amount_invalid"):
        reader.get_block(BLOCK_HASH)


def test_insight_reader_rejects_invalid_block_hash():
    reader = ZeroChainInsightBlockReader(lambda _: block_data(), lambda _: tx_data())
    with pytest.raises(ValueError, match="zerochain_insight_block_hash_invalid"):
        reader.get_block("bad-hash")
