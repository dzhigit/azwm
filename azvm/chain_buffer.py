"""Bounded, volatile transaction handoff for canonical ZeroChain blocks.

This queue is operational backpressure only. It is not the matrix participant
FIFO, does not persist a cursor, and is discarded on process restart.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Iterable

from .chain_scan import ScannedBlock, ScannedTransaction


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
        """Atomically enqueue all transactions from a contiguous block batch.

        The first batch may begin at any externally verified height. Later
        batches must extend the last accepted block by exactly one. A rejected
        batch leaves both the queue and its in-memory tip unchanged.
        """
        batch = tuple(blocks)
        if not batch:
            return 0
        if any(not isinstance(block, ScannedBlock) for block in batch):
            raise TypeError("zerochain_buffer_block_invalid")

        previous_height = self._last_block_height
        previous_hash = self._last_block_hash
        staged: list[BufferedTransaction] = []

        for block in batch:
            if previous_height is not None:
                if block.height != previous_height + 1:
                    raise ChainBufferError("zerochain_buffer_height_discontinuity")
                if block.previous_block_hash != previous_hash:
                    raise ChainBufferError("zerochain_buffer_chain_disconnected")
            for index, transaction in enumerate(block.transactions):
                staged.append(BufferedTransaction(
                    block_height=block.height,
                    block_hash=block.block_hash,
                    transaction_index=index,
                    transaction=transaction,
                ))
            previous_height = block.height
            previous_hash = block.block_hash

        if len(self._items) + len(staged) > self.max_transactions:
            raise ChainBufferError("zerochain_buffer_capacity_exceeded")

        self._items.extend(staged)
        self._last_block_height = previous_height
        self._last_block_hash = previous_hash
        return len(staged)

    def pop_batch(self, *, max_items: int = 100) -> tuple[BufferedTransaction, ...]:
        """Remove up to max_items oldest transactions for ordered execution."""
        if type(max_items) is not int or max_items < 1:
            raise ValueError("zerochain_buffer_batch_size_invalid")
        count = min(max_items, len(self._items))
        return tuple(self._items.popleft() for _ in range(count))

    def clear(self) -> None:
        """Discard pending RAM work; does not change any blockchain state."""
        self._items.clear()
