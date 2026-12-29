import os

import pytest

from azvm import contract_lifecycle as lifecycle_module
from azvm.contract_lifecycle import ContractLifecycleRegistry


def test_lifecycle_registry_requires_restart_after_uncertain_fsync(tmp_path, monkeypatch):
    path = tmp_path / "contracts.jsonl"
    registry = ContractLifecycleRegistry(path)
    original_fsync = os.fsync
    calls = 0

    def fsync_then_fail(fd):
        nonlocal calls
        original_fsync(fd)
        calls += 1
        if calls == 1:
            raise OSError("simulated fsync error after durable append")

    monkeypatch.setattr(lifecycle_module.os, "fsync", fsync_then_fail)
    with pytest.raises(OSError, match="simulated fsync error"):
        registry.register_version(
            contract_id="ALTYN:CONTRACT:TEST",
            version="1.0.0",
            source_sha="a" * 40,
            artifact_sha="b" * 64,
        )

    with pytest.raises(RuntimeError, match="restart_required"):
        registry.get(contract_id="ALTYN:CONTRACT:TEST", version="1.0.0")

    monkeypatch.setattr(lifecycle_module.os, "fsync", original_fsync)
    recovered = ContractLifecycleRegistry(path)
    assert recovered.get(
        contract_id="ALTYN:CONTRACT:TEST", version="1.0.0"
    )["status"] == "DRAFT"


def test_nested_store_directory_creation_fsyncs_each_parent(tmp_path, monkeypatch):
    from azvm import durable_fs

    calls = []
    original_fsync = durable_fs.os.fsync

    def track_fsync(fd):
        original_fsync(fd)
        calls.append(os.readlink(f"/proc/self/fd/{fd}"))

    monkeypatch.setattr(durable_fs.os, "fsync", track_fsync)
    target = tmp_path / "new-parent" / "nested" / "store"
    durable_fs.ensure_directory_durable(target)

    assert target.is_dir()
    assert len(calls) == 3
    assert str(tmp_path) in calls[0]
    assert "new-parent" in calls[1]
    assert "nested" in calls[2]
