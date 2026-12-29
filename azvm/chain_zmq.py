"""Event-driven ZeroChain block-tip notifications over the node's ZeroMQ PUB socket.

Notifications are hints only. Callers must fetch and verify each block through
ZeroChain RPC, detect sequence gaps, and reconcile from a trusted checkpoint.
"""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import struct
from urllib.parse import urlsplit


class ZeroMQNotificationError(RuntimeError):
    """Malformed or unsafe ZeroMQ notification."""


class ZeroMQNotificationGap(ZeroMQNotificationError):
    """A per-publisher sequence number was missed; chain catch-up is required."""


@dataclass(frozen=True)
class HashBlockNotification:
    block_hash: str
    sequence: int


def validate_zmq_endpoint(endpoint: str) -> str:
    """Allow local IPC or loopback TCP only; Zero's PUB socket has no auth."""
    if not isinstance(endpoint, str) or not endpoint:
        raise ValueError("zerochain_zmq_endpoint_invalid")
    parsed = urlsplit(endpoint)
    if parsed.scheme == "ipc":
        if parsed.netloc or not parsed.path.startswith("/") or parsed.query or parsed.fragment:
            raise ValueError("zerochain_zmq_endpoint_invalid")
        return endpoint
    if parsed.scheme != "tcp" or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("zerochain_zmq_endpoint_unsafe")
    try:
        address = ipaddress.ip_address(parsed.hostname or "")
        port = parsed.port
    except ValueError as exc:
        raise ValueError("zerochain_zmq_endpoint_invalid") from exc
    if not address.is_loopback or port is None or not 1 <= port <= 65535:
        raise ValueError("zerochain_zmq_endpoint_unsafe")
    return endpoint


class HashBlockNotificationDecoder:
    """Decode Zero's [topic, block-hash, little-endian sequence] multipart frame."""

    def __init__(self):
        self._last_sequence: int | None = None

    def decode(self, frames: list[bytes] | tuple[bytes, ...]) -> HashBlockNotification:
        if not isinstance(frames, (list, tuple)) or len(frames) != 3:
            raise ZeroMQNotificationError("zerochain_zmq_message_invalid")
        topic, body, sequence_frame = frames
        if topic != b"hashblock":
            raise ZeroMQNotificationError("zerochain_zmq_topic_invalid")
        if not isinstance(body, bytes) or len(body) != 32:
            raise ZeroMQNotificationError("zerochain_zmq_block_hash_invalid")
        if not isinstance(sequence_frame, bytes) or len(sequence_frame) != 4:
            raise ZeroMQNotificationError("zerochain_zmq_sequence_invalid")

        sequence = struct.unpack("<I", sequence_frame)[0]
        if self._last_sequence is not None:
            expected = (self._last_sequence + 1) & 0xFFFFFFFF
            if sequence != expected:
                raise ZeroMQNotificationGap("zerochain_zmq_sequence_gap")

        self._last_sequence = sequence
        return HashBlockNotification(body.hex(), sequence)

    def reset(self) -> None:
        """Reset after the caller has reconciled from a trusted chain checkpoint."""
        self._last_sequence = None


class ZeroMQHashBlockSubscriber:
    """Blocking event-driven subscriber; idle receive waits without polling."""

    def __init__(self, endpoint: str, *, receive_hwm: int = 1_000):
        self.endpoint = validate_zmq_endpoint(endpoint)
        if type(receive_hwm) is not int or receive_hwm < 1:
            raise ValueError("zerochain_zmq_receive_hwm_invalid")
        try:
            import zmq
        except ImportError as exc:
            raise RuntimeError("zerochain_pyzmq_not_installed") from exc

        self._decoder = HashBlockNotificationDecoder()
        self._socket = zmq.Context.instance().socket(zmq.SUB)
        self._socket.setsockopt(zmq.LINGER, 0)
        self._socket.setsockopt(zmq.RCVHWM, receive_hwm)
        self._socket.setsockopt(zmq.SUBSCRIBE, b"hashblock")
        try:
            self._socket.connect(self.endpoint)
        except Exception:
            self._socket.close(linger=0)
            raise

    def receive(self) -> HashBlockNotification:
        """Block until a hashblock notification arrives, then validate it."""
        return self._decoder.decode(self._socket.recv_multipart())

    def reset_sequence_after_reconciliation(self) -> None:
        self._decoder.reset()

    def close(self) -> None:
        self._socket.close(linger=0)
