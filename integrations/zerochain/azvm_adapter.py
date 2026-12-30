"""Thin ZeroChain-side handoff to AZVM.

This module deliberately does not implement node access, confirmation policy,
wallet signing, or broadcast. The ZeroChain host supplies a transaction only
after its own canonical-chain checks, then receives prepared requests back for
its existing wallet/transaction builder to process.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import json


class AZVMDeliveryError(RuntimeError):
    """AZVM did not accept or could not process a delivered transaction."""


def _post_json(
    url: str, payload: dict[str, Any], timeout: float, *, host_token: str
) -> dict[str, Any]:
    body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {host_token}",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            decoded = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AZVMDeliveryError("azvm_delivery_failed") from exc
    if not isinstance(decoded, dict):
        raise AZVMDeliveryError("azvm_response_invalid")
    return decoded


class ZeroChainAZVMAdapter:
    """Deliver a node-validated transaction and hand prepared outputs to ZeroChain.

    `submit_prepared` must be the host's existing transaction-construction
    boundary. It is responsible for any funding, signing, and broadcast.
    """

    def __init__(
        self,
        azvm_url: str,
        submit_prepared: Callable[[dict[str, Any]], Any],
        *,
        host_token: str,
        timeout: float = 10.0,
        post_json: Callable[[str, dict[str, Any], float], dict[str, Any]] | None = None,
    ) -> None:
        if not isinstance(azvm_url, str) or not azvm_url.startswith(("http://", "https://")):
            raise ValueError("azvm_url_invalid")
        if not isinstance(host_token, str) or not host_token or host_token != host_token.strip():
            raise ValueError("azvm_host_token_required")
        if not callable(submit_prepared):
            raise ValueError("submit_prepared_required")
        if type(timeout) not in (int, float) or timeout <= 0:
            raise ValueError("timeout_invalid")
        self.azvm_url = azvm_url.rstrip("/") + "/transactions/incoming"
        self.submit_prepared = submit_prepared
        self.timeout = float(timeout)
        self.host_token = host_token
        if post_json is not None and not callable(post_json):
            raise ValueError("post_json_invalid")
        self.post_json = post_json or (
            lambda url, payload, timeout: _post_json(
                url, payload, timeout, host_token=self.host_token
            )
        )

    def process_confirmed_transaction(
        self,
        *,
        txid: str,
        sequence: int,
        inputs: list[dict[str, Any]],
        outputs: list[dict[str, Any]],
        contract_context_by_id: dict[str, dict[str, Any]] | None = None,
    ) -> list[Any]:
        """Pass a confirmed canonical transaction through AZVM and submit requests.

        No incoming transaction is validated here. The caller must invoke this
        only from the ZeroChain node's trusted, confirmed-transaction path.
        """
        if not isinstance(txid, str) or len(txid) != 64:
            raise ValueError("zerochain_txid_invalid")
        if type(sequence) is not int or sequence < 1:
            raise ValueError("zerochain_sequence_invalid")
        if not isinstance(inputs, list) or not isinstance(outputs, list) or not outputs:
            raise ValueError("zerochain_transaction_io_invalid")

        payload = {"txid": txid, "sequence": sequence, "inputs": inputs, "outputs": outputs}
        if contract_context_by_id is not None:
            if (
                not isinstance(contract_context_by_id, dict)
                or any(
                    not isinstance(contract_id, str) or not isinstance(context, dict)
                    for contract_id, context in contract_context_by_id.items()
                )
            ):
                raise ValueError("zerochain_contract_context_invalid")
            payload["contract_context_by_id"] = contract_context_by_id

        response = self.post_json(self.azvm_url, payload, self.timeout)
        deliveries = response.get("deliveries")
        if not isinstance(deliveries, list):
            raise AZVMDeliveryError("azvm_deliveries_missing")

        submitted: list[Any] = []
        for delivery in deliveries:
            if not isinstance(delivery, Mapping):
                raise AZVMDeliveryError("azvm_delivery_invalid")
            prepared = delivery.get("transaction_request")
            if prepared is None:
                continue
            if not isinstance(prepared, dict) or prepared.get("transaction_state") != "prepared_for_zerochain":
                raise AZVMDeliveryError("azvm_prepared_request_invalid")
            if prepared.get("chain") != "ZeroChain" or not isinstance(prepared.get("outputs"), list):
                raise AZVMDeliveryError("azvm_prepared_request_invalid")
            self.submit_prepared(prepared)
            submitted.append(prepared)
        return submitted
