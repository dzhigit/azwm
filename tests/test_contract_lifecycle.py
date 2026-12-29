import pytest

from azvm.contract_lifecycle import (
    ContractLifecycleError,
    ContractLifecycleRegistry,
)

SOURCE_SHA = "a" * 40
ARTIFACT_SHA = "b" * 64


def register(registry, version="1.0.0", source_sha=SOURCE_SHA):
    return registry.register_version(
        contract_id="ALTYN:CONTRACT:MATRIX_139",
        version=version,
        source_sha=source_sha,
        artifact_sha=ARTIFACT_SHA,
    )


def move(registry, status, version="1.0.0", reason=None):
    return registry.transition(
        contract_id="ALTYN:CONTRACT:MATRIX_139",
        version=version,
        status=status,
        reason=reason,
    )


def test_contract_version_follows_review_activation_pause_and_revoke(tmp_path):
    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    created = register(registry)
    assert created["contract"]["status"] == "DRAFT"

    assert move(registry, "VERIFYING")["status"] == "VERIFYING"
    assert move(registry, "APPROVED")["status"] == "APPROVED"
    active = move(registry, "ACTIVE")
    assert active["status"] == "ACTIVE"
    assert registry.active_version(
        contract_id="ALTYN:CONTRACT:MATRIX_139"
    )["version"] == "1.0.0"

    assert move(registry, "PAUSED", reason="maintenance")["status"] == "PAUSED"
    assert registry.active_version(
        contract_id="ALTYN:CONTRACT:MATRIX_139"
    ) is None
    assert move(registry, "ACTIVE")["status"] == "ACTIVE"
    assert move(registry, "REVOKED", reason="retired")["status"] == "REVOKED"


def test_rejected_contract_cannot_be_activated(tmp_path):
    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    register(registry)
    move(registry, "VERIFYING")
    move(registry, "REJECTED", reason="static check failed")

    with pytest.raises(ContractLifecycleError, match="contract_transition_invalid"):
        move(registry, "ACTIVE")


def test_only_one_version_can_be_active_for_a_contract(tmp_path):
    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    register(registry, "1.0.0")
    move(registry, "VERIFYING")
    move(registry, "APPROVED")
    move(registry, "ACTIVE")

    register(registry, "1.1.0", source_sha="c" * 40)
    move(registry, "VERIFYING", version="1.1.0")
    move(registry, "APPROVED", version="1.1.0")

    with pytest.raises(
        ContractLifecycleError, match="contract_version_already_active"
    ):
        move(registry, "ACTIVE", version="1.1.0")


def test_contract_version_source_and_artifact_are_immutable(tmp_path):
    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    register(registry)

    with pytest.raises(ContractLifecycleError, match="contract_version_immutable"):
        register(registry, source_sha="c" * 40)


def test_registration_is_idempotent_and_journal_recovers(tmp_path):
    path = tmp_path / "contracts.jsonl"
    registry = ContractLifecycleRegistry(path)
    assert register(registry)["status"] == "registered"
    assert register(registry)["status"] == "duplicate"
    move(registry, "VERIFYING")
    move(registry, "APPROVED")

    recovered = ContractLifecycleRegistry(path)
    contract = recovered.get(
        contract_id="ALTYN:CONTRACT:MATRIX_139",
        version="1.0.0",
    )
    assert contract["status"] == "APPROVED"
    assert contract["source_sha"] == SOURCE_SHA
    assert contract["artifact_sha"] == ARTIFACT_SHA


def test_second_active_version_is_rejected_without_changing_first(tmp_path):
    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    register(registry, "1.0.0")
    move(registry, "VERIFYING", "1.0.0")
    move(registry, "APPROVED", "1.0.0")
    move(registry, "ACTIVE", "1.0.0")

    register(registry, "2.0.0", source_sha="c" * 40)
    move(registry, "VERIFYING", "2.0.0")
    move(registry, "APPROVED", "2.0.0")
    with pytest.raises(
        ContractLifecycleError, match="contract_version_already_active"
    ):
        move(registry, "ACTIVE", "2.0.0")

    assert registry.active_version(
        contract_id="ALTYN:CONTRACT:MATRIX_139"
    )["version"] == "1.0.0"


def test_failed_contract_must_be_paused_before_reactivation(tmp_path):
    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    register(registry)
    move(registry, "VERIFYING")
    move(registry, "APPROVED")
    move(registry, "ACTIVE")
    move(registry, "FAILED", reason="runtime exception")

    with pytest.raises(ContractLifecycleError, match="contract_transition_invalid"):
        move(registry, "ACTIVE")

    assert move(registry, "PAUSED")["status"] == "PAUSED"
    assert move(registry, "ACTIVE")["status"] == "ACTIVE"


def test_lifecycle_journal_fails_closed_when_truncated(tmp_path):
    path = tmp_path / "contracts.jsonl"
    path.write_text('{"contract_id":"broken"', encoding="utf-8")
    with pytest.raises(RuntimeError, match="contract_lifecycle_truncated:1"):
        ContractLifecycleRegistry(path)


def test_concurrent_duplicate_registration_is_serialized(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    registry = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")

    def submit(_):
        return register(registry)

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(submit, range(24)))

    assert sum(item["status"] == "registered" for item in results) == 1
    assert sum(item["status"] == "duplicate" for item in results) == 23
    assert len(registry.versions(contract_id="ALTYN:CONTRACT:MATRIX_139")) == 1

    recovered = ContractLifecycleRegistry(tmp_path / "contracts.jsonl")
    assert len(recovered.versions(contract_id="ALTYN:CONTRACT:MATRIX_139")) == 1


def test_lifecycle_store_fails_closed_on_short_journal_write(tmp_path, monkeypatch):
    import os

    path = tmp_path / "contracts.jsonl"
    registry = ContractLifecycleRegistry(path)
    original_fdopen = os.fdopen

    class ShortWriter:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def write(self, data):
            return self.stream.write(data[:-1])

        def __getattr__(self, name):
            return getattr(self.stream, name)

    monkeypatch.setattr(
        os, "fdopen",
        lambda *args, **kwargs: ShortWriter(original_fdopen(*args, **kwargs)),
    )

    with pytest.raises(OSError, match="contract_lifecycle_short_write"):
        register(registry)

    with pytest.raises(RuntimeError, match="restart_required"):
        registry.versions(contract_id="ALTYN:CONTRACT:MATRIX_139")


def test_recovery_rejects_multiple_active_versions_for_one_contract(tmp_path):
    import json

    path = tmp_path / "contracts.jsonl"
    records = []
    changed_at = 1
    for version, source_char in (("1.0.0", "a"), ("2.0.0", "c")):
        for status in ("DRAFT", "VERIFYING", "APPROVED", "ACTIVE"):
            records.append(
                {
                    "contract_id": "ALTYN:CONTRACT:MATRIX_139",
                    "version": version,
                    "source_sha": source_char * 40,
                    "artifact_sha": "b" * 64,
                    "status": status,
                    "reason": None,
                    "changed_at": changed_at,
                }
            )
            changed_at += 1
    path.write_text(
        "".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records)
    )

    with pytest.raises(
        RuntimeError, match="contract_lifecycle_multiple_active_versions"
    ):
        ContractLifecycleRegistry(path)
