"""End-to-end execution of the real 1-3-9 Lua contract through AZVM."""

from pathlib import Path

from azvm.contract_executor import ActiveContractExecutor
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.matrix import FileStateStore, MatrixEngine


CONTRACT_ID = "ALTYN:CONTRACT:MATRIX_139"
CONTRACT_PATH = Path(__file__).parents[1] / "contracts" / "matrix_139.lua"


def test_real_matrix_contract_completes_one_participant_cycle_through_azvm(tmp_path):
    source = CONTRACT_PATH.read_text(encoding="utf-8")
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    store = FileStateStore(tmp_path / "matrix.jsonl")
    executor = ActiveContractExecutor(MatrixEngine(store), lifecycle, sources)

    stored = sources.put(source)
    lifecycle.register_version(
        contract_id=CONTRACT_ID,
        version="1.0.0",
        source_sha=stored["source_sha"],
        artifact_sha="b" * 64,
    )
    lifecycle.transition(
        contract_id=CONTRACT_ID, version="1.0.0", status="VERIFYING"
    )
    lifecycle.transition(
        contract_id=CONTRACT_ID, version="1.0.0", status="APPROVED"
    )
    lifecycle.transition(
        contract_id=CONTRACT_ID, version="1.0.0", status="ACTIVE"
    )

    participant = "TEST-PARTICIPANT"
    referrer = "TEST-REFERRER"
    participant_payouts = []

    # Mint 1 enrolls the participant after the existing queue is processed.
    first = executor.process_event(
        CONTRACT_ID,
        "mint-001",
        {
            "amount_units": 150,
            "participant": participant,
            "referrer": referrer,
        },
        allocation_budget={"ZER": 150},
    )
    assert first["status"] == "processed"
    assert all(item["recipient"] != participant for item in first["payout_intents"])
    assert first["state"]["matrix_queue"] == [
        {"address": participant, "level": 1, "paid": 0}
    ]

    # The following 40 Mints must pay the participant exactly once each.
    for mint_number in range(2, 42):
        result = executor.process_event(
            CONTRACT_ID,
            f"mint-{mint_number:03d}",
            {
                "amount_units": 150,
                "participant": participant,
                "referrer": referrer,
            },
            allocation_budget={"ZER": 150},
        )
        assert result["status"] == "processed"
        participant_payouts.extend(
            item["amount_units"]
            for item in result["payout_intents"]
            if item["recipient"] == participant
        )

    assert participant_payouts == [5] + [10] * 3 + [15] * 9 + [35] * 27
    assert len(participant_payouts) == 40
    assert sum(participant_payouts) == 1115

    final_state = store.snapshot(CONTRACT_ID)
    assert final_state["matrix_queue"] == []
    assert final_state["completed_addresses"] == {participant: True}
    assert final_state["total_matrix_paid"] == 1115
    assert final_state["total_referrer"] == 41 * 15
    assert final_state["total_minted"] == 41 * 150
    assert (
        final_state["total_referrer"]
        + final_state["total_matrix_paid"]
        + final_state["system_retained"]
        == final_state["total_minted"]
    )

    # A later Mint from the same address must not enroll it a second time.
    after_completion = executor.process_event(
        CONTRACT_ID,
        "mint-042",
        {
            "amount_units": 150,
            "participant": participant,
            "referrer": referrer,
        },
        allocation_budget={"ZER": 150},
    )
    assert after_completion["state"]["matrix_queue"] == []
    assert after_completion["state"]["completed_addresses"] == {
        participant: True
    }
    assert all(
        item["recipient"] != participant
        for item in after_completion["payout_intents"]
    )

    # These are review-only intents, not signed or broadcast transfers.
    assert all(
        item["status"] == "pending_review"
        for item in after_completion["payout_intents"]
    )
