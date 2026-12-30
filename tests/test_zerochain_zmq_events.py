import pytest

from integrations.zerochain.zmq_events import (
    ZeroChainZMQError,
    ZeroChainZMQHashBlockSource,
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



def test_zmq_hashblock_source_receives_from_real_inproc_socket():
    import zmq

    context = zmq.Context()
    publisher = context.socket(zmq.XPUB)
    publisher.setsockopt(zmq.XPUB_VERBOSE, 1)
    publisher.setsockopt(zmq.RCVTIMEO, 2_000)
    endpoint = "inproc://azvm-zerochain-hashblock-test"
    publisher.bind(endpoint)
    source = ZeroChainZMQHashBlockSource(endpoint, context=context)
    try:
        subscription = publisher.recv()
        assert subscription == b"\x01hashblock"
        digest = bytes(range(32))
        publisher.send_multipart([
            b"hashblock",
            digest,
            (0x10203040).to_bytes(4, "little"),
        ])

        notification = source.receive()

        assert notification.block_hash == digest.hex()
        assert notification.publisher_sequence == 0x10203040
    finally:
        source.close()
        publisher.close(linger=0)
        context.term()
