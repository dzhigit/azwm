import hashlib
import importlib

from fastapi.testclient import TestClient

from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.contract_executor import ActiveContractExecutor
from azvm.matrix import FileStateStore, MatrixEngine

runtime = importlib.import_module("azvm.app")
client = TestClient(runtime.app)
CONTRACT_ID = "ALTYN:CONTRACT:API_TEST"
SOURCE = "function execute(input) return { accepted = true, allocations = {}, state_updates = {} } end"
SOURCE_SHA = hashlib.sha256(SOURCE.encode("utf-8")).hexdigest()
ARTIFACT_SHA = "b" * 64
TOKEN = "test-admin-secret"


def setup_registry(tmp_path, monkeypatch):
    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    sources.put(SOURCE)
    monkeypatch.setattr(runtime, "contract_registry", registry)
    monkeypatch.setattr(runtime, "contract_sources", sources)
    monkeypatch.setattr(
        runtime,
        "contract_executor",
        ActiveContractExecutor(
            MatrixEngine(FileStateStore(tmp_path / "matrix.jsonl")),
            registry,
            sources,
        ),
    )
    monkeypatch.setenv("AZVM_ADMIN_TOKEN", TOKEN)


def headers():
    return {"Authorization": f"Bearer {TOKEN}"}


def registration_payload():
    return {
        "contract_id": CONTRACT_ID,
        "version": "1.0.0",
        "source_sha": SOURCE_SHA,
        "artifact_sha": ARTIFACT_SHA,
    }


def test_contract_registration_requires_admin_token(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    monkeypatch.delenv("AZVM_ADMIN_TOKEN")
    response = client.post("/contracts/register", json=registration_payload())
    assert response.status_code == 503
    assert response.json()["detail"] == "contract_admin_not_configured"


def test_contract_lifecycle_api_registers_reads_and_transitions(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)

    denied = client.post("/contracts/register", json=registration_payload())
    assert denied.status_code == 401

    registered = client.post(
        "/contracts/register", json=registration_payload(), headers=headers()
    )
    assert registered.status_code == 200
    assert registered.json()["contract"]["status"] == "DRAFT"

    for status in ("VERIFYING", "APPROVED", "ACTIVE"):
        response = client.post(
            f"/contracts/{CONTRACT_ID}/1.0.0/status",
            json={"status": status},
            headers=headers(),
        )
        assert response.status_code == 200
        assert response.json()["status"] == status

    detail = client.get(f"/contracts/{CONTRACT_ID}/1.0.0")
    assert detail.status_code == 200
    assert detail.json()["status"] == "ACTIVE"

    event = client.post(
        f"/contracts/{CONTRACT_ID}/events",
        json={"event_id": "api-event-1", "event": {"kind": "test"}},
        headers=headers(),
    )
    assert event.status_code == 200
    assert event.json()["status"] == "processed"

    versions = client.get(f"/contracts/{CONTRACT_ID}/versions")
    assert versions.status_code == 200
    assert len(versions.json()["versions"]) == 1


def test_contract_lifecycle_api_rejects_invalid_transition(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    client.post("/contracts/register", json=registration_payload(), headers=headers())

    response = client.post(
        f"/contracts/{CONTRACT_ID}/1.0.0/status",
        json={"status": "ACTIVE"},
        headers=headers(),
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "contract_transition_invalid"


def test_contract_lifecycle_api_returns_not_found(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    response = client.get(f"/contracts/{CONTRACT_ID}/missing")
    assert response.status_code == 404
