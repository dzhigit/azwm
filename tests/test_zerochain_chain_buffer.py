import pytest

from azvm.chain_buffer import ChainBufferError, InMemoryTransactionBuffer
from azvm.chain_scan import ScannedBlock, ScannedTransaction, ScannedInput, ScannedOutput
from azvm.chain_reader import ZeroChainBlockReader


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



def test_buffer_reset_discards_orphaned_work_and_resumes_from_verified_ancestor():
    first = scanned_block(10, "a", "0" * 64)
    orphan = scanned_block(11, "b", first.block_hash)
    replacement = scanned_block(11, "c", first.block_hash)
    next_block = scanned_block(12, "d", replacement.block_hash)
    buffer = InMemoryTransactionBuffer()
    buffer.append_blocks((first, orphan))

    buffer.reset_to_checkpoint(height=10, block_hash=first.block_hash)
    assert len(buffer) == 0
    assert buffer.last_block == (10, first.block_hash)

    assert buffer.append_blocks((replacement, next_block)) == 4
    assert buffer.last_block == (12, next_block.block_hash)
    assert [item.block_hash for item in buffer.pop_batch(max_items=4)] == [
        replacement.block_hash, replacement.block_hash,
        next_block.block_hash, next_block.block_hash,
    ]


@pytest.mark.parametrize(
    ("height", "block_hash"),
    [(None, "a" * 64), (1, None), (-1, "a" * 64), (1.0, "a" * 64), (1, "bad")],
)
def test_buffer_rejects_invalid_reset_checkpoint(height, block_hash):
    buffer = InMemoryTransactionBuffer()
    with pytest.raises(ValueError, match="zerochain_buffer_checkpoint_invalid"):
        buffer.reset_to_checkpoint(height=height, block_hash=block_hash)



def test_verbose_block_reader_feeds_bounded_transaction_buffer_in_chain_order():
    def payload(height, block_hash, previous_hash, tx_number):
        return {
            "hash": block_hash * 64,
            "height": height,
            "confirmations": 2,
            "previousblockhash": previous_hash,
            "tx": [{
                "txid": f"{tx_number:064x}",
                "vin": [{"coinbase": "abcd"}],
                "vout": [{
                    "n": 0,
                    "valueZat": 1,
                    "scriptPubKey": {"hex": "6a01ab", "addresses": []},
                }],
            }],
        }

    blocks_by_height = {
        50: payload(50, "a", "0" * 64, 500),
        51: payload(51, "b", "a" * 64, 510),
    }
    def rpc(method, params):
        if method == "getblockhash":
            return blocks_by_height[params[0]]["hash"]
        if method == "getblock":
            return blocks_by_height[params[0]]
        raise AssertionError("unexpected RPC method: " + method)

    reader = ZeroChainBlockReader(rpc)
    scanned = reader.get_blocks(
        50, 51, min_confirmations=1, expected_previous_hash="0" * 64
    )
    buffer = InMemoryTransactionBuffer(max_transactions=2)

    assert buffer.append_blocks(scanned) == 2
    items = buffer.pop_batch(max_items=2)
    assert [(item.block_height, item.transaction.txid) for item in items] == [
        (50, f"{500:064x}"),
        (51, f"{510:064x}"),
    ]
