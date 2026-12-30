"""Composition root for the ZeroChain host → AZVM event pipeline."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from azvm.chain_reader import ZeroChainBlockReader

from .azvm_adapter import ZeroChainAZVMAdapter
from .host_worker import ContractContextProvider, SequenceProvider, ZeroChainBlockHandoffWorker
from .insight_history import InsightCanonicalContractHistoryProvider
from .rpc_client import ZeroChainJSONRPCClient
from .zmq_events import ZeroChainZMQHashBlockSource


class ZeroChainHostRuntime:
    """Own the event source and expose one verified handoff per call."""

    def __init__(self, event_source: Any, worker: ZeroChainBlockHandoffWorker) -> None:
        if not callable(getattr(event_source, "receive", None)):
            raise ValueError("zerochain_event_source_required")
        if not callable(getattr(event_source, "close", None)):
            raise ValueError("zerochain_event_source_close_required")
        if not isinstance(worker, ZeroChainBlockHandoffWorker):
            raise ValueError("zerochain_host_worker_required")
        self.event_source = event_source
        self.worker = worker
        self._closed = False

    def process_next(self) -> list[Any]:
        if self._closed:
            raise RuntimeError("zerochain_host_runtime_closed")
        notification = self.event_source.receive()
        return self.worker.process_notification(notification)

    def close(self) -> None:
        if not self._closed:
            self.event_source.close()
            self._closed = True

    def __enter__(self) -> "ZeroChainHostRuntime":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()


def build_zerochain_host_runtime(
    *,
    zmq_endpoint: str,
    rpc_endpoint: str,
    rpc_username: str,
    rpc_password: str,
    azvm_url: str,
    submit_prepared: Callable[[dict[str, Any]], Any],
    sequence_provider: SequenceProvider,
    contract_context_provider: ContractContextProvider | None = None,
    insight_history_api_url: str | None = None,
    contract_addresses_by_id: dict[str, str] | None = None,
    history_opener: Callable[..., Any] | None = None,
    history_prevout_address_resolver: Callable[[str, int], str | None] | None = None,
    min_confirmations: int = 1,
    rpc_timeout: float = 10.0,
    azvm_timeout: float = 10.0,
    source_factory: Callable[[str], Any] = ZeroChainZMQHashBlockSource,
    rpc_opener: Callable[..., Any] | None = None,
    post_json: Callable[[str, dict[str, Any], float], dict[str, Any]] | None = None,
) -> ZeroChainHostRuntime:
    """Build the real ZMQ → RPC → canonical block → AZVM → host callback path.

    The caller supplies node connection settings, the contract sequence policy,
    and the host's existing prepared-transaction submission callback. No node
    credentials or transaction policy are embedded in AZVM.
    """
    source = source_factory(zmq_endpoint)
    try:
        rpc_kwargs: dict[str, Any] = {"timeout": rpc_timeout}
        if rpc_opener is not None:
            rpc_kwargs["opener"] = rpc_opener
        rpc_client = ZeroChainJSONRPCClient(
            rpc_endpoint,
            rpc_username,
            rpc_password,
            **rpc_kwargs,
        )
        block_reader = ZeroChainBlockReader(rpc_client)
        adapter_kwargs: dict[str, Any] = {"timeout": azvm_timeout}
        if post_json is not None:
            adapter_kwargs["post_json"] = post_json
        adapter = ZeroChainAZVMAdapter(
            azvm_url,
            submit_prepared,
            **adapter_kwargs,
        )
        if contract_context_provider is not None and (
            insight_history_api_url is not None or contract_addresses_by_id is not None
        ):
            raise ValueError("zerochain_history_provider_configuration_conflict")
        if (insight_history_api_url is None) != (contract_addresses_by_id is None):
            raise ValueError("zerochain_history_provider_configuration_incomplete")
        if insight_history_api_url is not None and contract_addresses_by_id is not None:
            history_kwargs: dict[str, Any] = {"min_confirmations": min_confirmations}
            if history_opener is not None:
                history_kwargs["opener"] = history_opener
            if history_prevout_address_resolver is not None:
                history_kwargs["prevout_address_resolver"] = history_prevout_address_resolver
            contract_context_provider = InsightCanonicalContractHistoryProvider(
                insight_history_api_url,
                contract_addresses_by_id,
                block_reader,
                **history_kwargs,
            )
        worker = ZeroChainBlockHandoffWorker(
            block_reader,
            adapter,
            sequence_provider,
            contract_context_provider=contract_context_provider,
            min_confirmations=min_confirmations,
        )
        return ZeroChainHostRuntime(source, worker)
    except Exception:
        source.close()
        raise
