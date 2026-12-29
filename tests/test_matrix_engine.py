import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from azvm.matrix import FileStateStore, MatrixEngine, MatrixValidationError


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
    contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ALT", amount_units = 5 }
            },
            state_updates = {}
        }
    end
    """
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    first = engine.process_event("contract-1", "tx-1", contract, {})
    second = engine.process_event("contract-1", "tx-1", contract, {})
    assert first["status"] == "processed"
    assert second == first
    assert store.snapshot("contract-1")["balance:ALT:A"] == 5


def test_matrix_recovers_state_from_journal(tmp_path):
    contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ALT", amount_units = 5 }
            },
            state_updates = {}
        }
    end
    """
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    MatrixEngine(store).process_event("contract-1", "tx-1", contract, {})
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



def test_matrix_event_replay_returns_original_result_after_restart(tmp_path):
    contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ALT", amount_units = input.event.amount_units }
            },
            state_updates = { last_amount = input.event.amount_units }
        }
    end
    """
    path = tmp_path / "journal.jsonl"
    first = MatrixEngine(FileStateStore(path)).process_event(
        "contract-1", "tx-retry", contract, {"amount_units": 17}
    )

    recovered_engine = MatrixEngine(FileStateStore(path))
    replayed = recovered_engine.process_event(
        "contract-1", "tx-retry", contract, {"amount_units": 17}
    )

    assert replayed == first
    assert replayed["state"]["balance:ALT:A"] == 17
    assert len(recovered_engine.store.payout_intents("contract-1")) == 1


def test_matrix_rejects_reused_event_id_with_changed_payload(tmp_path):
    contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ALT", amount_units = input.event.amount_units }
            },
            state_updates = {}
        }
    end
    """
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    engine.process_event("contract-1", "tx-collision", contract, {"amount_units": 5})

    with pytest.raises(MatrixValidationError, match="event_id_payload_conflict"):
        engine.process_event("contract-1", "tx-collision", contract, {"amount_units": 9})

    assert store.snapshot("contract-1")["balance:ALT:A"] == 5
    assert len(store.payout_intents("contract-1")) == 1


def test_matrix_replays_original_result_after_contract_source_change(tmp_path):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    first_contract = """
    function execute(input)
        return { accepted = true, allocations = {}, state_updates = { version = 1 } }
    end
    """
    changed_contract = """
    function execute(input)
        return { accepted = true, allocations = {}, state_updates = { version = 2 } }
    end
    """
    engine = MatrixEngine(store)
    engine.process_event("contract-1", "tx-source", first_contract, {})

    replayed = engine.process_event("contract-1", "tx-source", changed_contract, {})

    assert replayed["state"]["version"] == 1
    assert store.snapshot("contract-1")["version"] == 1



def test_concurrent_same_event_commits_exactly_once(tmp_path):
    contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ZER", amount_units = 23 }
            },
            state_updates = { committed_event = input.event_id }
        }
    end
    """
    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)

    def submit(_):
        return engine.process_event(
            "contract-1", "tx-concurrent", contract, {"source": "same-mint"}
        )

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(submit, range(24)))

    assert all(result == results[0] for result in results)
    assert results[0]["status"] == "processed"
    assert results[0]["state"]["balance:ZER:A"] == 23
    assert store.snapshot("contract-1")["balance:ZER:A"] == 23
    assert len(store.payout_intents("contract-1")) == 1
    assert store.has_processed("contract-1", "tx-concurrent")

    recovered = FileStateStore(tmp_path / "journal.jsonl")
    assert recovered.snapshot("contract-1")["balance:ZER:A"] == 23
    assert len(recovered.payout_intents("contract-1")) == 1



def test_matrix_recovery_fails_closed_on_truncated_journal_tail(tmp_path):
    path = tmp_path / "journal.jsonl"
    valid = {
        "contract_id": "contract-1",
        "event_id": "tx-valid",
        "allocations": [],
        "state_updates": {"checkpoint": "committed"},
        "payout_intents": [],
        "event_fingerprint": "a" * 64,
        "result_state": {"checkpoint": "committed"},
        "recorded_at": 1,
    }
    path.write_bytes(
        (json.dumps(valid, separators=(",", ":")) + "\n").encode("utf-8")
        + b'{"contract_id":"contract-1","event_id":"tx-partial"'
    )

    with pytest.raises(RuntimeError, match="state_journal_truncated:2"):
        FileStateStore(path)



def test_matrix_commit_does_not_update_memory_when_journal_open_fails(tmp_path, monkeypatch):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    original_open = __import__("os").open

    def fail_journal_open(target, flags, mode=0o777):
        if str(target) == str(path):
            raise OSError("simulated_journal_open_failure")
        return original_open(target, flags, mode)

    import azvm.matrix as matrix_module

    monkeypatch.setattr(matrix_module.os, "open", fail_journal_open)
    with pytest.raises(OSError, match="simulated_journal_open_failure"):
        store.commit(
            "contract-1",
            "tx-before-append",
            [{"recipient": "A", "asset": "ZER", "amount_units": 7}],
            {"checkpoint": "not_committed"},
            event_fingerprint="b" * 64,
        )

    assert store.snapshot("contract-1") == {}
    assert not store.has_processed("contract-1", "tx-before-append")
    assert not path.exists()


def test_matrix_commit_recovers_when_fsync_reports_error_after_append(
    tmp_path, monkeypatch
):
    import azvm.matrix as matrix_module

    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    original_fsync = matrix_module.os.fsync

    def fsync_then_report_error(fd):
        original_fsync(fd)
        raise OSError("simulated_post_fsync_error")

    monkeypatch.setattr(matrix_module.os, "fsync", fsync_then_report_error)
    with pytest.raises(OSError, match="simulated_post_fsync_error"):
        store.commit(
            "contract-1",
            "tx-after-append",
            [{"recipient": "A", "asset": "ZER", "amount_units": 11}],
            {"checkpoint": "journaled"},
            event_fingerprint="c" * 64,
        )

    # The live instance must refuse reads and writes after an uncertain append.
    with pytest.raises(RuntimeError, match="restart_required"):
        store.snapshot("contract-1")
    with pytest.raises(RuntimeError, match="restart_required"):
        store.has_processed("contract-1", "tx-after-append")
    with pytest.raises(RuntimeError, match="restart_required"):
        store.commit(
            "contract-1",
            "tx-after-append",
            [],
            {},
            event_fingerprint="c" * 64,
        )

    # The journal is authoritative after restart: if the complete record
    # survived, recovery restores it and retries return the original result.
    monkeypatch.setattr(matrix_module.os, "fsync", original_fsync)
    recovered = FileStateStore(path)
    assert recovered.snapshot("contract-1") == {
        "checkpoint": "journaled",
        "balance:ZER:A": 11,
    }
    replayed = recovered.replay("contract-1", "tx-after-append", "c" * 64)
    assert replayed is not None
    assert replayed["status"] == "processed"
    assert replayed["state"]["balance:ZER:A"] == 11
    assert len(recovered.payout_intents("contract-1")) == 1


def test_matrix_first_journal_creation_syncs_parent_and_requires_restart_on_error(
    tmp_path, monkeypatch
):
    import os
    import azvm.matrix as matrix_module

    journal_dir = tmp_path / "fresh" / "state"
    path = journal_dir / "matrix.jsonl"
    store = FileStateStore(path)
    original_fsync = matrix_module.os.fsync
    calls = 0

    def fail_directory_sync(fd):
        nonlocal calls
        original_fsync(fd)
        calls += 1
        if calls == 2:
            raise OSError("simulated state directory fsync failure")

    monkeypatch.setattr(matrix_module.os, "fsync", fail_directory_sync)
    with pytest.raises(OSError, match="directory fsync"):
        store.commit(
            "contract-1",
            "tx-first",
            [{"recipient": "A", "asset": "ZER", "amount_units": 9}],
            {},
            event_fingerprint="d" * 64,
        )

    assert path.is_file()
    with pytest.raises(RuntimeError, match="restart_required"):
        store.snapshot("contract-1")

    monkeypatch.setattr(matrix_module.os, "fsync", original_fsync)
    recovered = FileStateStore(path)
    assert recovered.snapshot("contract-1")["balance:ZER:A"] == 9



def test_contract_states_are_isolated_even_with_same_keys_and_event_ids(tmp_path):
    path = tmp_path / "journal.jsonl"
    engine = MatrixEngine(FileStateStore(path))
    contract = """
    function execute(input)
        local previous = input.state.counter or 0
        return {
            accepted = true,
            allocations = {
                { recipient = input.event.recipient, asset = "ZER", amount_units = input.event.amount }
            },
            state_updates = {
                counter = previous + input.event.amount,
                owner = input.event.owner
            }
        }
    end
    """

    alpha_first = engine.process_event(
        "contract-alpha", "shared-event", contract,
        {"amount": 3, "recipient": "ALPHA", "owner": "alpha"}
    )
    beta_first = engine.process_event(
        "contract-beta", "shared-event", contract,
        {"amount": 8, "recipient": "BETA", "owner": "beta"}
    )

    assert alpha_first["state"]["counter"] == 3
    assert alpha_first["state"]["owner"] == "alpha"
    assert beta_first["state"]["counter"] == 8
    assert beta_first["state"]["owner"] == "beta"
    assert "balance:ZER:BETA" not in alpha_first["state"]
    assert "balance:ZER:ALPHA" not in beta_first["state"]

    alpha_second = engine.process_event(
        "contract-alpha", "alpha-next", contract,
        {"amount": 2, "recipient": "ALPHA", "owner": "alpha"}
    )
    beta_second = engine.process_event(
        "contract-beta", "beta-next", contract,
        {"amount": 5, "recipient": "BETA", "owner": "beta"}
    )

    assert alpha_second["state"]["counter"] == 5
    assert alpha_second["state"]["balance:ZER:ALPHA"] == 5
    assert beta_second["state"]["counter"] == 13
    assert beta_second["state"]["balance:ZER:BETA"] == 13

    recovered = FileStateStore(path)
    assert recovered.snapshot("contract-alpha") == alpha_second["state"]
    assert recovered.snapshot("contract-beta") == beta_second["state"]
    assert recovered.has_processed("contract-alpha", "shared-event")
    assert recovered.has_processed("contract-beta", "shared-event")
    assert len(recovered.payout_intents("contract-alpha")) == 2
    assert len(recovered.payout_intents("contract-beta")) == 2


def test_contract_cannot_overwrite_engine_owned_balance_namespace(tmp_path):
    engine = MatrixEngine(FileStateStore(tmp_path / "journal.jsonl"))
    bad_contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {},
            state_updates = {
                ["balance:ZER:VICTIM"] = 999999,
                harmless = true
            }
        }
    end
    """

    with pytest.raises(MatrixValidationError, match="matrix_state_update_invalid"):
        engine.process_event("contract-attacker", "event-1", bad_contract, {})

    assert engine.store.snapshot("contract-attacker") == {}
    assert not engine.store.has_processed("contract-attacker", "event-1")


@pytest.mark.parametrize(
    ("contract", "allocation_budget", "error"),
    [
        (
            'function execute(input) error("contract_failure") end',
            None,
            "lua_execution_failed",
        ),
        (
            'function execute(input) return "malformed-result" end',
            None,
            "matrix_event_rejected",
        ),
        (
            """
            function execute(input)
                return {
                    accepted = true,
                    allocations = {
                        { recipient = "A", asset = "ZER", amount_units = 5 }
                    },
                    state_updates = { checkpoint = "must_not_commit" }
                }
            end
            """,
            {"ZER": 4},
            "matrix_allocation_exceeds_budget",
        ),
    ],
)
def test_matrix_execution_failures_never_partially_commit(
    tmp_path, contract, allocation_budget, error
):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    engine = MatrixEngine(store)

    with pytest.raises((MatrixValidationError, ValueError), match=error):
        engine.process_event(
            "contract-atomic",
            "event-failure",
            contract,
            {},
            allocation_budget=allocation_budget,
        )

    assert store.snapshot("contract-atomic") == {}
    assert not store.has_processed("contract-atomic", "event-failure")
    assert store.payout_intents("contract-atomic") == []
    assert not path.exists()


def test_concurrent_distinct_events_on_one_contract_preserve_every_update(tmp_path):
    contract = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ZER", amount_units = 1 }
            },
            state_updates = { processed_count = (input.state.processed_count or 0) + 1 }
        }
    end
    """
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    engine = MatrixEngine(store)

    def submit(index):
        return engine.process_event(
            "contract-concurrent", f"event-{index}", contract, {"index": index}
        )

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(submit, range(24)))

    assert len(results) == 24
    assert all(result["status"] == "processed" for result in results)
    assert store.snapshot("contract-concurrent")["processed_count"] == 24
    assert store.snapshot("contract-concurrent")["balance:ZER:A"] == 24
    assert len(store.payout_intents("contract-concurrent")) == 24

    recovered = FileStateStore(path)
    assert recovered.snapshot("contract-concurrent") == store.snapshot("contract-concurrent")
    assert len(recovered.payout_intents("contract-concurrent")) == 24


def test_balance_overflow_does_not_partially_commit_or_create_payout_intent(tmp_path):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    engine = MatrixEngine(store)
    fingerprint = "e" * 64

    store.commit(
        "contract-overflow",
        "event-max",
        [{"recipient": "A", "asset": "ZER", "amount_units": (2**63) - 1}],
        {},
        event_fingerprint=fingerprint,
    )
    before_bytes = path.read_bytes()
    before_state = store.snapshot("contract-overflow")
    before_intents = store.payout_intents("contract-overflow")

    with pytest.raises(RuntimeError, match="state_balance_overflow"):
        store.commit(
            "contract-overflow",
            "event-overflow",
            [{"recipient": "A", "asset": "ZER", "amount_units": 1}],
            {"checkpoint": "must_not_commit"},
            event_fingerprint="f" * 64,
        )

    assert path.read_bytes() == before_bytes
    assert store.snapshot("contract-overflow") == before_state
    assert store.payout_intents("contract-overflow") == before_intents
    assert not store.has_processed("contract-overflow", "event-overflow")


def test_payout_status_is_audited_idempotent_and_recovered(tmp_path):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    engine = MatrixEngine(store)
    result = engine.process_event(
        "contract-payout",
        "event-payout",
        """
        function execute(input)
            return {
                accepted = true,
                allocations = {
                    { recipient = "ALICE", asset = "ZER", amount_units = 12 }
                },
                state_updates = {}
            }
        end
        """,
        {},
    )
    intent_id = result["payout_intents"][0]["intent_id"]

    approved = store.update_payout_status(
        "contract-payout", intent_id, "approved", actor="reviewer-1", note="checked"
    )
    duplicate = store.update_payout_status(
        "contract-payout", intent_id, "approved", actor="reviewer-2"
    )

    assert approved["status"] == "updated"
    assert approved["payout_intent"]["status"] == "approved"
    assert duplicate["status"] == "duplicate"
    assert duplicate["payout_intent"]["decision_by"] == "reviewer-1"

    recovered = FileStateStore(path)
    restored = recovered.payout_intents("contract-payout")[0]
    assert restored["status"] == "approved"
    assert restored["decision_by"] == "reviewer-1"
    assert restored["decision_note"] == "checked"


def test_payout_status_open_failure_does_not_change_pending_intent(tmp_path, monkeypatch):
    import os
    import azvm.matrix as matrix_module

    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    result = MatrixEngine(store).process_event(
        "contract-payout",
        "event-payout",
        """
        function execute(input)
            return {
                accepted = true,
                allocations = {
                    { recipient = "ALICE", asset = "ZER", amount_units = 12 }
                },
                state_updates = {}
            }
        end
        """,
        {},
    )
    intent_id = result["payout_intents"][0]["intent_id"]
    before_bytes = path.read_bytes()
    original_open = os.open

    def fail_journal_open(target, flags, mode=0o777):
        if str(target) == str(path):
            raise OSError("simulated_payout_journal_open_failure")
        return original_open(target, flags, mode)

    monkeypatch.setattr(matrix_module.os, "open", fail_journal_open)
    with pytest.raises(OSError, match="simulated_payout_journal_open_failure"):
        store.update_payout_status(
            "contract-payout", intent_id, "approved", actor="reviewer-1"
        )

    assert path.read_bytes() == before_bytes
    intent = store.payout_intents("contract-payout")[0]
    assert intent["status"] == "pending_review"
    assert "decision_by" not in intent
    assert not store._poisoned


def test_state_snapshot_is_deeply_isolated_from_nested_mutation(tmp_path):
    path = tmp_path / "journal.jsonl"
    store = FileStateStore(path)
    store.commit(
        "contract-1",
        "nested-state-event",
        [],
        {"nested": {"items": [1, 2]}},
        event_fingerprint="a" * 64,
    )

    snapshot = store.snapshot("contract-1")
    snapshot["nested"]["items"].append(3)
    snapshot["nested"]["other"] = "mutated"

    assert store.snapshot("contract-1") == {"nested": {"items": [1, 2]}}
    assert FileStateStore(path).snapshot("contract-1") == {
        "nested": {"items": [1, 2]}
    }


def test_committed_response_cannot_mutate_internal_state_or_replay_record(tmp_path):
    store = FileStateStore(tmp_path / "journal.jsonl")
    fingerprint = "c" * 64
    result = store.commit(
        "contract-1",
        "nested-response-event",
        [],
        {"nested": {"items": [1]}},
        event_fingerprint=fingerprint,
    )

    result["state"]["nested"]["items"].append(2)
    replayed = store.replay("contract-1", "nested-response-event", fingerprint)

    assert store.snapshot("contract-1") == {"nested": {"items": [1]}}
    assert replayed["state"] == {"nested": {"items": [1]}}


def test_event_payload_is_frozen_before_waiting_for_lua_execution(tmp_path, monkeypatch):
    import threading
    import azvm.app as app_module

    entered_worker = threading.Event()
    release_worker = threading.Event()
    original_execute = app_module.execute_isolated

    def blocked_execute(script, input_data):
        entered_worker.set()
        if not release_worker.wait(timeout=5):
            raise TimeoutError("test_worker_gate_timeout")
        return original_execute(script, input_data)

    monkeypatch.setattr(app_module, "execute_isolated", blocked_execute)

    store = FileStateStore(tmp_path / "journal.jsonl")
    engine = MatrixEngine(store)
    event = {"amount_units": 5}
    script = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "A", asset = "ZER",
                  amount_units = input.event.amount_units }
            },
            state_updates = {}
        }
    end
    """
    results = []

    worker = threading.Thread(
        target=lambda: results.append(
            engine.process_event("contract-1", "frozen-event", script, event)
        )
    )
    worker.start()
    assert entered_worker.wait(timeout=5)

    event["amount_units"] = 99
    release_worker.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert results[0]["state"]["balance:ZER:A"] == 5
    replay = engine.replay_event(
        "contract-1", "frozen-event", {"amount_units": 5}
    )
    assert replay == results[0]

def test_matrix_accepts_allocation_budget_at_asset_limit():
    from azvm.matrix import (
        MAX_ALLOCATION_BUDGET_ASSETS,
        _validate_allocation_budget,
    )

    budget = {
        f"ASSET-{index}": 1
        for index in range(MAX_ALLOCATION_BUDGET_ASSETS)
    }
    assert _validate_allocation_budget([], budget) == budget


def test_matrix_rejects_allocation_budget_with_too_many_assets():
    from azvm.matrix import _validate_allocation_budget

    budget = {f"ASSET-{index}": 1 for index in range(65)}
    with pytest.raises(
        MatrixValidationError, match="matrix_allocation_budget_invalid"
    ):
        _validate_allocation_budget([], budget)

