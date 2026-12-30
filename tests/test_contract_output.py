import azvm.app as app_module
from fastapi.testclient import TestClient

from azvm.chain_scan import ScannedOutput
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.registry import ContractAddressRegistry


def test_incoming_route_executes_active_lua_and_returns_labeled_transaction(tmp_path, monkeypatch):
    contract_id = "SIMPLE_CONTRACT"
    address = "Zcontract"
    source = """
function execute(input)
    local amount = input.delivery.amount_units - 15
    if amount <= 0 then
        return { valid = false, error = "amount_too_small" }
    end
    return {
        operation = "PAYOUT",
        seen_sequence = input.sequence,
        outputs = {
            { address = "Zrecipient", amount_units = amount }
        }
    }
end
"""
    sources = ContractSourceStore(tmp_path / "sources")
    stored = sources.put(source)
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    lifecycle.register_version(
        contract_id=contract_id,
        version="1",
        source_sha=stored["source_sha"],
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
    monkeypatch.setattr(app_module, "contract_sources", sources)
    monkeypatch.setattr(app_module, "contract_addresses", addresses)
    monkeypatch.setattr(
        app_module,
        "contract_ingress",
        app_module.ContractTransactionIngress(
            addresses, chain="ZeroChain", network="testnet"
        ),
    )
    monkeypatch.setattr(
        app_module,
        "contract_ingress_executor",
        app_module.ApprovedContractTransactionExecutor(
            lifecycle, sources, app_module.execute_lua
        ),
    )

    response = TestClient(app_module.app).post(
        "/transactions/incoming",
        json={
            "txid": "c" * 64,
            "sequence": 23,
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
    assert response.json()["deliveries"][0]["result"]["seen_sequence"] == 23
    assert prepared["outputs"][0] == {
        "address": "Zrecipient",
        "amount_units": 135,
    }
    assert prepared["transaction_state"] == "prepared_for_zerochain"
    assert prepared["metadata"] == "ALTYN:CONTRACT:PAYOUT:SIMPLE_CONTRACT:1:23"
    assert not {"signature", "private_key", "broadcast", "txid"} & set(prepared)
    marker = ScannedOutput(1, 0, prepared["outputs"][1]["script_hex"], None)
    assert marker.contract_metadata == {
        "operation": "PAYOUT",
        "contract_id": contract_id,
        "protocol_version": 1,
        "sequence": 23,
    }


def test_incoming_route_requires_zerochain_sequence():
    response = TestClient(app_module.app).post(
        "/transactions/incoming",
        json={
            "txid": "c" * 64,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "11" * 20 + "88ac",
                "address": "Zcontract",
            }],
        },
    )
    assert response.status_code == 422

def test_incoming_route_returns_conflict_for_inactive_contract(tmp_path, monkeypatch):
    contract_id = "INACTIVE_CONTRACT"
    address = "ZinactiveContract"
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    addresses = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    addresses.register(
        contract_id=contract_id,
        chain="ZeroChain",
        network="testnet",
        address=address,
    )

    monkeypatch.setattr(app_module, "contract_registry", lifecycle)
    monkeypatch.setattr(app_module, "contract_sources", sources)
    monkeypatch.setattr(app_module, "contract_addresses", addresses)
    monkeypatch.setattr(
        app_module,
        "contract_ingress",
        app_module.ContractTransactionIngress(
            addresses, chain="ZeroChain", network="testnet"
        ),
    )
    monkeypatch.setattr(
        app_module,
        "contract_ingress_executor",
        app_module.ApprovedContractTransactionExecutor(
            lifecycle, sources, app_module.execute_lua
        ),
    )

    response = TestClient(app_module.app).post(
        "/transactions/incoming",
        json={
            "txid": "d" * 64,
            "sequence": 1,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "11" * 20 + "88ac",
                "address": address,
            }],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "contract_not_active"

