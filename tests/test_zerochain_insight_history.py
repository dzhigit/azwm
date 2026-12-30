import json
from types import SimpleNamespace

import pytest

from azvm.chain_scan import ScannedBlock, ScannedInput, ScannedOutput, ScannedTransaction
from integrations.zerochain.insight_history import (
    InsightCanonicalContractHistoryProvider,
    ZeroChainHistoryError,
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


def _tx(txid, address="Zcontract"):
    return ScannedTransaction(
        txid=txid,
        inputs=(ScannedInput("f" * 64, 0, False),),
        outputs=(ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", address),),
    )


def test_history_provider_returns_only_prior_transactions_verified_from_canonical_blocks():
    previous = _tx("1" * 64)
    same_block_previous = _tx("2" * 64)
    current = _tx("3" * 64)
    same_block_future = _tx("4" * 64)
    old_block = ScannedBlock("a" * 64, 122, 5, "b" * 64, (previous,))
    current_block = ScannedBlock(
        "c" * 64,
        123,
        4,
        "a" * 64,
        (same_block_previous, current, same_block_future),
    )
    calls = []

    def opener(request, timeout):
        calls.append((request.full_url, timeout))
        return FakeResponse({
            "totalItems": 5,
            "from": 0,
            "to": 5,
            "items": [
                {"txid": previous.txid, "blockhash": old_block.block_hash, "blockheight": 122},
                {"txid": same_block_previous.txid, "blockhash": current_block.block_hash, "blockheight": 123},
                {"txid": current.txid, "blockhash": current_block.block_hash, "blockheight": 123},
                {"txid": same_block_future.txid, "blockhash": current_block.block_hash, "blockheight": 123},
                {"txid": "9" * 64, "blockheight": -1, "confirmations": 0},
            ],
        })

    reader = SimpleNamespace(
        get_block_by_hash=lambda block_hash, min_confirmations: {
            old_block.block_hash: old_block,
            current_block.block_hash: current_block,
        }[block_hash]
    )
    provider = InsightCanonicalContractHistoryProvider(
        "https://insight.example/insight-api-zero",
        {"MATRIX_139": "Zcontract"},
        reader,
        page_size=10,
        opener=opener,
    )

    result = provider(current_block, current)

    assert len(calls) == 1
    assert "/addrs/Zcontract/txs?from=0&to=10" in calls[0][0]
    history = result["MATRIX_139"]["confirmed_transactions"]
    assert [item["txid"] for item in history] == [previous.txid, same_block_previous.txid]
    assert [item["block_height"] for item in history] == [122, 123]
    assert all(item["outputs"][0]["address"] == "Zcontract" for item in history)
    assert result["MATRIX_139"]["history_lookup"] == "zerochain_insight_address_index"
    assert result["MATRIX_139"]["transaction_verification"] == "zerochain_canonical_rpc"


def test_history_provider_fails_closed_if_address_index_points_to_noncanonical_tx():
    listed = _tx("5" * 64)
    block = ScannedBlock("d" * 64, 120, 8, "e" * 64, (_tx("6" * 64),))
    current = _tx("7" * 64)
    current_block = ScannedBlock("f" * 64, 123, 4, "d" * 64, (current,))
    provider = InsightCanonicalContractHistoryProvider(
        "https://insight.example/insight-api-zero",
        {"MATRIX_139": "Zcontract"},
        SimpleNamespace(get_block_by_hash=lambda *_args, **_kwargs: block),
        opener=lambda *_args, **_kwargs: FakeResponse({
            "totalItems": 1,
            "from": 0,
            "to": 1,
            "items": [{"txid": listed.txid, "blockhash": block.block_hash, "blockheight": block.height}],
        }),
    )

    with pytest.raises(ZeroChainHistoryError, match="zerochain_history_transaction_not_in_canonical_block"):
        provider(current_block, current)


def test_history_provider_rejects_truncated_address_index_history():
    provider = InsightCanonicalContractHistoryProvider(
        "https://insight.example/insight-api-zero",
        {"MATRIX_139": "Zcontract"},
        SimpleNamespace(get_block_by_hash=lambda *_args, **_kwargs: None),
        max_transactions_per_contract=1,
        opener=lambda *_args, **_kwargs: FakeResponse({
            "totalItems": 2,
            "from": 0,
            "to": 2,
            "items": [],
        }),
    )
    block = ScannedBlock("a" * 64, 123, 4, "b" * 64, (_tx("8" * 64),))

    with pytest.raises(ZeroChainHistoryError, match="zerochain_history_limit_exceeded"):
        provider(block, block.transactions[0])
