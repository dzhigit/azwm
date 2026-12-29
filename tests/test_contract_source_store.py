import os

import pytest

from azvm import contract_source_store as source_module
from azvm.contract_source_store import ContractSourceStore


def test_source_store_does_not_publish_file_after_uncertain_fsync(tmp_path, monkeypatch):
    store = ContractSourceStore(tmp_path / "sources")
    source = "function execute(input) return input end"
    original_fsync = os.fsync
    calls = 0

    def fsync_then_fail(fd):
        nonlocal calls
        original_fsync(fd)
        calls += 1
        if calls == 1:
            raise OSError("simulated fsync error after durable write")

    monkeypatch.setattr(source_module.os, "fsync", fsync_then_fail)
    with pytest.raises(OSError, match="simulated fsync error"):
        store.put(source)

    digest = store.digest(source)
    assert not (store.root / f"{digest}.lua").exists()

    monkeypatch.setattr(source_module.os, "fsync", original_fsync)
    assert store.put(source) == {"source_sha": digest, "status": "stored"}
    assert store.get(digest) == source
    assert not list(store.root.glob(".source-*"))


def test_source_store_keeps_published_file_after_directory_fsync_error(tmp_path, monkeypatch):
    store = ContractSourceStore(tmp_path / "sources")
    source = "function execute(input) return input + 1 end"
    original_fsync = os.fsync
    calls = 0

    def fsync_then_fail_directory(fd):
        nonlocal calls
        original_fsync(fd)
        calls += 1
        if calls == 2:
            raise OSError("simulated directory fsync error")

    monkeypatch.setattr(source_module.os, "fsync", fsync_then_fail_directory)
    with pytest.raises(OSError, match="directory fsync"):
        store.put(source)

    digest = store.digest(source)
    assert store.get(digest) == source

    monkeypatch.setattr(source_module.os, "fsync", original_fsync)
    assert store.put(source) == {"source_sha": digest, "status": "duplicate"}
    assert not list(store.root.glob(".source-*"))


def test_source_store_concurrent_same_source_publishes_one_immutable_file(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store = ContractSourceStore(tmp_path / "sources")
    source = "function execute(input) return input * 2 end"

    def put(_):
        return store.put(source)

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(put, range(24)))

    digest = store.digest(source)
    assert {item["source_sha"] for item in results} == {digest}
    assert sum(item["status"] == "stored" for item in results) == 1
    assert sum(item["status"] == "duplicate" for item in results) == 23
    assert store.get(digest) == source
    assert not list(store.root.glob(".source-*"))
