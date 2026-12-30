"""Read-only ZeroChain JSON-RPC adapter for verbose block retrieval.

The transport is injected by the caller so credentials, endpoint selection,
timeouts, and HTTP policy stay outside this module. This adapter never writes
state and never submits transactions.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .chain_scan import (
    ScannedBlock,
    ZeroChainBlockParseError,
    parse_verbose_block,
)


RpcCall = Callable[[str, list[Any]], Any]


class ZeroChainBlockReadError(RuntimeError):
    """Raised when a requested block cannot be safely read."""


class ZeroChainBlockReader:
    """Fetch and parse verbose blocks through an injected RPC callable."""

    def __init__(self, rpc_call: RpcCall, *, max_blocks: int = 1_000):
        if not callable(rpc_call):
            raise TypeError("zerochain_rpc_callable_required")
        if type(max_blocks) is not int or max_blocks < 1:
            raise ValueError("zerochain_block_batch_limit_invalid")
        self._rpc_call = rpc_call
        self.max_blocks = max_blocks

    def get_confirmed_tip_height(self, *, min_confirmations: int = 1) -> int:
        """Return the highest height that currently meets the confirmation floor."""
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("zerochain_min_confirmations_invalid")
        tip_height = self._rpc_call("getblockcount", [])
        if type(tip_height) is not int or tip_height < 0:
            raise ZeroChainBlockReadError("zerochain_chain_tip_height_invalid")
        confirmed_height = tip_height - min_confirmations + 1
        if confirmed_height < 0:
            raise ZeroChainBlockReadError("zerochain_confirmed_tip_unavailable")
        return confirmed_height

    def get_canonical_block_hash(self, height: int) -> str:
        """Return the active-chain hash currently mapped to a block height."""
        if type(height) is not int or height < 0:
            raise ValueError("zerochain_requested_height_invalid")
        canonical_hash = self._rpc_call("getblockhash", [height])
        if (
            not isinstance(canonical_hash, str)
            or len(canonical_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in canonical_hash)
        ):
            raise ZeroChainBlockReadError("zerochain_canonical_block_hash_invalid")
        return canonical_hash.lower()

    def get_block(
        self,
        height: int,
        *,
        expected_hash: str | None = None,
    ) -> ScannedBlock:
        if type(height) is not int or height < 0:
            raise ValueError("zerochain_requested_height_invalid")
        payload = self._rpc_call("getblock", [height, 2])
        try:
            block = parse_verbose_block(payload)
        except ZeroChainBlockParseError as exc:
            raise ZeroChainBlockReadError(str(exc)) from exc
        if block.height != height:
            raise ZeroChainBlockReadError("zerochain_block_height_mismatch")
        if expected_hash is not None:
            if (
                not isinstance(expected_hash, str)
                or len(expected_hash) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in expected_hash)
            ):
                raise ValueError("zerochain_expected_hash_invalid")
            if block.block_hash != expected_hash.lower():
                raise ZeroChainBlockReadError("zerochain_block_hash_mismatch")
        return block

    def get_block_by_hash(
        self,
        block_hash: str,
        *,
        min_confirmations: int = 1,
    ) -> ScannedBlock:
        """Fetch a block and prove it is on the active chain."""
        if (
            not isinstance(block_hash, str)
            or len(block_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in block_hash)
        ):
            raise ValueError("zerochain_requested_block_hash_invalid")
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("zerochain_min_confirmations_invalid")
        requested_hash = block_hash.lower()
        payload = self._rpc_call("getblock", [requested_hash, 2])
        try:
            block = parse_verbose_block(payload)
        except ZeroChainBlockParseError as exc:
            raise ZeroChainBlockReadError(str(exc)) from exc
        if block.block_hash != requested_hash:
            raise ZeroChainBlockReadError("zerochain_block_hash_mismatch")
        if block.confirmations < min_confirmations:
            raise ZeroChainBlockReadError("zerochain_block_confirmations_insufficient")
        canonical_hash = self._rpc_call("getblockhash", [block.height])
        if (
            not isinstance(canonical_hash, str)
            or len(canonical_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in canonical_hash)
        ):
            raise ZeroChainBlockReadError("zerochain_canonical_block_hash_invalid")
        if canonical_hash.lower() != requested_hash:
            raise ZeroChainBlockReadError("zerochain_block_not_canonical")
        return block

    def get_blocks(
        self,
        start_height: int,
        end_height: int,
        *,
        min_confirmations: int = 1,
        expected_previous_hash: str | None = None,
    ) -> tuple[ScannedBlock, ...]:
        """Read a bounded canonical block range in chain order."""
        if (
            type(start_height) is not int
            or type(end_height) is not int
            or start_height < 0
            or end_height < start_height
        ):
            raise ValueError("zerochain_block_range_invalid")
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("zerochain_min_confirmations_invalid")
        if end_height - start_height + 1 > self.max_blocks:
            raise ValueError("zerochain_block_batch_too_large")
        if expected_previous_hash is not None and (
            not isinstance(expected_previous_hash, str)
            or len(expected_previous_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in expected_previous_hash)
        ):
            raise ValueError("zerochain_previous_block_hash_invalid")

        blocks: list[ScannedBlock] = []
        previous: ScannedBlock | None = None
        for height in range(start_height, end_height + 1):
            block = self.get_block(height)
            if block.confirmations < min_confirmations:
                raise ZeroChainBlockReadError("zerochain_block_confirmations_insufficient")
            expected_parent = (
                previous.block_hash if previous is not None else
                expected_previous_hash.lower() if expected_previous_hash is not None else None
            )
            if expected_parent is not None and block.previous_block_hash != expected_parent:
                raise ZeroChainBlockReadError("zerochain_block_range_disconnected")
            blocks.append(block)
            previous = block

        # Re-check every height after the complete range has been read.
        for block in blocks:
            if self.get_canonical_block_hash(block.height) != block.block_hash:
                raise ZeroChainBlockReadError("zerochain_block_not_canonical")
        return tuple(blocks)
