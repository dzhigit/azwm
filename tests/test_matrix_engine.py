import json

import pytest

from azvm.matrix import FileStateStore, MatrixEngine, MatrixValidationError


DISTRIBUTION_CONTRACT = """
function execute(input)
    local amount = input.event.amount_units
    if type(amount) ~= "number" or amount <= 0 or amount % 1 ~= 0 then
        return { accepted = false }
    end
    local third = math.floor(amount / 3)
    return {
        accepted = true,
        allocations = {
            { recipient = "A", asset = "ALT", amount_units = third },
            { recipient = "B", asset = "ALT", amount_units = third },
            { recipient = "C", asset = "ALT", amount_units = amount - third * 2 }
        },
        state_updates = { last_event = input.event_id }
    }
end
"""


def test_matrix_processes_and_distributes_135_units(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    result = engine.process_event("contract-1", "tx-135", DISTRIBUTION_CONTRACT, {"amount_units": 135})
    assert result["status"] == "processed"
    assert result["state"]["balance:ALT:A"] == 45
    assert result["state"]["balance:ALT:B"] == 45
    assert result["state"]["balance:ALT:C"] == 45
    assert sum(result["state"][f"balance:ALT:{name}"] for name in ("A", "B", "C")) == 135
    assert result["state"]["last_event"] == "tx-135"


def test_matrix_handles_other_amounts_without_code_changes(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    result = engine.process_event("contract-1", "tx-100", DISTRIBUTION_CONTRACT, {"amount_units": 100})
    assert result["status"] == "processed"
    assert [result["state"][f"balance:ALT:{name}"] for name in ("A", "B", "C")] == [33, 33, 34]


def test_matrix_event_is_idempotent(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    first = engine.process_event("contract-1", "tx-1", DISTRIBUTION_CONTRACT, {"amount_units": 90})
    second = engine.process_event("contract-1", "tx-1", DISTRIBUTION_CONTRACT, {"amount_units": 90})
    assert first["status"] == "processed"
    assert second == {"status": "duplicate", "event_id": "tx-1"}
    assert store.snapshot("contract-1")["balance:ALT:A"] == 30


def test_matrix_recovers_state_from_journal(tmp_path):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    MatrixEngine(store).process_event("contract-1", "tx-1", DISTRIBUTION_CONTRACT, {"amount_units": 12})
    recovered = FileStateStore(path)
    assert recovered.snapshot("contract-1")["balance:ALT:A"] == 4
    assert recovered.has_processed("contract-1", "tx-1")


def test_matrix_rejects_fractional_amount_units(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    bad_contract = """
    function execute(input)
        return { accepted = true, allocations = {
            { recipient = "A", asset = "ALT", amount_units = 1.5 }
        }, state_updates = {} }
    end
    """
    with pytest.raises(MatrixValidationError, match="matrix_amount_units_invalid"):
        engine.process_event("contract-1", "tx-1", bad_contract, {})


def test_matrix_rejects_contract_updates_to_engine_balance_namespace(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    bad_contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {},
            state_updates = { ["balance:ALT:A"] = 999999 }
        }
    end
    """
    with pytest.raises(MatrixValidationError, match="matrix_state_update_invalid"):
        engine.process_event("contract-1", "tx-1", bad_contract, {})


def test_matrix_rejects_oversized_state_values(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    bad_contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {},
            state_updates = { payload = string.rep("x", 5000) }
        }
    end
    """
    with pytest.raises(MatrixValidationError, match="matrix_state_update_invalid"):
        engine.process_event("contract-1", "tx-1", bad_contract, {})


def test_matrix_recovery_rejects_invalid_journal_allocation(tmp_path):
    path = tmp_path / "journal.jsonl"
    record = {
        "contract_id": "contract-1",
        "event_id": "tx-bad",
        "allocations": [{"recipient": "A", "asset": "ALT", "amount_units": -1}],
        "state_updates": {},
        "recorded_at": 1,
    }
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="state_journal_invalid:1"):
        FileStateStore(path)


def test_matrix_does_not_commit_rejected_event(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    rejected = "function execute(input) return { accepted = false } end"
    with pytest.raises(MatrixValidationError, match="matrix_event_rejected"):
        engine.process_event("contract-1", "tx-1", rejected, {})
    assert not store.has_processed("contract-1", "tx-1")
