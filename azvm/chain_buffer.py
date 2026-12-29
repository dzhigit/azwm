"""Bounded, volatile transaction handoff for canonical ZeroChain blocks.

This queue is operational backpressure only. It is not the matrix participant
FIFO, does not persist a cursor, and is discarded on process restart.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
import re

from .chain_scan import ScannedBlock, ScannedTransaction


_HASH = re.compile(r"^[0-9a-f]{64}$")


class ChainBufferError(RuntimeError):
    """Raised when a block batch cannot be safely accepted."""


@dataclass(frozen=True)
class BufferedTransaction:
    block_height: int
    block_hash: str
    transaction_index: int
    transaction: ScannedTransaction


class InMemoryTransactionBuffer:
    """Hold a bounded number of transactions in canonical block order."""

    def __init__(self, *, max_transactions: int = 10_000):
        if type(max_transactions) is not int or max_transactions < 1:
            raise ValueError("zerochain_buffer_capacity_invalid")
        self.max_transactions = max_transactions
        self._items: deque[BufferedTransaction] = deque()
        self._last_block_height: int | None = None
        self._last_block_hash: str | None = None

    def __len__(self) -> int:
        return len(self._items)

    @property
    def last_block(self) -> tuple[int, str] | None:
        """Most recently accepted block checkpoint, held in RAM only."""
        if self._last_block_height is None or self._last_block_hash is None:
            return None
        return self._last_block_height, self._last_block_hash

    def append_blocks(self, blocks: Iterable[ScannedBlock]) -> int:
        """Atomically enqueue a contiguous batch without unbounded staging.

        The first batch may begin at any externally verified height. Later
        batches must extend the last accepted block by exactly one. Overflow
        or malformed input leaves the existing queue and RAM tip unchanged.
        """
        previous_height = self._last_block_height
        previous_hash = self._last_block_hash
        staged: list[BufferedTransaction] = []

        for block in blocks:
            if not isinstance(block, ScannedBlock):
                raise TypeError("zerochain_buffer_block_invalid")
            if (
                type(block.height) is not int
                or block.height < 0
                or type(block.confirmations) is not int
                or block.confirmations < 1
                or not isinstance(block.block_hash, str)
                or not _HASH.fullmatch(block.block_hash)
                or (
                    block.previous_block_hash is not None
                    and (
                        not isinstance(block.previous_block_hash, str)
                        or not _HASH.fullmatch(block.previous_block_hash)
                    )
                )
                or not isinstance(block.transactions, tuple)
                or not block.transactions
                or any(not isinstance(tx, ScannedTransaction) for tx in block.transactions)
            ):
                raise ChainBufferError("zerochain_buffer_block_invalid")

            if previous_height is not None:
                if block.height != previous_height + 1:
                    raise ChainBufferError("zerochain_buffer_height_discontinuity")
                if block.previous_block_hash != previous_hash:
                    raise ChainBufferError("zerochain_buffer_chain_disconnected")

            for index, transaction in enumerate(block.transactions):
                if len(self._items) + len(staged) >= self.max_transactions:
                    raise ChainBufferError("zerochain_buffer_capacity_exceeded")
                staged.append(BufferedTransaction(
                    block_height=block.height,
                    block_hash=block.block_hash,
                    transaction_index=index,
                    transaction=transaction,
                ))
            previous_height = block.height
            previous_hash = block.block_hash

        self._items.extend(staged)
        if previous_height is not None:
            self._last_block_height = previous_height
            self._last_block_hash = previous_hash
        return len(staged)

    def pop_batch(self, *, max_items: int = 100) -> tuple[BufferedTransaction, ...]:
        """Remove up to max_items oldest transactions for ordered execution."""
        if type(max_items) is not int or max_items < 1:
            raise ValueError("zerochain_buffer_batch_size_invalid")
        count = min(max_items, len(self._items))
        return tuple(self._items.popleft() for _ in range(count))

    def reset_to_checkpoint(
        self, *, height: int | None, block_hash: str | None
    ) -> None:
        """Discard pending work and resume from a caller-verified canonical tip.

        The checkpoint must come from a fresh trusted chain read. It is kept
        only in RAM and is never written as historical AZVM state.
        """
        if height is None and block_hash is None:
            self._items.clear()
            self._last_block_height = None
            self._last_block_hash = None
            return
        if (
            type(height) is not int
            or height < 0
            or not isinstance(block_hash, str)
            or not _HASH.fullmatch(block_hash)
        ):
            raise ValueError("zerochain_buffer_checkpoint_invalid")
        self._items.clear()
        self._last_block_height = height
        self._last_block_hash = block_hash

    def clear(self) -> None:
        """Discard pending RAM work while retaining the accepted volatile tip."""
        self._items.clear()
