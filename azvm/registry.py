"""Persistent contract-address registry for AZVM.

The registry stores public address metadata and opaque signer references only.
It never stores private keys, seed phrases, or derivation secrets.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from .durable_fs import ensure_directory_durable, fsync_directory

MAX_FIELD_LENGTH = 256


class RegistryValidationError(ValueError):
    """Raised when an address registration is invalid or conflicts."""


def _field(value: Any, code: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > MAX_FIELD_LENGTH
    ):
        raise RegistryValidationError(code)
    return value


def _optional_reference(value: Any) -> str | None:
    if value is None:
        return None
    return _field(value, "signer_reference_invalid")


class ContractAddressRegistry:
    """Append-only mapping from (chain, network, address) to contract ID.

    Multiple deposit addresses may belong to one contract. An address can
    never be reassigned to another contract. Registry instances are
    single-process/single-writer, matching FileStateStore's current limits.
    """

    def __init__(self, journal_path: str | Path):
        self.journal_path = Path(journal_path)
        ensure_directory_durable(self.journal_path.parent)
        self._lock = threading.RLock()
        self._poisoned = False
        self._by_address: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._by_contract: dict[str, list[dict[str, Any]]] = {}
        self._recover()

    @staticmethod
    def _key(chain: str, network: str, address: str) -> tuple[str, str, str]:
        return chain, network, address

    def _validate_record(self, record: Any) -> dict[str, Any]:
        if not isinstance(record, dict):
            raise RegistryValidationError("registry_record_invalid")
        contract_id = _field(record.get("contract_id"), "contract_id_invalid")
        chain = _field(record.get("chain"), "chain_invalid")
        network = _field(record.get("network"), "network_invalid")
        address = _field(record.get("address"), "address_invalid")
        signer_ref = _optional_reference(record.get("signer_ref"))
        created_at = record.get("created_at")
        if type(created_at) is not int or created_at <= 0:
            raise RegistryValidationError("registry_record_invalid")
        return {
            "contract_id": contract_id,
            "chain": chain,
            "network": network,
            "address": address,
            "signer_ref": signer_ref,
            "created_at": created_at,
        }

    def _ensure_healthy(self) -> None:
        if self._poisoned:
            raise RuntimeError("address_registry_uncertain_restart_required")

    def _append(self, encoded: bytes) -> None:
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
                    raise OSError("address_registry_short_write")
                stream.flush()
                os.fsync(stream.fileno())
            if was_missing:
                fsync_directory(self.journal_path.parent)
        except Exception:
            # A write/fsync failure can leave the durable outcome uncertain.
            # Stop this instance from appending duplicate or conflicting records.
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
                    raise RuntimeError(f"address_registry_truncated:{line_number}")
                try:
                    record = self._validate_record(json.loads(raw))
                except (ValueError, TypeError, json.JSONDecodeError, RegistryValidationError) as exc:
                    raise RuntimeError(f"address_registry_invalid:{line_number}") from exc
                key = self._key(record["chain"], record["network"], record["address"])
                if key in self._by_address:
                    raise RuntimeError(f"address_registry_duplicate:{line_number}")
                self._by_address[key] = record
                self._by_contract.setdefault(record["contract_id"], []).append(record)

    def register(
        self,
        *,
        contract_id: str,
        chain: str,
        network: str,
        address: str,
        signer_ref: str | None = None,
    ) -> dict[str, Any]:
        contract_id = _field(contract_id, "contract_id_invalid")
        chain = _field(chain, "chain_invalid")
        network = _field(network, "network_invalid")
        address = _field(address, "address_invalid")
        signer_ref = _optional_reference(signer_ref)
        key = self._key(chain, network, address)

        with self._lock:
            self._ensure_healthy()
            existing = self._by_address.get(key)
            if existing is not None:
                if (
                    existing["contract_id"] == contract_id
                    and existing["signer_ref"] == signer_ref
                ):
                    return {"status": "duplicate", "registration": dict(existing)}
                raise RegistryValidationError("address_already_registered")

            record = {
                "contract_id": contract_id,
                "chain": chain,
                "network": network,
                "address": address,
                "signer_ref": signer_ref,
                "created_at": int(time.time()),
            }
            encoded = (
                json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n"
            ).encode("utf-8")
            self._append(encoded)

            self._by_address[key] = record
            self._by_contract.setdefault(contract_id, []).append(record)
            return {"status": "registered", "registration": dict(record)}

    def resolve(self, *, chain: str, network: str, address: str) -> dict[str, Any] | None:
        chain = _field(chain, "chain_invalid")
        network = _field(network, "network_invalid")
        address = _field(address, "address_invalid")
        with self._lock:
            self._ensure_healthy()
            record = self._by_address.get(self._key(chain, network, address))
            return dict(record) if record is not None else None

    def addresses_for(self, contract_id: str) -> list[dict[str, Any]]:
        contract_id = _field(contract_id, "contract_id_invalid")
        with self._lock:
            self._ensure_healthy()
            return [dict(record) for record in self._by_contract.get(contract_id, [])]
