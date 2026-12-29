import hashlib

import pytest

from azvm.contract_executor import ActiveContractExecutor, ContractExecutionError
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceError, ContractSourceStore
from azvm.matrix import FileStateStore, MatrixEngine


CONTRACT_ID = "ALTYN:CONTRACT:EXECUTOR_TEST"
SOURCE = """
function execute(input)
    return {
        accepted = true,
        allocations = {
            { recipient = "A", asset = "ZER", amount_units = 7 }
        },
        state_updates = { last_event = input.event_id }
    }
end
"""


def activate(registry, source_sha):
    registry.register_version(
        contract_id=CONTRACT_ID,
        version="1.0.0",
        source_sha=source_sha,
        artifact_sha="b" * 64,
    )
    registry.transition(contract_id=CONTRACT_ID, version="1.0.0", status="VERIFYING")
    registry.transition(contract_id=CONTRACT_ID, version="1.0.0", status="APPROVED")
    registry.transition(contract_id=CONTRACT_ID, version="1.0.0", status="ACTIVE")


def build_executor(tmp_path):
    registry = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    sources = ContractSourceStore(tmp_path / "sources")
    store = FileStateStore(tmp_path / "matrix.jsonl")
    return ActiveContractExecutor(MatrixEngine(store), registry, sources), registry, sources, store


def test_active_executor_refuses_contract_without_active_version(tmp_path):
    executor, _, _, _ = build_executor(tmp_path)
    with pytest.raises(ContractExecutionError, match="contract_not_active"):
        executor.process_event(CONTRACT_ID, "event-1", {})


def test_active_executor_loads_source_by_sha_and_commits_event(tmp_path):
    executor, registry, sources, store = build_executor(tmp_path)
    stored = sources.put(SOURCE)
    activate(registry, stored["source_sha"])

    result = executor.process_event(CONTRACT_ID, "event-1", {"amount": 7})

    assert result["status"] == "processed"
    assert result["state"]["balance:ZER:A"] == 7
    assert result["state"]["last_event"] == "event-1"
    assert store.has_processed(CONTRACT_ID, "event-1")

    registry.transition(
        contract_id=CONTRACT_ID, version="1.0.0", status="PAUSED"
    )
    replayed = executor.process_event(CONTRACT_ID, "event-1", {"amount": 7})
    assert replayed == result


def test_active_executor_fails_closed_when_source_is_missing(tmp_path):
    executor, registry, _, _ = build_executor(tmp_path)
    missing_sha = hashlib.sha256(SOURCE.encode("utf-8")).hexdigest()
    activate(registry, missing_sha)

    with pytest.raises(ContractExecutionError, match="contract_source_not_found"):
        executor.process_event(CONTRACT_ID, "event-1", {})


def test_active_executor_rejects_source_hash_mismatch(tmp_path):
    executor, registry, sources, _ = build_executor(tmp_path)
    stored = sources.put(SOURCE)
    activate(registry, stored["source_sha"])
    (sources.root / f"{stored['source_sha']}.lua").write_text(
        "function execute(input) return { accepted = false } end",
        encoding="utf-8",
    )

    with pytest.raises(ContractExecutionError, match="contract_source_hash_mismatch"):
        executor.process_event(CONTRACT_ID, "event-1", {})


def test_source_store_is_immutable_and_idempotent(tmp_path):
    sources = ContractSourceStore(tmp_path / "sources")
    first = sources.put(SOURCE)
    second = sources.put(SOURCE)

    assert first["status"] == "stored"
    assert second["status"] == "duplicate"
    assert sources.get(first["source_sha"]) == SOURCE
    with pytest.raises(ContractSourceError, match="contract_source_not_found"):
        sources.get("c" * 64)



def test_contract_state_persists_across_events_and_runtime_restart(tmp_path):
    executor, registry, sources, store = build_executor(tmp_path)
    stateful_source = """
    function execute(input)
        local previous = input.state.counter or 0
        local next_value = previous + 1
        return {
            accepted = true,
            allocations = {},
            state_updates = {
                counter = next_value,
                last_event = input.event_id
            }
        }
    end
    """
    stored = sources.put(stateful_source)
    activate(registry, stored["source_sha"])

    first = executor.process_event(CONTRACT_ID, "state-event-1", {})
    second = executor.process_event(CONTRACT_ID, "state-event-2", {})

    assert first["state"]["counter"] == 1
    assert second["state"]["counter"] == 2
    assert second["state"]["last_event"] == "state-event-2"

    # A new store/engine instance must recover the same contract state.
    recovered_store = FileStateStore(tmp_path / "matrix.jsonl")
    recovered_executor = ActiveContractExecutor(
        MatrixEngine(recovered_store), registry, sources
    )
    third = recovered_executor.process_event(CONTRACT_ID, "state-event-3", {})

    assert third["state"]["counter"] == 3
    assert third["state"]["last_event"] == "state-event-3"
    assert recovered_store.snapshot(CONTRACT_ID)["counter"] == 3
    assert store.snapshot(CONTRACT_ID)["counter"] == 2


def test_pause_waits_until_inflight_contract_event_commits(tmp_path):
    import threading

    executor, registry, sources, store = build_executor(tmp_path)
    stored = sources.put(SOURCE)
    activate(registry, stored["source_sha"])

    execution_started = threading.Event()
    allow_commit = threading.Event()
    transition_finished = threading.Event()
    original_process = executor.engine.process_event
    execution_result = []
    transition_result = []

    def blocked_process(*args, **kwargs):
        execution_started.set()
        if not allow_commit.wait(timeout=5):
            raise TimeoutError("test_commit_gate_timeout")
        return original_process(*args, **kwargs)

    executor.engine.process_event = blocked_process

    def submit_event():
        execution_result.append(
            executor.process_event(CONTRACT_ID, "guarded-event", {"amount": 7})
        )

    def pause_contract():
        transition_result.append(
            registry.transition(
                contract_id=CONTRACT_ID,
                version="1.0.0",
                status="PAUSED",
            )
        )
        transition_finished.set()

    event_thread = threading.Thread(target=submit_event)
    event_thread.start()
    assert execution_started.wait(timeout=5)

    transition_thread = threading.Thread(target=pause_contract)
    transition_thread.start()
    assert not transition_finished.wait(timeout=0.1)

    allow_commit.set()
    event_thread.join(timeout=5)
    transition_thread.join(timeout=5)

    assert not event_thread.is_alive()
    assert not transition_thread.is_alive()
    assert execution_result[0]["status"] == "processed"
    assert store.has_processed(CONTRACT_ID, "guarded-event")
    assert transition_result[0]["status"] == "PAUSED"

    with pytest.raises(ContractExecutionError, match="contract_not_active"):
        executor.process_event(CONTRACT_ID, "after-pause", {"amount": 7})
