import pytest

from azvm.chain_reader import ZeroChainBlockReadError
from azvm.chain_scan import (
    ScannedBlock, ScannedInput, ScannedOutput, ScannedTransaction,
)
from azvm.contract_event_router import ContractEventCandidate
from azvm.contract_event_verifier import (
    ContractEventVerificationError,
    ContractEventVerifier,
)


TXID = "a" * 64
BLOCK_HASH = "b" * 64
ADDRESS = "ZregisteredAddress"


def make_block(*, confirmations=3, txid=TXID, amount=150, address=ADDRESS,
               sequence=7, contract_id="MATRIX_139", version=1, operation="EVENT"):
    payload = (
        f"ALTYN:CONTRACT:{operation}:{contract_id}:{version}:{sequence}".encode()
    )
    marker = ScannedOutput(
        1, 0, "6a" + bytes([len(payload)]).hex() + payload.hex(), None
    )
    payment = ScannedOutput(0, amount, "76a914" + "11" * 20 + "88ac", address)
    tx = ScannedTransaction(
        txid=txid,
        inputs=(ScannedInput("c" * 64, 0, False),),
        outputs=(payment, marker),
    )
    return ScannedBlock(
        block_hash=BLOCK_HASH,
        height=123,
        confirmations=confirmations,
        previous_block_hash="d" * 64,
        transactions=(tx,),
    )


def candidate():
    return ContractEventCandidate(
        contract_id="MATRIX_139",
        protocol_version=1,
        sequence=7,
        operation="EVENT",
        event_id=f"{TXID}:0",
        txid=TXID,
        output_index=0,
        recipient=ADDRESS,
        amount_units=150,
        chain="ZeroChain",
        network="testnet",
        block_height=123,
        block_hash=BLOCK_HASH,
        transaction_index=0,
    )


class FakeReader:
    def __init__(self, block=None, error=None):
        self.block = block or make_block()
        self.error = error
        self.calls = []

    def get_block_by_hash(self, block_hash, *, min_confirmations=1):
        self.calls.append((block_hash, min_confirmations))
        if self.error:
            raise self.error
        return self.block


def test_verifies_candidate_against_fresh_canonical_block():
    reader = FakeReader()
    result = ContractEventVerifier(reader, min_confirmations=3).verify(candidate())

    assert result.candidate == candidate()
    assert result.confirmations == 3
    assert reader.calls == [(BLOCK_HASH, 3)]


@pytest.mark.parametrize(
    ("block", "error_code"),
    [
        (make_block(confirmations=1), "contract_event_finality_insufficient"),
        (make_block(txid="e" * 64), "contract_event_transaction_mismatch"),
        (make_block(amount=149), "contract_event_amount_mismatch"),
        (make_block(address="Zattacker"), "contract_event_recipient_mismatch"),
        (make_block(sequence=8), "contract_event_metadata_mismatch"),
        (make_block(contract_id="OTHER"), "contract_event_metadata_mismatch"),
        (make_block(version=2), "contract_event_metadata_mismatch"),
        (make_block(operation="PAYOUT"), "contract_event_metadata_mismatch"),
    ],
)
def test_rejects_candidate_mismatch(block, error_code):
    with pytest.raises(ContractEventVerificationError, match=error_code):
        ContractEventVerifier(FakeReader(block), min_confirmations=2).verify(candidate())


def test_rejects_orphaned_or_noncanonical_block():
    reader = FakeReader(error=ZeroChainBlockReadError("zerochain_block_not_canonical"))
    with pytest.raises(ContractEventVerificationError, match="zerochain_block_not_canonical"):
        ContractEventVerifier(reader).verify(candidate())


def test_rejects_wrong_block_height():
    block = make_block()
    block = ScannedBlock(
        block_hash=block.block_hash,
        height=124,
        confirmations=3,
        previous_block_hash=block.previous_block_hash,
        transactions=block.transactions,
    )
    with pytest.raises(ContractEventVerificationError, match="contract_event_block_height_mismatch"):
        ContractEventVerifier(FakeReader(block)).verify(candidate())


def test_rejects_missing_transaction_index():
    block = make_block()
    block = ScannedBlock(
        block_hash=block.block_hash,
        height=block.height,
        confirmations=block.confirmations,
        previous_block_hash=block.previous_block_hash,
        transactions=(),
    )
    with pytest.raises(ContractEventVerificationError, match="contract_event_transaction_missing"):
        ContractEventVerifier(FakeReader(block)).verify(candidate())


def test_rejects_tampered_candidate_identity():
    item = candidate()
    tampered = ContractEventCandidate(
        **{**item.__dict__, "event_id": "f" * 64 + ":0"}
    )
    with pytest.raises(ContractEventVerificationError, match="contract_event_identity_invalid"):
        ContractEventVerifier(FakeReader()).verify(tampered)


def test_rejects_invalid_confirmation_policy():
    with pytest.raises(ValueError, match="contract_event_min_confirmations_invalid"):
        ContractEventVerifier(FakeReader(), min_confirmations=0)
