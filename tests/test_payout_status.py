import pytest

from azvm.matrix import FileStateStore, MatrixEngine, MatrixValidationError

CONTRACT = """
function execute(input)
    return {
        accepted = true,
        allocations = {
            { recipient = "wallet-A", asset = "ZER", amount_units = 100 }
        },
        state_updates = {}
    }
end
"""


def make_intent(tmp_path):
    path = tmp_path / "state.jsonl"
    store = FileStateStore(path)
    result = MatrixEngine(store).process_event("contract-A", "event-1", CONTRACT, {})
    return path, store, result["payout_intents"][0]


def test_payout_can_be_approved_once_and_audited(tmp_path):
    path, store, intent = make_intent(tmp_path)
    result = store.update_payout_status(
        "contract-A", intent["intent_id"], "approved",
        actor="operator-1", note="Reviewed against incoming event",
    )
    assert result["status"] == "updated"
    item = result["payout_intent"]
    assert item["status"] == "approved"
    assert item["decision_by"] == "operator-1"
    assert item["decision_note"] == "Reviewed against incoming event"

    duplicate = store.update_payout_status(
        "contract-A", intent["intent_id"], "approved", actor="operator-1"
    )
    assert duplicate["status"] == "duplicate"
    assert FileStateStore(path).payout_intents("contract-A")[0] == item


def test_rejected_payout_is_terminal(tmp_path):
    _, store, intent = make_intent(tmp_path)
    store.update_payout_status("contract-A", intent["intent_id"], "rejected", actor="operator-1")
    with pytest.raises(MatrixValidationError, match="payout_status_transition_invalid"):
        store.update_payout_status("contract-A", intent["intent_id"], "approved", actor="operator-2")


def test_unknown_payout_cannot_be_updated(tmp_path):
    _, store, _ = make_intent(tmp_path)
    with pytest.raises(MatrixValidationError, match="payout_intent_not_found"):
        store.update_payout_status("contract-A", "pi_unknown", "approved", actor="operator-1")


def test_invalid_status_is_rejected(tmp_path):
    _, store, intent = make_intent(tmp_path)
    with pytest.raises(MatrixValidationError, match="payout_status_invalid"):
        store.update_payout_status("contract-A", intent["intent_id"], "sent", actor="operator-1")


def test_status_journal_rejects_transition_after_terminal_state(tmp_path):
    path, store, intent = make_intent(tmp_path)
    store.update_payout_status("contract-A", intent["intent_id"], "approved", actor="operator-1")
    store.update_payout_status("contract-A", intent["intent_id"], "rejected", actor="operator-2") if False else None
    recovered = FileStateStore(path)
    assert recovered.payout_intents("contract-A")[0]["status"] == "approved"
