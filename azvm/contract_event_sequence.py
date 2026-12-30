"""Read-only replay and sequence checks for verified contract events.

The caller must supply accepted events freshly reconstructed from confirmed,
canonical ZeroChain blocks. This module deliberately keeps no cursor, journal,
or independent history and never executes contract code.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from .contract_event_verifier import VerifiedContractEvent


class ContractEventSequenceError(ValueError):
    """Raised when the supplied chain-derived sequence view is inconsistent."""


class SequenceDisposition(str, Enum):
    ACCEPT = "accept"
    DUPLICATE = "duplicate"
    GAP = "gap"
    STALE = "stale"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class ContractEventSequenceDecision:
    disposition: SequenceDisposition
    expected_sequence: int
    candidate_sequence: int
    event_id: str
    reason: str


class ContractEventSequenceGuard:
    """Evaluate replay/sequence status without mutating state.

    accepted_events must be the complete, confirmed, canonical event history
    for this contract and protocol version, rebuilt from ZeroChain at the
    time of evaluation. It must not be a locally persisted cursor or cache.
    """

    def evaluate(
        self,
        candidate: VerifiedContractEvent,
        *,
        accepted_events: Iterable[VerifiedContractEvent],
        first_sequence: int = 1,
    ) -> ContractEventSequenceDecision:
        if not isinstance(candidate, VerifiedContractEvent):
            raise ContractEventSequenceError("contract_event_verified_candidate_required")
        if type(first_sequence) is not int or first_sequence < 0:
            raise ContractEventSequenceError("contract_event_first_sequence_invalid")

        current = candidate.candidate
        if current.sequence < first_sequence:
            raise ContractEventSequenceError("contract_event_candidate_sequence_invalid")

        by_sequence: dict[int, str] = {}
        by_event_id: dict[str, int] = {}
        accepted = tuple(accepted_events)

        for item in accepted:
            if not isinstance(item, VerifiedContractEvent):
                raise ContractEventSequenceError("contract_event_chain_history_invalid")
            event = item.candidate
            if (
                event.contract_id != current.contract_id
                or event.protocol_version != current.protocol_version
                or event.operation != "EVENT"
            ):
                raise ContractEventSequenceError("contract_event_chain_history_scope_mismatch")
            if (
                event.event_id != f"{event.txid}:{event.output_index}"
                or event.sequence < first_sequence
            ):
                raise ContractEventSequenceError("contract_event_chain_history_identity_invalid")
            prior_id = by_sequence.get(event.sequence)
            if prior_id is not None and prior_id != event.event_id:
                raise ContractEventSequenceError("contract_event_chain_history_sequence_conflict")
            prior_sequence = by_event_id.get(event.event_id)
            if prior_sequence is not None:
                raise ContractEventSequenceError("contract_event_chain_history_duplicate_event_id")
            by_sequence[event.sequence] = event.event_id
            by_event_id[event.event_id] = event.sequence

        # An exact event already present in canonical history is an idempotent
        # replay, even if a caller retried it after losing the prior response.
        if current.event_id in by_event_id:
            return ContractEventSequenceDecision(
                SequenceDisposition.DUPLICATE,
                self._next_sequence(by_sequence, first_sequence),
                current.sequence,
                current.event_id,
                "event_id_already_confirmed",
            )

        expected = self._next_sequence(by_sequence, first_sequence)
        existing_id = by_sequence.get(current.sequence)
        if existing_id is not None and current.sequence == max(by_sequence):
            return ContractEventSequenceDecision(
                SequenceDisposition.CONFLICT, expected, current.sequence,
                current.event_id, "sequence_already_used_by_another_event",
            )
        if current.sequence < expected:
            return ContractEventSequenceDecision(
                SequenceDisposition.STALE, expected, current.sequence,
                current.event_id, "candidate_sequence_is_older_than_chain_state",
            )
        if current.sequence > expected:
            return ContractEventSequenceDecision(
                SequenceDisposition.GAP, expected, current.sequence,
                current.event_id, "candidate_sequence_skips_chain_state",
            )
        return ContractEventSequenceDecision(
            SequenceDisposition.ACCEPT, expected, current.sequence,
            current.event_id, "next_chain_sequence",
        )

    @staticmethod
    def _next_sequence(by_sequence: dict[int, str], first_sequence: int) -> int:
        expected = first_sequence
        while expected in by_sequence:
            expected += 1
        # A gap in the reconstructed history makes the snapshot unsafe:
        # do not infer a valid next sequence from a later event.
        if any(sequence > expected for sequence in by_sequence):
            raise ContractEventSequenceError("contract_event_chain_history_gap")
        return expected
