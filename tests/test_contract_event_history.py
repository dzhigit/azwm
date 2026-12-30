import pytest

from azvm.chain_reader import ZeroChainBlockReadError
from azvm.chain_scan import ScannedBlock, ScannedInput, ScannedOutput, ScannedTransaction
from azvm.contract_event_history import (
    ContractEventHistoryError,
    ContractEventHistoryProvider,
)
from azvm.registry import ContractAddressRegistry


CONTRACT = "MATRIX_139"
ADDRESS = "Zcontract"
PARENT = "0" * 64


def make_block(height, *, sequence=None, tx_char="a", confirmations=4):
    txs = []
    if sequence is not None:
        txid = tx_char * 64
        payload = f"ALTYN:CONTRACT:EVENT:{CONTRACT}:1:{sequence}".encode()
        marker = ScannedOutput(
            1, 0, "6a" + bytes([len(payload)]).hex() + payload.hex(), None
        )
        payment = ScannedOutput(
            0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS
        )
        txs.append(ScannedTransaction(
            txid, (ScannedInput("f" * 64, 0, False),), (payment, marker)
        ))
    else:
        txs.append(ScannedTransaction(
            tx_char * 64,
            (ScannedInput("f" * 64, 0, False),),
            (ScannedOutput(0, 1, "51", "Zunrelated"),),
        ))
    return ScannedBlock(
        block_hash=("%x" % (height + 1)).rjust(64, "0"),
        height=height,
        confirmations=confirmations,
        previous_block_hash=PARENT if height == 10 else ("%x" % height).rjust(64, "0"),
        transactions=tuple(txs),
    )


class FakeReader:
    def __init__(self, blocks, error=None, verification_error=None):
        self.blocks = tuple(blocks)
        self.error = error
        self.verification_error = verification_error
        self.range_calls = []
        self.block_calls = []

    def get_blocks(self, start, end, *, min_confirmations=1,
                   expected_previous_hash=None):
        self.range_calls.append((start, end, min_confirmations, expected_previous_hash))
        if self.error:
            raise self.error
        assert self.blocks[0].height == start
        assert self.blocks[-1].height == end
        assert self.blocks[0].previous_block_hash == expected_previous_hash
        return self.blocks

    def get_block_by_hash(self, block_hash, *, min_confirmations=1):
        self.block_calls.append((block_hash, min_confirmations))
        if self.verification_error:
            raise self.verification_error
        for block in self.blocks:
            if block.block_hash == block_hash:
                if block.confirmations < min_confirmations:
                    raise ZeroChainBlockReadError("zerochain_block_confirmations_insufficient")
                return block
        raise ZeroChainBlockReadError("zerochain_block_not_canonical")


def provider(tmp_path, reader):
    registry = ContractAddressRegistry(tmp_path / "registry.jsonl")
    registry.register(
        contract_id=CONTRACT, chain="ZeroChain", network="testnet", address=ADDRESS
    )
    return ContractEventHistoryProvider(
        reader, registry, chain="ZeroChain", network="testnet",
        min_confirmations=3,
    )


def test_rebuilds_verified_history_in_canonical_order(tmp_path):
    blocks = [
        make_block(10, sequence=1, tx_char="a"),
        make_block(11, sequence=2, tx_char="b"),
        make_block(12, sequence=None, tx_char="c"),
    ]
    reader = FakeReader(blocks)
    history = provider(tmp_path, reader).load(
        contract_id=CONTRACT, start_height=10, end_height=12,
        expected_previous_hash=PARENT,
    )
    assert [item.candidate.sequence for item in history] == [1, 2]
    assert [item.candidate.event_id for item in history] == [
        "a" * 64 + ":0", "b" * 64 + ":0"
    ]
    assert len(reader.block_calls) == 2
    assert reader.range_calls == [(10, 12, 3, PARENT)]


def test_rejects_duplicate_event_identity_in_rebuilt_range(tmp_path):
    blocks = [
        make_block(10, sequence=1, tx_char="a"),
        make_block(11, sequence=2, tx_char="a"),
    ]
    with pytest.raises(ContractEventHistoryError, match="duplicate_event_id"):
        provider(tmp_path, FakeReader(blocks)).load(
            contract_id=CONTRACT, start_height=10, end_height=11,
            expected_previous_hash=PARENT,
        )


def test_rejects_duplicate_sequence_in_rebuilt_range(tmp_path):
    blocks = [
        make_block(10, sequence=1, tx_char="a"),
        make_block(11, sequence=1, tx_char="b"),
    ]
    with pytest.raises(ContractEventHistoryError, match="duplicate_sequence"):
        provider(tmp_path, FakeReader(blocks)).load(
            contract_id=CONTRACT, start_height=10, end_height=11,
            expected_previous_hash=PARENT,
        )


def test_fails_closed_when_chain_range_is_not_canonical(tmp_path):
    reader = FakeReader([], error=ZeroChainBlockReadError("zerochain_block_not_canonical"))
    with pytest.raises(ContractEventHistoryError, match="zerochain_block_not_canonical"):
        provider(tmp_path, reader).load(
            contract_id=CONTRACT, start_height=10, end_height=10,
            expected_previous_hash=PARENT,
        )


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"contract_id": "", "start_height": 10, "end_height": 10,
          "expected_previous_hash": PARENT}, "contract_id_invalid"),
        ({"contract_id": CONTRACT, "start_height": 10, "end_height": 9,
          "expected_previous_hash": PARENT}, "range_invalid"),
        ({"contract_id": CONTRACT, "start_height": 10, "end_height": 10,
          "expected_previous_hash": "bad"}, "parent_hash_invalid"),
    ],
)
def test_validates_history_range_inputs(tmp_path, kwargs, error):
    item = provider(tmp_path, FakeReader([make_block(10)]))
    with pytest.raises(ValueError, match=error):
        item.load(**kwargs)


def test_reorg_between_range_scan_and_event_verification_fails_closed(tmp_path):
    blocks = [make_block(10, sequence=1, tx_char="a")]
    reader = FakeReader(
        blocks,
        verification_error=ZeroChainBlockReadError("zerochain_block_not_canonical"),
    )
    with pytest.raises(ContractEventHistoryError, match="zerochain_block_not_canonical"):
        provider(tmp_path, reader).load(
            contract_id=CONTRACT, start_height=10, end_height=10,
            expected_previous_hash=PARENT,
        )
    assert reader.range_calls
    assert reader.block_calls == [(blocks[0].block_hash, 3)]
