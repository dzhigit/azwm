"""Read-only adapter for the public ZeroChain Insight-compatible explorer API.

This is an indexer adapter for diagnostics and discovery only. Explorer
responses are not an independent consensus proof and must never be treated as
the authoritative matrix state or used to authorize payouts.
"""
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

from .chain_scan import (
    ScannedBlock,
    ScannedInput,
    ScannedOutput,
    ScannedTransaction,
    ZeroChainBlockParseError,
)


class ZeroChainInsightReadError(RuntimeError):
    """Raised when an Insight explorer response is incomplete or inconsistent."""


def _object(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ZeroChainInsightReadError(code)
    return value


def _amount_units(value: Any) -> int:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ZeroChainInsightReadError("zerochain_insight_output_amount_invalid")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ZeroChainInsightReadError("zerochain_insight_output_amount_invalid") from exc
    scaled = amount * Decimal(100_000_000)
    if not amount.is_finite() or scaled != scaled.to_integral_value() or scaled < 0:
        raise ZeroChainInsightReadError("zerochain_insight_output_amount_invalid")
    return int(scaled)


class ZeroChainInsightBlockReader:
    """Assemble a verbose-like block from Insight /block and /tx responses.

    Inject:
      block_fetcher(block_hash) -> decoded GET /block/{hash} JSON
      transaction_fetcher(txid) -> decoded GET /tx/{txid} JSON

    This reader is deliberately labelled as explorer-derived. It is useful
    for checking field shapes and finding candidate events, not for consensus
    verification, chain-state authority, or payout authorization.
    """

    def __init__(
        self,
        block_fetcher: Callable[[str], Any],
        transaction_fetcher: Callable[[str], Any],
    ):
        if not callable(block_fetcher) or not callable(transaction_fetcher):
            raise TypeError("zerochain_insight_fetchers_required")
        self._block_fetcher = block_fetcher
        self._transaction_fetcher = transaction_fetcher

    def get_block(self, block_hash: str) -> ScannedBlock:
        if (
            not isinstance(block_hash, str)
            or len(block_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in block_hash)
        ):
            raise ValueError("zerochain_insight_block_hash_invalid")

        raw_block = _object(
            self._block_fetcher(block_hash),
            "zerochain_insight_block_invalid",
        )
        returned_hash = raw_block.get("hash")
        if not isinstance(returned_hash, str) or returned_hash.lower() != block_hash.lower():
            raise ZeroChainInsightReadError("zerochain_insight_block_hash_mismatch")
        height = raw_block.get("height")
        confirmations = raw_block.get("confirmations")
        if type(height) is not int or height < 0:
            raise ZeroChainInsightReadError("zerochain_insight_block_height_invalid")
        if type(confirmations) is not int or confirmations < 1:
            raise ZeroChainInsightReadError("zerochain_insight_block_not_confirmed")
        if raw_block.get("isMainChain") is not True:
            raise ZeroChainInsightReadError("zerochain_insight_block_not_main_chain")

        txids = raw_block.get("tx")
        if not isinstance(txids, list) or not txids:
            raise ZeroChainInsightReadError("zerochain_insight_block_transactions_invalid")

        transactions = []
        seen_txids = set()
        for txid in txids:
            if (
                not isinstance(txid, str)
                or len(txid) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in txid)
            ):
                raise ZeroChainInsightReadError("zerochain_insight_txid_invalid")
            normalized_txid = txid.lower()
            if normalized_txid in seen_txids:
                raise ZeroChainInsightReadError("zerochain_insight_duplicate_txid")
            seen_txids.add(normalized_txid)

            tx = _object(
                self._transaction_fetcher(normalized_txid),
                "zerochain_insight_transaction_invalid",
            )
            returned_txid = tx.get("txid")
            if not isinstance(returned_txid, str) or returned_txid.lower() != normalized_txid:
                raise ZeroChainInsightReadError("zerochain_insight_transaction_hash_mismatch")
            tx_block_hash = tx.get("blockhash")
            if not isinstance(tx_block_hash, str) or tx_block_hash.lower() != block_hash.lower():
                raise ZeroChainInsightReadError("zerochain_insight_transaction_block_mismatch")
            tx_confirmations = tx.get("confirmations")
            if type(tx_confirmations) is not int or tx_confirmations < 1:
                raise ZeroChainInsightReadError("zerochain_insight_transaction_not_confirmed")

            raw_inputs = tx.get("vin")
            raw_outputs = tx.get("vout")
            if not isinstance(raw_inputs, list) or not isinstance(raw_outputs, list):
                raise ZeroChainInsightReadError("zerochain_insight_transaction_io_invalid")

            inputs = []
            for item in raw_inputs:
                item = _object(item, "zerochain_insight_input_invalid")
                if "coinbase" in item:
                    inputs.append(ScannedInput(None, None, True))
                else:
                    prev_txid = item.get("txid")
                    prev_index = item.get("vout")
                    if (
                        not isinstance(prev_txid, str)
                        or len(prev_txid) != 64
                        or any(c not in "0123456789abcdefABCDEF" for c in prev_txid)
                        or type(prev_index) is not int
                        or prev_index < 0
                    ):
                        raise ZeroChainInsightReadError("zerochain_insight_prevout_invalid")
                    inputs.append(ScannedInput(prev_txid.lower(), prev_index, False))

            outputs = []
            seen_indexes = set()
            for item in raw_outputs:
                item = _object(item, "zerochain_insight_output_invalid")
                index = item.get("n")
                if type(index) is not int or index < 0 or index in seen_indexes:
                    raise ZeroChainInsightReadError("zerochain_insight_output_index_invalid")
                seen_indexes.add(index)
                script = _object(
                    item.get("scriptPubKey"),
                    "zerochain_insight_output_script_invalid",
                )
                script_hex = script.get("hex")
                if (
                    not isinstance(script_hex, str)
                    or len(script_hex) % 2
                    or any(c not in "0123456789abcdefABCDEF" for c in script_hex)
                ):
                    raise ZeroChainInsightReadError("zerochain_insight_output_script_hex_invalid")
                addresses = script.get("addresses", [])
                if not isinstance(addresses, list) or any(not isinstance(a, str) for a in addresses):
                    raise ZeroChainInsightReadError("zerochain_insight_output_addresses_invalid")
                outputs.append(
                    ScannedOutput(
                        output_index=index,
                        amount_units=_amount_units(item.get("value")),
                        script_hex=script_hex.lower(),
                        address=addresses[0] if len(addresses) == 1 else None,
                    )
                )

            transactions.append(
                ScannedTransaction(
                    txid=normalized_txid,
                    inputs=tuple(inputs),
                    outputs=tuple(sorted(outputs, key=lambda output: output.output_index)),
                )
            )

        previous_hash = raw_block.get("previousblockhash")
        if previous_hash is not None and (
            not isinstance(previous_hash, str)
            or len(previous_hash) != 64
            or any(c not in "0123456789abcdefABCDEF" for c in previous_hash)
        ):
            raise ZeroChainInsightReadError("zerochain_insight_previous_hash_invalid")

        return ScannedBlock(
            block_hash=block_hash.lower(),
            height=height,
            confirmations=confirmations,
            previous_block_hash=previous_hash.lower() if previous_hash else None,
            transactions=tuple(transactions),
        )
