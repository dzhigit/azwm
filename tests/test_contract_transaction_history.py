import pytest

from azvm.chain_scan import (
    ScannedBlock,
    ScannedInput,
    ScannedOutput,
    ScannedTransaction,
)
from azvm.contract_transaction_history import (
    ContractTransactionHistoryError,
    ContractTransactionHistoryReader,
)


CONTRACT = "MATRIX_139"
PARENT = "00" * 32
REGISTER_TXID = "a" * 64


def make_tx(tx_char: str, sequence: int | None, operation: str = "EVENT"):
    outputs = [ScannedOutput(
        0, 150, "76a914" + "11" * 20 + "88ac", "t1participant"
    )]
    if sequence is not None:
        payload = (
            f"ALTYN:CONTRACT:{operation}:{CONTRACT}:1:{sequence}".encode()
        )
        if operation == "REGISTER":
            payload += b":" + bytes(32)
        if len(payload) <= 75:
            push = bytes([len(payload)]) + payload
        else:
            push = bytes([0x4c, len(payload)]) + payload
        outputs.append(ScannedOutput(1, 0, "6a" + push.hex(), None))
    return ScannedTransaction(
        tx_char * 64,
        (ScannedInput("ff" * 32, 0, False),),
        tuple(outputs),
    )


def make_block(height, *transactions):
    return ScannedBlock(
        block_hash=f"{height + 1:064x}",
        height=height,
        confirmations=5,
        previous_block_hash=PARENT if height == 10 else f"{height:064x}",
        transactions=tuple(transactions),
    )


def load_history(reader, *, min_confirmations=2, **kwargs):
    return ContractTransactionHistoryReader(
        reader, min_confirmations=min_confirmations
    ).load(
        activation_txid=REGISTER_TXID,
        activation_transaction_index=0,
        **kwargs,
    )


class Reader:
    def __init__(
        self, blocks, error=None, tip_heights=None, tip_height=None,
        max_blocks=1000, canonical_overrides=None,
    ):
        self.blocks = tuple(blocks)
        self.error = error
        self.calls = []
        self.tip_heights = list(tip_heights or [])
        self.tip_height = (
            tip_height if tip_height is not None
            else self.blocks[-1].height if self.blocks
            else 10
        )
        self.max_blocks = max_blocks
        self.canonical_overrides = dict(canonical_overrides or {})

    def get_confirmed_tip_height(self, *, min_confirmations):
        assert min_confirmations >= 1
        if self.tip_heights:
            return self.tip_heights.pop(0)
        return self.tip_height

    def get_blocks(self, start, end, *, min_confirmations, expected_previous_hash):
        self.calls.append((start, end, min_confirmations, expected_previous_hash))
        if self.error:
            raise self.error
        selected = tuple(
            block for block in self.blocks if start <= block.height <= end
        )
        assert selected[0].height == start
        assert selected[-1].height == end
        assert selected[0].previous_block_hash == expected_previous_hash
        return selected

    def get_canonical_block_hash(self, height):
        if height in self.canonical_overrides:
            return self.canonical_overrides[height]
        for block in self.blocks:
            if block.height == height:
                return block.block_hash
        raise RuntimeError("canonical_hash_missing")


def test_rebuilds_all_contract_operations_in_chain_order_without_persisting():
    reader = Reader([
        make_block(10, make_tx("a", 1, "REGISTER"), make_tx("b", None)),
        make_block(11, make_tx("c", 2, "CALL"), make_tx("d", 3, "PAYOUT")),
    ])
    history = load_history(
        reader,
        min_confirmations=3,
        contract_id=CONTRACT,
        start_height=10,
        end_height=11,
        expected_previous_hash=PARENT,
    )

    assert [
        (item.transaction.operation, item.transaction.sequence)
        for item in history
    ] == [("REGISTER", 1), ("CALL", 2), ("PAYOUT", 3)]
    assert [
        (item.block_height, item.transaction_index) for item in history
    ] == [(10, 0), (11, 0), (11, 1)]
    assert reader.calls == [(10, 11, 3, PARENT)]


def test_keeps_operation_sequences_independent_and_preserves_chain_order():
    reader = Reader([
        make_block(
            10,
            make_tx("a", 1, "REGISTER"),
            make_tx("b", 1, "EVENT"),
            make_tx("c", 3, "EVENT"),
            make_tx("d", 1, "PAYOUT"),
        )
    ])
    history = load_history(
        reader,
        contract_id=CONTRACT,
        start_height=10,
        end_height=10,
        expected_previous_hash=PARENT,
    )

    assert [
        (item.transaction.operation, item.transaction.sequence)
        for item in history
    ] == [("REGISTER", 1), ("EVENT", 1), ("EVENT", 3), ("PAYOUT", 1)]


def test_rejects_duplicate_txid_in_contract_history():
    reader = Reader([
        make_block(10, make_tx("a", 1, "REGISTER"), make_tx("a", 2))
    ])
    with pytest.raises(
        ContractTransactionHistoryError,
        match="contract_transaction_history_duplicate_txid",
    ):
        load_history(
            reader,
            contract_id=CONTRACT,
            start_height=10,
            end_height=10,
            expected_previous_hash=PARENT,
        )


def test_rejects_incomplete_block_range_even_if_reader_returns_partial_data():
    class PartialReader:
        max_blocks = 1000

        def get_confirmed_tip_height(self, *, min_confirmations):
            return 11

        def get_canonical_block_hash(self, height):
            return make_block(height).block_hash

        def get_blocks(self, start, end, *, min_confirmations, expected_previous_hash):
            return (make_block(start, make_tx("a", 1, "REGISTER")),)

    with pytest.raises(
        ContractTransactionHistoryError,
        match="contract_transaction_history_incomplete",
    ):
        load_history(
            PartialReader(),
            contract_id=CONTRACT,
            start_height=10,
            end_height=11,
            expected_previous_hash=PARENT,
        )


def test_rejects_invalid_contract_id_before_reading_chain():
    class NoReadReader:
        def get_blocks(self, *args, **kwargs):
            raise AssertionError("reader_must_not_be_called")

    with pytest.raises(ValueError, match="contract_transaction_contract_id_invalid"):
        load_history(
            NoReadReader(),
            contract_id="bad id",
            start_height=10,
            end_height=10,
            expected_previous_hash=PARENT,
        )


def test_replays_history_in_bounded_chunks_and_rechecks_all_heights():
    blocks = [
        make_block(10, make_tx("a", 1, "REGISTER")),
        make_block(11, make_tx("b", 2)),
        make_block(12, make_tx("c", 3)),
        make_block(13, make_tx("d", 4)),
    ]
    reader = Reader(blocks, max_blocks=2)

    history = load_history(
        reader,
        contract_id=CONTRACT,
        start_height=10,
        end_height=13,
        expected_previous_hash=PARENT,
    )

    assert [item.transaction.txid[0] for item in history] == ["a", "b", "c", "d"]
    assert [(call[0], call[1]) for call in reader.calls] == [(10, 11), (12, 13)]


def test_rejects_reorg_in_an_earlier_chunk_before_returning_history():
    blocks = [
        make_block(10, make_tx("a", 1, "REGISTER")),
        make_block(11, make_tx("b", 2)),
    ]
    reader = Reader(
        blocks,
        max_blocks=1,
        canonical_overrides={10: "ee" * 32},
    )

    with pytest.raises(
        ContractTransactionHistoryError,
        match="contract_transaction_history_block_not_canonical",
    ):
        load_history(
            reader,
            contract_id=CONTRACT,
            start_height=10,
            end_height=11,
            expected_previous_hash=PARENT,
        )


def test_rejects_stale_history_end_height_before_scanning():
    reader = Reader(
        [make_block(10, make_tx("a", 1, "REGISTER"))],
        tip_height=11,
    )

    with pytest.raises(
        ContractTransactionHistoryError,
        match="contract_transaction_history_tip_mismatch",
    ):
        load_history(
            reader,
            contract_id=CONTRACT,
            start_height=10,
            end_height=10,
            expected_previous_hash=PARENT,
        )

    assert reader.calls == []


def test_rejects_confirmed_tip_change_during_history_replay():
    reader = Reader(
        [make_block(10, make_tx("a", 1, "REGISTER"))],
        tip_heights=[10, 11],
    )

    with pytest.raises(
        ContractTransactionHistoryError,
        match="contract_transaction_history_confirmed_tip_changed",
    ):
        load_history(
            reader,
            contract_id=CONTRACT,
            start_height=10,
            end_height=10,
            expected_previous_hash=PARENT,
        )


def test_fails_closed_when_zerochain_cannot_supply_history():
    reader = Reader([], error=RuntimeError("zerochain_unavailable"))
    with pytest.raises(
        ContractTransactionHistoryError, match="zerochain_unavailable"
    ):
        load_history(
            reader,
            contract_id=CONTRACT,
            start_height=10,
            end_height=10,
            expected_previous_hash=PARENT,
        )


def test_validates_activation_boundary():
    reader = Reader([make_block(10, make_tx("a", 1, "REGISTER"))])
    history = load_history(
        reader,
        contract_id=CONTRACT,
        start_height=10,
        end_height=10,
        expected_previous_hash=PARENT,
    )
    assert len(history) == 1


def test_ignores_contract_markers_before_exact_register_position_in_activation_block():
    reader = Reader([
        make_block(
            10,
            make_tx("b", 77, "EVENT"),
            make_tx("a", 1, "REGISTER"),
            make_tx("c", 1, "EVENT"),
        ),
    ])

    history = ContractTransactionHistoryReader(reader).load(
        contract_id=CONTRACT,
        start_height=10,
        end_height=10,
        expected_previous_hash=PARENT,
        activation_txid="a" * 64,
        activation_transaction_index=1,
    )

    assert [
        (item.transaction.operation, item.transaction.sequence)
        for item in history
    ] == [("REGISTER", 1), ("EVENT", 1)]
    assert [item.transaction.txid[0] for item in history] == ["a", "c"]


def test_rejects_activation_anchor_when_txid_does_not_match_position():
    reader = Reader([make_block(10, make_tx("a", 1, "REGISTER"))])

    with pytest.raises(
        ContractTransactionHistoryError,
        match="contract_transaction_history_activation_mismatch",
    ):
        ContractTransactionHistoryReader(reader).load(
            contract_id=CONTRACT,
            start_height=10,
            end_height=10,
            expected_previous_hash=PARENT,
            activation_txid="b" * 64,
            activation_transaction_index=0,
        )


def test_rejects_activation_anchor_that_is_not_register_sequence_one():
    reader = Reader([make_block(10, make_tx("a", 1, "EVENT"))])

    with pytest.raises(
        ContractTransactionHistoryError,
        match="contract_transaction_history_activation_invalid",
    ):
        ContractTransactionHistoryReader(reader).load(
            contract_id=CONTRACT,
            start_height=10,
            end_height=10,
            expected_previous_hash=PARENT,
            activation_txid="a" * 64,
            activation_transaction_index=0,
        )
