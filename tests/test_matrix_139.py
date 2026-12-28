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
        ("R3", 15), ("A", 15), ("B", 5)
    ]
    assert mint3["state"]["last_mint"]["matrix_paid"] == 20
    assert mint3["state"]["last_mint"]["system_retained"] == 115
    assert mint3["state"]["matrix_queue"] == [
        {"address": "A", "level": 2, "paid": 1},
        {"address": "B", "level": 2, "paid": 0},
        {"address": "C", "level": 1, "paid": 0},
    ]

    state = mint3["state"]
    assert state["mint_number"] == 3
    assert state["total_minted"] == 450
    assert state["total_referrer"] == 45
    assert state["total_matrix_paid"] == 25
    assert state["system_retained"] == 380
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
