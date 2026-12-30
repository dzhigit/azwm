"""Read canonical contract history through a trusted ZeroChain address index.

The Insight API is used only to discover transaction IDs for registered
addresses. Every returned transaction is reloaded from the configured Zero
node's canonical block RPC and checked against the active chain before it is
passed to Lua. No history is persisted by AZVM or this provider.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from azvm.chain_reader import ZeroChainBlockReader
from azvm.chain_scan import ScannedBlock, ScannedTransaction


_TXID = re.compile(r"^[0-9a-fA-F]{64}$")


class ZeroChainHistoryError(RuntimeError):
    """Canonical contract history could not be obtained safely."""


class InsightCanonicalContractHistoryProvider:
    """Callable host provider for per-contract confirmed transaction history.

    addresses_by_contract_id must be populated from the trusted contract
    address registry/configuration. The Insight endpoint is a lookup index,
    not a source of transaction contents or canonicality.
    """

    def __init__(
        self,
        insight_api_url: str,
        addresses_by_contract_id: dict[str, str],
        block_reader: ZeroChainBlockReader,
        *,
        page_size: int = 100,
        max_transactions_per_contract: int = 10_000,
        min_confirmations: int = 1,
        timeout: float = 20.0,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        if not isinstance(insight_api_url, str) or not insight_api_url.startswith(("http://", "https://")):
            raise ValueError("zerochain_history_endpoint_invalid")
        if not isinstance(addresses_by_contract_id, dict) or not addresses_by_contract_id:
            raise ValueError("zerochain_history_addresses_required")
        for contract_id, address in addresses_by_contract_id.items():
            if not isinstance(contract_id, str) or not contract_id.strip():
                raise ValueError("zerochain_history_contract_id_invalid")
            if not isinstance(address, str) or not address.strip():
                raise ValueError("zerochain_history_address_invalid")
        if not callable(getattr(block_reader, "get_block_by_hash", None)):
            raise ValueError("zerochain_history_block_reader_required")
        if type(page_size) is not int or page_size < 1:
            raise ValueError("zerochain_history_page_size_invalid")
        if type(max_transactions_per_contract) is not int or max_transactions_per_contract < 1:
            raise ValueError("zerochain_history_limit_invalid")
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("zerochain_history_confirmations_invalid")
        if type(timeout) not in (int, float) or timeout <= 0:
            raise ValueError("zerochain_history_timeout_invalid")
        if not callable(opener):
            raise ValueError("zerochain_history_opener_invalid")

        self.insight_api_url = insight_api_url.rstrip("/")
        self.addresses_by_contract_id = dict(addresses_by_contract_id)
        self.block_reader = block_reader
        self.page_size = page_size
        self.max_transactions_per_contract = max_transactions_per_contract
        self.min_confirmations = min_confirmations
        self.timeout = float(timeout)
        self.opener = opener

    def _fetch_page(self, address: str, start: int, end: int) -> dict[str, Any]:
        query = urlencode({
            "from": start,
            "to": end,
            "noAsm": 1,
            "noScriptSig": 1,
            "noSpent": 1,
        })
        url = f"{self.insight_api_url}/addrs/{quote(address, safe='')}/txs?{query}"
        request = Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with self.opener(request, timeout=self.timeout) as response:
                raw = response.read()
            payload = json.loads(raw.decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ZeroChainHistoryError("zerochain_history_index_unavailable") from exc
        if not isinstance(payload, dict):
            raise ZeroChainHistoryError("zerochain_history_page_invalid")
        return payload

    def _address_tx_refs(self, address: str) -> list[tuple[str, str, int]]:
        refs: list[tuple[str, str, int]] = []
        seen: set[str] = set()
        start = 0
        total: int | None = None

        while total is None or start < total:
            end = start + self.page_size
            page = self._fetch_page(address, start, end)
            page_total = page.get("totalItems")
            page_from = page.get("from")
            page_to = page.get("to")
            items = page.get("items")
            if (
                type(page_total) is not int
                or page_total < 0
                or type(page_from) is not int
                or type(page_to) is not int
                or not isinstance(items, list)
            ):
                raise ZeroChainHistoryError("zerochain_history_page_invalid")
            expected_to = min(end, page_total)
            if page_from != start or page_to != expected_to or len(items) != expected_to - start:
                raise ZeroChainHistoryError("zerochain_history_page_bounds_invalid")
            if total is None:
                total = page_total
                if total > self.max_transactions_per_contract:
                    raise ZeroChainHistoryError("zerochain_history_limit_exceeded")
            elif page_total != total:
                raise ZeroChainHistoryError("zerochain_history_changed_during_read")
            if not items and start < total:
                raise ZeroChainHistoryError("zerochain_history_page_incomplete")

            for item in items:
                if not isinstance(item, dict):
                    raise ZeroChainHistoryError("zerochain_history_transaction_ref_invalid")
                txid = item.get("txid")
                block_hash = item.get("blockhash")
                height = item.get("blockheight")
                confirmations = item.get("confirmations")
                if not isinstance(txid, str) or not _TXID.fullmatch(txid):
                    raise ZeroChainHistoryError("zerochain_history_transaction_ref_invalid")
                # Insight address history may include mempool entries. They
                # are intentionally excluded: contract state is confirmed-only.
                if type(height) is int and height == -1:
                    continue
                if type(confirmations) is int and confirmations == 0:
                    continue
                if (
                    not isinstance(block_hash, str)
                    or not _TXID.fullmatch(block_hash)
                    or type(height) is not int
                    or height < 0
                    or (confirmations is not None and (type(confirmations) is not int or confirmations < 1))
                ):
                    raise ZeroChainHistoryError("zerochain_history_transaction_ref_invalid")
                normalized_txid = txid.lower()
                if normalized_txid in seen:
                    raise ZeroChainHistoryError("zerochain_history_duplicate_transaction")
                seen.add(normalized_txid)
                refs.append((normalized_txid, block_hash.lower(), height))

            if len(items) > self.page_size:
                raise ZeroChainHistoryError("zerochain_history_page_size_invalid")
            start += len(items)

        # The page offsets count every address appearance, including any
        # unconfirmed entries skipped above; refs intentionally contain only
        # confirmed canonical candidates.
        return refs

    @staticmethod
    def _transaction_dict(transaction: ScannedTransaction, block: ScannedBlock, index: int) -> dict[str, Any]:
        return {
            "txid": transaction.txid,
            "block_height": block.height,
            "block_hash": block.block_hash,
            "transaction_index": index,
            "inputs": [
                {
                    "txid": item.txid,
                    "output_index": item.output_index,
                    "coinbase": item.coinbase,
                }
                for item in transaction.inputs
            ],
            "outputs": [
                {
                    "output_index": item.output_index,
                    "amount_units": item.amount_units,
                    "script_hex": item.script_hex,
                    "address": item.address,
                    **(
                        {"contract_metadata": item.contract_metadata}
                        if item.contract_metadata is not None
                        else {}
                    ),
                }
                for item in transaction.outputs
            ],
        }

    def __call__(
        self,
        current_block: ScannedBlock,
        current_transaction: ScannedTransaction,
    ) -> dict[str, dict[str, Any]]:
        if not isinstance(current_block, ScannedBlock) or not isinstance(current_transaction, ScannedTransaction):
            raise ZeroChainHistoryError("zerochain_history_current_position_invalid")
        try:
            current_index = next(
                index for index, item in enumerate(current_block.transactions)
                if item.txid == current_transaction.txid
            )
        except StopIteration as exc:
            raise ZeroChainHistoryError("zerochain_history_current_transaction_missing") from exc

        canonical_blocks: dict[str, ScannedBlock] = {}
        result: dict[str, dict[str, Any]] = {}
        current_addresses = {output.address for output in current_transaction.outputs if output.address}
        for contract_id, address in self.addresses_by_contract_id.items():
            if address not in current_addresses:
                continue
            refs = self._address_tx_refs(address)
            verified_candidates: list[tuple[ScannedBlock, int, ScannedTransaction]] = []
            for txid, block_hash, height in refs:
                if height > current_block.height:
                    continue
                if block_hash not in canonical_blocks:
                    block = self.block_reader.get_block_by_hash(
                        block_hash,
                        min_confirmations=self.min_confirmations,
                    )
                    if block.block_hash != block_hash:
                        raise ZeroChainHistoryError("zerochain_history_block_hash_mismatch")
                    canonical_blocks[block_hash] = block
                block = canonical_blocks[block_hash]
                if block.height != height:
                    raise ZeroChainHistoryError("zerochain_history_block_height_mismatch")
                tx_index = next(
                    (index for index, tx in enumerate(block.transactions) if tx.txid == txid),
                    None,
                )
                if tx_index is None:
                    raise ZeroChainHistoryError("zerochain_history_transaction_not_in_canonical_block")
                if height == current_block.height and tx_index >= current_index:
                    continue
                verified_candidates.append((block, tx_index, block.transactions[tx_index]))

            # Build an ephemeral set of canonical outpoints paid to this exact
            # contract address. A later indexed transaction is related to the
            # contract only if it either pays the address itself or spends one
            # of these verified outpoints. This proves outgoing PAYOUT linkage
            # without trusting Insight's vin.addr fields or requiring txindex.
            contract_outpoints = {
                (transaction.txid, output.output_index)
                for _, _, transaction in verified_candidates
                for output in transaction.outputs
                if output.address == address
            }
            history: list[dict[str, Any]] = []
            for block, tx_index, transaction in verified_candidates:
                pays_contract = any(
                    output.address == address for output in transaction.outputs
                )
                spends_contract = any(
                    not item.coinbase
                    and (item.txid, item.output_index) in contract_outpoints
                    for item in transaction.inputs
                )
                if not pays_contract and not spends_contract:
                    raise ZeroChainHistoryError(
                        "zerochain_history_transaction_not_related_to_contract_address"
                    )
                history.append(self._transaction_dict(transaction, block, tx_index))

            history.sort(key=lambda item: (item["block_height"], item["transaction_index"]))
            result[contract_id] = {
                "history_lookup": "zerochain_insight_address_index",
                "transaction_verification": "zerochain_canonical_rpc",
                "address": address,
                "through_block_hash": current_block.block_hash,
                "through_block_height": current_block.height,
                "through_transaction_index": current_index,
                "confirmed_transactions": history,
            }
        return result
