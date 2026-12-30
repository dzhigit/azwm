"""Immutable, versioned signer policies for AZVM contracts.

This is a local registration primitive, not blockchain proof of policy
activation. A policy is immutable for a contract_id; changing authority
requires a new contract identity until an on-chain policy activation format
is specified and verified.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Iterable

from .durable_fs import ensure_directory_durable, fsync_directory

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_SIGNERS = 64
_POLICY_SCHEMA = 1
_POLICY_MODE = "ALL_INPUTS_P2PKH_ALLOWLIST"


class ContractSignerPolicyError(ValueError):
    """Raised when a signer policy is invalid or conflicts with registration."""


def _identifier(value: Any, code: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ContractSignerPolicyError(code)
    return value


def _signers(values: Iterable[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ContractSignerPolicyError("contract_signer_policy_addresses_invalid")
    try:
        items = tuple(values)
    except TypeError as exc:
        raise ContractSignerPolicyError(
            "contract_signer_policy_addresses_invalid"
        ) from exc
    if (
        not items
        or len(items) > _MAX_SIGNERS
        or any(
            not isinstance(item, str)
            or not item
            or item != item.strip()
            or len(item) > 128
            for item in items
        )
        or len(set(items)) != len(items)
    ):
        raise ContractSignerPolicyError("contract_signer_policy_addresses_invalid")
    return tuple(sorted(items))


def _canonical_payload(
    contract_id: str, chain: str, network: str, signers: tuple[str, ...]
) -> dict[str, Any]:
    return {
        "schema_version": _POLICY_SCHEMA,
        "contract_id": contract_id,
        "chain": chain,
        "network": network,
        "policy_version": 1,
        "mode": _POLICY_MODE,
        "authorized_signer_addresses": list(signers),
    }


def _digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def contract_signer_policy_hash(policy: dict[str, Any]) -> str:
    """Recompute the canonical digest of a resolved signer policy document."""
    if not isinstance(policy, dict):
        raise ContractSignerPolicyError("contract_signer_policy_record_invalid")
    contract_id = _identifier(
        policy.get("contract_id"), "contract_signer_policy_contract_id_invalid"
    )
    chain = _identifier(policy.get("chain"), "contract_signer_policy_chain_invalid")
    network = _identifier(
        policy.get("network"), "contract_signer_policy_network_invalid"
    )
    if type(policy.get("policy_version")) is not int or policy.get("policy_version") != 1:
        raise ContractSignerPolicyError("contract_signer_policy_version_invalid")
    if policy.get("mode") != _POLICY_MODE:
        raise ContractSignerPolicyError("contract_signer_policy_version_invalid")
    signers = _signers(policy.get("authorized_signer_addresses", ()))
    return _digest(_canonical_payload(contract_id, chain, network, signers))


class ContractSignerPolicyRegistry:
    """Append-only registry with one immutable signer policy per contract ID.

    Policy changes are deliberately not supported in-place. Until policy
    activation is represented and verified on ZeroChain, rotating a signer
    requires deploying/registering a new contract identity.
    """

    def __init__(self, journal_path: str | Path):
        self.journal_path = Path(journal_path)
        ensure_directory_durable(self.journal_path.parent)
        self._lock = threading.RLock()
        self._poisoned = False
        self._policies: dict[str, dict[str, Any]] = {}
        self._recover()

    @staticmethod
    def _validate(record: Any) -> dict[str, Any]:
        if not isinstance(record, dict):
            raise ContractSignerPolicyError("contract_signer_policy_record_invalid")
        contract_id = _identifier(
            record.get("contract_id"), "contract_signer_policy_contract_id_invalid"
        )
        chain = _identifier(record.get("chain"), "contract_signer_policy_chain_invalid")
        network = _identifier(
            record.get("network"), "contract_signer_policy_network_invalid"
        )
        if type(record.get("schema_version")) is not int or record.get("schema_version") != _POLICY_SCHEMA:
            raise ContractSignerPolicyError("contract_signer_policy_schema_unsupported")
        if type(record.get("policy_version")) is not int or record.get("policy_version") != 1 or record.get("mode") != _POLICY_MODE:
            raise ContractSignerPolicyError("contract_signer_policy_version_invalid")
        signers = _signers(record.get("authorized_signer_addresses", ()))
        payload = _canonical_payload(contract_id, chain, network, signers)
        policy_hash = record.get("policy_hash")
        if not isinstance(policy_hash, str) or policy_hash != _digest(payload):
            raise ContractSignerPolicyError("contract_signer_policy_hash_invalid")
        created_at = record.get("created_at")
        if type(created_at) is not int or created_at <= 0:
            raise ContractSignerPolicyError("contract_signer_policy_record_invalid")
        return {**payload, "policy_hash": policy_hash, "created_at": created_at}

    def _ensure_healthy(self) -> None:
        if self._poisoned:
            raise RuntimeError("contract_signer_policy_uncertain_restart_required")

    def _append(self, record: dict[str, Any]) -> None:
        encoded = (json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n").encode()
        was_missing = not self.journal_path.exists()
        fd = os.open(self.journal_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            with os.fdopen(fd, "ab", closefd=False) as stream:
                if stream.write(encoded) != len(encoded):
                    raise OSError("contract_signer_policy_short_write")
                stream.flush()
                os.fsync(stream.fileno())
            if was_missing:
                fsync_directory(self.journal_path.parent)
        except Exception:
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
                    raise RuntimeError(f"contract_signer_policy_truncated:{line_number}")
                try:
                    record = self._validate(json.loads(raw))
                    contract_id = record["contract_id"]
                    if contract_id in self._policies:
                        raise ContractSignerPolicyError("contract_signer_policy_duplicate")
                    self._policies[contract_id] = record
                except (ValueError, TypeError, ContractSignerPolicyError) as exc:
                    raise RuntimeError(
                        f"contract_signer_policy_invalid:{line_number}"
                    ) from exc

    def register(
        self, *, contract_id: str, chain: str, network: str,
        authorized_signer_addresses: Iterable[str],
    ) -> dict[str, Any]:
        contract_id = _identifier(
            contract_id, "contract_signer_policy_contract_id_invalid"
        )
        chain = _identifier(chain, "contract_signer_policy_chain_invalid")
        network = _identifier(network, "contract_signer_policy_network_invalid")
        signers = _signers(authorized_signer_addresses)
        payload = _canonical_payload(contract_id, chain, network, signers)
        policy_hash = _digest(payload)
        with self._lock:
            self._ensure_healthy()
            existing = self._policies.get(contract_id)
            if existing is not None:
                if existing["policy_hash"] == policy_hash:
                    return {"status": "duplicate", "policy": dict(existing)}
                raise ContractSignerPolicyError("contract_signer_policy_immutable")
            import time
            record = {**payload, "policy_hash": policy_hash, "created_at": int(time.time())}
            self._append(record)
            self._policies[contract_id] = record
            return {"status": "registered", "policy": dict(record)}

    def resolve(self, *, contract_id: str, chain: str, network: str) -> dict[str, Any] | None:
        contract_id = _identifier(
            contract_id, "contract_signer_policy_contract_id_invalid"
        )
        chain = _identifier(chain, "contract_signer_policy_chain_invalid")
        network = _identifier(network, "contract_signer_policy_network_invalid")
        with self._lock:
            self._ensure_healthy()
            record = self._policies.get(contract_id)
            if record is None:
                return None
            if record["chain"] != chain or record["network"] != network:
                raise ContractSignerPolicyError("contract_signer_policy_network_mismatch")
            return dict(record)
