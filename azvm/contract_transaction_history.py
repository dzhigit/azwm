"""Rebuild a contract's complete transaction sequence from canonical ZeroChain.

This is intentionally read-only and stateless. It does not create an index,
cursor, database, snapshot, or contract ledger. Each call reads the requested
canonical range again from the activation boundary.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .chain_reader import ZeroChainBlockReader
from .contract_transaction import (
    ContractTransaction,
    extract_contract_transaction,
)


_CONTRACT_ID_TOKEN = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")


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
        activation_txid: str,
        activation_transaction_index: int,
    ) -> tuple[LocatedContractTransaction, ...]:
        """Re-read the complete contract chain slice in canonical order.

        Operation-specific verifiers validate their own sequence domains.
        The start block and parent hash must come from canonical activation;
        the exact REGISTER txid and transaction index pin the activation
        position inside that block. Contract-looking transactions before that
        position are ignored, so copied markers earlier in the activation
        block cannot enter this contract's history. No recent-range shortcut
        is permitted: missing earlier operations would change truth.
        """
        if not isinstance(contract_id, str) or not _CONTRACT_ID_TOKEN.fullmatch(contract_id):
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
        if (
            not isinstance(activation_txid, str)
            or len(activation_txid) != 64
            or any(c not in "0123456789abcdefABCDEF" for c in activation_txid)
        ):
            raise ValueError("contract_transaction_activation_txid_invalid")
        if type(activation_transaction_index) is not int or activation_transaction_index < 0:
            raise ValueError("contract_transaction_activation_index_invalid")

        tip_reader = getattr(self.reader, "get_confirmed_tip_height", None)
        if not callable(tip_reader):
            raise ContractTransactionHistoryError(
                "contract_transaction_history_confirmed_tip_unavailable"
            )
        try:
            tip_before = tip_reader(min_confirmations=self.min_confirmations)
        except Exception as exc:
            raise ContractTransactionHistoryError(str(exc)) from exc
        if type(tip_before) is not int or tip_before < 0:
            raise ContractTransactionHistoryError(
                "contract_transaction_history_confirmed_tip_invalid"
            )
        if end_height != tip_before:
            raise ContractTransactionHistoryError(
                "contract_transaction_history_tip_mismatch"
            )

        max_blocks = getattr(self.reader, "max_blocks", None)
        if type(max_blocks) is not int or max_blocks < 1:
            raise ContractTransactionHistoryError(
                "contract_transaction_history_batch_limit_invalid"
            )
        canonical_hash_reader = getattr(
            self.reader, "get_canonical_block_hash", None
        )
        if not callable(canonical_hash_reader):
            raise ContractTransactionHistoryError(
                "contract_transaction_history_canonical_hash_unavailable"
            )

        located: list[LocatedContractTransaction] = []
        seen_txids: set[str] = set()
        block_hashes: list[tuple[int, str]] = []
        activation_seen = False
        expected_height = start_height
        expected_parent = expected_previous_hash.lower()

        while expected_height <= end_height:
            chunk_end = min(end_height, expected_height + max_blocks - 1)
            try:
                blocks = self.reader.get_blocks(
                    expected_height,
                    chunk_end,
                    min_confirmations=self.min_confirmations,
                    expected_previous_hash=expected_parent,
                )
            except Exception as exc:
                raise ContractTransactionHistoryError(str(exc)) from exc

            expected_count = chunk_end - expected_height + 1
            if len(blocks) != expected_count:
                raise ContractTransactionHistoryError(
                    "contract_transaction_history_incomplete"
                )

            for block in blocks:
                if (
                    block.height != expected_height
                    or block.previous_block_hash != expected_parent
                    or block.confirmations < self.min_confirmations
                ):
                    raise ContractTransactionHistoryError(
                        "contract_transaction_history_chain_invalid"
                    )
                for transaction_index, raw_tx in enumerate(block.transactions):
                    if block.height == start_height:
                        if transaction_index < activation_transaction_index:
                            continue
                        if transaction_index == activation_transaction_index:
                            if raw_tx.txid.lower() != activation_txid.lower():
                                raise ContractTransactionHistoryError(
                                    "contract_transaction_history_activation_mismatch"
                                )
                            activation_position = True
                        else:
                            activation_position = False
                    else:
                        activation_position = False

                    try:
                        parsed = extract_contract_transaction(
                            raw_tx, contract_id=contract_id
                        )
                    except ValueError as exc:
                        raise ContractTransactionHistoryError(str(exc)) from exc
                    if parsed is None:
                        if activation_position:
                            raise ContractTransactionHistoryError(
                                "contract_transaction_history_activation_marker_missing"
                            )
                        continue
                    if activation_position:
                        if (
                            parsed.operation != "REGISTER"
                            or parsed.protocol_version != 1
                            or parsed.sequence != 1
                        ):
                            raise ContractTransactionHistoryError(
                                "contract_transaction_history_activation_invalid"
                            )
                        activation_seen = True
                    if parsed.txid in seen_txids:
                        raise ContractTransactionHistoryError(
                            "contract_transaction_history_duplicate_txid"
                        )
                    seen_txids.add(parsed.txid)
                    located.append(LocatedContractTransaction(
                        block_height=block.height,
                        block_hash=block.block_hash,
                        transaction_index=transaction_index,
                        transaction=parsed,
                    ))
                block_hashes.append((block.height, block.block_hash))
                expected_height += 1
                expected_parent = block.block_hash

        if not activation_seen:
            raise ContractTransactionHistoryError(
                "contract_transaction_history_activation_not_found"
            )

        # A later chunk can be read after an earlier chunk has been reorganized.
        # Re-check every height against the active chain after the full replay.
        for height, expected_hash in block_hashes:
            try:
                canonical_hash = canonical_hash_reader(height)
            except Exception as exc:
                raise ContractTransactionHistoryError(str(exc)) from exc
            if (
                not isinstance(canonical_hash, str)
                or len(canonical_hash) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in canonical_hash)
                or canonical_hash.lower() != expected_hash
            ):
                raise ContractTransactionHistoryError(
                    "contract_transaction_history_block_not_canonical"
                )

        try:
            tip_after = tip_reader(min_confirmations=self.min_confirmations)
        except Exception as exc:
            raise ContractTransactionHistoryError(str(exc)) from exc
        if type(tip_after) is not int or tip_after < 0:
            raise ContractTransactionHistoryError(
                "contract_transaction_history_confirmed_tip_invalid"
            )
        if tip_after != tip_before:
            raise ContractTransactionHistoryError(
                "contract_transaction_history_confirmed_tip_changed"
            )

        return tuple(located)
