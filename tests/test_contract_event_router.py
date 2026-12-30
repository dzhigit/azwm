import pytest

from azvm.chain_buffer import BufferedTransaction
from azvm.chain_scan import ScannedInput, ScannedOutput, ScannedTransaction
from azvm.contract_event_router import (
    ContractEventCandidateRouter,
    ContractEventRoutingError,
)
from azvm.registry import ContractAddressRegistry


CONTRACT_ID = "MATRIX_139"
ADDRESS = "ZregisteredAddress"
TXID = "a" * 64
BLOCK_HASH = "b" * 64


def marker(operation="EVENT", contract_id=CONTRACT_ID, version=1, sequence=7):
    payload = f"ALTYN:CONTRACT:{operation}:{contract_id}:{version}:{sequence}".encode()
    return ScannedOutput(
        output_index=1,
        amount_units=0,
        script_hex="6a" + bytes([len(payload)]).hex() + payload.hex(),
        address=None,
    )


def transaction(*outputs):
    return ScannedTransaction(
        txid=TXID,
        inputs=(ScannedInput("c" * 64, 0, False),),
        outputs=tuple(outputs),
    )


def buffered(tx):
    return BufferedTransaction(
        block_height=123,
        block_hash=BLOCK_HASH,
        transaction_index=4,
        transaction=tx,
    )


def setup_router(tmp_path):
    registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    registry.register(
        contract_id=CONTRACT_ID,
        chain="ZeroChain",
        network="testnet",
        address=ADDRESS,
    )
    return ContractEventCandidateRouter(
        registry, chain="ZeroChain", network="testnet"
    )


def test_routes_versioned_event_to_exact_registered_output(tmp_path):
    router = setup_router(tmp_path)
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
        marker(),
    )

    candidate = router.route(buffered(tx))

    assert candidate is not None
    assert candidate.contract_id == CONTRACT_ID
    assert candidate.protocol_version == 1
    assert candidate.sequence == 7
    assert candidate.event_id == f"{TXID}:0"
    assert candidate.recipient == ADDRESS
    assert candidate.amount_units == 150
    assert candidate.block_height == 123
    assert candidate.block_hash == BLOCK_HASH
    assert candidate.transaction_index == 4


def test_ignores_unregistered_marker_and_unrelated_operation(tmp_path):
    router = setup_router(tmp_path)
    unregistered = transaction(
        ScannedOutput(0, 150, "76a914" + "22" * 20 + "88ac", "Zother"),
        marker(),
    )
    payout = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
        marker(operation="PAYOUT"),
    )

    assert router.route(buffered(unregistered)) is None
    assert router.route(buffered(payout)) is None


def test_rejects_marker_contract_mismatch(tmp_path):
    router = setup_router(tmp_path)
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
        marker(contract_id="OTHER"),
    )

    with pytest.raises(ContractEventRoutingError, match="contract_event_contract_mismatch"):
        router.route(buffered(tx))


def test_rejects_invalid_versioned_metadata(tmp_path):
    router = setup_router(tmp_path)
    malformed = ScannedOutput(
        1, 0, "6a" + bytes([len(b"ALTYN:CONTRACT:EVENT:MATRIX_139:x:7")]).hex()
        + b"ALTYN:CONTRACT:EVENT:MATRIX_139:x:7".hex(), None,
    )
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
        malformed,
    )

    with pytest.raises(ContractEventRoutingError, match="contract_event_metadata_invalid"):
        router.route(buffered(tx))


def test_rejects_multiple_contract_markers(tmp_path):
    router = setup_router(tmp_path)
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
        marker(),
        marker(sequence=8),
    )

    with pytest.raises(ContractEventRoutingError, match="contract_event_marker_ambiguous"):
        router.route(buffered(tx))


def test_rejects_multiple_registered_outputs(tmp_path):
    router = setup_router(tmp_path)
    second_address = "ZsecondRegisteredAddress"
    router.registry.register(
        contract_id=CONTRACT_ID,
        chain="ZeroChain",
        network="testnet",
        address=second_address,
    )
    tx = transaction(
        ScannedOutput(0, 100, "76a914" + "11" * 20 + "88ac", ADDRESS),
        ScannedOutput(1, 50, "76a914" + "22" * 20 + "88ac", second_address),
        marker(),
    )

    with pytest.raises(
        ContractEventRoutingError,
        match="contract_event_registered_output_ambiguous",
    ):
        router.route(buffered(tx))


def test_does_not_execute_contract_or_modify_registry(tmp_path):
    router = setup_router(tmp_path)
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
        marker(),
    )

    candidate = router.route(buffered(tx))

    assert candidate is not None
    assert len(router.registry.addresses_for(CONTRACT_ID)) == 1
