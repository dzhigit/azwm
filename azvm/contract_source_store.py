"""Immutable content-addressed storage for Lua contract source files."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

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
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def digest(source: str) -> str:
        if not isinstance(source, str) or not source:
            raise ContractSourceError("contract_source_invalid")
        encoded = source.encode("utf-8")
        if len(encoded) > MAX_SOURCE_BYTES:
            raise ContractSourceError("contract_source_too_large")
        return hashlib.sha256(encoded).hexdigest()

    def put(self, source: str) -> dict[str, str]:
        encoded = source.encode("utf-8") if isinstance(source, str) else b""
        digest = self.digest(source)
        path = self.root / f"{digest}.lua"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            existing = path.read_bytes()
            if hashlib.sha256(existing).hexdigest() != digest or existing != encoded:
                raise RuntimeError("contract_source_store_corrupt")
            return {"source_sha": digest, "status": "duplicate"}

        write_complete = False
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                write_complete = True
                os.fsync(stream.fileno())
            dir_fd = os.open(self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except Exception:
            # Preserve a complete file after an uncertain fsync result. A retry
            # verifies its content hash and safely returns "duplicate".
            if not write_complete:
                path.unlink(missing_ok=True)
            raise
        return {"source_sha": digest, "status": "stored"}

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
