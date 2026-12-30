import pytest

from integrations.zerochain.zmq_events import (
    ZeroChainZMQError,
    parse_hashblock_frames,
)


def test_parses_zero_hashblock_three_frame_message():
    digest = bytes(range(32))
    notification = parse_hashblock_frames(
        [b"hashblock", digest, (0x12345678).to_bytes(4, "little")]
    )

    assert notification.block_hash == digest.hex()
    assert notification.publisher_sequence == 0x12345678


@pytest.mark.parametrize(
    "frames",
    [
        [],
        [b"hashtx", b"0" * 32, b"\x00\x00\x00\x00"],
        [b"hashblock", b"short", b"\x00\x00\x00\x00"],
        [b"hashblock", b"0" * 32, b"\x00"],
    ],
)
def test_rejects_malformed_or_unexpected_zmq_message(frames):
    with pytest.raises(ZeroChainZMQError):
        parse_hashblock_frames(frames)
