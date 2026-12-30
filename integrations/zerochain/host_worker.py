"""Glue a ZeroMQ hashblock wake-up to canonical RPC retrieval and AZVM handoff.

This worker deliberately requires an injected chain-position-to-contract-
sequence policy. The ZeroMQ publisher counter is never used as that sequence.
Durable reconnect recovery/checkpointing remains a host deployment concern.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from azvm.chain_reader import ZeroChainBlockReader
from azvm.chain_scan import ScannedBlock, ScannedInput, ScannedOutput, ScannedTransaction

from .azvm_adapter import ZeroChainAZVMAdapter
from .zmq_events import HashBlockNotification


SequenceProvider = Callable[[ScannedBlock, int, ScannedTransaction], int]
ContractContextProvider = Callable[[ScannedBlock, ScannedTransaction], dict[str, dict[str, Any]]]


class ZeroChainBlockHandoffWorker:
    """Fetch canonical blocks and pass their transactions through AZVM."""

    def __init__(
        self,
        block_reader: ZeroChainBlockReader,
        azvm_adapter: ZeroChainAZVMAdapter,
        sequence_provider: SequenceProvider,
        *,
        contract_context_provider: ContractContextProvider | None = None,
        min_confirmations: int = 1,
    ) -> None:
        if not callable(getattr(block_reader, "get_block_by_hash", None)):
            raise ValueError("zerochain_block_reader_required")
        if not callable(getattr(azvm_adapter, "process_confirmed_transaction", None)):
            raise ValueError("zerochain_azvm_adapter_required")
        if not callable(sequence_provider):
            raise ValueError("zerochain_sequence_provider_required")
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("zerochain_min_confirmations_invalid")
        self.block_reader = block_reader
        self.azvm_adapter = azvm_adapter
        self.sequence_provider = sequence_provider
        if contract_context_provider is not None and not callable(contract_context_provider):
            raise ValueError("zerochain_contract_context_provider_required")
        self.contract_context_provider = contract_context_provider
        self.min_confirmations = min_confirmations

    @staticmethod
    def _input_dict(item: ScannedInput) -> dict[str, Any]:
        if item.coinbase:
            return {"coinbase": True}
        return {"txid": item.txid, "output_index": item.output_index}

    @staticmethod
    def _output_dict(item: ScannedOutput) -> dict[str, Any]:
        return {
            "output_index": item.output_index,
            "amount_units": item.amount_units,
            "script_hex": item.script_hex,
            "address": item.address,
        }

    def process_notification(self, notification: HashBlockNotification) -> list[Any]:
        if not isinstance(notification, HashBlockNotification):
            raise ValueError("zerochain_hashblock_notification_required")

        # This RPC reader checks the returned hash, confirmation floor and
        # getblockhash(height) canonical mapping before the block is delivered.
        block = self.block_reader.get_block_by_hash(
            notification.block_hash,
            min_confirmations=self.min_confirmations,
        )
        if not isinstance(block, ScannedBlock):
            raise ValueError("zerochain_scanned_block_required")

        submitted: list[Any] = []
        for transaction_index, transaction in enumerate(block.transactions):
            sequence = self.sequence_provider(block, transaction_index, transaction)
            if type(sequence) is not int or sequence < 1:
                raise ValueError("zerochain_sequence_provider_invalid")
            if not transaction.outputs:
                continue
            contract_context_by_id = (
                self.contract_context_provider(block, transaction)
                if self.contract_context_provider is not None
                else None
            )
            if contract_context_by_id is not None and (
                not isinstance(contract_context_by_id, dict)
                or any(
                    not isinstance(contract_id, str) or not isinstance(context, dict)
                    for contract_id, context in contract_context_by_id.items()
                )
            ):
                raise ValueError("zerochain_contract_context_provider_invalid")
            adapter_request = {
                "txid": transaction.txid,
                "sequence": sequence,
                "inputs": [self._input_dict(item) for item in transaction.inputs],
                "outputs": [self._output_dict(item) for item in transaction.outputs],
            }
            if contract_context_by_id is not None:
                adapter_request["contract_context_by_id"] = contract_context_by_id
            submitted.extend(
                self.azvm_adapter.process_confirmed_transaction(**adapter_request)
            )
        return submitted
