"""Re-verify a routed contract event against a fresh canonical block read.

The verifier is intentionally read-only. It proves that the candidate still
matches the active-chain block and exact transaction outputs at the configured
confirmation threshold. It does not authorize execution or mutate contract
state.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .chain_reader import ZeroChainBlockReader, ZeroChainBlockReadError
from .contract_event_router import ContractEventCandidate, ContractEventRoutingError


class ContractEventVerificationError(ValueError):
    """Raised when a candidate cannot be re-verified against ZeroChain."""


@dataclass(frozen=True)
class VerifiedContractEvent:
    candidate: ContractEventCandidate
    confirmations: int


class BlockReader(Protocol):
    def get_block_by_hash(
        self, block_hash: str, *, min_confirmations: int = 1
    ):
        ...


class ContractEventVerifier:
    """Freshly verify a candidate against the active canonical chain."""

    def __init__(
        self,
        reader: BlockReader | ZeroChainBlockReader,
        *,
        min_confirmations: int = 2,
    ):
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("contract_event_min_confirmations_invalid")
        self.reader = reader
        self.min_confirmations = min_confirmations

    def verify(self, candidate: ContractEventCandidate) -> VerifiedContractEvent:
        if not isinstance(candidate, ContractEventCandidate):
            raise ContractEventVerificationError("contract_event_candidate_required")
        if candidate.operation != "EVENT":
            raise ContractEventVerificationError("contract_event_operation_invalid")
        if candidate.event_id != f"{candidate.txid}:{candidate.output_index}":
            raise ContractEventVerificationError("contract_event_identity_invalid")

        try:
            block = self.reader.get_block_by_hash(
                candidate.block_hash,
                min_confirmations=self.min_confirmations,
            )
        except (ZeroChainBlockReadError, ValueError) as exc:
            raise ContractEventVerificationError(str(exc)) from exc

        if block.block_hash != candidate.block_hash:
            raise ContractEventVerificationError("contract_event_block_hash_mismatch")
        if block.height != candidate.block_height:
            raise ContractEventVerificationError("contract_event_block_height_mismatch")
        if block.confirmations < self.min_confirmations:
            raise ContractEventVerificationError("contract_event_finality_insufficient")
        if candidate.transaction_index >= len(block.transactions):
            raise ContractEventVerificationError("contract_event_transaction_missing")

        tx = block.transactions[candidate.transaction_index]
        if tx.txid != candidate.txid:
            raise ContractEventVerificationError("contract_event_transaction_mismatch")

        markers = [output for output in tx.outputs if output.has_contract_marker]
        if len(markers) != 1:
            raise ContractEventVerificationError("contract_event_marker_ambiguous")
        metadata = markers[0].contract_metadata
        if metadata is None:
            raise ContractEventVerificationError("contract_event_metadata_invalid")
        expected_metadata = {
            "operation": "EVENT",
            "contract_id": candidate.contract_id,
            "protocol_version": candidate.protocol_version,
            "sequence": candidate.sequence,
        }
        if metadata != expected_metadata:
            raise ContractEventVerificationError("contract_event_metadata_mismatch")

        matching_outputs = [
            output for output in tx.outputs
            if output.output_index == candidate.output_index
        ]
        if len(matching_outputs) != 1:
            raise ContractEventVerificationError("contract_event_output_missing")
        output = matching_outputs[0]
        if output.address != candidate.recipient:
            raise ContractEventVerificationError("contract_event_recipient_mismatch")
        if output.amount_units != candidate.amount_units or output.amount_units <= 0:
            raise ContractEventVerificationError("contract_event_amount_mismatch")

        return VerifiedContractEvent(
            candidate=candidate,
            confirmations=block.confirmations,
        )
