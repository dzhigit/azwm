import pytest

from azvm.chain_buffer import ChainBufferError, InMemoryTransactionBuffer
from azvm.chain_scan import ScannedBlock, ScannedTransaction, ScannedInput, ScannedOutput


def scanned_block(height, block_hash, previous_hash):
    transactions = tuple(
        ScannedTransaction(
            txid=f"{height * 10 + index:064x}",
            inputs=(ScannedInput(None, None, True),),
            outputs=(ScannedOutput(0, 1, "6a01ab", None),),
        )
        for index in range(2)
    )
    return ScannedBlock(
        block_hash=block_hash * 64,
        height=height,
        confirmations=1,
        previous_block_hash=previous_hash,
        transactions=transactions,
    )


def test_buffer_preserves_block_and_transaction_order():
    first = scanned_block(10, "a", "0" * 64)
    second = scanned_block(11, "b", first.block_hash)
    buffer = InMemoryTransactionBuffer(max_transactions=5)

    assert buffer.append_blocks((first, second)) == 4
    assert len(buffer) == 4
    assert buffer.last_block == (11, second.block_hash)
    items = buffer.pop_batch(max_items=3)
    assert [(item.block_height, item.transaction_index) for item in items] == [
        (10, 0), (10, 1), (11, 0)
    ]
    assert len(buffer) == 1
    assert buffer.pop_batch()[0].block_height == 11
    assert len(buffer) == 0


def test_buffer_rejects_disconnected_batch_atomically():
    first = scanned_block(10, "a", "0" * 64)
    disconnected = scanned_block(11, "b", "f" * 64)
    buffer = InMemoryTransactionBuffer()
    with pytest.raises(ChainBufferError, match="zerochain_buffer_chain_disconnected"):
        buffer.append_blocks((first, disconnected))
    assert len(buffer) == 0
    assert buffer.last_block is None


def test_buffer_requires_next_batch_to_extend_accepted_tip():
    first = scanned_block(10, "a", "0" * 64)
    wrong_next = scanned_block(12, "c", first.block_hash)
    buffer = InMemoryTransactionBuffer()
    buffer.append_blocks((first,))
    with pytest.raises(ChainBufferError, match="zerochain_buffer_height_discontinuity"):
        buffer.append_blocks((wrong_next,))
    assert len(buffer) == 2
    assert buffer.last_block == (10, first.block_hash)


def test_buffer_rejects_capacity_overflow_without_partial_enqueue():
    first = scanned_block(10, "a", "0" * 64)
    buffer = InMemoryTransactionBuffer(max_transactions=1)
    with pytest.raises(ChainBufferError, match="zerochain_buffer_capacity_exceeded"):
        buffer.append_blocks((first,))
    assert len(buffer) == 0
    assert buffer.last_block is None


def test_buffer_stops_consuming_input_when_capacity_is_exceeded():
    first = scanned_block(10, "a", "0" * 64)
    consumed = []

    def blocks():
        consumed.append(1)
        yield first
        consumed.append(2)
        yield scanned_block(11, "b", first.block_hash)
        consumed.append(3)

    buffer = InMemoryTransactionBuffer(max_transactions=1)
    with pytest.raises(ChainBufferError, match="zerochain_buffer_capacity_exceeded"):
        buffer.append_blocks(blocks())
    assert consumed == [1]
    assert len(buffer) == 0
    assert buffer.last_block is None


def test_buffer_empty_append_and_clear_are_safe():
    first = scanned_block(10, "a", "0" * 64)
    buffer = InMemoryTransactionBuffer()
    assert buffer.append_blocks(()) == 0
    buffer.append_blocks((first,))
    buffer.clear()
    assert len(buffer) == 0
    assert buffer.last_block == (10, first.block_hash)


@pytest.mark.parametrize("capacity", [0, -1, True, 1.0])
def test_buffer_rejects_invalid_capacity(capacity):
    with pytest.raises(ValueError, match="zerochain_buffer_capacity_invalid"):
        InMemoryTransactionBuffer(max_transactions=capacity)


@pytest.mark.parametrize("batch_size", [0, -1, True, 1.0])
def test_buffer_rejects_invalid_pop_batch_size(batch_size):
    with pytest.raises(ValueError, match="zerochain_buffer_batch_size_invalid"):
        InMemoryTransactionBuffer().pop_batch(max_items=batch_size)
