import pytest

from azvm.chain_scan import ScannedInput, ScannedOutput, ScannedTransaction
from azvm.contract_ingress import ContractTransactionIngress, ContractIngressError
from azvm.registry import ContractAddressRegistry


CONTRACT_ID = "MATRIX_139"
ADDRESS = "ZregisteredAddress"
TXID = "a" * 64


def marker(payload=b"ALTYN:CONTRACT:EVENT:MATRIX_139:1:7"):
    # The marker is deliberately opaque to ingress, including malformed data.
    return ScannedOutput(
        output_index=9,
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


def setup_ingress(tmp_path):
    registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    registry.register(
        contract_id=CONTRACT_ID,
        chain="ZeroChain",
        network="testnet",
        address=ADDRESS,
    )
    return ContractTransactionIngress(
        registry, chain="ZeroChain", network="testnet"
    )


def test_routes_registered_address_without_any_marker(tmp_path):
    ingress = setup_ingress(tmp_path)
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
    )

    deliveries = ingress.route(tx)

    assert len(deliveries) == 1
    delivery = deliveries[0]
    assert delivery.contract_id == CONTRACT_ID
    assert delivery.event_id == f"{TXID}:0"
    assert delivery.recipient == ADDRESS
    assert delivery.amount_units == 150
    assert delivery.transaction is tx


def test_marker_does_not_trigger_or_change_address_routing(tmp_path):
    ingress = setup_ingress(tmp_path)
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
        marker(b"not-even-a-valid-contract-marker"),
    )

    deliveries = ingress.route(tx)

    assert [item.event_id for item in deliveries] == [f"{TXID}:0"]


def test_unregistered_transaction_is_ignored_even_with_contract_marker(tmp_path):
    ingress = setup_ingress(tmp_path)
    tx = transaction(
        ScannedOutput(0, 150, "76a914" + "22" * 20 + "88ac", "ZnotRegistered"),
        marker(),
    )

    assert ingress.route(tx) == ()


def test_multiple_registered_outputs_are_delivered_independently(tmp_path):
    ingress = setup_ingress(tmp_path)
    second_address = "ZsecondRegisteredAddress"
    ingress.registry.register(
        contract_id="OTHER_CONTRACT",
        chain="ZeroChain",
        network="testnet",
        address=second_address,
    )
    tx = transaction(
        ScannedOutput(0, 100, "76a914" + "11" * 20 + "88ac", ADDRESS),
        ScannedOutput(1, 50, "76a914" + "22" * 20 + "88ac", second_address),
    )

    deliveries = ingress.route(tx)

    assert [(item.contract_id, item.event_id, item.amount_units) for item in deliveries] == [
        (CONTRACT_ID, f"{TXID}:0", 100),
        ("OTHER_CONTRACT", f"{TXID}:1", 50),
    ]


def test_rejects_zero_value_registered_output(tmp_path):
    ingress = setup_ingress(tmp_path)
    tx = transaction(
        ScannedOutput(0, 0, "76a914" + "11" * 20 + "88ac", ADDRESS),
    )

    with pytest.raises(ContractIngressError, match="contract_ingress_amount_invalid"):
        ingress.route(tx)


def test_rejects_non_transaction_input(tmp_path):
    ingress = setup_ingress(tmp_path)

    with pytest.raises(ContractIngressError, match="contract_ingress_transaction_required"):
        ingress.route(object())
