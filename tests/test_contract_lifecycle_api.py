import hashlib
import importlib

import pytest

from fastapi.testclient import TestClient

from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.registry import ContractAddressRegistry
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

    # A committed replay must not consume or wait for a Lua execution slot.
    assert runtime._execution_slots.acquire(blocking=False)
    assert runtime._execution_slots.acquire(blocking=False)
    try:
        replay = client.post(
            f"/contracts/{CONTRACT_ID}/events",
            json={"event_id": "api-event-1", "event": {"kind": "test"}},
            headers=headers(),
        )
    finally:
        runtime._execution_slots.release()
        runtime._execution_slots.release()
    assert replay.status_code == 200
    assert replay.json() == event.json()

    conflict = client.post(
        f"/contracts/{CONTRACT_ID}/events",
        json={"event_id": "api-event-1", "event": {"kind": "changed"}},
        headers=headers(),
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "event_id_payload_conflict"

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



def test_matrix_139_full_cycle_through_active_contract_api(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    matrix_source = (
        __import__("pathlib").Path(__file__).parents[1]
        / "contracts"
        / "matrix_139.lua"
    ).read_text(encoding="utf-8")

    uploaded = client.post(
        "/contracts/source",
        json={"source": matrix_source},
        headers=headers(),
    )
    assert uploaded.status_code == 200
    source_sha = uploaded.json()["source_sha"]

    registered = client.post(
        "/contracts/register",
        json={
            "contract_id": CONTRACT_ID,
            "version": "1.0.0",
            "source_sha": source_sha,
            "artifact_sha": ARTIFACT_SHA,
        },
        headers=headers(),
    )
    assert registered.status_code == 200

    for status in ("VERIFYING", "APPROVED", "ACTIVE"):
        transition = client.post(
            f"/contracts/{CONTRACT_ID}/1.0.0/status",
            json={"status": status},
            headers=headers(),
        )
        assert transition.status_code == 200

    participant_payouts = []
    final_state = None
    for mint_number in range(1, 42):
        response = client.post(
            f"/contracts/{CONTRACT_ID}/events",
            json={
                "event_id": f"matrix-cycle-mint-{mint_number}",
                "event": {
                    "amount_units": 150,
                    "participant": "A",
                    "referrer": f"R{mint_number}",
                },
                "allocation_budget": {"ZER": 150},
            },
            headers=headers(),
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "processed"
        participant_payouts.extend(
            item["amount_units"]
            for item in result["payout_intents"]
            if item["recipient"] == "A"
        )
        final_state = result["state"]

    expected = [5] + [10] * 3 + [15] * 9 + [35] * 27
    assert participant_payouts == expected
    assert len(participant_payouts) == 40
    assert sum(participant_payouts) == 1115
    assert final_state["balance:ZER:A"] == 1115
    assert final_state["matrix_queue"] == []
    assert final_state["completed_addresses"] == {"A": True}

    # A later Mint must not re-enroll or pay the completed participant.
    after_completion = client.post(
        f"/contracts/{CONTRACT_ID}/events",
        json={
            "event_id": "matrix-cycle-mint-42",
            "event": {
                "amount_units": 150,
                "participant": "A",
                "referrer": "R42",
            },
            "allocation_budget": {"ZER": 150},
        },
        headers=headers(),
    )
    assert after_completion.status_code == 200
    later = after_completion.json()
    assert not any(item["recipient"] == "A" for item in later["payout_intents"])
    assert later["state"]["balance:ZER:A"] == 1115
    assert later["state"]["matrix_queue"] == []
    assert later["state"]["completed_addresses"] == {"A": True}


def test_source_upload_and_registration_reject_missing_or_invalid_admin_auth(
    tmp_path, monkeypatch
):
    setup_registry(tmp_path, monkeypatch)

    missing = client.post("/contracts/source", json={"source": SOURCE})
    assert missing.status_code == 401

    invalid = client.post(
        "/contracts/source",
        json={"source": SOURCE},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert invalid.status_code == 401

    monkeypatch.delenv("AZVM_ADMIN_TOKEN")
    unavailable = client.post(
        "/contracts/source", json={"source": SOURCE}, headers=headers()
    )
    assert unavailable.status_code == 503


def test_registration_requires_previously_uploaded_source(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    payload = registration_payload()
    payload["source_sha"] = "c" * 64

    response = client.post("/contracts/register", json=payload, headers=headers())

    assert response.status_code == 409
    assert response.json()["detail"] == "contract_source_not_uploaded"


def test_inactive_contract_cannot_process_events(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    registered = client.post(
        "/contracts/register", json=registration_payload(), headers=headers()
    )
    assert registered.status_code == 200

    response = client.post(
        f"/contracts/{CONTRACT_ID}/events",
        json={"event_id": "inactive-event", "event": {}},
        headers=headers(),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "contract_not_active"


def test_raw_execute_is_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("AZVM_ENABLE_RAW_EXECUTE", raising=False)

    response = client.post(
        "/execute",
        json={"script": "function execute(input) return input end", "input": {}},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "raw_execute_disabled"


@pytest.mark.parametrize("amount", [True, 150.0, "150"])
def test_event_api_rejects_non_integer_allocation_budget(tmp_path, monkeypatch, amount):
    setup_registry(tmp_path, monkeypatch)

    response = client.post(
        f"/contracts/{CONTRACT_ID}/events",
        json={
            "event_id": "invalid-budget",
            "event": {},
            "allocation_budget": {"ZER": amount},
        },
        headers=headers(),
    )

    assert response.status_code == 422


def test_contract_registration_rejects_non_sha256_source_hash(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    payload = registration_payload()
    payload["source_sha"] = "a" * 40

    response = client.post(
        "/contracts/register", json=payload, headers=headers()
    )

    assert response.status_code == 422


def test_contract_source_upload_rejects_invalid_unicode_with_422(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)

    response = client.post(
        "/contracts/source",
        content=b'{"source":"\\ud800"}',
        headers={**headers(), "content-type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "string_unicode"
    assert "input" not in response.json()["detail"][0]




def test_contract_address_registry_write_requires_admin_token(tmp_path, monkeypatch):
    setup_registry(tmp_path, monkeypatch)
    address_registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    monkeypatch.setattr(runtime, "contract_addresses", address_registry)
    payload = {
        "contract_id": "MATRIX_139",
        "chain": "ZeroChain",
        "network": "mainnet",
        "address": "t1contractaddress",
        "signer_ref": "signer:matrix:139",
    }

    denied = client.post("/contracts/address", json=payload)
    assert denied.status_code == 401
    assert denied.json()["detail"] == "unauthorized"
    assert address_registry.addresses_for("MATRIX_139") == []

    registered = client.post(
        "/contracts/address", json=payload, headers=headers()
    )
    assert registered.status_code == 200
    assert registered.json()["status"] == "registered"

    duplicate = client.post(
        "/contracts/address", json=payload, headers=headers()
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["status"] == "duplicate"
