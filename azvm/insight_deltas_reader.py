"""Strict read-only adapter for ZeroChain getblockdeltas.

The spent index supplies transparent prevout address candidates. This data is
useful for authorization checks only after the caller binds it to the same
canonical block and exact transaction/input outpoints. Missing or shielded
input addresses fail closed. This module never writes chain state or submits
transactions.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
import re


_HASH = re.compile(r"^[0-9a-fA-F]{64}$")
RpcCall = Callable[[str, list[Any]], Any]


class ZeroChainInsightDeltasError(RuntimeError):
    """Raised when getblockdeltas cannot provide a complete trusted snapshot."""


@dataclass(frozen=True)
class InsightInputDelta:
    input_index: int
    previous_txid: str
    previous_output_index: int
    address: str
    amount_units: int


@dataclass(frozen=True)
class InsightTransactionDelta:
    txid: str
    transaction_index: int
    inputs: tuple[InsightInputDelta, ...]


@dataclass(frozen=True)
class InsightBlockDeltas:
    block_hash: str
    height: int
    confirmations: int
    previous_block_hash: str | None
    transactions: tuple[InsightTransactionDelta, ...]


def _mapping(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ZeroChainInsightDeltasError(code)
    return value


def _hash(value: Any, code: str) -> str:
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise ZeroChainInsightDeltasError(code)
    return value.lower()


def _integer(value: Any, code: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ZeroChainInsightDeltasError(code)
    return value


class ZeroChainInsightDeltasReader:
    """Fetch getblockdeltas and verify its block identity against active chain.

    The injected RPC callable must use a trusted ZeroChain node. The node must
    have experimental mode and -insightexplorer enabled. getblockdeltas also
    depends on the spent index; an unavailable spent record is a hard failure.
    """

    def __init__(self, rpc_call: RpcCall):
        if not callable(rpc_call):
            raise TypeError("zerochain_rpc_callable_required")
        self._rpc_call = rpc_call

    def get_block_deltas(self, block_hash: str) -> InsightBlockDeltas:
        requested_hash = _hash(block_hash, "zerochain_insight_deltas_hash_invalid")
        raw = _mapping(
            self._rpc_call("getblockdeltas", [requested_hash]),
            "zerochain_insight_deltas_block_invalid",
        )
        returned_hash = _hash(raw.get("hash"), "zerochain_insight_deltas_hash_missing")
        if returned_hash != requested_hash:
            raise ZeroChainInsightDeltasError("zerochain_insight_deltas_hash_mismatch")

        height = _integer(raw.get("height"), "zerochain_insight_deltas_height_invalid")
        confirmations = _integer(
            raw.get("confirmations"),
            "zerochain_insight_deltas_confirmations_invalid",
            minimum=1,
        )
        previous = raw.get("previousblockhash")
        previous_hash = (
            _hash(previous, "zerochain_insight_deltas_previous_hash_invalid")
            if previous is not None else None
        )

        raw_transactions = raw.get("deltas")
        if not isinstance(raw_transactions, list) or not raw_transactions:
            raise ZeroChainInsightDeltasError("zerochain_insight_deltas_transactions_invalid")

        transactions: list[InsightTransactionDelta] = []
        seen_txids: set[str] = set()
        seen_indexes: set[int] = set()
        for raw_tx in raw_transactions:
            tx = _mapping(raw_tx, "zerochain_insight_deltas_transaction_invalid")
            txid = _hash(tx.get("txid"), "zerochain_insight_deltas_txid_invalid")
            if txid in seen_txids:
                raise ZeroChainInsightDeltasError("zerochain_insight_deltas_duplicate_txid")
            seen_txids.add(txid)
            transaction_index = _integer(
                tx.get("index"), "zerochain_insight_deltas_transaction_index_invalid"
            )
            if transaction_index in seen_indexes:
                raise ZeroChainInsightDeltasError(
                    "zerochain_insight_deltas_duplicate_transaction_index"
                )
            seen_indexes.add(transaction_index)

            raw_inputs = tx.get("inputs")
            if not isinstance(raw_inputs, list):
                raise ZeroChainInsightDeltasError("zerochain_insight_deltas_inputs_invalid")
            inputs: list[InsightInputDelta] = []
            seen_input_indexes: set[int] = set()
            seen_outpoints: set[tuple[str, int]] = set()
            for raw_input in raw_inputs:
                item = _mapping(raw_input, "zerochain_insight_deltas_input_invalid")
                input_index = _integer(
                    item.get("index"), "zerochain_insight_deltas_input_index_invalid"
                )
                if input_index in seen_input_indexes:
                    raise ZeroChainInsightDeltasError(
                        "zerochain_insight_deltas_duplicate_input_index"
                    )
                seen_input_indexes.add(input_index)
                previous_txid = _hash(
                    item.get("prevtxid"), "zerochain_insight_deltas_prevtxid_invalid"
                )
                previous_output_index = _integer(
                    item.get("prevout"), "zerochain_insight_deltas_prevout_invalid"
                )
                outpoint = (previous_txid, previous_output_index)
                if outpoint in seen_outpoints:
                    raise ZeroChainInsightDeltasError(
                        "zerochain_insight_deltas_duplicate_prevout"
                    )
                seen_outpoints.add(outpoint)
                address = item.get("address")
                if not isinstance(address, str) or not address or address != address.strip():
                    raise ZeroChainInsightDeltasError(
                        "zerochain_insight_deltas_input_address_missing"
                    )
                satoshis = item.get("satoshis")
                if type(satoshis) is not int or satoshis >= 0:
                    raise ZeroChainInsightDeltasError(
                        "zerochain_insight_deltas_input_amount_invalid"
                    )
                inputs.append(
                    InsightInputDelta(
                        input_index=input_index,
                        previous_txid=previous_txid,
                        previous_output_index=previous_output_index,
                        address=address,
                        amount_units=-satoshis,
                    )
                )

            if sorted(seen_input_indexes) != list(range(len(inputs))):
                raise ZeroChainInsightDeltasError(
                    "zerochain_insight_deltas_input_indexes_incomplete"
                )
            transactions.append(
                InsightTransactionDelta(
                    txid=txid,
                    transaction_index=transaction_index,
                    inputs=tuple(sorted(inputs, key=lambda item: item.input_index)),
                )
            )

        canonical_hash = self._rpc_call("getblockhash", [height])
        if _hash(canonical_hash, "zerochain_insight_deltas_canonical_hash_invalid") != requested_hash:
            raise ZeroChainInsightDeltasError("zerochain_insight_deltas_block_not_canonical")

        return InsightBlockDeltas(
            block_hash=requested_hash,
            height=height,
            confirmations=confirmations,
            previous_block_hash=previous_hash,
            transactions=tuple(sorted(transactions, key=lambda item: item.transaction_index)),
        )
