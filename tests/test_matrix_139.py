from pathlib import Path

from azvm.matrix import FileStateStore, MatrixEngine


CONTRACT = (Path(__file__).parents[1] / "contracts" / "matrix_139.lua").read_text(
    encoding="utf-8"
)


def run_mint(engine, number, participant):
    return engine.process_event(
        "matrix-139-test",
        f"mint-{number}",
        CONTRACT,
        {"amount_units": 150, "participant": participant, "referrer": f"R{number}"},
        allocation_budget={"ZER": 150},
    )


def allocation_total(result):
    return sum(item["amount_units"] for item in result["payout_intents"])


def test_first_three_mints_follow_1_3_9_progression_and_balance(tmp_path):
    journal = tmp_path / "matrix-139.jsonl"
    store = FileStateStore(journal)
    engine = MatrixEngine(store)

    mint1 = run_mint(engine, 1, "A")
    assert mint1["status"] == "processed"
    assert [(p["recipient"], p["amount_units"]) for p in mint1["payout_intents"]] == [
        ("R1", 15)
    ]
    assert mint1["state"]["last_mint"]["matrix_paid"] == 0
    assert mint1["state"]["last_mint"]["system_retained"] == 135
    assert mint1["state"]["matrix_queue"] == [
        {"address": "A", "level": 1, "paid": 0}
    ]

    mint2 = run_mint(engine, 2, "B")
    assert mint2["status"] == "processed"
    assert [(p["recipient"], p["amount_units"]) for p in mint2["payout_intents"]] == [
        ("R2", 15), ("A", 5)
    ]
    assert mint2["state"]["last_mint"]["matrix_paid"] == 5
    assert mint2["state"]["last_mint"]["system_retained"] == 130
    assert mint2["state"]["matrix_queue"] == [
        {"address": "A", "level": 2, "paid": 0},
        {"address": "B", "level": 1, "paid": 0},
    ]

    mint3 = run_mint(engine, 3, "C")
    assert mint3["status"] == "processed"
    assert [(p["recipient"], p["amount_units"]) for p in mint3["payout_intents"]] == [
        ("R3", 15), ("A", 10), ("B", 5)
    ]
    assert mint3["state"]["last_mint"]["matrix_paid"] == 15
    assert mint3["state"]["last_mint"]["system_retained"] == 120
    assert mint3["state"]["matrix_queue"] == [
        {"address": "A", "level": 2, "paid": 1},
        {"address": "B", "level": 2, "paid": 0},
        {"address": "C", "level": 1, "paid": 0},
    ]

    state = mint3["state"]
    assert state["mint_number"] == 3
    assert state["total_minted"] == 450
    assert state["total_referrer"] == 45
    assert state["total_matrix_paid"] == 20
    assert state["system_retained"] == 385
    assert state["total_referrer"] + state["total_matrix_paid"] + state["system_retained"] == 450


def test_first_three_mints_are_recoverable_from_append_only_journal(tmp_path):
    journal = tmp_path / "matrix-139.jsonl"
    engine = MatrixEngine(FileStateStore(journal))
    for number, participant in enumerate(("A", "B", "C"), start=1):
        run_mint(engine, number, participant)

    recovered = FileStateStore(journal).snapshot("matrix-139-test")
    assert recovered["mint_number"] == 3
    assert recovered["matrix_queue"] == [
        {"address": "A", "level": 2, "paid": 1},
        {"address": "B", "level": 2, "paid": 0},
        {"address": "C", "level": 1, "paid": 0},
    ]


def test_one_participant_receives_exactly_40_grid_payouts(tmp_path):
    journal = tmp_path / "matrix-40-payouts.jsonl"
    engine = MatrixEngine(FileStateStore(journal))

    participant_payouts = []
    for mint_number in range(1, 43):
        result = run_mint(engine, mint_number, "A")
        assert result["status"] == "processed"
        assert allocation_total(result) <= 150
        participant_payouts.extend(
            item["amount_units"]
            for item in result["payout_intents"]
            if item["recipient"] == "A"
        )

    expected = [5] + [10] * 3 + [15] * 9 + [35] * 27
    assert participant_payouts == expected
    assert len(participant_payouts) == 40
    assert sum(participant_payouts) == 1115

    state = engine.store.snapshot("matrix-139-test")
    assert state["matrix_queue"] == []
    assert state["completed_addresses"] == {"A": True}
    assert len(participant_payouts) == 40
    assert participant_payouts[-1] == 35

def test_multiple_participants_complete_without_exceeding_matrix_budget(tmp_path):
    journal = tmp_path / "matrix-multiple-participants.jsonl"
    engine = MatrixEngine(FileStateStore(journal))
    participants = ("A", "B", "C", "D", "E", "F")
    payouts = {address: [] for address in participants}

    # Enroll six distinct participants, then keep processing Mints until
    # every participant has received the complete 40-payment cycle.
    for mint_number in range(1, 501):
        participant = participants[min(mint_number - 1, len(participants) - 1)]
        result = run_mint(engine, mint_number, participant)

        assert result["status"] == "processed"
        assert allocation_total(result) <= 150
        assert result["state"]["last_mint"]["matrix_paid"] <= 135

        for item in result["payout_intents"]:
            if item["recipient"] in payouts:
                payouts[item["recipient"]].append(item["amount_units"])

        state = result["state"]
        if len(state.get("completed_addresses", {})) == len(participants):
            break

    expected = [5] + [10] * 3 + [15] * 9 + [35] * 27
    for address in participants:
        assert payouts[address] == expected
        assert len(payouts[address]) == 40
        assert sum(payouts[address]) == 1115

    final_state = engine.store.snapshot("matrix-139-test")
    assert final_state["matrix_queue"] == []
    assert final_state["completed_addresses"] == {
        address: True for address in participants
    }
