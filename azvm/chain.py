"""Read-only ZeroChain Insight API adapter.

The adapter verifies transparent ZER outputs against the ZeroChain Insight
index: node sync state, transaction inclusion, canonical block index, main-chain
membership, confirmation depth, recipient and exact integer satoshi amount.

This is an indexer-backed verification boundary, not a cryptographic SPV proof.
Do not enable real payouts until a second independent node/source is checked.
"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .events import VerifiedIncomingEvent


DEFAULT_INSIGHT_URL = "https://insight.zerocurrency.io/insight-api-zero/"
MAX_INSIGHT_RESPONSE_BYTES = 1_048_576


class ZeroChainVerificationError(RuntimeError):
    """Fail-closed error while inspecting ZeroChain data."""


class ZeroChainPendingError(ZeroChainVerificationError):
    """The transaction exists or may exist, but has not reached finality."""


def _default_get_json(url: str, timeout: float) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "AZVM/0.1"})
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_INSIGHT_RESPONSE_BYTES + 1)
            if len(raw) > MAX_INSIGHT_RESPONSE_BYTES:
                raise ZeroChainVerificationError("zerochain_response_too_large")
            payload = json.loads(raw.decode("utf-8"), parse_float=Decimal)
    except ZeroChainVerificationError:
        raise
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ZeroChainVerificationError("zerochain_api_unavailable") from exc
    if not isinstance(payload, dict):
        raise ZeroChainVerificationError("zerochain_response_invalid")
    return payload


def _positive_int(value: Any, code: str, *, allow_zero: bool = False) -> int:
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise ZeroChainVerificationError(code)
    return value


def _amount_to_satoshis(value: Any) -> int:
    try:
        amount = Decimal(str(value))
        satoshis = amount * Decimal(100_000_000)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ZeroChainVerificationError("zerochain_output_amount_invalid") from exc
    if not amount.is_finite() or satoshis != satoshis.to_integral_value():
        raise ZeroChainVerificationError("zerochain_output_amount_precision_invalid")
    result = int(satoshis)
    if result <= 0 or result > (2**63) - 1:
        raise ZeroChainVerificationError("zerochain_output_amount_invalid")
    return result


class ZeroChainInsightAdapter:
    """Verify one transparent output using the ZeroChain Insight API.

    min_confirmations is an AZVM policy parameter, not a consensus constant.
    The caller must choose it explicitly for the deployment.
    """

    def __init__(
        self,
        *,
        network: str,
        min_confirmations: int,
        base_url: str = DEFAULT_INSIGHT_URL,
        timeout: float = 8.0,
        get_json: Callable[[str, float], dict[str, Any]] | None = None,
    ):
        if network not in {"mainnet", "testnet"}:
            raise ValueError("zerochain_network_invalid")
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("zerochain_min_confirmations_invalid")
        if not isinstance(base_url, str) or not base_url.startswith("https://"):
            raise ValueError("zerochain_insight_url_must_use_https")
        if timeout <= 0:
            raise ValueError("zerochain_timeout_invalid")
        self.network = network
        self.min_confirmations = min_confirmations
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout
        self._get_json = get_json or _default_get_json

    def _get(self, path: str) -> dict[str, Any]:
        return self._get_json(self.base_url + path.lstrip("/"), self.timeout)

    def verify_incoming_output(
        self,
        *,
        tx_id: str,
        output_index: int,
        expected_address: str,
        min_confirmations: int | None = None,
    ) -> VerifiedIncomingEvent:
        tx_id = tx_id.lower() if isinstance(tx_id, str) else ""
        if len(tx_id) != 64 or any(char not in "0123456789abcdef" for char in tx_id):
            raise ZeroChainVerificationError("zerochain_txid_invalid")
        output_index = _positive_int(output_index, "zerochain_output_index_invalid", allow_zero=True)
        if not isinstance(expected_address, str) or not expected_address.strip():
            raise ZeroChainVerificationError("zerochain_address_invalid")
        required_confirmations = (
            self.min_confirmations if min_confirmations is None else min_confirmations
        )
        if type(required_confirmations) is not int or required_confirmations < 1:
            raise ZeroChainVerificationError("zerochain_min_confirmations_invalid")

        sync = self._get("sync")
        if sync.get("status") != "finished":
            raise ZeroChainPendingError("zerochain_index_sync_incomplete")

        status = self._get("status?q=getInfo")
        info = status.get("info")
        if not isinstance(info, dict) or type(info.get("testnet")) is not bool:
            raise ZeroChainVerificationError("zerochain_network_status_invalid")
        if info["testnet"] != (self.network == "testnet"):
            raise ZeroChainVerificationError("zerochain_network_mismatch")
        chain_height = _positive_int(
            info.get("blocks"), "zerochain_chain_height_invalid"
        )

        tx = self._get(f"tx/{tx_id}")
        if tx.get("txid") != tx_id:
            raise ZeroChainVerificationError("zerochain_txid_mismatch")
        confirmations = tx.get("confirmations")
        if type(confirmations) is not int or confirmations < 0:
            raise ZeroChainVerificationError("zerochain_confirmations_invalid")
        block_hash = tx.get("blockhash")
        block_height = tx.get("blockheight")
        if confirmations == 0 or block_hash is None:
            raise ZeroChainPendingError("zerochain_transaction_unconfirmed")
        if (
            not isinstance(block_hash, str)
            or len(block_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in block_hash)
        ):
            raise ZeroChainVerificationError("zerochain_block_hash_invalid")
        block_height = _positive_int(block_height, "zerochain_block_height_invalid", allow_zero=True)
        if block_height > chain_height:
            raise ZeroChainVerificationError("zerochain_block_height_ahead_of_tip")
        expected_confirmations = chain_height - block_height + 1
        if confirmations != expected_confirmations:
            raise ZeroChainVerificationError("zerochain_confirmations_inconsistent")
        if confirmations < required_confirmations:
            raise ZeroChainPendingError("zerochain_confirmations_insufficient")

        block_hash = block_hash.lower()
        block = self._get(f"block/{block_hash}")
        returned_block_hash = block.get("hash")
        if (
            not isinstance(returned_block_hash, str)
            or len(returned_block_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in returned_block_hash)
        ):
            raise ZeroChainVerificationError("zerochain_block_hash_invalid")
        if returned_block_hash.lower() != block_hash:
            raise ZeroChainVerificationError("zerochain_block_hash_mismatch")
        if block.get("isMainChain") is not True:
            raise ZeroChainVerificationError("zerochain_block_not_main_chain")
        returned_height = block.get("height")
        if type(returned_height) is not int or returned_height != block_height:
            raise ZeroChainVerificationError("zerochain_block_height_mismatch")
        block_confirmations = block.get("confirmations")
        if type(block_confirmations) is not int or block_confirmations != expected_confirmations:
            raise ZeroChainVerificationError("zerochain_block_confirmations_inconsistent")

        canonical = self._get(f"block-index/{block_height}")
        canonical_hash = canonical.get("blockHash")
        if (
            not isinstance(canonical_hash, str)
            or len(canonical_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in canonical_hash)
        ):
            raise ZeroChainVerificationError("zerochain_block_hash_invalid")
        if canonical_hash.lower() != block_hash:
            raise ZeroChainVerificationError("zerochain_block_not_canonical")

        outputs = tx.get("vout")
        if not isinstance(outputs, list):
            raise ZeroChainVerificationError("zerochain_outputs_invalid")
        output = next(
            (
                item for index, item in enumerate(outputs)
                if isinstance(item, dict)
                and type(item.get("n", index)) is int
                and item.get("n", index) == output_index
            ),
            None,
        )
        if output is None:
            raise ZeroChainVerificationError("zerochain_output_not_found")
        script = output.get("scriptPubKey")
        if not isinstance(script, dict):
            raise ZeroChainVerificationError("zerochain_output_script_invalid")
        addresses = script.get("addresses")
        if not isinstance(addresses, list):
            address = script.get("address")
            addresses = [address] if isinstance(address, str) else []
        if expected_address not in addresses:
            raise ZeroChainVerificationError("zerochain_recipient_mismatch")

        amount_units = _amount_to_satoshis(output.get("value"))
        return VerifiedIncomingEvent(
            event_id=f"{tx_id}:{output_index}",
            tx_id=tx_id,
            chain="ZeroChain",
            network=self.network,
            to_address=expected_address,
            asset="ZER",
            amount_units=amount_units,
            finalized=True,
            block_hash=block_hash,
            block_height=block_height,
            confirmations=confirmations,
            output_index=output_index,
        )
