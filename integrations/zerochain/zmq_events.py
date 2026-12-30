"""Minimal ZeroMQ hashblock subscriber for the ZeroChain host process.

The notification is only a wake-up signal. Callers must fetch the block over
JSON-RPC and verify its canonical hash/confirmation state before delivery.
The 4-byte publisher sequence is diagnostic transport metadata, never the
contract operation sequence passed to AZVM.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class ZeroChainZMQError(RuntimeError):
    """A ZeroChain ZeroMQ notification is malformed or unavailable."""


@dataclass(frozen=True)
class HashBlockNotification:
    block_hash: str
    publisher_sequence: int


def parse_hashblock_frames(frames: Any) -> HashBlockNotification:
    """Decode Zero's three-frame hashblock publication."""
    if not isinstance(frames, (list, tuple)) or len(frames) != 3:
        raise ZeroChainZMQError("zerochain_zmq_message_invalid")
    topic, digest, sequence = frames
    if topic != b"hashblock":
        raise ZeroChainZMQError("zerochain_zmq_topic_unexpected")
    if not isinstance(digest, bytes) or len(digest) != 32:
        raise ZeroChainZMQError("zerochain_zmq_block_hash_invalid")
    if not isinstance(sequence, bytes) or len(sequence) != 4:
        raise ZeroChainZMQError("zerochain_zmq_sequence_invalid")
    return HashBlockNotification(
        block_hash=digest.hex(),
        publisher_sequence=int.from_bytes(sequence, "little", signed=False),
    )


class ZeroChainZMQHashBlockSource:
    """Small SUB socket wrapper; no persistence or chain validation."""

    def __init__(self, endpoint: str, *, context: Any = None):
        if not isinstance(endpoint, str) or not endpoint.startswith(
            ("tcp://", "ipc://", "inproc://")
        ):
            raise ValueError("zerochain_zmq_endpoint_invalid")
        try:
            import zmq
        except ImportError as exc:
            raise ZeroChainZMQError("zerochain_zmq_dependency_missing") from exc

        self._zmq = zmq
        self._context = context if context is not None else zmq.Context.instance()
        self._socket = self._context.socket(zmq.SUB)
        self._socket.setsockopt(zmq.SUBSCRIBE, b"hashblock")
        self._socket.connect(endpoint)
        self._closed = False

    def receive(self) -> HashBlockNotification:
        if self._closed:
            raise ZeroChainZMQError("zerochain_zmq_source_closed")
        try:
            return parse_hashblock_frames(self._socket.recv_multipart())
        except self._zmq.ZMQError as exc:
            raise ZeroChainZMQError("zerochain_zmq_receive_failed") from exc

    def close(self) -> None:
        if not self._closed:
            self._socket.close(linger=0)
            self._closed = True

    def __enter__(self) -> "ZeroChainZMQHashBlockSource":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
