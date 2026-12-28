import json

from azvm.matrix import FileStateStore, MatrixEngine


CONTRACT = """
function execute(input)
    return {
        accepted = true,
        allocations = {
            { recipient = "wallet-A", asset = "ZER", amount_units = 100 },
            { recipient = "wallet-B", asset = "ZER", amount_units = 35 }
        },
        state_updates = { processed_count = 1 }
    }
end
"""


def test_allocations_create_deterministic_review_only_payout_intents(tmp_path):
    store = FileStateStore(tmp_path / "state.jsonl")
    result = MatrixEngine(store).process_event(
        "contract-A", "event-1", CONTRACT, {"amount_units": 135}
    )

    intents = result["payout_intents"]
    assert len(intents) == 2
    assert [item["amount_units"] for item in intents] == [100, 35]
    assert [item["recipient"] for item in intents] == ["wallet-A", "wallet-B"]
    assert all(item["status"] == "pending_review" for item in intents)
    assert all(item["source_event_id"] == "event-1" for item in intents)
    assert len({item["intent_id"] for item in intents}) == 2
    assert store.payout_intents("contract-A") == intents


def test_payout_intents_recover_from_same_atomic_journal_record(tmp_path):
    path = tmp_path / "state.jsonl"
    first_store = FileStateStore(path)
    first = MatrixEngine(first_store).process_event(
        "contract-A", "event-1", CONTRACT, {"amount_units": 135}
    )

    recovered = FileStateStore(path)
    assert recovered.payout_intents("contract-A") == first["payout_intents"]
    assert recovered.snapshot("contract-A")["balance:ZER:wallet-A"] == 100


def test_duplicate_event_does_not_create_duplicate_payout_intents(tmp_path):
    path = tmp_path / "state.jsonl"
    engine = MatrixEngine(FileStateStore(path))
    first = engine.process_event("contract-A", "event-1", CONTRACT, {})
    second = engine.process_event("contract-A", "event-1", CONTRACT, {})

    assert second == {"status": "duplicate", "event_id": "event-1"}
    assert engine.store.payout_intents("contract-A") == first["payout_intents"]


def test_recovery_rejects_tampered_payout_intent_record(tmp_path):
    path = tmp_path / "state.jsonl"
    store = FileStateStore(path)
    MatrixEngine(store).process_event("contract-A", "event-1", CONTRACT, {})
    records = [json.loads(line) for line in path.read_text().splitlines()]
    records[0]["payout_intents"][0]["amount_units"] = 999
    path.write_text("".join(json.dumps(item, separators=(",", ":")) + "\\n" for item in records))

    try:
        FileStateStore(path)
    except RuntimeError as exc:
        assert "state_journal_invalid" in str(exc)
    else:
        raise AssertionError("tampered payout intent journal must fail closed")
