"""Address-first ingress for transactions already delivered to AZVM.

The host/node adapter supplies a transaction. Contract ownership is resolved
only from registered output addresses. OP_RETURN data is deliberately not
parsed here: markers describe transactions for later interpretation and never
trigger or select execution.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .chain_scan import ScannedTransaction
from .registry import ContractAddressRegistry


class ContractIngressError(ValueError):
    """Raised when a delivered transaction cannot be safely routed."""


@dataclass(frozen=True)
class IncomingContractTransaction:
    contract_id: str
    chain: str
    network: str
    txid: str
    output_index: int
    recipient: str
    amount_units: int
    transaction: ScannedTransaction
    sequence: int | None = None
    contract_context: dict[str, Any] | None = None

    @property
    def event_id(self) -> str:
        """Stable identity for this specific payment output."""
        return f"{self.txid}:{self.output_index}"


class ContractTransactionIngress:
    """Route an already-delivered transaction by registered recipient address.

    This class does not scan blocks, query transaction history, inspect
    OP_RETURN markers, verify confirmations, execute Lua, or persist state.
    Those concerns belong to the host transport, contract approval process,
    and the execution layer respectively.
    """

    def __init__(
        self,
        registry: ContractAddressRegistry,
        *,
        chain: str,
        network: str,
    ):
        if not isinstance(chain, str) or not chain.strip():
            raise ValueError("contract_ingress_chain_invalid")
        if not isinstance(network, str) or not network.strip():
            raise ValueError("contract_ingress_network_invalid")
        self.registry = registry
        self.chain = chain
        self.network = network

    def route(
        self,
        transaction: ScannedTransaction,
        *,
        sequence: int | None = None,
        contract_context_by_id: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[IncomingContractTransaction, ...]:
        if not isinstance(transaction, ScannedTransaction):
            raise ContractIngressError("contract_ingress_transaction_required")
        if sequence is not None and (type(sequence) is not int or sequence < 1):
            raise ContractIngressError("contract_ingress_sequence_invalid")
        if contract_context_by_id is None:
            contract_context_by_id = {}
        if (
            not isinstance(contract_context_by_id, dict)
            or any(
                not isinstance(contract_id, str) or not isinstance(context, dict)
                for contract_id, context in contract_context_by_id.items()
            )
        ):
            raise ContractIngressError("contract_ingress_context_invalid")

        deliveries: list[IncomingContractTransaction] = []
        for output in transaction.outputs:
            if output.address is None:
                continue
            registration = self.registry.resolve(
                chain=self.chain,
                network=self.network,
                address=output.address,
            )
            if registration is None:
                continue
            if type(output.amount_units) is not int or output.amount_units <= 0:
                raise ContractIngressError("contract_ingress_amount_invalid")
            deliveries.append(
                IncomingContractTransaction(
                    contract_id=registration["contract_id"],
                    chain=self.chain,
                    network=self.network,
                    txid=transaction.txid,
                    output_index=output.output_index,
                    recipient=output.address,
                    amount_units=output.amount_units,
                    transaction=transaction,
                    sequence=sequence,
                    contract_context=dict(
                        contract_context_by_id.get(registration["contract_id"], {})
                    ),
                )
            )

        return tuple(deliveries)
