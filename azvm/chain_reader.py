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
    """Fetch and parse one verbose block through an injected RPC callable.

    The callable contract is rpc_call(method, params) -> decoded JSON result.
    It should implement authenticated transport, bounded timeouts, and
    response/error handling. No endpoint or credentials are stored here.
    """

    def __init__(self, rpc_call: RpcCall):
        if not callable(rpc_call):
            raise TypeError("zerochain_rpc_callable_required")
        self._rpc_call = rpc_call

    def get_block(
        self,
        height: int,
        *,
        expected_hash: str | None = None,
    ) -> ScannedBlock:
        if type(height) is not int or height < 0:
            raise ValueError("zerochain_requested_height_invalid")

        # ZeroChain's getblock supports a height/hash identifier and verbosity 2.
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
            normalized = expected_hash.lower()
            if block.block_hash != normalized:
                raise ZeroChainBlockReadError("zerochain_block_hash_mismatch")

        return block

    def get_blocks(
        self,
        start_height: int,
        end_height: int,
        *,
        min_confirmations: int = 1,
    ) -> tuple[ScannedBlock, ...]:
        """Read a bounded canonical block range in chain order.

        Results live only in the caller's working memory. This method does not
        persist a cursor, transaction history, or participant state.
        """
        if (
            type(start_height) is not int
            or type(end_height) is not int
            or start_height < 0
            or end_height < start_height
        ):
            raise ValueError("zerochain_block_range_invalid")
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("zerochain_min_confirmations_invalid")

        blocks: list[ScannedBlock] = []
        previous: ScannedBlock | None = None
        for height in range(start_height, end_height + 1):
            block = self.get_block(height)
            if block.confirmations < min_confirmations:
                raise ZeroChainBlockReadError(
                    "zerochain_block_confirmations_insufficient"
                )
            if previous is not None and block.previous_block_hash != previous.block_hash:
                raise ZeroChainBlockReadError("zerochain_block_range_disconnected")
            blocks.append(block)
            previous = block

        return tuple(blocks)
