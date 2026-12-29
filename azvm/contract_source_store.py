"""Immutable content-addressed storage for Lua contract source files."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .durable_fs import ensure_directory_durable, fsync_directory

MAX_SOURCE_BYTES = 64 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ContractSourceError(ValueError):
    """Raised when source content is missing, invalid, or does not match its hash."""


class ContractSourceStore:
    """Stores exact UTF-8 source bytes under their SHA-256 digest.

    Files are immutable: an existing digest path is never overwritten.
    The store is intended for a single AZVM writer process.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)
        ensure_directory_durable(self.root)

    @staticmethod
    def _encode(source: str) -> bytes:
        if not isinstance(source, str) or not source:
            raise ContractSourceError("contract_source_invalid")
        try:
            encoded = source.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ContractSourceError("contract_source_encoding_invalid") from exc
        if len(encoded) > MAX_SOURCE_BYTES:
            raise ContractSourceError("contract_source_too_large")
        return encoded

    @classmethod
    def digest(cls, source: str) -> str:
        return hashlib.sha256(cls._encode(source)).hexdigest()

    def put(self, source: str) -> dict[str, str]:
        encoded = self._encode(source)
        digest = hashlib.sha256(encoded).hexdigest()
        path = self.root / f"{digest}.lua"
        import tempfile

        fd, temporary_name = tempfile.mkstemp(prefix=".source-", dir=self.root)
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                written = stream.write(encoded)
                if written != len(encoded):
                    raise OSError("contract_source_short_write")
                stream.flush()
                os.fsync(stream.fileno())

            try:
                # Hard-link publication is atomic and never overwrites an
                # existing content-addressed source.
                os.link(temporary_path, path)
                status = "stored"
            except FileExistsError:
                existing = path.read_bytes()
                if hashlib.sha256(existing).hexdigest() != digest or existing != encoded:
                    raise RuntimeError("contract_source_store_corrupt")
                status = "duplicate"

            fsync_directory(self.root)
        finally:
            temporary_path.unlink(missing_ok=True)

        return {"source_sha": digest, "status": status}

    def contains(self, source_sha: str) -> bool:
        if not isinstance(source_sha, str) or not _SHA256_RE.fullmatch(source_sha):
            return False
        return (self.root / f"{source_sha}.lua").is_file()

    def get(self, source_sha: str) -> str:
        if not isinstance(source_sha, str) or not _SHA256_RE.fullmatch(source_sha):
            raise ContractSourceError("source_sha_invalid")
        path = self.root / f"{source_sha}.lua"
        try:
            encoded = path.read_bytes()
        except FileNotFoundError as exc:
            raise ContractSourceError("contract_source_not_found") from exc
        if len(encoded) > MAX_SOURCE_BYTES:
            raise ContractSourceError("contract_source_too_large")
        if hashlib.sha256(encoded).hexdigest() != source_sha:
            raise ContractSourceError("contract_source_hash_mismatch")
        try:
            return encoded.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ContractSourceError("contract_source_encoding_invalid") from exc
