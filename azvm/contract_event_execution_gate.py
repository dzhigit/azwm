"""Final, synchronous authorization gate before a contract side effect.

The gate rebuilds canonical history, requires the candidate to be the current
contract-event tip, checks sequence continuity, and performs one last fresh
block verification immediately before invoking the supplied callback.

This narrows (but cannot make atomic) the chain-read / external-side-effect
race. Callbacks must be synchronous and idempotent by event_id. No state,
cursor, ledger, or payout is persisted by this module.
"""
from __future__ import annotations

import inspect
from typing import Callable, TypeVar

from .contract_event_history import ContractEventHistoryProvider, ContractEventHistoryError
from .contract_event_router import ContractEventCandidate
from .contract_event_sequence import (
    ContractEventSequenceError,
    ContractEventSequenceGuard,
    SequenceDisposition,
)
from .contract_event_verifier import (
    ContractEventVerificationError,
    VerifiedContractEvent,
)

T = TypeVar("T")


class ContractEventExecutionGateError(ValueError):
    """Raised when an event is not safe to pass to a side-effect callback."""


class ContractEventExecutionGate:
    """Run a synchronous effect only for the verified canonical chain tip."""

    def __init__(
        self,
        history: ContractEventHistoryProvider,
        sequence_guard: ContractEventSequenceGuard | None = None,
    ):
        self.history = history
        self.sequence_guard = sequence_guard or ContractEventSequenceGuard()

    def run_if_authorized(
        self,
        candidate: ContractEventCandidate,
        *,
        start_height: int,
        end_height: int,
        expected_previous_hash: str,
        effect: Callable[[VerifiedContractEvent], T],
        first_sequence: int = 1,
    ) -> T:
        """Rebuild history and invoke effect only after final fresh verification.

        The range must cover the contract activation boundary through the
        current confirmed tip. The candidate must be the last EVENT in that
        rebuilt history; an event followed by another event is no longer the
        execution tip. The callback must not be async and should use event_id
        as its idempotency key for any external effect.
        """
        if not isinstance(candidate, ContractEventCandidate):
            raise ContractEventExecutionGateError("contract_event_candidate_required")
        if not callable(effect):
            raise ContractEventExecutionGateError("contract_event_effect_required")
        if inspect.iscoroutinefunction(effect) or inspect.iscoroutinefunction(
            getattr(effect, "__call__", None)
        ):
            raise ContractEventExecutionGateError("contract_event_effect_must_be_synchronous")

        try:
            if self.history.confirmed_tip_height() != end_height:
                raise ContractEventExecutionGateError("contract_event_history_tip_not_current")
            rebuilt = self.history.load(
                contract_id=candidate.contract_id,
                start_height=start_height,
                end_height=end_height,
                expected_previous_hash=expected_previous_hash,
            )
        except (ContractEventHistoryError, ValueError) as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc

        try:
            if self.history.confirmed_tip_height() != end_height:
                raise ContractEventExecutionGateError("contract_event_chain_tip_changed_during_scan")
        except ContractEventHistoryError as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc

        matches = [
            item for item in rebuilt
            if item.candidate.event_id == candidate.event_id
        ]
        if len(matches) != 1 or matches[0].candidate != candidate:
            raise ContractEventExecutionGateError("contract_event_candidate_not_in_canonical_history")
        if not rebuilt or rebuilt[-1].candidate != candidate:
            raise ContractEventExecutionGateError("contract_event_candidate_not_chain_tip")

        verified = matches[0]
        try:
            decision = self.sequence_guard.evaluate(
                verified,
                accepted_events=rebuilt[:-1],
                first_sequence=first_sequence,
            )
        except ContractEventSequenceError as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc
        if decision.disposition is not SequenceDisposition.ACCEPT:
            raise ContractEventExecutionGateError(
                f"contract_event_sequence_{decision.disposition.value}"
            )

        # Last read is deliberately adjacent to the synchronous effect call.
        # A chain can still reorganize after this read; ZeroChain cannot make
        # an external callback atomic with consensus.
        try:
            final_verified = self.history.verifier.verify(candidate)
        except (ContractEventVerificationError, ValueError) as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc

        if final_verified.candidate != candidate:
            raise ContractEventExecutionGateError("contract_event_final_verification_mismatch")
        try:
            if self.history.confirmed_tip_height() != end_height:
                raise ContractEventExecutionGateError("contract_event_chain_tip_changed_before_effect")
        except ContractEventHistoryError as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc

        result = effect(final_verified)
        if hasattr(result, "__await__"):
            close = getattr(result, "close", None)
            if callable(close):
                close()
            raise ContractEventExecutionGateError("contract_event_effect_must_be_synchronous")
        return result
