"""Strict parser for ZeroChain getblock(height, 2) responses.

This is a read-only parsing primitive for an isolated block-scan proof of
concept. It does not fetch blocks, persist an index, identify matrix events,
or authorize any transaction.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


_HEX_256 = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_BYTES = re.compile(r"^(?:[0-9a-fA-F]{2})*$")
MAX_MONEY_UNITS = (2**63) - 1


class ZeroChainBlockParseError(ValueError):
    """Raised when a verbose ZeroChain block response is malformed."""


@dataclass(frozen=True)
class ScannedInput:
    txid: str | None
    output_index: int | None
    coinbase: bool


@dataclass(frozen=True)
class ScannedOutput:
    output_index: int
    amount_units: int
    script_hex: str
    address: str | None

    @property
    def is_op_return(self) -> bool:
        return self.script_hex.startswith("6a")


@dataclass(frozen=True)
class ScannedTransaction:
    txid: str
    inputs: tuple[ScannedInput, ...]
    outputs: tuple[ScannedOutput, ...]


@dataclass(frozen=True)
class ScannedBlock:
    block_hash: str
    height: int
    confirmations: int
    previous_block_hash: str | None
    transactions: tuple[ScannedTransaction, ...]


def _mapping(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ZeroChainBlockParseError(code)
    return value


def _integer(value: Any, code: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ZeroChainBlockParseError(code)
    return value


def _hash(value: Any, code: str) -> str:
    if not isinstance(value, str) or not _HEX_256.fullmatch(value):
        raise ZeroChainBlockParseError(code)
    return value.lower()


def parse_verbose_block(payload: Any) -> ScannedBlock:
    """Parse a canonical verbose block response (getblock <height> 2).

    The caller remains responsible for obtaining the block from a trusted
    node and comparing the returned hash/height with its canonical chain tip.
    """
    block = _mapping(payload, "zerochain_block_invalid")
    block_hash = _hash(block.get("hash"), "zerochain_block_hash_invalid")
    height = _integer(block.get("height"), "zerochain_block_height_invalid")
    confirmations = _integer(
        block.get("confirmations"),
        "zerochain_block_confirmations_invalid",
        minimum=1,
    )

    previous = block.get("previousblockhash")
    previous_hash = (
        _hash(previous, "zerochain_previous_block_hash_invalid")
        if previous is not None
        else None
    )

    raw_transactions = block.get("tx")
    if not isinstance(raw_transactions, list) or not raw_transactions:
        raise ZeroChainBlockParseError("zerochain_block_transactions_invalid")

    transactions: list[ScannedTransaction] = []
    seen_txids: set[str] = set()
    for raw_tx in raw_transactions:
        tx = _mapping(raw_tx, "zerochain_transaction_invalid")
        txid = _hash(tx.get("txid"), "zerochain_txid_invalid")
        if txid in seen_txids:
            raise ZeroChainBlockParseError("zerochain_duplicate_txid")
        seen_txids.add(txid)

        raw_inputs = tx.get("vin")
        raw_outputs = tx.get("vout")
        if not isinstance(raw_inputs, list) or not isinstance(raw_outputs, list):
            raise ZeroChainBlockParseError("zerochain_transaction_io_invalid")

        inputs: list[ScannedInput] = []
        for raw_input in raw_inputs:
            item = _mapping(raw_input, "zerochain_input_invalid")
            if "coinbase" in item:
                if not isinstance(item["coinbase"], str):
                    raise ZeroChainBlockParseError("zerochain_coinbase_input_invalid")
                inputs.append(ScannedInput(None, None, True))
                continue

            prev_txid = _hash(item.get("txid"), "zerochain_prev_txid_invalid")
            prev_index = _integer(
                item.get("vout"), "zerochain_prevout_index_invalid"
            )
            inputs.append(ScannedInput(prev_txid, prev_index, False))

        outputs: list[ScannedOutput] = []
        seen_indexes: set[int] = set()
        for raw_output in raw_outputs:
            output = _mapping(raw_output, "zerochain_output_invalid")
            output_index = _integer(
                output.get("n"), "zerochain_output_index_invalid"
            )
            if output_index in seen_indexes:
                raise ZeroChainBlockParseError("zerochain_duplicate_output_index")
            seen_indexes.add(output_index)

            amount_units = _integer(
                output.get("valueZat"), "zerochain_output_amount_invalid"
            )
            if amount_units > MAX_MONEY_UNITS:
                raise ZeroChainBlockParseError("zerochain_output_amount_invalid")

            script = _mapping(
                output.get("scriptPubKey"), "zerochain_output_script_invalid"
            )
            script_hex = script.get("hex")
            if not isinstance(script_hex, str) or not _HEX_BYTES.fullmatch(script_hex):
                raise ZeroChainBlockParseError("zerochain_output_script_hex_invalid")

            addresses = script.get("addresses")
            address = None
            if addresses is not None:
                if (
                    not isinstance(addresses, list)
                    or any(not isinstance(entry, str) for entry in addresses)
                ):
                    raise ZeroChainBlockParseError("zerochain_output_addresses_invalid")
                if len(addresses) == 1:
                    address = addresses[0]

            outputs.append(
                ScannedOutput(
                    output_index=output_index,
                    amount_units=amount_units,
                    script_hex=script_hex.lower(),
                    address=address,
                )
            )

        transactions.append(
            ScannedTransaction(
                txid=txid,
                inputs=tuple(inputs),
                outputs=tuple(sorted(outputs, key=lambda output: output.output_index)),
            )
        )

    return ScannedBlock(
        block_hash=block_hash,
        height=height,
        confirmations=confirmations,
        previous_block_hash=previous_hash,
        transactions=tuple(transactions),
    )
