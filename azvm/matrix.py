"""Deterministic matrix processing and append-only state journal.

This module does not observe a blockchain or sign/move funds. It processes
already-verified events supplied by a trusted adapter.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from .app import execute_lua


class MatrixValidationError(ValueError):
    pass


class FileStateStore:
    """Per-contract key/value state backed by an fsync'd append-only journal."""

    def __init__(self, journal_path: str | Path):
        self.journal_path = Path(journal_path)
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._states: dict[str, dict[str, Any]] = {}
        self._processed: dict[str, set[str]] = {}
        self._recover()

    def _recover(self) -> None:
        if not self.journal_path.exists():
            return
        with self._lock, self.journal_path.open("rb") as stream:
            for line_number, raw in enumerate(stream, start=1):
                if not raw.endswith(b"\n"):
                    raise RuntimeError(f"state_journal_truncated:{line_number}")
                try:
                    record = json.loads(raw)
                    contract_id = record["contract_id"]
                    event_id = record["event_id"]
                    updates = record["state_updates"]
                    allocations = record["allocations"]
                    if not isinstance(contract_id, str) or not contract_id:
                        raise ValueError
                    if not isinstance(event_id, str) or not event_id:
                        raise ValueError
                    if not isinstance(updates, dict) or not isinstance(allocations, list):
                        raise ValueError
                except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                    raise RuntimeError(f"state_journal_invalid:{line_number}") from exc
                processed = self._processed.setdefault(contract_id, set())
                if event_id in processed:
                    raise RuntimeError(f"state_journal_duplicate_event:{line_number}")
                state = self._states.setdefault(contract_id, {})
                state.update(updates)
                for item in allocations:
                    key = f"balance:{item['asset']}:{item['recipient']}"
                    state[key] = state.get(key, 0) + item["amount_units"]
                processed.add(event_id)

    def snapshot(self, contract_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._states.get(contract_id, {}))

    def has_processed(self, contract_id: str, event_id: str) -> bool:
        with self._lock:
            return event_id in self._processed.get(contract_id, set())

    def commit(
        self,
        contract_id: str,
        event_id: str,
        allocations: list[dict[str, Any]],
        state_updates: dict[str, Any],
    ) -> dict[str, Any]:
        with self._lock:
            if self.has_processed(contract_id, event_id):
                return {"status": "duplicate", "event_id": event_id}

            record = {
                "contract_id": contract_id,
                "event_id": event_id,
                "allocations": allocations,
                "state_updates": state_updates,
                "recorded_at": int(time.time()),
            }
            encoded = (json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n").encode()
            fd = os.open(self.journal_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                with os.fdopen(fd, "ab", closefd=False) as stream:
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                os.close(fd)

            state = self._states.setdefault(contract_id, {})
            state.update(state_updates)
            for item in allocations:
                key = f"balance:{item['asset']}:{item['recipient']}"
                state[key] = state.get(key, 0) + item["amount_units"]
            self._processed.setdefault(contract_id, set()).add(event_id)
            return {"status": "processed", "event_id": event_id, "state": dict(state)}


class MatrixEngine:
    """Runs Lua policy against a state snapshot, then commits its result once."""

    def __init__(self, store: FileStateStore):
        self.store = store
        self._contract_locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()

    def _contract_lock(self, contract_id: str) -> threading.RLock:
        with self._locks_guard:
            return self._contract_locks.setdefault(contract_id, threading.RLock())

    @staticmethod
    def _validate_result(result: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        if not isinstance(result, dict) or result.get("accepted") is not True:
            raise MatrixValidationError("matrix_event_rejected")
        allocations = result.get("allocations", [])
        updates = result.get("state_updates", {})
        # Lupa converts an empty Lua table to an empty Python list because it has
        # no keys from which to infer whether the table is an array or object.
        # For this field the contract is explicitly a key/value object, so accept
        # only that ambiguous empty-list case and normalize it to an empty dict.
        if updates == []:
            updates = {}
        if not isinstance(allocations, list) or not isinstance(updates, dict):
            raise MatrixValidationError("matrix_result_invalid")

        clean_allocations = []
        for item in allocations:
            if not isinstance(item, dict):
                raise MatrixValidationError("matrix_allocation_invalid")
            recipient = item.get("recipient")
            asset = item.get("asset")
            amount = item.get("amount_units")
            if not isinstance(recipient, str) or not recipient.strip():
                raise MatrixValidationError("matrix_recipient_invalid")
            if not isinstance(asset, str) or not asset.strip():
                raise MatrixValidationError("matrix_asset_invalid")
            if type(amount) is not int or amount <= 0:
                raise MatrixValidationError("matrix_amount_units_invalid")
            clean_allocations.append({
                "recipient": recipient,
                "asset": asset,
                "amount_units": amount,
            })

        for key, value in updates.items():
            if not isinstance(key, str) or not key or not isinstance(value, (str, int, float, bool, type(None), list, dict)):
                raise MatrixValidationError("matrix_state_update_invalid")
            try:
                json.dumps(value, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise MatrixValidationError("matrix_state_update_invalid") from exc
        return clean_allocations, updates

    def process_event(
        self,
        contract_id: str,
        event_id: str,
        script: str,
        event: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(contract_id, str) or not contract_id.strip():
            raise MatrixValidationError("contract_id_invalid")
        if not isinstance(event_id, str) or not event_id.strip():
            raise MatrixValidationError("event_id_invalid")
        if not isinstance(event, dict):
            raise MatrixValidationError("event_must_be_object")

        with self._contract_lock(contract_id):
            if self.store.has_processed(contract_id, event_id):
                return {"status": "duplicate", "event_id": event_id}

            result = execute_lua(script, {
                "event": event,
                "event_id": event_id,
                "state": self.store.snapshot(contract_id),
            })
            allocations, updates = self._validate_result(result)
            return self.store.commit(contract_id, event_id, allocations, updates)
