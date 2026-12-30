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
from .contract_event_authorization import (
    ContractEventSenderAuthorizer,
    ContractEventSenderAuthorizationError,
)
from .contract_signer_policy import (
    ContractSignerPolicyRegistry,
    ContractSignerPolicyError,
)
from .insight_deltas_reader import (
    ZeroChainInsightDeltasReader,
    ZeroChainInsightDeltasError,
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
        *,
        sender_authorizer: ContractEventSenderAuthorizer | None = None,
        signer_policy_registry: ContractSignerPolicyRegistry | None = None,
        insight_deltas_reader: ZeroChainInsightDeltasReader | None = None,
        policy_anchor_verifier: Callable[[ContractEventCandidate, dict], bool] | None = None,
    ):
        self.history = history
        self.sequence_guard = sequence_guard or ContractEventSequenceGuard()
        configured = (
            sender_authorizer is not None,
            signer_policy_registry is not None,
            insight_deltas_reader is not None,
            policy_anchor_verifier is not None,
        )
        if any(configured) and not all(configured):
            raise ValueError("contract_event_sender_authorization_dependencies_incomplete")
        self.sender_authorizer = sender_authorizer
        self.signer_policy_registry = signer_policy_registry
        self.insight_deltas_reader = insight_deltas_reader
        self.policy_anchor_verifier = policy_anchor_verifier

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

        # Sender authorization is mandatory before any effect. The policy is
        # local immutable metadata today; callers must separately ensure its
        # hash/version is anchored by the contract's verified registration.
        if (
            self.sender_authorizer is None
            or self.signer_policy_registry is None
            or self.insight_deltas_reader is None
            or self.policy_anchor_verifier is None
        ):
            raise ContractEventExecutionGateError(
                "contract_event_sender_authorization_unconfigured"
            )
        try:
            policy = self.signer_policy_registry.resolve(
                contract_id=candidate.contract_id,
                chain=candidate.chain,
                network=candidate.network,
            )
            if (
                policy is None
                or policy.get("schema_version") != 1
                or policy.get("policy_version") != 1
                or policy.get("mode") != "ALL_INPUTS_P2PKH_ALLOWLIST"
            ):
                raise ContractEventExecutionGateError(
                    "contract_event_signer_policy_missing_or_unsupported"
                )
            if self.policy_anchor_verifier(candidate, policy) is not True:
                raise ContractEventExecutionGateError(
                    "contract_event_signer_policy_not_chain_anchored"
                )
            block = self.history.reader.get_block_by_hash(
                candidate.block_hash,
                min_confirmations=self.history.min_confirmations,
            )
            if (
                block.block_hash != candidate.block_hash
                or block.height != candidate.block_height
                or candidate.transaction_index >= len(block.transactions)
            ):
                raise ContractEventExecutionGateError(
                    "contract_event_sender_scanned_block_mismatch"
                )
            transaction = block.transactions[candidate.transaction_index]
            if transaction.txid != candidate.txid:
                raise ContractEventExecutionGateError(
                    "contract_event_sender_scanned_transaction_mismatch"
                )
            block_deltas = self.insight_deltas_reader.get_block_deltas(
                candidate.block_hash
            )
            self.sender_authorizer.authorize_candidate(
                candidate,
                block_deltas,
                transaction,
                authorized_signer_addresses=policy["authorized_signer_addresses"],
            )
        except ContractEventExecutionGateError:
            raise
        except (
            ContractSignerPolicyError,
            ZeroChainInsightDeltasError,
            ContractEventSenderAuthorizationError,
            ValueError,
            RuntimeError,
        ) as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc

        # Final canonical read after sender authorization, immediately before
        # the synchronous effect. A reorg can still occur after this read;
        # downstream effects must be idempotent by event_id.
        try:
            final_verified = self.history.verifier.verify(candidate)
        except (ContractEventVerificationError, ValueError) as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc

        if final_verified.candidate != candidate:
            raise ContractEventExecutionGateError("contract_event_final_verification_mismatch")
        try:
            if self.history.confirmed_tip_height() != end_height:
                raise ContractEventExecutionGateError("contract_event_chain_tip_changed_before_effect")
            # Revalidate REGISTER after the final EVENT read. This forces a
            # fresh canonical registration-range scan and fresh REGISTER
            # input/prevout authorization at the last authorization boundary.
            # It still cannot make an external callback atomic with consensus;
            # callbacks must remain idempotent by event_id.
            if self.policy_anchor_verifier(candidate, policy) is not True:
                raise ContractEventExecutionGateError(
                    "contract_event_signer_policy_anchor_changed_before_effect"
                )
            # The REGISTER scan can take long enough for a same-height
            # EVENT reorg. Re-fetch the EVENT block after REGISTER validation,
            # not merely the tip height (which does not change on same-height
            # replacement).
            final_verified = self.history.verifier.verify(candidate)
            if final_verified.candidate != candidate:
                raise ContractEventExecutionGateError(
                    "contract_event_final_verification_mismatch_after_registration_recheck"
                )
            if self.history.confirmed_tip_height() != end_height:
                raise ContractEventExecutionGateError(
                    "contract_event_chain_tip_changed_after_registration_recheck"
                )
        except ContractEventHistoryError as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc
        except (
            ContractSignerPolicyError,
            ZeroChainInsightDeltasError,
            ContractEventSenderAuthorizationError,
            ValueError,
            RuntimeError,
        ) as exc:
            raise ContractEventExecutionGateError(str(exc)) from exc

        result = effect(final_verified)
        if hasattr(result, "__await__"):
            close = getattr(result, "close", None)
            if callable(close):
                close()
            raise ContractEventExecutionGateError("contract_event_effect_must_be_synchronous")
        return result
