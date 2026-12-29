"""Exercise the 1-3-9 contract through AZVM's public HTTP lifecycle API."""

from pathlib import Path

from fastapi.testclient import TestClient

from azvm import app as runtime_app
from azvm.contract_executor import ActiveContractExecutor
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.matrix import FileStateStore, MatrixEngine


CONTRACT_ID = "ALTYN:CONTRACT:MATRIX_139"
CONTRACT_PATH = Path(__file__).parents[1] / "contracts" / "matrix_139.lua"


def test_matrix_139_contract_runs_end_to_end_over_http(tmp_path, monkeypatch):
    monkeypatch.setenv("AZVM_ADMIN_TOKEN", "test-admin-token")
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    state_store = FileStateStore(tmp_path / "matrix.jsonl")
    runtime_app.contract_registry = lifecycle
    runtime_app.contract_sources = sources
    runtime_app.contract_executor = ActiveContractExecutor(
        MatrixEngine(state_store), lifecycle, sources
    )

    client = TestClient(runtime_app.app)
    headers = {"Authorization": "Bearer test-admin-token"}
    source = CONTRACT_PATH.read_text(encoding="utf-8")

    uploaded = client.post(
        "/contracts/source", json={"source": source}, headers=headers
    )
    assert uploaded.status_code == 200, uploaded.text
    source_sha = uploaded.json()["source_sha"]

    registered = client.post(
        "/contracts/register",
        json={
            "contract_id": CONTRACT_ID,
            "version": "1.0.0",
            "source_sha": source_sha,
            "artifact_sha": "b" * 64,
        },
        headers=headers,
    )
    assert registered.status_code == 200, registered.text

    for status in ("VERIFYING", "APPROVED", "ACTIVE"):
        response = client.post(
            f"/contracts/{CONTRACT_ID}/1.0.0/status",
            json={"status": status},
            headers=headers,
        )
        assert response.status_code == 200, response.text

    participant = "HTTP-TEST-PARTICIPANT"
    referrer = "HTTP-TEST-REFERRER"
    payouts = []

    for mint_number in range(1, 43):
        response = client.post(
            f"/contracts/{CONTRACT_ID}/events",
            json={
                "event_id": f"http-mint-{mint_number:03d}",
                "event": {
                    "amount_units": 150,
                    "participant": participant,
                    "referrer": referrer,
                },
                "allocation_budget": {"ZER": 150},
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "processed"
        payouts.extend(
            item["amount_units"]
            for item in result["payout_intents"]
            if item["recipient"] == participant
        )

        if mint_number == 1:
            assert all(
                item["recipient"] != participant
                for item in result["payout_intents"]
            )

    assert payouts == [5] + [10] * 3 + [15] * 9 + [35] * 27
    assert len(payouts) == 40
    assert sum(payouts) == 1115

    final_state = state_store.snapshot(CONTRACT_ID)
    assert final_state["matrix_queue"] == []
    assert final_state["completed_addresses"] == {participant: True}
    assert final_state["total_matrix_paid"] == 1115
    assert (
        final_state["total_referrer"]
        + final_state["total_matrix_paid"]
        + final_state["system_retained"]
        == final_state["total_minted"]
    )

    # A further Mint must not re-enroll or pay the retired participant.
    assert all(
        item["recipient"] != participant
        for item in client.post(
            f"/contracts/{CONTRACT_ID}/events",
            json={
                "event_id": "http-mint-043",
                "event": {
                    "amount_units": 150,
                    "participant": participant,
                    "referrer": referrer,
                },
                "allocation_budget": {"ZER": 150},
            },
            headers=headers,
        ).json()["payout_intents"]
    )
    assert state_store.snapshot(CONTRACT_ID)["matrix_queue"] == []
    assert state_store.snapshot(CONTRACT_ID)["completed_addresses"] == {
        participant: True
    }
