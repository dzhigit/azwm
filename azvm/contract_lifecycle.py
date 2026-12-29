"""Append-only lifecycle registry for immutable AZVM contract versions."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .durable_fs import ensure_directory_durable
from typing import Any

STATUSES = {
    "DRAFT",
    "VERIFYING",
    "REJECTED",
    "APPROVED",
    "ACTIVE",
    "PAUSED",
    "FAILED",
    "REVOKED",
}
TRANSITIONS = {
    "DRAFT": {"VERIFYING", "REVOKED"},
    "VERIFYING": {"APPROVED", "REJECTED", "FAILED"},
    "REJECTED": set(),
    "APPROVED": {"ACTIVE", "REVOKED"},
    "ACTIVE": {"PAUSED", "FAILED", "REVOKED"},
    "PAUSED": {"ACTIVE", "REVOKED"},
    "FAILED": {"PAUSED", "REVOKED"},
    "REVOKED": set(),
}
_SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class ContractLifecycleError(ValueError):
    """Raised when a contract version or lifecycle transition is invalid."""


def _identifier(value: Any, code: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ContractLifecycleError(code)
    return value


def _sha(value: Any, code: str) -> str:
    if not isinstance(value, str) or not _SHA_RE.fullmatch(value):
        raise ContractLifecycleError(code)
    return value


class ContractLifecycleRegistry:
    """Tracks immutable contract versions and append-only status transitions.

    This is a single-process/single-writer JSONL store. It does not load or
    execute contract code and does not authorize blockchain transactions.
    """

    def __init__(self, journal_path: str | Path):
        self.journal_path = Path(journal_path)
        ensure_directory_durable(self.journal_path.parent)
        self._lock = threading.RLock()
        self._contract_locks_guard = threading.Lock()
        self._contract_locks: dict[str, threading.RLock] = {}
        self._versions: dict[tuple[str, str], dict[str, Any]] = {}
        self._poisoned = False
        self._recover()

    @contextmanager
    def contract_guard(self, contract_id: str):
        """Serialize lifecycle transitions against execution for one contract."""
        contract_id = _identifier(contract_id, "contract_id_invalid")
        with self._contract_locks_guard:
            lock = self._contract_locks.setdefault(contract_id, threading.RLock())
        with lock:
            yield

    @staticmethod
    def _key(contract_id: str, version: str) -> tuple[str, str]:
        return contract_id, version

    def _validate_record(self, record: Any) -> dict[str, Any]:
        if not isinstance(record, dict):
            raise ContractLifecycleError("lifecycle_record_invalid")
        contract_id = _identifier(record.get("contract_id"), "contract_id_invalid")
        version = _identifier(record.get("version"), "contract_version_invalid")
        source_sha = _sha(record.get("source_sha"), "source_sha_invalid")
        artifact_sha = _sha(record.get("artifact_sha"), "artifact_sha_invalid")
        status = record.get("status")
        if status not in STATUSES:
            raise ContractLifecycleError("contract_status_invalid")
        reason = record.get("reason")
        if reason is not None and (
            not isinstance(reason, str) or len(reason) > 512
        ):
            raise ContractLifecycleError("contract_reason_invalid")
        changed_at = record.get("changed_at")
        if type(changed_at) is not int or changed_at <= 0:
            raise ContractLifecycleError("lifecycle_record_invalid")
        return {
            "contract_id": contract_id,
            "version": version,
            "source_sha": source_sha,
            "artifact_sha": artifact_sha,
            "status": status,
            "reason": reason,
            "changed_at": changed_at,
        }

    def _ensure_healthy(self) -> None:
        if self._poisoned:
            raise RuntimeError("contract_lifecycle_store_uncertain_restart_required")

    def _append(self, record: dict[str, Any]) -> None:
        encoded = (
            json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n"
        ).encode("utf-8")
        was_missing = not self.journal_path.exists()
        fd = os.open(
            self.journal_path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND,
            0o600,
        )
        try:
            with os.fdopen(fd, "ab", closefd=False) as stream:
                written = stream.write(encoded)
                if written != len(encoded):
                    raise OSError("contract_lifecycle_short_write")
                stream.flush()
                os.fsync(stream.fileno())
            if was_missing:
                dir_fd = os.open(self.journal_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except Exception:
            # A failed fsync can happen after the complete record reached disk.
            # Do not continue with stale in-memory state; restart and replay the journal.
            self._poisoned = True
            raise
        finally:
            os.close(fd)

    def _recover(self) -> None:
        if not self.journal_path.exists():
            return
        with self._lock, self.journal_path.open("rb") as stream:
            for line_number, raw in enumerate(stream, start=1):
                if not raw.endswith(b"\n"):
                    raise RuntimeError(f"contract_lifecycle_truncated:{line_number}")
                try:
                    record = self._validate_record(json.loads(raw))
                    key = self._key(record["contract_id"], record["version"])
                    previous = self._versions.get(key)
                    if previous is None:
                        if record["status"] != "DRAFT":
                            raise ContractLifecycleError("lifecycle_initial_status_invalid")
                    else:
                        if (
                            record["source_sha"] != previous["source_sha"]
                            or record["artifact_sha"] != previous["artifact_sha"]
                        ):
                            raise ContractLifecycleError("contract_version_immutable")
                        if record["status"] not in TRANSITIONS[previous["status"]]:
                            raise ContractLifecycleError("contract_transition_invalid")
                    self._versions[key] = record
                except (ValueError, TypeError, json.JSONDecodeError, ContractLifecycleError) as exc:
                    raise RuntimeError(f"contract_lifecycle_invalid:{line_number}") from exc

            active_contracts: set[str] = set()
            for (contract_id, _), record in self._versions.items():
                if record["status"] == "ACTIVE":
                    if contract_id in active_contracts:
                        raise RuntimeError(
                            "contract_lifecycle_multiple_active_versions"
                        )
                    active_contracts.add(contract_id)

    def register_version(
        self,
        *,
        contract_id: str,
        version: str,
        source_sha: str,
        artifact_sha: str,
    ) -> dict[str, Any]:
        contract_id = _identifier(contract_id, "contract_id_invalid")
        version = _identifier(version, "contract_version_invalid")
        source_sha = _sha(source_sha, "source_sha_invalid")
        artifact_sha = _sha(artifact_sha, "artifact_sha_invalid")
        key = self._key(contract_id, version)
        with self._lock:
            self._ensure_healthy()
            existing = self._versions.get(key)
            if existing is not None:
                if (
                    existing["source_sha"] == source_sha
                    and existing["artifact_sha"] == artifact_sha
                ):
                    return {"status": "duplicate", "contract": dict(existing)}
                raise ContractLifecycleError("contract_version_immutable")
            record = {
                "contract_id": contract_id,
                "version": version,
                "source_sha": source_sha,
                "artifact_sha": artifact_sha,
                "status": "DRAFT",
                "reason": None,
                "changed_at": int(time.time()),
            }
            self._append(record)
            self._versions[key] = record
            return {"status": "registered", "contract": dict(record)}

    def transition(
        self,
        *,
        contract_id: str,
        version: str,
        status: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        contract_id = _identifier(contract_id, "contract_id_invalid")
        version = _identifier(version, "contract_version_invalid")
        if status not in STATUSES:
            raise ContractLifecycleError("contract_status_invalid")
        if reason is not None and (
            not isinstance(reason, str) or len(reason) > 512
        ):
            raise ContractLifecycleError("contract_reason_invalid")
        key = self._key(contract_id, version)
        with self.contract_guard(contract_id), self._lock:
            self._ensure_healthy()
            current = self._versions.get(key)
            if current is None:
                raise ContractLifecycleError("contract_version_not_found")
            if status not in TRANSITIONS[current["status"]]:
                raise ContractLifecycleError("contract_transition_invalid")
            if status == "ACTIVE":
                for (other_id, other_version), other in self._versions.items():
                    if (
                        other_id == contract_id
                        and other_version != version
                        and other["status"] == "ACTIVE"
                    ):
                        raise ContractLifecycleError("contract_version_already_active")
            record = {
                **current,
                "status": status,
                "reason": reason,
                "changed_at": int(time.time()),
            }
            self._append(record)
            self._versions[key] = record
            return dict(record)

    def get(self, *, contract_id: str, version: str) -> dict[str, Any] | None:
        contract_id = _identifier(contract_id, "contract_id_invalid")
        version = _identifier(version, "contract_version_invalid")
        with self._lock:
            self._ensure_healthy()
            record = self._versions.get(self._key(contract_id, version))
            return dict(record) if record is not None else None

    def versions(self, *, contract_id: str) -> list[dict[str, Any]]:
        contract_id = _identifier(contract_id, "contract_id_invalid")
        with self._lock:
            self._ensure_healthy()
            return [
                dict(record)
                for (item_id, _), record in sorted(self._versions.items())
                if item_id == contract_id
            ]

    def active_version(self, *, contract_id: str) -> dict[str, Any] | None:
        contract_id = _identifier(contract_id, "contract_id_invalid")
        with self._lock:
            self._ensure_healthy()
            active = [
                record for (item_id, _), record in self._versions.items()
                if item_id == contract_id and record["status"] == "ACTIVE"
            ]
            if len(active) > 1:
                raise RuntimeError("contract_multiple_active_versions")
            return dict(active[0]) if active else None
