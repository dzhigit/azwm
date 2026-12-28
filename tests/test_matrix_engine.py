import json

import pytest

from azvm.matrix import FileStateStore, MatrixEngine, MatrixValidationError


PYTHAGOREAN_MATRIX_CONTRACT = """
function execute(input)
    local slots = input.event.current_slots
    if type(slots) ~= "table" or #slots ~= 4 then
        return { accepted = false }
    end
    return {
        accepted = true,
        allocations = {
            { recipient = slots[1], asset = "ALT", amount_units = 5 },
            { recipient = slots[2], asset = "ALT", amount_units = 15 },
            { recipient = slots[3], asset = "ALT", amount_units = 45 },
            { recipient = slots[4], asset = "ALT", amount_units = 70 }
        },
        state_updates = { last_event = input.event_id }
    }
end
"""


def test_matrix_processes_135_as_four_cell_distributions(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    result = engine.process_event(
        "contract-1",
        "tx-135",
        PYTHAGOREAN_MATRIX_CONTRACT,
        {"amount_units": 135, "current_slots": ["cell-5", "cell-15", "cell-45", "cell-70"]},
    )
    assert result["status"] == "processed"
    assert result["state"]["balance:ALT:cell-5"] == 5
    assert result["state"]["balance:ALT:cell-15"] == 15
    assert result["state"]["balance:ALT:cell-45"] == 45
    assert result["state"]["balance:ALT:cell-70"] == 70
    assert sum(result["state"][f"balance:ALT:{name}"] for name in ("cell-5", "cell-15", "cell-45", "cell-70")) == 135
    assert result["state"]["last_event"] == "tx-135"


def test_matrix_engine_accepts_other_integer_amounts(tmp_path):
    contract = """
    function execute(input)
        local amount = input.event.amount_units
        if type(amount) ~= "number" or amount <= 0 or amount % 1 ~= 0 then
            return { accepted = false }
        end
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ALT", amount_units = amount }
            },
            state_updates = {}
        }
    end
    """
    store = FileStateStore(tmp_path / "journal.jsonl")
    result = MatrixEngine(store).process_event(
        "contract-1", "tx-100", contract, {"amount_units": 100}
    )
    assert result["state"]["balance:ALT:A"] == 100


def test_matrix_event_is_idempotent(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    first = engine.process_event(
        "contract-1", "tx-1", PYTHAGOREAN_MATRIX_CONTRACT,
        {"amount_units": 135, "current_slots": ["A", "B", "C", "D"]},
    )
    second = engine.process_event(
        "contract-1", "tx-1", PYTHAGOREAN_MATRIX_CONTRACT,
        {"amount_units": 135, "current_slots": ["A", "B", "C", "D"]},
    )
    assert first["status"] == "processed"
    assert second == {"status": "duplicate", "event_id": "tx-1"}
    assert store.snapshot("contract-1")["balance:ALT:A"] == 5


def test_matrix_recovers_state_from_journal(tmp_path):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    MatrixEngine(store).process_event(
        "contract-1", "tx-1", PYTHAGOREAN_MATRIX_CONTRACT,
        {"amount_units": 135, "current_slots": ["A", "B", "C", "D"]},
    )
    recovered = FileStateStore(path)
    assert recovered.snapshot("contract-1")["balance:ALT:A"] == 5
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
