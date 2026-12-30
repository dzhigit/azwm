import pytest

from azvm.chain_scan import ScannedInput, ScannedOutput, ScannedTransaction
from azvm.contract_transaction import (
    ContractTransactionParseError,
    extract_contract_transaction,
)


CONTRACT = "MATRIX_139"
TXID = "ab" * 32


def marker(payload: bytes, index: int = 1) -> ScannedOutput:
    assert len(payload) <= 75
    script = "6a" + bytes([len(payload)]).hex() + payload.hex()
    return ScannedOutput(index, 0, script, None)


def payment(index: int = 0) -> ScannedOutput:
    return ScannedOutput(
        index, 500, "76a914" + "11" * 20 + "88ac", "t1recipient"
    )


def tx(*outputs: ScannedOutput) -> ScannedTransaction:
    return ScannedTransaction(
        TXID, (ScannedInput("cd" * 32, 0, False),), tuple(outputs)
    )


def test_extracts_any_operation_for_exact_contract_without_interpreting_it():
    transaction = tx(
        payment(),
        marker(b"ALTYN:CONTRACT:PAYOUT:MATRIX_139:1:17"),
    )

    found = extract_contract_transaction(transaction, contract_id=CONTRACT)

    assert found is not None
    assert found.txid == TXID
    assert found.contract_id == CONTRACT
    assert found.operation == "PAYOUT"
    assert found.protocol_version == 1
    assert found.sequence == 17
    assert found.marker_output_index == 1
    assert found.outputs == transaction.outputs


def test_ignores_another_contract_and_non_contract_op_return():
    transaction = tx(
        payment(),
        marker(b"ALTYN:CONTRACT:EVENT:OTHER_CONTRACT:1:1"),
        marker(b"ordinary metadata", index=2),
    )

    assert extract_contract_transaction(
        transaction, contract_id=CONTRACT
    ) is None


def test_rejects_malformed_marker_that_claims_this_contract():
    transaction = tx(
        payment(),
        marker(b"ALTYN:CONTRACT:PAYOUT:MATRIX_139:bad-version:17"),
    )

    with pytest.raises(
        ContractTransactionParseError,
        match="contract_transaction_metadata_invalid",
    ):
        extract_contract_transaction(transaction, contract_id=CONTRACT)


def test_rejects_two_markers_claiming_same_contract():
    transaction = tx(
        payment(),
        marker(b"ALTYN:CONTRACT:EVENT:MATRIX_139:1:1"),
        marker(b"ALTYN:CONTRACT:PAYOUT:MATRIX_139:1:2", index=2),
    )

    with pytest.raises(
        ContractTransactionParseError,
        match="contract_transaction_marker_ambiguous",
    ):
        extract_contract_transaction(transaction, contract_id=CONTRACT)


def test_rejects_duplicate_marker_output_index():
    transaction = tx(
        payment(),
        marker(b"ALTYN:CONTRACT:EVENT:MATRIX_139:1:1", index=1),
        marker(b"ALTYN:CONTRACT:EVENT:OTHER_CONTRACT:1:1", index=1),
    )

    with pytest.raises(
        ContractTransactionParseError,
        match="contract_transaction_marker_output_index_ambiguous",
    ):
        extract_contract_transaction(transaction, contract_id=CONTRACT)


@pytest.mark.parametrize("contract_id", ["", "bad id", "MATRIX_139\n"])
def test_rejects_invalid_contract_id(contract_id):
    with pytest.raises(ValueError, match="contract_transaction_contract_id_invalid"):
        extract_contract_transaction(tx(payment()), contract_id=contract_id)
