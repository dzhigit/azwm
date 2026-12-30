"""Rebuild a contract's complete transaction sequence from canonical ZeroChain.

This is intentionally read-only and stateless. It does not create an index,
cursor, database, snapshot, or contract ledger. Each call reads the requested
canonical range again from the activation boundary.
"""
from __future__ import annotations

from dataclasses import dataclass

from .chain_reader import ZeroChainBlockReader
from .contract_transaction import (
    ContractTransaction,
    ContractTransactionParseError,
    extract_contract_transaction,
)


class ContractTransactionHistoryError(ValueError):
    """Raised when a complete contract transaction sequence cannot be proven."""


@dataclass(frozen=True)
class LocatedContractTransaction:
    block_height: int
    block_hash: str
    transaction_index: int
    transaction: ContractTransaction


class ContractTransactionHistoryReader:
    """Read one contract's own transactions directly from canonical ZeroChain."""

    def __init__(
        self,
        reader: ZeroChainBlockReader,
        *,
        min_confirmations: int = 2,
    ):
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("contract_transaction_min_confirmations_invalid")
        self.reader = reader
        self.min_confirmations = min_confirmations

    def load(
        self,
        *,
        contract_id: str,
        start_height: int,
        end_height: int,
        expected_previous_hash: str,
        first_sequence: int = 1,
    ) -> tuple[LocatedContractTransaction, ...]:
        """Re-read the complete contract chain slice and validate its sequence.

        The start boundary and parent hash must come from the contract's
        canonical activation/registration transaction. No recent-range
        shortcut is permitted: missing earlier operations would change truth.
        """
        if not isinstance(contract_id, str) or not contract_id.strip():
            raise ValueError("contract_transaction_contract_id_invalid")
        if type(start_height) is not int or start_height < 0:
            raise ValueError("contract_transaction_start_height_invalid")
        if type(end_height) is not int or end_height < start_height:
            raise ValueError("contract_transaction_range_invalid")
        if (
            not isinstance(expected_previous_hash, str)
            or len(expected_previous_hash) != 64
            or any(c not in "0123456789abcdefABCDEF" for c in expected_previous_hash)
        ):
            raise ValueError("contract_transaction_parent_hash_invalid")
        if type(first_sequence) is not int or first_sequence < 1:
            raise ValueError("contract_transaction_first_sequence_invalid")

        try:
            blocks = self.reader.get_blocks(
                start_height,
                end_height,
                min_confirmations=self.min_confirmations,
                expected_previous_hash=expected_previous_hash,
            )
        except (ValueError, RuntimeError) as exc:
            raise ContractTransactionHistoryError(str(exc)) from exc

        located: list[LocatedContractTransaction] = []
        expected_sequence = first_sequence
        seen_txids: set[str] = set()

        for block in blocks:
            for transaction_index, raw_tx in enumerate(block.transactions):
                try:
                    parsed = extract_contract_transaction(
                        raw_tx, contract_id=contract_id
                    )
                except (ValueError, ContractTransactionParseError) as exc:
                    raise ContractTransactionHistoryError(str(exc)) from exc
                if parsed is None:
                    continue
                if parsed.txid in seen_txids:
                    raise ContractTransactionHistoryError(
                        "contract_transaction_history_duplicate_txid"
                    )
                if parsed.sequence != expected_sequence:
                    raise ContractTransactionHistoryError(
                        "contract_transaction_history_sequence_invalid"
                    )
                seen_txids.add(parsed.txid)
                located.append(LocatedContractTransaction(
                    block_height=block.height,
                    block_hash=block.block_hash,
                    transaction_index=transaction_index,
                    transaction=parsed,
                ))
                expected_sequence += 1

        return tuple(located)
