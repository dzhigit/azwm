import azvm.app as app_module
from fastapi.testclient import TestClient

from azvm.chain_scan import ScannedOutput
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_output import build_transaction_request
from azvm.contract_transaction import extract_contract_transaction
from azvm.registry import ContractAddressRegistry


def test_builds_payout_outputs_with_explorer_marker():
    result = {
        "operation": "PAYOUT",
        "sequence": 17,
        "outputs": [{"address": "Zrecipient", "amount_units": 125}],
    }

    prepared = build_transaction_request(
        contract_id="MATRIX_139",
        version="1",
        sequence=17,
        source_address="Zcontract",
        result=result,
    )

    assert prepared["transaction_state"] == "prepared_for_zerochain"
    assert prepared["source_address"] == "Zcontract"
    assert prepared["outputs"][0] == {
        "address": "Zrecipient",
        "amount_units": 125,
    }
    marker = prepared["outputs"][1]
    parsed = ScannedOutput(1, 0, marker["script_hex"], None)
    assert parsed.contract_metadata == {
        "operation": "PAYOUT",
        "contract_id": "MATRIX_139",
        "protocol_version": 1,
        "sequence": 17,
    }


def test_incoming_route_executes_contract_and_returns_labeled_transaction(tmp_path, monkeypatch):
    contract_id = "SIMPLE_CONTRACT"
    address = "Zcontract"
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    lifecycle.register_version(
        contract_id=contract_id,
        version="1",
        source_sha="a" * 64,
        artifact_sha="b" * 40,
    )
    lifecycle.transition(contract_id=contract_id, version="1", status="VERIFYING")
    lifecycle.transition(contract_id=contract_id, version="1", status="APPROVED")
    lifecycle.transition(contract_id=contract_id, version="1", status="ACTIVE")

    addresses = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    addresses.register(
        contract_id=contract_id,
        chain="ZeroChain",
        network="testnet",
        address=address,
    )
    monkeypatch.setattr(app_module, "contract_registry", lifecycle)
    monkeypatch.setattr(app_module, "contract_addresses", addresses)
    monkeypatch.setattr(
        app_module,
        "contract_ingress",
        app_module.ContractTransactionIngress(
            addresses, chain="ZeroChain", network="testnet"
        ),
    )

    class Executor:
        def execute(self, delivery):
            assert delivery.contract_id == contract_id
            assert delivery.amount_units == 150
            return {
                "operation": "PAYOUT",
                "sequence": 1,
                "outputs": [{"address": "Zrecipient", "amount_units": 135}],
            }

    monkeypatch.setattr(app_module, "contract_ingress_executor", Executor())
    client = TestClient(app_module.app)
    response = client.post(
        "/transactions/incoming",
        json={
            "txid": "c" * 64,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "11" * 20 + "88ac",
                "address": address,
            }],
        },
    )

    assert response.status_code == 200
    prepared = response.json()["deliveries"][0]["transaction_request"]
    assert prepared["outputs"][0] == {
        "address": "Zrecipient",
        "amount_units": 135,
    }
    marker = ScannedOutput(
        1, 0, prepared["outputs"][1]["script_hex"], None
    )
    assert marker.contract_metadata == {
        "operation": "PAYOUT",
        "contract_id": contract_id,
        "protocol_version": 1,
        "sequence": 1,
    }
