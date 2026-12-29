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



def test_real_matrix_contract_preserves_fifo_for_multiple_participants(tmp_path):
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
        artifact_sha="c" * 64,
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

    participants = [f"FIFO-PARTICIPANT-{index}" for index in range(1, 6)]
    payouts = {address: [] for address in participants}
    previous_state = {"matrix_queue": []}
    completed_at = {}

    # Enroll five participants in order. Later events name the first
    # participant again, exercising the permanent no-reentry rule.
    for mint_number in range(1, 301):
        participant = (
            participants[mint_number - 1]
            if mint_number <= len(participants)
            else participants[0]
        )
        queue_before = [
            member["address"] for member in previous_state["matrix_queue"]
        ]
        result = executor.process_event(
            CONTRACT_ID,
            f"fifo-mint-{mint_number:03d}",
            {
                "amount_units": 150,
                "participant": participant,
                "referrer": "FIFO-REFERRER",
            },
            allocation_budget={"ZER": 150},
        )
        assert result["status"] == "processed"

        processed = result["state"]["last_mint"]["processed"]
        processed_addresses = [item["address"] for item in processed]
        # The contract may stop before four positions when the next
        # payment would exceed the 135-unit budget, but may never skip
        # an earlier queue position to pay a later one.
        assert processed_addresses == queue_before[: len(processed_addresses)]
        assert len(processed_addresses) <= 4

        for intent in result["payout_intents"]:
            if intent["recipient"] in payouts:
                payouts[intent["recipient"]].append(intent["amount_units"])

        state = result["state"]
        for address in participants:
            if state["completed_addresses"].get(address):
                completed_at.setdefault(address, mint_number)

        previous_state = state
        if all(state["completed_addresses"].get(address) for address in participants):
            break

    assert all(
        previous_state["completed_addresses"].get(address)
        for address in participants
    )
    assert previous_state["matrix_queue"] == []

    expected_cycle = [5] + [10] * 3 + [15] * 9 + [35] * 27
    for address in participants:
        assert payouts[address] == expected_cycle
        assert len(payouts[address]) == 40
        assert sum(payouts[address]) == 1115

    # The first participant is already retired. Naming it again must not
    # re-enroll it or create another payout.
    final = executor.process_event(
        CONTRACT_ID,
        "fifo-after-retirement",
        {
            "amount_units": 150,
            "participant": participants[0],
            "referrer": "FIFO-REFERRER",
        },
        allocation_budget={"ZER": 150},
    )
    assert final["state"]["matrix_queue"] == []
    assert all(
        item["recipient"] != participants[0]
        for item in final["payout_intents"]
    )
    assert all(final["state"]["completed_addresses"].get(address) for address in participants)
