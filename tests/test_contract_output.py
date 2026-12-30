import pytest

import azvm.app as app_module
from fastapi.testclient import TestClient

from azvm.chain_scan import ScannedOutput
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.registry import ContractAddressRegistry


HOST_HEADERS = {"Authorization": "Bearer test-host-secret"}


@pytest.fixture(autouse=True)
def configure_host_auth(monkeypatch):
    monkeypatch.setenv("AZVM_HOST_TOKEN", "test-host-secret")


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
        seen_history_source = input.contract_context.history_source,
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
            "contract_context_by_id": {
                contract_id: {
                    "history_source": "test_canonical_chain",
                    "confirmed_transactions": [
                        {"txid": "1" * 64, "block_height": 10}
                    ],
                }
            },
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "11" * 20 + "88ac",
                "address": address,
            }],
        },
        headers=HOST_HEADERS,
    )

    assert response.status_code == 200
    prepared = response.json()["deliveries"][0]["transaction_request"]
    assert response.json()["deliveries"][0]["result"]["seen_sequence"] == 23
    assert response.json()["deliveries"][0]["result"]["seen_history_source"] == "test_canonical_chain"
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
        headers=HOST_HEADERS,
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
        headers=HOST_HEADERS,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "contract_not_active"

def test_incoming_route_executes_each_registered_output_for_its_contract(tmp_path, monkeypatch):
    source = """
function execute(input)
    return {
        operation = "PAYOUT",
        outputs = {
            { address = input.delivery.recipient, amount_units = input.delivery.amount_units - 1 }
        }
    }
end
"""
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    stored = sources.put(source)
    addresses = ContractAddressRegistry(tmp_path / "addresses.jsonl")

    registrations = [
        ("CONTRACT_A", "ZcontractA"),
        ("CONTRACT_B", "ZcontractB"),
    ]
    for contract_id, address in registrations:
        lifecycle.register_version(
            contract_id=contract_id,
            version="1",
            source_sha=stored["source_sha"],
            artifact_sha="b" * 40,
        )
        lifecycle.transition(contract_id=contract_id, version="1", status="VERIFYING")
        lifecycle.transition(contract_id=contract_id, version="1", status="APPROVED")
        lifecycle.transition(contract_id=contract_id, version="1", status="ACTIVE")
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
            "txid": "e" * 64,
            "sequence": 24,
            "inputs": [],
            "outputs": [
                {
                    "output_index": 0,
                    "amount_units": 100,
                    "script_hex": "76a914" + "11" * 20 + "88ac",
                    "address": "ZcontractA",
                },
                {
                    "output_index": 1,
                    "amount_units": 200,
                    "script_hex": "76a914" + "22" * 20 + "88ac",
                    "address": "ZcontractB",
                },
            ],
        },
        headers=HOST_HEADERS,
    )

    assert response.status_code == 200
    deliveries = response.json()["deliveries"]
    assert [item["contract_id"] for item in deliveries] == [
        "CONTRACT_A",
        "CONTRACT_B",
    ]
    assert [item["transaction_request"]["outputs"][0]["amount_units"] for item in deliveries] == [
        99,
        199,
    ]
    assert [item["transaction_request"]["metadata"] for item in deliveries] == [
        "ALTYN:CONTRACT:PAYOUT:CONTRACT_A:1:24",
        "ALTYN:CONTRACT:PAYOUT:CONTRACT_B:1:24",
    ]

def test_incoming_route_ignores_unregistered_address_and_op_return_marker(tmp_path, monkeypatch):
    addresses = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    addresses.register(
        contract_id="REGISTERED_CONTRACT",
        chain="ZeroChain",
        network="testnet",
        address="ZregisteredOnly",
    )
    monkeypatch.setattr(app_module, "contract_addresses", addresses)
    monkeypatch.setattr(
        app_module,
        "contract_ingress",
        app_module.ContractTransactionIngress(
            addresses, chain="ZeroChain", network="testnet"
        ),
    )

    response = TestClient(app_module.app).post(
        "/transactions/incoming",
        json={
            "txid": "f" * 64,
            "sequence": 25,
            "inputs": [],
            "outputs": [
                {
                    "output_index": 0,
                    "amount_units": 150,
                    "script_hex": "76a914" + "33" * 20 + "88ac",
                    "address": "ZnotRegistered",
                },
                {
                    "output_index": 1,
                    "amount_units": 0,
                    "script_hex": "6a1d414c54594e3a434f4e54524143543a5041594f55543a524547495354455245445f434f4e54524143543a313a3235",
                    "address": None,
                },
            ],
        },
        headers=HOST_HEADERS,
    )

    assert response.status_code == 200
    assert response.json() == {"deliveries": []}

def test_incoming_route_maps_lua_timeout_to_execution_timeout(tmp_path, monkeypatch):
    contract_id = "TIMEOUT_CONTRACT"
    address = "ZtimeoutContract"
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    stored = sources.put("function execute(input) return { outputs = {} } end")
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

    def timeout_executor(delivery):
        raise TimeoutError("execution_timeout")

    class TimeoutExecutor:
        def execute_with_version(self, delivery):
            return timeout_executor(delivery)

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
    monkeypatch.setattr(app_module, "contract_ingress_executor", TimeoutExecutor())

    response = TestClient(app_module.app).post(
        "/transactions/incoming",
        json={
            "txid": "1" * 64,
            "sequence": 26,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 100,
                "script_hex": "76a914" + "44" * 20 + "88ac",
                "address": address,
            }],
        },
        headers=HOST_HEADERS,
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "execution_timeout"

def test_incoming_route_returns_service_error_when_approved_source_is_missing(tmp_path, monkeypatch):
    contract_id = "MISSING_SOURCE_CONTRACT"
    address = "ZmissingSource"
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    lifecycle.register_version(
        contract_id=contract_id,
        version="1",
        source_sha="c" * 64,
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
            "txid": "2" * 64,
            "sequence": 27,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 100,
                "script_hex": "76a914" + "55" * 20 + "88ac",
                "address": address,
            }],
        },
        headers=HOST_HEADERS,
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "contract_source_not_found"




def test_incoming_route_rejects_unauthenticated_host_delivery():
    response = TestClient(app_module.app).post(
        "/transactions/incoming",
        json={
            "txid": "9" * 64,
            "sequence": 1,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "11" * 20 + "88ac",
                "address": "Zcontract",
            }],
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "unauthorized"



def test_incoming_route_fails_closed_when_host_token_is_not_configured(monkeypatch):
    monkeypatch.delenv("AZVM_HOST_TOKEN")
    response = TestClient(app_module.app).post(
        "/transactions/incoming",
        headers=HOST_HEADERS,
        json={
            "txid": "8" * 64,
            "sequence": 1,
            "inputs": [],
            "outputs": [{
                "output_index": 0,
                "amount_units": 150,
                "script_hex": "76a914" + "11" * 20 + "88ac",
                "address": "Zcontract",
            }],
        },
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "zerochain_host_not_configured"
