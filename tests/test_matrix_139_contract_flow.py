"""End-to-end execution of the real 1-3-9 Lua contract through AZVM."""

from pathlib import Path

import pytest

from azvm.contract_executor import ActiveContractExecutor
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.matrix import FileStateStore, MatrixEngine, MatrixValidationError


CONTRACT_ID = "ALTYN:CONTRACT:MATRIX_139"
CONTRACT_PATH = Path(__file__).parents[1] / "contracts" / "matrix_139.lua"


def _is_completed(state, address):
    completed = state["completed_addresses"]
    if isinstance(completed, dict):
        return completed.get(address, False)
    return address in completed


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
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="VERIFYING")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="APPROVED")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="ACTIVE")

    participant = "TEST-PARTICIPANT"
    referrer = "TEST-REFERRER"
    participant_payouts = []

    first = executor.process_event(
        CONTRACT_ID,
        "mint-001",
        {"amount_units": 150, "participant": participant, "referrer": referrer},
        allocation_budget={"ZER": 150},
    )
    assert first["status"] == "processed"
    assert all(item["recipient"] != participant for item in first["payout_intents"])
    assert first["state"]["matrix_queue"] == [
        {"address": participant, "level": 1, "paid": 0}
    ]

    for mint_number in range(2, 42):
        result = executor.process_event(
            CONTRACT_ID,
            f"mint-{mint_number:03d}",
            {"amount_units": 150, "participant": participant, "referrer": referrer},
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

    after_completion = executor.process_event(
        CONTRACT_ID,
        "mint-042",
        {"amount_units": 150, "participant": participant, "referrer": referrer},
        allocation_budget={"ZER": 150},
    )
    assert after_completion["state"]["matrix_queue"] == []
    assert after_completion["state"]["completed_addresses"] == {participant: True}
    assert all(item["recipient"] != participant for item in after_completion["payout_intents"])
    assert all(item["status"] == "pending_review" for item in after_completion["payout_intents"])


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
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="VERIFYING")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="APPROVED")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="ACTIVE")

    participants = [f"FIFO-PARTICIPANT-{index}" for index in range(1, 6)]
    payouts = {address: [] for address in participants}
    previous_state = {"matrix_queue": []}

    for mint_number in range(1, 301):
        participant = participants[mint_number - 1] if mint_number <= len(participants) else participants[0]
        queue_before = [member["address"] for member in previous_state["matrix_queue"]]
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
        assert processed_addresses == queue_before[: len(processed_addresses)]
        assert len(processed_addresses) <= 4

        for intent in result["payout_intents"]:
            if intent["recipient"] in payouts:
                payouts[intent["recipient"]].append(intent["amount_units"])

        state = result["state"]
        previous_state = state
        if all(_is_completed(state, address) for address in participants):
            break

    assert all(_is_completed(previous_state, address) for address in participants)
    assert previous_state["matrix_queue"] == []

    expected_cycle = [5] + [10] * 3 + [15] * 9 + [35] * 27
    for address in participants:
        assert payouts[address] == expected_cycle
        assert len(payouts[address]) == 40
        assert sum(payouts[address]) == 1115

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
    assert all(item["recipient"] != participants[0] for item in final["payout_intents"])
    assert all(_is_completed(final["state"], address) for address in participants)



@pytest.mark.parametrize(
    "corrupt_updates",
    [
        {
            "matrix_queue": [
                {"address": "DUPLICATE", "level": 1, "paid": 0},
                {"address": "DUPLICATE", "level": 1, "paid": 0},
            ],
            "completed_addresses": {},
        },
        {
            "matrix_queue": [
                {"address": "ALREADY-RETIRED", "level": 1, "paid": 0},
            ],
            "completed_addresses": {"ALREADY-RETIRED": True},
        },
        {
            "matrix_queue": [
                {"address": "INVALID-LEVEL", "level": 5, "paid": 0},
            ],
            "completed_addresses": {},
        },
        {
            "matrix_queue": [
                {"address": "INVALID-PROGRESS", "level": 1, "paid": 1},
            ],
            "completed_addresses": {},
        },
        {
            "matrix_queue": [
                {"address": "INVALID-MEMBER", "level": 1, "paid": 0, "completed": True},
            ],
            "completed_addresses": {},
        },
        {
            "matrix_queue": [],
            "completed_addresses": False,
        },
    ],
)
def test_real_matrix_contract_rejects_corrupt_queue_state_without_partial_commit(
    tmp_path, corrupt_updates
):
    source = CONTRACT_PATH.read_text(encoding="utf-8")
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    journal_path = tmp_path / "matrix.jsonl"
    store = FileStateStore(journal_path)
    executor = ActiveContractExecutor(MatrixEngine(store), lifecycle, sources)

    stored = sources.put(source)
    lifecycle.register_version(
        contract_id=CONTRACT_ID,
        version="1.0.0",
        source_sha=stored["source_sha"],
        artifact_sha="d" * 64,
    )
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="VERIFYING")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="APPROVED")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="ACTIVE")

    # Seed a previously committed but structurally inconsistent state. The
    # next real contract execution must reject it before creating any payout.
    store.commit(
        CONTRACT_ID,
        "seed-corrupt-state",
        [],
        corrupt_updates,
        event_fingerprint="e" * 64,
    )
    state_before = store.snapshot(CONTRACT_ID)
    journal_before = journal_path.read_bytes()
    intents_before = store.payout_intents(CONTRACT_ID)

    with pytest.raises(MatrixValidationError, match="matrix_event_rejected"):
        executor.process_event(
            CONTRACT_ID,
            "mint-after-corruption",
            {
                "amount_units": 150,
                "participant": "NEW-PARTICIPANT",
                "referrer": "REFERRER",
            },
            allocation_budget={"ZER": 150},
        )

    assert store.snapshot(CONTRACT_ID) == state_before
    assert journal_path.read_bytes() == journal_before
    assert store.payout_intents(CONTRACT_ID) == intents_before
    assert not store.has_processed(CONTRACT_ID, "mint-after-corruption")



def test_real_matrix_contract_respects_135_budget_and_stops_at_fifo_boundary(tmp_path):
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
        artifact_sha="f" * 64,
    )
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="VERIFYING")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="APPROVED")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1.0.0", status="ACTIVE")

    existing = [f"L4-PARTICIPANT-{index}" for index in range(1, 5)]
    store.commit(
        CONTRACT_ID,
        "seed-l4-budget-boundary",
        [],
        {
            "matrix_queue": [
                {"address": address, "level": 4, "paid": 0}
                for address in existing
            ],
            "completed_addresses": {},
            "mint_number": 0,
            "system_retained": 0,
            "total_minted": 0,
            "total_referrer": 0,
            "total_matrix_paid": 0,
        },
        event_fingerprint="f" * 64,
    )

    result = executor.process_event(
        CONTRACT_ID,
        "mint-l4-budget-boundary",
        {
            "amount_units": 150,
            "participant": "NEW-L4-BOUNDARY-PARTICIPANT",
            "referrer": "L4-BOUNDARY-REFERRER",
        },
        allocation_budget={"ZER": 150},
    )

    assert result["status"] == "processed"
    allocations = result["payout_intents"]
    assert [(item["recipient"], item["amount_units"]) for item in allocations] == [
        ("L4-BOUNDARY-REFERRER", 15),
        (existing[0], 35),
        (existing[1], 35),
        (existing[2], 35),
    ]

    state = result["state"]
    last_mint = state["last_mint"]
    assert [item["address"] for item in last_mint["processed"]] == existing[:3]
    assert last_mint["matrix_paid"] == 105
    assert last_mint["system_retained"] == 30
    assert sum(item["amount_units"] for item in allocations) == 120
    assert last_mint["matrix_paid"] <= 135
    assert last_mint["matrix_paid"] + last_mint["system_retained"] == 135
    assert state["total_minted"] == 150
    assert state["total_referrer"] == 15
    assert state["total_matrix_paid"] == 105
    assert state["system_retained"] == 30
    assert state["matrix_queue"] == [
        {"address": existing[0], "level": 4, "paid": 1},
        {"address": existing[1], "level": 4, "paid": 1},
        {"address": existing[2], "level": 4, "paid": 1},
        {"address": existing[3], "level": 4, "paid": 0},
        {"address": "NEW-L4-BOUNDARY-PARTICIPANT", "level": 1, "paid": 0},
    ]
    assert all(item["status"] == "pending_review" for item in allocations)
