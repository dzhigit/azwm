"""Deterministic matrix processing and append-only state journal.

This module does not observe a blockchain or sign/move funds. It processes
already-verified events supplied by a trusted adapter.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import threading
import time
from pathlib import Path

from .durable_fs import ensure_directory_durable, fsync_directory
from typing import Any


MAX_IDENTIFIER_LENGTH = 256
MAX_STATE_KEY_LENGTH = 256
MAX_STATE_STRING_LENGTH = 4096
MAX_STATE_DEPTH = 16
MAX_STATE_ITEMS = 2000
MAX_AMOUNT_UNITS = (2**63) - 1
MAX_ALLOCATION_BUDGET_ASSETS = 64
RESERVED_STATE_PREFIXES = ("balance:",)


class MatrixValidationError(ValueError):
    pass


def _validate_identifier(value: Any, error_code: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_IDENTIFIER_LENGTH
    ):
        raise MatrixValidationError(error_code)
    return value


def _validate_json_value(value: Any, *, depth: int = 0, counter: list[int] | None = None) -> None:
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] > MAX_STATE_ITEMS or depth > MAX_STATE_DEPTH:
        raise MatrixValidationError("matrix_state_update_invalid")

    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        if len(value) > MAX_STATE_STRING_LENGTH:
            raise MatrixValidationError("matrix_state_update_invalid")
        return
    if type(value) is int:
        if abs(value) > MAX_AMOUNT_UNITS:
            raise MatrixValidationError("matrix_state_update_invalid")
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise MatrixValidationError("matrix_state_update_invalid")
        return
    if isinstance(value, list):
        for item in value:
            _validate_json_value(item, depth=depth + 1, counter=counter)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if (
                not isinstance(key, str)
                or not key
                or len(key) > MAX_STATE_KEY_LENGTH
            ):
                raise MatrixValidationError("matrix_state_update_invalid")
            _validate_json_value(item, depth=depth + 1, counter=counter)
        return
    raise MatrixValidationError("matrix_state_update_invalid")


def _validate_state_updates(updates: Any) -> dict[str, Any]:
    # Lupa converts an empty Lua table to an empty Python list because it has
    # no keys from which to infer whether the table is an array or object.
    if updates == []:
        updates = {}
    if not isinstance(updates, dict):
        raise MatrixValidationError("matrix_result_invalid")

    for key, value in updates.items():
        if (
            not isinstance(key, str)
            or not key
            or len(key) > MAX_STATE_KEY_LENGTH
            or key.startswith(RESERVED_STATE_PREFIXES)
        ):
            raise MatrixValidationError("matrix_state_update_invalid")
        _validate_json_value(value)
    return updates


def _validate_allocations(allocations: Any) -> list[dict[str, Any]]:
    if not isinstance(allocations, list):
        raise MatrixValidationError("matrix_result_invalid")

    clean: list[dict[str, Any]] = []
    for item in allocations:
        if not isinstance(item, dict):
            raise MatrixValidationError("matrix_allocation_invalid")
        recipient = item.get("recipient")
        asset = item.get("asset")
        amount = item.get("amount_units")
        if (
            not isinstance(recipient, str)
            or not recipient.strip()
            or len(recipient) > MAX_IDENTIFIER_LENGTH
        ):
            raise MatrixValidationError("matrix_recipient_invalid")
        if (
            not isinstance(asset, str)
            or not asset.strip()
            or len(asset) > MAX_IDENTIFIER_LENGTH
        ):
            raise MatrixValidationError("matrix_asset_invalid")
        if type(amount) is not int or amount <= 0 or amount > MAX_AMOUNT_UNITS:
            raise MatrixValidationError("matrix_amount_units_invalid")
        clean.append({
            "recipient": recipient,
            "asset": asset,
            "amount_units": amount,
        })
    return clean


def _validate_allocation_budget(
    allocations: list[dict[str, Any]],
    budget: Any,
) -> dict[str, int]:
    if (
        not isinstance(budget, dict)
        or not budget
        or len(budget) > MAX_ALLOCATION_BUDGET_ASSETS
    ):
        raise MatrixValidationError("matrix_allocation_budget_invalid")

    clean_budget: dict[str, int] = {}
    for asset, amount in budget.items():
        if (
            not isinstance(asset, str)
            or not asset.strip()
            or len(asset) > MAX_IDENTIFIER_LENGTH
            or type(amount) is not int
            or amount <= 0
            or amount > MAX_AMOUNT_UNITS
        ):
            raise MatrixValidationError("matrix_allocation_budget_invalid")
        clean_budget[asset] = amount

    totals: dict[str, int] = {}
    for item in allocations:
        asset = item["asset"]
        if asset not in clean_budget:
            raise MatrixValidationError("matrix_allocation_exceeds_budget")
        totals[asset] = totals.get(asset, 0) + item["amount_units"]
        if totals[asset] > clean_budget[asset]:
            raise MatrixValidationError("matrix_allocation_exceeds_budget")
    return clean_budget


def _snapshot_event_payload(
    event: dict[str, Any],
    allocation_budget: dict[str, int] | None,
) -> tuple[dict[str, Any], dict[str, int] | None]:
    try:
        return copy.deepcopy(event), copy.deepcopy(allocation_budget)
    except Exception as exc:
        raise MatrixValidationError("event_payload_invalid") from exc


def _event_fingerprint(
    event: dict[str, Any],
    allocation_budget: dict[str, int] | None,
) -> str:
    """Bind an event id to the canonical client request, independent of retries."""
    payload = {
        "event": event,
        "allocation_budget": allocation_budget,
    }
    try:
        encoded = json.dumps(
            payload, separators=(",", ":"), sort_keys=True,
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise MatrixValidationError("event_payload_invalid") from exc
    return hashlib.sha256(encoded).hexdigest()


def _build_payout_intents(
    contract_id: str,
    event_id: str,
    allocations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Create deterministic, review-only payout records for committed allocations."""
    intents: list[dict[str, Any]] = []
    for index, item in enumerate(allocations):
        identity = "\\0".join((
            contract_id,
            event_id,
            str(index),
            item["recipient"],
            item["asset"],
            str(item["amount_units"]),
        ))
        intent_id = "pi_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
        intents.append({
            "intent_id": intent_id,
            "contract_id": contract_id,
            "source_event_id": event_id,
            "recipient": item["recipient"],
            "asset": item["asset"],
            "amount_units": item["amount_units"],
            "status": "pending_review",
        })
    return intents


def _apply_record(
    state: dict[str, Any],
    allocations: list[dict[str, Any]],
    state_updates: dict[str, Any],
) -> None:
    # Contract updates cannot write into the engine-owned balance namespace.
    state.update(state_updates)
    for item in allocations:
        key = f"balance:{item['asset']}:{item['recipient']}"
        current = state.get(key, 0)
        if type(current) is not int or current < 0:
            raise RuntimeError("state_balance_invalid")
        total = current + item["amount_units"]
        if total > MAX_AMOUNT_UNITS:
            raise RuntimeError("state_balance_overflow")
        state[key] = total


class FileStateStore:
    """Per-contract key/value state backed by an fsync'd append-only journal.

    A store instance is intended for a single AZVM process. Do not point
    multiple worker processes at the same journal; use a single writer until
    a cross-process locking and refresh strategy is implemented.
    """

    def __init__(self, journal_path: str | Path):
        self.journal_path = Path(journal_path)
        ensure_directory_durable(self.journal_path.parent)
        self._lock = threading.RLock()
        self._states: dict[str, dict[str, Any]] = {}
        self._processed: dict[str, set[str]] = {}
        self._payout_intents: dict[str, list[dict[str, Any]]] = {}
        self._event_records: dict[str, dict[str, dict[str, Any]]] = {}
        self._poisoned = False
        self._recover()

    def _ensure_healthy(self) -> None:
        if self._poisoned:
            raise RuntimeError("state_store_uncertain_restart_required")

    def _append_record(self, encoded: bytes) -> None:
        was_missing = not self.journal_path.exists()
        fd = os.open(self.journal_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            with os.fdopen(fd, "ab", closefd=False) as stream:
                written = stream.write(encoded)
                if written != len(encoded):
                    raise OSError("state_journal_short_write")
                stream.flush()
                os.fsync(stream.fileno())
            if was_missing:
                fsync_directory(self.journal_path.parent)
        except Exception:
            # Once append has begun, the durable outcome may be uncertain.
            # Never append again from stale memory; restart and replay the log.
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
                    raise RuntimeError(f"state_journal_truncated:{line_number}")
                try:
                    record = json.loads(raw)
                    if not isinstance(record, dict):
                        raise ValueError
                    record_type = record.get("record_type", "event")
                    if record_type == "payout_status":
                        contract_id = _validate_identifier(record["contract_id"], "contract_id_invalid")
                        intent_id = _validate_identifier(record["intent_id"], "payout_intent_id_invalid")
                        status = record["status"]
                        actor = _validate_identifier(record["actor"], "payout_actor_invalid")
                        note = record.get("note", "")
                        recorded_at = record["recorded_at"]
                        if status not in {"approved", "rejected"} or not isinstance(note, str) or len(note) > 500:
                            raise ValueError
                        if type(recorded_at) is not int or recorded_at <= 0:
                            raise ValueError
                        intents = self._payout_intents.get(contract_id, [])
                        target = next((item for item in intents if item["intent_id"] == intent_id), None)
                        if target is None or target["status"] != "pending_review":
                            raise ValueError
                        target["status"] = status
                        target["status_updated_at"] = recorded_at
                        target["decision_by"] = actor
                        target["decision_note"] = note
                        continue
                    if record_type != "event":
                        raise ValueError
                    contract_id = _validate_identifier(record["contract_id"], "contract_id_invalid")
                    event_id = _validate_identifier(record["event_id"], "event_id_invalid")
                    updates = _validate_state_updates(record["state_updates"])
                    allocations = _validate_allocations(record["allocations"])
                    source_event = record.get("source_event")
                    if source_event is not None:
                        if not isinstance(source_event, dict):
                            raise ValueError
                        _validate_json_value(source_event)
                        if source_event.get("event_id") != event_id:
                            raise ValueError
                    payout_intents = _build_payout_intents(contract_id, event_id, allocations)
                    if "payout_intents" in record and record["payout_intents"] != payout_intents:
                        raise ValueError
                    recorded_at = record["recorded_at"]
                    if type(recorded_at) is not int or recorded_at <= 0:
                        raise ValueError
                except (KeyError, TypeError, ValueError, json.JSONDecodeError, MatrixValidationError) as exc:
                    raise RuntimeError(f"state_journal_invalid:{line_number}") from exc

                processed = self._processed.setdefault(contract_id, set())
                if event_id in processed:
                    raise RuntimeError(f"state_journal_duplicate_event:{line_number}")
                state = self._states.setdefault(contract_id, {})
                try:
                    _apply_record(state, allocations, updates)
                except RuntimeError as exc:
                    raise RuntimeError(f"state_journal_invalid:{line_number}") from exc
                processed.add(event_id)
                fingerprint = record.get("event_fingerprint")
                saved_result_state = record.get("result_state")
                if fingerprint is not None and (
                    not isinstance(fingerprint, str)
                    or len(fingerprint) != 64
                    or any(ch not in "0123456789abcdef" for ch in fingerprint)
                ):
                    raise RuntimeError(f"state_journal_invalid:{line_number}")
                if saved_result_state is not None:
                    if not isinstance(saved_result_state, dict):
                        raise RuntimeError(f"state_journal_invalid:{line_number}")
                    # The reconstructed state is already validated record by
                    # record; compare it directly without applying a second,
                    # cumulative per-update size limit to the full snapshot.
                    if saved_result_state != state or fingerprint is None:
                        raise RuntimeError(f"state_journal_invalid:{line_number}")
                    saved_result = {
                        "status": "processed",
                        "event_id": event_id,
                        "state": saved_result_state,
                        "payout_intents": [dict(item) for item in payout_intents],
                    }
                else:
                    saved_result = None
                self._event_records.setdefault(contract_id, {})[event_id] = {
                    "fingerprint": fingerprint,
                    "result": saved_result,
                }
                self._payout_intents.setdefault(contract_id, []).extend(payout_intents)

    def snapshot(self, contract_id: str) -> dict[str, Any]:
        with self._lock:
            self._ensure_healthy()
            return copy.deepcopy(self._states.get(contract_id, {}))

    def has_processed(self, contract_id: str, event_id: str) -> bool:
        with self._lock:
            self._ensure_healthy()
            return event_id in self._processed.get(contract_id, set())

    def replay(self, contract_id: str, event_id: str, fingerprint: str) -> dict[str, Any] | None:
        """Return the original committed response, or reject an event-id collision."""
        with self._lock:
            self._ensure_healthy()
            if event_id not in self._processed.get(contract_id, set()):
                return None
            entry = self._event_records.get(contract_id, {}).get(event_id)
            if entry is None or entry.get("fingerprint") is None or entry.get("result") is None:
                raise MatrixValidationError("event_id_legacy_unverifiable")
            if entry["fingerprint"] != fingerprint:
                raise MatrixValidationError("event_id_payload_conflict")
            # JSON round-trip gives the caller a detached copy of the journal result.
            return json.loads(json.dumps(entry["result"], ensure_ascii=False))

    def payout_intents(self, contract_id: str) -> list[dict[str, Any]]:
        """Return a copy of all persisted payout intents for one contract."""
        with self._lock:
            self._ensure_healthy()
            return [dict(item) for item in self._payout_intents.get(contract_id, [])]

    def update_payout_status(
        self,
        contract_id: str,
        intent_id: str,
        status: str,
        *,
        actor: str,
        note: str = "",
    ) -> dict[str, Any]:
        """Append an audited approval/rejection; never sends or signs funds."""
        contract_id = _validate_identifier(contract_id, "contract_id_invalid")
        intent_id = _validate_identifier(intent_id, "payout_intent_id_invalid")
        actor = _validate_identifier(actor, "payout_actor_invalid")
        if status not in {"approved", "rejected"}:
            raise MatrixValidationError("payout_status_invalid")
        if not isinstance(note, str) or len(note) > 500:
            raise MatrixValidationError("payout_note_invalid")

        with self._lock:
            self._ensure_healthy()
            target = next(
                (item for item in self._payout_intents.get(contract_id, [])
                 if item["intent_id"] == intent_id),
                None,
            )
            if target is None:
                raise MatrixValidationError("payout_intent_not_found")
            if target["status"] == status:
                return {"status": "duplicate", "payout_intent": dict(target)}
            if target["status"] != "pending_review":
                raise MatrixValidationError("payout_status_transition_invalid")

            recorded_at = int(time.time())
            record = {
                "record_type": "payout_status",
                "contract_id": contract_id,
                "intent_id": intent_id,
                "status": status,
                "actor": actor,
                "note": note,
                "recorded_at": recorded_at,
            }
            encoded = (json.dumps(record, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n").encode()
            self._append_record(encoded)

            target.update({
                "status": status,
                "status_updated_at": recorded_at,
                "decision_by": actor,
                "decision_note": note,
            })
            return {"status": "updated", "payout_intent": dict(target)}

    def commit(
        self,
        contract_id: str,
        event_id: str,
        allocations: list[dict[str, Any]],
        state_updates: dict[str, Any],
        *,
        source_event: dict[str, Any] | None = None,
        event_fingerprint: str,
    ) -> dict[str, Any]:
        contract_id = _validate_identifier(contract_id, "contract_id_invalid")
        event_id = _validate_identifier(event_id, "event_id_invalid")
        clean_allocations = _validate_allocations(allocations)
        clean_updates = _validate_state_updates(state_updates)
        clean_source_event = None
        if source_event is not None:
            if not isinstance(source_event, dict):
                raise MatrixValidationError("source_event_invalid")
            _validate_json_value(source_event)
            if source_event.get("event_id") != event_id:
                raise MatrixValidationError("source_event_id_mismatch")
            clean_source_event = dict(source_event)
        if (
            not isinstance(event_fingerprint, str)
            or len(event_fingerprint) != 64
            or any(ch not in "0123456789abcdef" for ch in event_fingerprint)
        ):
            raise MatrixValidationError("event_fingerprint_invalid")
        payout_intents = _build_payout_intents(contract_id, event_id, clean_allocations)

        with self._lock:
            replayed = self.replay(contract_id, event_id, event_fingerprint)
            if replayed is not None:
                return replayed

            state = self._states.get(contract_id, {})
            next_state = dict(state)
            _apply_record(next_state, clean_allocations, clean_updates)

            response = {
                "status": "processed",
                "event_id": event_id,
                "state": copy.deepcopy(next_state),
                "payout_intents": [dict(item) for item in payout_intents],
            }
            record = {
                "contract_id": contract_id,
                "event_id": event_id,
                "allocations": clean_allocations,
                "state_updates": clean_updates,
                "payout_intents": payout_intents,
                "event_fingerprint": event_fingerprint,
                "result_state": dict(next_state),
                "recorded_at": int(time.time()),
            }
            if clean_source_event is not None:
                record["source_event"] = clean_source_event
            encoded = (json.dumps(record, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n").encode()
            self._append_record(encoded)

            self._states[contract_id] = next_state
            self._processed.setdefault(contract_id, set()).add(event_id)
            self._event_records.setdefault(contract_id, {})[event_id] = {
                "fingerprint": event_fingerprint,
                "result": copy.deepcopy(response),
            }
            self._payout_intents.setdefault(contract_id, []).extend(payout_intents)
            return copy.deepcopy(response)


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
        allocations = _validate_allocations(result.get("allocations", []))
        updates = _validate_state_updates(result.get("state_updates", {}))
        return allocations, updates

    def replay_event(
        self,
        contract_id: str,
        event_id: str,
        event: dict[str, Any],
        *,
        allocation_budget: dict[str, int] | None = None,
    ) -> dict[str, Any] | None:
        contract_id = _validate_identifier(contract_id, "contract_id_invalid")
        event_id = _validate_identifier(event_id, "event_id_invalid")
        if not isinstance(event, dict):
            raise MatrixValidationError("event_must_be_object")
        event_snapshot, budget_snapshot = _snapshot_event_payload(
            event, allocation_budget
        )
        fingerprint = _event_fingerprint(event_snapshot, budget_snapshot)
        return self.store.replay(contract_id, event_id, fingerprint)

    def process_event(
        self,
        contract_id: str,
        event_id: str,
        script: str,
        event: dict[str, Any],
        *,
        allocation_budget: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        contract_id = _validate_identifier(contract_id, "contract_id_invalid")
        event_id = _validate_identifier(event_id, "event_id_invalid")
        if not isinstance(event, dict):
            raise MatrixValidationError("event_must_be_object")

        # Freeze caller-owned payloads before fingerprinting or waiting on locks.
        # The digest and Lua execution must observe exactly the same event bytes.
        event_snapshot, budget_snapshot = _snapshot_event_payload(
            event, allocation_budget
        )

        # Use the same isolated worker boundary as the HTTP runtime.
        # Direct in-process Lua execution would bypass the hard wall-time limit.
        from .app import execute_isolated

        fingerprint = _event_fingerprint(event_snapshot, budget_snapshot)
        with self._contract_lock(contract_id):
            replayed = self.store.replay(contract_id, event_id, fingerprint)
            if replayed is not None:
                return replayed

            try:
                result = execute_isolated(script, {
                    "event": event_snapshot,
                    "event_id": event_id,
                    "state": self.store.snapshot(contract_id),
                })
            except ValueError as exc:
                # An oversized Lua return value is a rejected state update,
                # not an opaque runtime crash. Preserve the matrix API error.
                if str(exc) == "result_too_large":
                    raise MatrixValidationError("matrix_state_update_invalid") from exc
                raise
            allocations, updates = self._validate_result(result)
            if budget_snapshot is not None:
                _validate_allocation_budget(allocations, budget_snapshot)
            source_event = dict(event_snapshot)
            if "event_id" in source_event and source_event["event_id"] != event_id:
                raise MatrixValidationError("source_event_id_mismatch")
            source_event["event_id"] = event_id
            return self.store.commit(
                contract_id,
                event_id,
                allocations,
                updates,
                source_event=source_event,
                event_fingerprint=fingerprint,
            )
