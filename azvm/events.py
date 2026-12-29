"""Trusted-adapter boundary for verified incoming chain events.

This module does not verify blockchain proofs or query ZeroChain. A chain
adapter must construct VerifiedIncomingEvent only after checking transaction
inclusion, recipient, asset, amount, and the configured finality policy.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .contract_executor import ActiveContractExecutor, ContractExecutionError
from .matrix import MAX_AMOUNT_UNITS, MatrixValidationError, _validate_identifier
from .registry import ContractAddressRegistry


class IncomingEventError(ValueError):
    pass


@dataclass(frozen=True)
class VerifiedIncomingEvent:
    event_id: str
    tx_id: str
    chain: str
    network: str
    to_address: str
    asset: str
    amount_units: int
    finalized: bool
    block_hash: str | None = None
    block_height: int | None = None
    confirmations: int | None = None
    output_index: int | None = None


class IncomingEventProcessor:
    """Routes adapter-verified payments to the contract bound to their address."""

    def __init__(self, registry: ContractAddressRegistry, executor: ActiveContractExecutor):
        self.registry = registry
        self.executor = executor

    def process(
        self,
        incoming: VerifiedIncomingEvent,
    ) -> dict[str, Any]:
        if not isinstance(incoming, VerifiedIncomingEvent):
            raise IncomingEventError("verified_event_required")
        if incoming.finalized is not True:
            raise IncomingEventError("incoming_event_not_finalized")

        try:
            event_id = _validate_identifier(incoming.event_id, "event_id_invalid")
            tx_id = _validate_identifier(incoming.tx_id, "tx_id_invalid")
            chain = _validate_identifier(incoming.chain, "chain_invalid")
            network = _validate_identifier(incoming.network, "network_invalid")
            address = _validate_identifier(incoming.to_address, "address_invalid")
            asset = _validate_identifier(incoming.asset, "asset_invalid")
        except MatrixValidationError as exc:
            raise IncomingEventError(str(exc)) from exc

        if (
            type(incoming.amount_units) is not int
            or incoming.amount_units <= 0
            or incoming.amount_units > MAX_AMOUNT_UNITS
        ):
            raise IncomingEventError("incoming_amount_invalid")

        registration = self.registry.resolve(
            chain=chain,
            network=network,
            address=address,
        )
        if registration is None:
            raise IncomingEventError("contract_address_unknown")

        chain_metadata = (
            incoming.block_hash,
            incoming.block_height,
            incoming.confirmations,
            incoming.output_index,
        )
        if any(value is not None for value in chain_metadata):
            if (
                not isinstance(incoming.block_hash, str)
                or len(incoming.block_hash) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in incoming.block_hash)
                or type(incoming.block_height) is not int
                or incoming.block_height < 0
                or type(incoming.confirmations) is not int
                or incoming.confirmations < 1
                or type(incoming.output_index) is not int
                or incoming.output_index < 0
            ):
                raise IncomingEventError("incoming_chain_metadata_invalid")

            # The idempotency key must identify this exact transaction output.
            # Otherwise a caller could replay one output under a fresh event ID.
            if (
                len(tx_id) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in tx_id)
                or event_id != f"{tx_id.lower()}:{incoming.output_index}"
            ):
                raise IncomingEventError("incoming_event_id_mismatch")

        event = {
            "tx_id": tx_id,
            "chain": chain,
            "network": network,
            "to_address": address,
            "asset": asset,
            "amount_units": incoming.amount_units,
            "finalized": True,
        }
        if any(value is not None for value in chain_metadata):
            event.update({
                "block_hash": incoming.block_hash.lower(),
                "block_height": incoming.block_height,
                "confirmations": incoming.confirmations,
                "output_index": incoming.output_index,
            })
        try:
            return self.executor.process_event(
                registration["contract_id"],
                event_id,
                event,
                allocation_budget={asset: incoming.amount_units},
            )
        except (MatrixValidationError, ContractExecutionError) as exc:
            raise IncomingEventError(str(exc)) from exc
