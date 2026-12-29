import struct

import pytest

from azvm.chain_zmq import (
    HashBlockNotificationDecoder,
    ZeroMQNotificationError,
    ZeroMQNotificationGap,
    validate_zmq_endpoint,
)


def frames(sequence, block_hash=b"\x11" * 32):
    return [b"hashblock", block_hash, struct.pack("<I", sequence)]


def test_decodes_zero_hashblock_message():
    decoder = HashBlockNotificationDecoder()
    notification = decoder.decode(frames(7))
    assert notification.block_hash == "11" * 32
    assert notification.sequence == 7


def test_detects_lost_notification_sequence():
    decoder = HashBlockNotificationDecoder()
    decoder.decode(frames(7))
    with pytest.raises(ZeroMQNotificationGap, match="zerochain_zmq_sequence_gap"):
        decoder.decode(frames(9))


def test_sequence_wraps_at_uint32_boundary():
    decoder = HashBlockNotificationDecoder()
    decoder.decode(frames(0xFFFFFFFF))
    assert decoder.decode(frames(0)).sequence == 0


def test_decoder_can_resume_after_external_chain_reconciliation():
    decoder = HashBlockNotificationDecoder()
    decoder.decode(frames(7))
    decoder.reset()
    assert decoder.decode(frames(900)).sequence == 900


@pytest.mark.parametrize(
    "message",
    [
        [],
        [b"hashblock", b"short", b"\x00" * 4],
        [b"hashtx", b"\x11" * 32, b"\x00" * 4],
        [b"hashblock", b"\x11" * 32, b"short"],
    ],
)
def test_rejects_malformed_or_unexpected_notification(message):
    with pytest.raises(ZeroMQNotificationError):
        HashBlockNotificationDecoder().decode(message)


@pytest.mark.parametrize(
    "endpoint",
    [
        "ipc:///run/zerod/hashblock.sock",
        "tcp://127.0.0.1:28332",
        "tcp://[::1]:28332",
    ],
)
def test_accepts_local_zmq_endpoints(endpoint):
    assert validate_zmq_endpoint(endpoint) == endpoint


@pytest.mark.parametrize(
    "endpoint",
    [
        "",
        "tcp://0.0.0.0:28332",
        "tcp://192.0.2.10:28332",
        "tcp://localhost:28332",
        "tcp://127.0.0.1",
        "tcp://127.0.0.1:70000",
        "https://127.0.0.1:28332",
    ],
)
def test_rejects_unsafe_or_invalid_zmq_endpoints(endpoint):
    with pytest.raises(ValueError):
        validate_zmq_endpoint(endpoint)
