"""Execute an address-routed transaction with its exact active contract source.

The host adapter is responsible for delivering a transaction to ingress. This
executor resolves the immutable ACTIVE contract version and runs its Lua
entrypoint. It keeps no event history, contract ledger, or parallel state.
"""
from __future__ import annotations

from typing import Any, Callable

from .contract_ingress import IncomingContractTransaction
from .contract_lifecycle import ContractLifecycleRegistry
from .contract_source_store import ContractSourceError, ContractSourceStore


class ContractIngressExecutionError(ValueError):
    """Raised when an incoming transaction cannot be executed."""


ExecuteLua = Callable[[str, dict[str, Any]], Any]


def transaction_input(delivery: IncomingContractTransaction) -> dict[str, Any]:
    """Build the Lua input from the delivered transaction without parsing labels."""
    tx = delivery.transaction
    input_data = {
        "contract_id": delivery.contract_id,
        "chain": delivery.chain,
        "network": delivery.network,
        "event_id": delivery.event_id,
        "sequence": delivery.sequence,
        "transaction": {
            "txid": tx.txid,
            "inputs": [
                {
                    "txid": item.txid,
                    "output_index": item.output_index,
                    "coinbase": item.coinbase,
                }
                for item in tx.inputs
            ],
            "outputs": [
                {
                    "output_index": item.output_index,
                    "amount_units": item.amount_units,
                    "script_hex": item.script_hex,
                    "address": item.address,
                }
                for item in tx.outputs
            ],
        },
        "delivery": {
            "output_index": delivery.output_index,
            "recipient": delivery.recipient,
            "amount_units": delivery.amount_units,
        },
    }
    if delivery.contract_context:
        input_data["contract_context"] = delivery.contract_context
    return input_data


class ApprovedContractTransactionExecutor:
    """Run the exact ACTIVE version for one address-routed transaction."""

    def __init__(
        self,
        lifecycle: ContractLifecycleRegistry,
        sources: ContractSourceStore,
        execute_lua: ExecuteLua,
    ):
        if not callable(execute_lua):
            raise TypeError("contract_ingress_lua_executor_required")
        self.lifecycle = lifecycle
        self.sources = sources
        self.execute_lua = execute_lua

    def execute_with_version(
        self, delivery: IncomingContractTransaction
    ) -> tuple[str, Any]:
        if not isinstance(delivery, IncomingContractTransaction):
            raise ContractIngressExecutionError(
                "contract_ingress_delivery_required"
            )

        # Keep the exact ACTIVE version paired with its Lua result. The caller
        # must label the prepared transaction with this version, not re-read
        # lifecycle state after the guard is released.
        with self.lifecycle.contract_guard(delivery.contract_id):
            active = self.lifecycle.active_version(
                contract_id=delivery.contract_id
            )
            if active is None or active.get("status") != "ACTIVE":
                raise ContractIngressExecutionError("contract_not_active")
            try:
                source = self.sources.get(active["source_sha"])
            except ContractSourceError as exc:
                raise ContractIngressExecutionError(str(exc)) from exc

            result = self.execute_lua(source, transaction_input(delivery))
            return active["version"], result

    def execute(self, delivery: IncomingContractTransaction) -> Any:
        """Compatibility helper returning only the Lua result."""
        _, result = self.execute_with_version(delivery)
        return result
