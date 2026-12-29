from pathlib import Path

import pytest

from azvm.matrix import FileStateStore, MatrixEngine, MatrixValidationError


CONTRACT = (
    Path(__file__).resolve().parents[1] / "contracts" / "matrix_139.lua"
).read_text(encoding="utf-8")


def mint(engine, index, participant, referrer=None):
    return engine.process_event(
        "ALTYN:CONTRACT:MATRIX_139_TEST",
        f"mint-{index}",
        CONTRACT,
        {
            "participant": participant,
            "referrer": referrer or f"REF-{index:05d}",
            "amount_units": 150,
        },
        allocation_budget={"ZER": 150},
    )


def test_matrix_139_large_participant_queue_fails_closed_at_state_limit(tmp_path):
    store = FileStateStore(tmp_path / "large-queue.jsonl")
    engine = MatrixEngine(store)
    accepted = 0

    for index in range(1, 1001):
        try:
            mint(engine, index, f"USER-{index:05d}")
        except MatrixValidationError as exc:
            assert str(exc) == "matrix_state_update_invalid"
            assert store.snapshot("ALTYN:CONTRACT:MATRIX_139_TEST")["mint_number"] == accepted
            assert not store.has_processed(
                "ALTYN:CONTRACT:MATRIX_139_TEST", f"mint-{index}"
            )
            break
        accepted += 1
    else:
        pytest.fail("large queue did not reach the configured state item limit")

    assert accepted > 100


def test_matrix_139_same_address_cannot_occupy_queue_twice(tmp_path):
    store = FileStateStore(tmp_path / "duplicate-address.jsonl")
    engine = MatrixEngine(store)

    mint(engine, 1, "ALICE")
    mint(engine, 2, "BOB")
    mint(engine, 3, "ALICE")

    state = store.snapshot("ALTYN:CONTRACT:MATRIX_139_TEST")
    addresses = [member["address"] for member in state["matrix_queue"]]
    assert addresses.count("ALICE") == 1
    assert len(addresses) == len(set(addresses))


def test_matrix_139_participant_retires_after_exactly_40_payouts(tmp_path):
    store = FileStateStore(tmp_path / "forty-payouts.jsonl")
    engine = MatrixEngine(store)

    first = mint(engine, 1, "ALICE")
    assert first["state"]["matrix_queue"] == [
        {"address": "ALICE", "level": 1, "paid": 0}
    ]

    for index in range(2, 42):
        result = mint(engine, index, f"FILLER-{index:05d}")
        alice_payments = [
            item for item in result["state"]["last_mint"]["processed"]
            if item["address"] == "ALICE"
        ]
        assert len(alice_payments) == 1

    state = store.snapshot("ALTYN:CONTRACT:MATRIX_139_TEST")
    assert state["completed_addresses"]["ALICE"] is True
    assert all(member["address"] != "ALICE" for member in state["matrix_queue"])

    # A later Mint naming ALICE again must not re-enrol the retired address.
    final = mint(engine, 42, "ALICE")
    assert final["state"]["completed_addresses"]["ALICE"] is True
    assert all(
        member["address"] != "ALICE"
        for member in final["state"]["matrix_queue"]
    )
