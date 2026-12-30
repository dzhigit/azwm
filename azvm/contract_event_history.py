"""Rebuild verified contract-event history from a canonical ZeroChain range.

No history, cursor, or replay state is persisted here. The requested range must
start at the contract's activation boundary and be anchored to its canonical
parent hash; callers should supply the deployment/registration boundary.
"""
from __future__ import annotations

from .chain_buffer import BufferedTransaction
from .chain_reader import ZeroChainBlockReader
from .contract_event_router import ContractEventCandidateRouter
from .contract_event_verifier import (
    ContractEventVerificationError,
    ContractEventVerifier,
    VerifiedContractEvent,
)
from .registry import ContractAddressRegistry


class ContractEventHistoryError(ValueError):
    """Raised when a complete canonical contract history cannot be rebuilt."""


class ContractEventHistoryProvider:
    """Load a bounded, chain-derived event history for one contract."""

    def __init__(
        self,
        reader: ZeroChainBlockReader,
        registry: ContractAddressRegistry,
        *,
        chain: str,
        network: str,
        min_confirmations: int = 2,
    ):
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("contract_event_history_min_confirmations_invalid")
        self.reader = reader
        self.router = ContractEventCandidateRouter(
            registry, chain=chain, network=network
        )
        self.verifier = ContractEventVerifier(
            reader, min_confirmations=min_confirmations
        )
        self.min_confirmations = min_confirmations

    def confirmed_tip_height(self) -> int:
        """Return the latest height that meets this provider's finality floor."""
        getter = getattr(self.reader, "get_confirmed_tip_height", None)
        if not callable(getter):
            raise ContractEventHistoryError("contract_event_confirmed_tip_unavailable")
        try:
            return getter(min_confirmations=self.min_confirmations)
        except (ValueError, RuntimeError) as exc:
            raise ContractEventHistoryError(str(exc)) from exc

    def load(
        self,
        *,
        contract_id: str,
        start_height: int,
        end_height: int,
        expected_previous_hash: str,
    ) -> tuple[VerifiedContractEvent, ...]:
        """Reconstruct all verified EVENTs in an anchored canonical range.

        start_height must be the contract's activation block (or an earlier
        known boundary), not an arbitrary recent height. expected_previous_hash
        anchors the first block to the known canonical parent. A caller must
        re-run this read before every sequence decision; the result is a
        transient snapshot, not a durable checkpoint.
        """
        if not isinstance(contract_id, str) or not contract_id.strip():
            raise ValueError("contract_event_history_contract_id_invalid")
        if type(start_height) is not int or start_height < 0:
            raise ValueError("contract_event_history_start_height_invalid")
        if type(end_height) is not int or end_height < start_height:
            raise ValueError("contract_event_history_range_invalid")
        if (
            not isinstance(expected_previous_hash, str)
            or len(expected_previous_hash) != 64
            or any(c not in "0123456789abcdefABCDEF" for c in expected_previous_hash)
        ):
            raise ValueError("contract_event_history_parent_hash_invalid")

        try:
            blocks = self.reader.get_blocks(
                start_height,
                end_height,
                min_confirmations=self.min_confirmations,
                expected_previous_hash=expected_previous_hash,
            )
        except (ValueError, RuntimeError) as exc:
            raise ContractEventHistoryError(str(exc)) from exc

        verified: list[VerifiedContractEvent] = []
        seen_event_ids: set[str] = set()
        seen_sequences: set[int] = set()

        for block in blocks:
            for transaction_index, transaction in enumerate(block.transactions):
                buffered = BufferedTransaction(
                    block_height=block.height,
                    block_hash=block.block_hash,
                    transaction_index=transaction_index,
                    transaction=transaction,
                )
                try:
                    candidate = self.router.route(buffered)
                    if candidate is None or candidate.contract_id != contract_id:
                        continue
                    event = self.verifier.verify(candidate)
                except (ValueError, RuntimeError) as exc:
                    raise ContractEventHistoryError(str(exc)) from exc

                if event.candidate.event_id in seen_event_ids:
                    raise ContractEventHistoryError(
                        "contract_event_history_duplicate_event_id"
                    )
                if event.candidate.sequence in seen_sequences:
                    raise ContractEventHistoryError(
                        "contract_event_history_duplicate_sequence"
                    )
                seen_event_ids.add(event.candidate.event_id)
                seen_sequences.add(event.candidate.sequence)
                verified.append(event)

        # Preserve canonical block/transaction order. Sequence validation is
        # deliberately delegated to ContractEventSequenceGuard.
        return tuple(verified)
