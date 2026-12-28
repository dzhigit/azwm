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


def test_matrix_processes_and_distributes_integer_units(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    result = engine.process_event("contract-1", "tx-1", DISTRIBUTION_CONTRACT, {"amount_units": 100})
    assert result["status"] == "processed"
    assert result["state"]["balance:ALT:A"] == 33
    assert result["state"]["balance:ALT:B"] == 33
    assert result["state"]["balance:ALT:C"] == 34
    assert result["state"]["last_event"] == "tx-1"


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


def test_matrix_does_not_commit_rejected_event(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    rejected = "function execute(input) return { accepted = false } end"
    with pytest.raises(MatrixValidationError, match="matrix_event_rejected"):
        engine.process_event("contract-1", "tx-1", rejected, {})
    assert not store.has_processed("contract-1", "tx-1")
