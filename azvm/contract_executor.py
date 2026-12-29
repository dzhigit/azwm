"""Lifecycle-gated execution of immutable, active contract versions."""
from __future__ import annotations

from typing import Any

from .contract_lifecycle import ContractLifecycleRegistry
from .contract_source_store import ContractSourceStore, ContractSourceError
from .matrix import MatrixEngine, MatrixValidationError


class ContractExecutionError(ValueError):
    """Raised when a contract is not eligible for execution."""


class ActiveContractExecutor:
    """Resolve ACTIVE version, verify its source hash, then process one event."""

    def __init__(
        self,
        engine: MatrixEngine,
        lifecycle: ContractLifecycleRegistry,
        sources: ContractSourceStore,
    ):
        self.engine = engine
        self.lifecycle = lifecycle
        self.sources = sources

    def replay_event(
        self,
        contract_id: str,
        event_id: str,
        event: dict[str, Any],
        *,
        allocation_budget: dict[str, int] | None = None,
    ) -> dict[str, Any] | None:
        return self.engine.replay_event(
            contract_id, event_id, event, allocation_budget=allocation_budget
        )

    def process_event(
        self,
        contract_id: str,
        event_id: str,
        event: dict[str, Any],
        *,
        allocation_budget: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        # A committed event must remain replayable even if its contract is
        # paused or upgraded after the original request was committed.
        replayed = self.replay_event(
            contract_id, event_id, event, allocation_budget=allocation_budget
        )
        if replayed is not None:
            return replayed

        # Hold the per-contract lifecycle guard from active-version lookup
        # through durable event commit. A concurrent PAUSE/REVOKE therefore
        # happens either before execution starts or after its commit, never in
        # the gap between the last status check and execution.
        with self.lifecycle.contract_guard(contract_id):
            active = self.lifecycle.active_version(contract_id=contract_id)
            if active is None or active.get("status") != "ACTIVE":
                raise ContractExecutionError("contract_not_active")

            try:
                source = self.sources.get(active["source_sha"])
            except ContractSourceError as exc:
                raise ContractExecutionError(str(exc)) from exc

            return self.engine.process_event(
                contract_id,
                event_id,
                source,
                event,
                allocation_budget=allocation_budget,
            )
