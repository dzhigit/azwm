"""Read-only routing of versioned OP_RETURN contract event candidates.

This module deliberately stops before execution. A marker is only a discovery
hint; it is not authorization, proof of payment, or proof of canonical state.
"""
from __future__ import annotations

from dataclasses import dataclass

from .chain_buffer import BufferedTransaction
from .registry import ContractAddressRegistry


class ContractEventRoutingError(ValueError):
    """Raised when a marked transaction is ambiguous or inconsistent."""


@dataclass(frozen=True)
class ContractEventCandidate:
    contract_id: str
    protocol_version: int
    sequence: int
    operation: str
    event_id: str
    txid: str
    output_index: int
    recipient: str
    amount_units: int
    chain: str
    network: str
    block_height: int
    block_hash: str
    transaction_index: int


class ContractEventCandidateRouter:
    """Find registered-address EVENT candidates in already-scanned blocks.

    The router does not call Lua, mutate matrix state, or treat OP_RETURN as
    authorization. It requires exactly one valid versioned contract marker
    and exactly one output routed to a registered contract address. A later
    verification stage must still prove transaction finality, output details,
    sequence continuity, and contract authorization before execution.
    """

    def __init__(
        self,
        registry: ContractAddressRegistry,
        *,
        chain: str,
        network: str,
    ):
        if not isinstance(chain, str) or not chain.strip():
            raise ValueError("contract_event_chain_invalid")
        if not isinstance(network, str) or not network.strip():
            raise ValueError("contract_event_network_invalid")
        self.registry = registry
        self.chain = chain
        self.network = network

    def route(self, item: BufferedTransaction) -> ContractEventCandidate | None:
        if not isinstance(item, BufferedTransaction):
            raise ContractEventRoutingError("contract_event_buffer_item_invalid")

        markers = [
            output for output in item.transaction.outputs
            if output.has_contract_marker
        ]
        if not markers:
            return None
        if len(markers) != 1:
            raise ContractEventRoutingError("contract_event_marker_ambiguous")

        marker = markers[0]
        metadata = marker.contract_metadata
        if metadata is None:
            raise ContractEventRoutingError("contract_event_metadata_invalid")
        if metadata["operation"] != "EVENT":
            return None

        registered_outputs = []
        for output in item.transaction.outputs:
            if output.address is None:
                continue
            registration = self.registry.resolve(
                chain=self.chain,
                network=self.network,
                address=output.address,
            )
            if registration is not None:
                registered_outputs.append((output, registration))

        if not registered_outputs:
            return None
        if len(registered_outputs) != 1:
            raise ContractEventRoutingError("contract_event_registered_output_ambiguous")

        output, registration = registered_outputs[0]
        contract_id = str(metadata["contract_id"])
        if registration["contract_id"] != contract_id:
            raise ContractEventRoutingError("contract_event_contract_mismatch")
        if type(output.amount_units) is not int or output.amount_units <= 0:
            raise ContractEventRoutingError("contract_event_amount_invalid")

        return ContractEventCandidate(
            contract_id=contract_id,
            protocol_version=int(metadata["protocol_version"]),
            sequence=int(metadata["sequence"]),
            operation="EVENT",
            event_id=f"{item.transaction.txid}:{output.output_index}",
            txid=item.transaction.txid,
            output_index=output.output_index,
            recipient=output.address,
            amount_units=output.amount_units,
            chain=self.chain,
            network=self.network,
            block_height=item.block_height,
            block_hash=item.block_hash,
            transaction_index=item.transaction_index,
        )
