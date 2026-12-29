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
    queue_before = []

    # Enroll six distinct participants, then keep processing Mints until
    # every participant has received the complete 40-payment cycle.
    for mint_number in range(1, 501):
        participant = participants[min(mint_number - 1, len(participants) - 1)]
        result = run_mint(engine, mint_number, participant)

        assert result["status"] == "processed"
        assert allocation_total(result) <= 150

        state = result["state"]
        assert (
            state["total_referrer"]
            + state["total_matrix_paid"]
            + state["system_retained"]
            == state["total_minted"]
        )
        assert state["total_referrer"] == mint_number * 15
        assert state["total_minted"] == mint_number * 150
        last_mint = state["last_mint"]
        processed = last_mint["processed"]
        processed_addresses = [item["address"] for item in processed]

        # FIFO: this Mint may service only a prefix of the existing queue.
        assert processed_addresses == queue_before[: len(processed_addresses)]
        assert len(processed_addresses) <= 4
        assert len(processed_addresses) == len(set(processed_addresses))

        matrix_paid = sum(item["amount_units"] for item in processed)
        assert matrix_paid == last_mint["matrix_paid"]
        assert matrix_paid <= 135
        assert last_mint["system_retained"] == 135 - matrix_paid

        for item in result["payout_intents"]:
            if item["recipient"] in payouts:
                payouts[item["recipient"]].append(item["amount_units"])

        queue_after = [member["address"] for member in state["matrix_queue"]]
        completed = state.get("completed_addresses", {})
        assert len(queue_after) == len(set(queue_after))
        assert not (set(queue_after) & set(completed))
        assert all(completed.get(address) is True for address in participants
                   if payouts[address] and len(payouts[address]) == 40)

        queue_before = queue_after
        if len(completed) == len(participants):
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


def test_matrix_contract_rejects_completed_address_left_in_queue():
    from azvm.app import execute_lua

    result = execute_lua(
        CONTRACT,
        {
            "event": {"amount_units": 150, "participant": "B", "referrer": "R"},
            "state": {
                "matrix_queue": [{"address": "A", "level": 4, "paid": 3}],
                "completed_addresses": {"A": True},
            },
        },
    )

    assert result == {"accepted": False}


def test_matrix_contract_rejects_invalid_queue_progress():
    from azvm.app import execute_lua
    import pytest

    invalid_members = [
        {"address": "A", "level": 0, "paid": 0},
        {"address": "A", "level": 5, "paid": 0},
        {"address": "A", "level": 1, "paid": -1},
        {"address": "A", "level": 1, "paid": 1},
        {"address": "A", "level": 2, "paid": 3},
        {"address": "A", "level": True, "paid": 0},
        {"address": "A", "level": 1, "paid": False},
        {"address": "A", "level": 1.0, "paid": 0},
        {"address": "A", "level": 1, "paid": 0.0},
    ]

    for member in invalid_members:
        result = execute_lua(
            CONTRACT,
            {
                "event": {"amount_units": 150, "participant": "B", "referrer": "R"},
                "state": {"matrix_queue": [member]},
            },
        )
        assert result == {"accepted": False}


def test_matrix_contract_rejects_invalid_completed_address_tombstone():
    from azvm.app import execute_lua

    result = execute_lua(
        CONTRACT,
        {
            "event": {"amount_units": 150, "participant": "B", "referrer": "R"},
            "state": {"completed_addresses": {"A": False}},
        },
    )

    assert result == {"accepted": False}


def test_matrix_contract_requires_exact_150_unit_mint():
    from azvm.app import execute_lua

    for amount in (0, 149, 151, 150.0, 150.5, "150", True):
        result = execute_lua(
            CONTRACT,
            {
                "event": {
                    "amount_units": amount,
                    "participant": "A",
                    "referrer": "R",
                },
                "state": {},
            },
        )
        assert result == {"accepted": False}


def test_matrix_contract_rejects_malformed_queue_container_and_entries():
    from azvm.app import execute_lua

    invalid_queues = [
        "not-a-queue",
        {"1": {"address": "A", "level": 1, "paid": 0}},
        [{"address": "A", "level": 1, "paid": 0, "completed": True}],
    ]
    for queue in invalid_queues:
        result = execute_lua(
            CONTRACT,
            {
                "event": {
                    "amount_units": 150,
                    "participant": "B",
                    "referrer": "R",
                },
                "state": {"matrix_queue": queue},
            },
        )
        assert result == {"accepted": False}


def test_matrix_contract_rejects_non_table_completed_registry():
    from azvm.app import execute_lua

    result = execute_lua(
        CONTRACT,
        {
            "event": {
                "amount_units": 150,
                "participant": "B",
                "referrer": "R",
            },
            "state": {"completed_addresses": "corrupt"},
        },
    )

    assert result == {"accepted": False}


def test_matrix_contract_rejects_blank_or_oversized_addresses():
    from azvm.app import execute_lua

    invalid_events = [
        {"participant": "   ", "referrer": "R"},
        {"participant": "A", "referrer": "   "},
        {"participant": "A" * 257, "referrer": "R"},
        {"participant": "A", "referrer": "R" * 257},
    ]
    for event in invalid_events:
        result = execute_lua(
            CONTRACT,
            {
                "event": {"amount_units": 150, **event},
                "state": {},
            },
        )
        assert result == {"accepted": False}


def test_matrix_contract_rejects_blank_or_oversized_queue_addresses():
    from azvm.app import execute_lua

    invalid_addresses = ["   ", "A" * 257]
    for address in invalid_addresses:
        result = execute_lua(
            CONTRACT,
            {
                "event": {
                    "amount_units": 150,
                    "participant": "B",
                    "referrer": "R",
                },
                "state": {
                    "matrix_queue": [{"address": address, "level": 1, "paid": 0}]
                },
            },
        )
        assert result == {"accepted": False}


def test_matrix_contract_stops_at_first_unaffordable_fifo_position():
    from azvm.app import execute_lua

    queue = [
        {"address": f"L4-{index}", "level": 4, "paid": 0}
        for index in range(1, 6)
    ]
    result = execute_lua(
        CONTRACT,
        {
            "event": {
                "amount_units": 150,
                "participant": "NEW",
                "referrer": "REF",
            },
            "state": {"matrix_queue": queue},
        },
    )

    assert result["accepted"] is True
    assert [item["recipient"] for item in result["allocations"]] == [
        "REF", "L4-1", "L4-2", "L4-3"
    ]
    assert result["state_updates"]["last_mint"]["matrix_paid"] == 105
    assert result["state_updates"]["last_mint"]["system_retained"] == 30
    assert result["state_updates"]["matrix_queue"] == [
        {"address": "L4-1", "level": 4, "paid": 1},
        {"address": "L4-2", "level": 4, "paid": 1},
        {"address": "L4-3", "level": 4, "paid": 1},
        {"address": "L4-4", "level": 4, "paid": 0},
        {"address": "L4-5", "level": 4, "paid": 0},
        {"address": "NEW", "level": 1, "paid": 0},
    ]
    assert len(result["state_updates"]["last_mint"]["processed"]) == 3
