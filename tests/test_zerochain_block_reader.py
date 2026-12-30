import pytest

from azvm.chain_reader import ZeroChainBlockReadError, ZeroChainBlockReader
from azvm.chain_scan import ZeroChainBlockParseError


BLOCK_HASH = "ab" * 32


def block_payload(height=12345, block_hash=BLOCK_HASH):
    return {
        "hash": block_hash,
        "height": height,
        "confirmations": 2,
        "previousblockhash": "cd" * 32,
        "tx": [
            {
                "txid": "11" * 32,
                "vin": [{"coinbase": "abcd"}],
                "vout": [
                    {
                        "n": 0,
                        "valueZat": 1,
                        "scriptPubKey": {"hex": "6a01ab", "addresses": []},
                    }
                ],
            }
        ],
    }


def test_reader_returns_canonical_hash_for_height():
    calls = []

    def rpc_call(method, params):
        calls.append((method, params))
        return BLOCK_HASH

    reader = ZeroChainBlockReader(rpc_call)
    assert reader.get_canonical_block_hash(12345) == BLOCK_HASH
    assert calls == [("getblockhash", [12345])]


@pytest.mark.parametrize("height", [-1, True, 1.5, "123"])
def test_reader_rejects_invalid_canonical_hash_height(height):
    reader = ZeroChainBlockReader(lambda method, params: BLOCK_HASH)
    with pytest.raises(ValueError, match="zerochain_requested_height_invalid"):
        reader.get_canonical_block_hash(height)


def test_reader_rejects_invalid_canonical_hash_response():
    reader = ZeroChainBlockReader(lambda method, params: "not-a-hash")
    with pytest.raises(
        ZeroChainBlockReadError,
        match="zerochain_canonical_block_hash_invalid",
    ):
        reader.get_canonical_block_hash(12345)


def test_reader_calls_getblock_with_height_and_verbosity_two():
    calls = []

    def rpc_call(method, params):
        calls.append((method, params))
        return block_payload()

    result = ZeroChainBlockReader(rpc_call).get_block(12345)

    assert calls == [("getblock", [12345, 2])]
    assert result.height == 12345
    assert result.block_hash == BLOCK_HASH


def test_reader_checks_expected_hash_case_insensitively():
    reader = ZeroChainBlockReader(lambda method, params: block_payload())
    assert reader.get_block(12345, expected_hash=BLOCK_HASH.upper()).block_hash == BLOCK_HASH


def test_reader_rejects_height_mismatch():
    reader = ZeroChainBlockReader(lambda method, params: block_payload(height=12344))
    with pytest.raises(ZeroChainBlockReadError, match="zerochain_block_height_mismatch"):
        reader.get_block(12345)


def test_reader_rejects_expected_hash_mismatch():
    reader = ZeroChainBlockReader(lambda method, params: block_payload())
    with pytest.raises(ZeroChainBlockReadError, match="zerochain_block_hash_mismatch"):
        reader.get_block(12345, expected_hash="ef" * 32)


def test_reader_rejects_malformed_expected_hash():
    reader = ZeroChainBlockReader(lambda method, params: block_payload())
    with pytest.raises(ValueError, match="zerochain_expected_hash_invalid"):
        reader.get_block(12345, expected_hash="not-a-hash")


@pytest.mark.parametrize("height", [-1, True, 1.5, "123"])
def test_reader_rejects_invalid_requested_height(height):
    reader = ZeroChainBlockReader(lambda method, params: block_payload())
    with pytest.raises(ValueError, match="zerochain_requested_height_invalid"):
        reader.get_block(height)


def test_reader_wraps_malformed_rpc_result():
    reader = ZeroChainBlockReader(lambda method, params: {"error": "not a block"})
    with pytest.raises(ZeroChainBlockReadError, match="zerochain_block_hash_invalid"):
        reader.get_block(12345)


def test_reader_requires_callable_transport():
    with pytest.raises(TypeError, match="zerochain_rpc_callable_required"):
        ZeroChainBlockReader(None)



def test_reader_reads_bounded_range_in_chain_order():
    payloads = {
        100: block_payload(height=100, block_hash="aa" * 32),
        101: {
            **block_payload(height=101, block_hash="bb" * 32),
            "previousblockhash": "aa" * 32,
        },
        102: {
            **block_payload(height=102, block_hash="cc" * 32),
            "previousblockhash": "bb" * 32,
        },
    }
    calls = []

    def rpc_call(method, params):
        calls.append((method, params))
        if method == "getblock":
            return payloads[params[0]]
        return payloads[params[0]]["hash"]

    blocks = ZeroChainBlockReader(rpc_call).get_blocks(100, 102)

    assert [block.height for block in blocks] == [100, 101, 102]
    assert [block.block_hash for block in blocks] == [
        "aa" * 32, "bb" * 32, "cc" * 32
    ]
    assert calls == [
        ("getblock", [100, 2]),
        ("getblock", [101, 2]),
        ("getblock", [102, 2]),
        ("getblockhash", [100]),
        ("getblockhash", [101]),
        ("getblockhash", [102]),
    ]


def test_reader_rejects_disconnected_block_range():
    payloads = {
        100: block_payload(height=100, block_hash="aa" * 32),
        101: {
            **block_payload(height=101, block_hash="bb" * 32),
            "previousblockhash": "ff" * 32,
        },
    }
    reader = ZeroChainBlockReader(
        lambda method, params: (
            payloads[params[0]] if method == "getblock"
            else payloads[params[0]]["hash"]
        )
    )

    with pytest.raises(
        ZeroChainBlockReadError, match="zerochain_block_range_disconnected"
    ):
        reader.get_blocks(100, 101)


def test_reader_rejects_block_below_requested_confirmation_threshold():
    payload = block_payload(height=100)
    payload["confirmations"] = 1
    reader = ZeroChainBlockReader(
        lambda method, params: payload if method == "getblock" else payload["hash"]
    )

    with pytest.raises(
        ZeroChainBlockReadError, match="zerochain_block_confirmations_insufficient"
    ):
        reader.get_blocks(100, 100, min_confirmations=2)


@pytest.mark.parametrize(
    ("start", "end", "confirmations"),
    [(-1, 1, 1), (2, 1, 1), (1.0, 2, 1), (1, 2.0, 1), (1, 2, 0), (1, 2, True)],
)
def test_reader_rejects_invalid_range_or_confirmation_policy(
    start, end, confirmations
):
    reader = ZeroChainBlockReader(lambda method, params: block_payload())
    with pytest.raises(ValueError):
        reader.get_blocks(start, end, min_confirmations=confirmations)



def test_reader_anchors_first_block_to_expected_previous_hash():
    payload = block_payload(height=100, block_hash="aa" * 32)
    payload["previousblockhash"] = "bb" * 32
    reader = ZeroChainBlockReader(
        lambda method, params: payload if method == "getblock" else payload["hash"]
    )

    blocks = reader.get_blocks(100, 100, expected_previous_hash="bb" * 32)
    assert blocks[0].height == 100

    with pytest.raises(
        ZeroChainBlockReadError, match="zerochain_block_range_disconnected"
    ):
        reader.get_blocks(100, 100, expected_previous_hash="cc" * 32)


def test_reader_rejects_batch_larger_than_configured_bound():
    reader = ZeroChainBlockReader(lambda method, params: block_payload(), max_blocks=2)
    with pytest.raises(ValueError, match="zerochain_block_batch_too_large"):
        reader.get_blocks(100, 102)


@pytest.mark.parametrize("max_blocks", [0, -1, True, 1.0])
def test_reader_rejects_invalid_batch_limit(max_blocks):
    with pytest.raises(ValueError, match="zerochain_block_batch_limit_invalid"):
        ZeroChainBlockReader(lambda method, params: block_payload(), max_blocks=max_blocks)



def test_reader_fetches_hashblock_notification_and_checks_active_chain():
    payload = block_payload(height=100, block_hash="aa" * 32)
    calls = []

    def rpc_call(method, params):
        calls.append((method, params))
        if method == "getblock":
            return payload
        if method == "getblockhash":
            return "aa" * 32
        raise AssertionError(method)

    block = ZeroChainBlockReader(rpc_call).get_block_by_hash("AA" * 32)
    assert block.height == 100
    assert calls == [
        ("getblock", ["aa" * 32, 2]),
        ("getblockhash", [100]),
    ]


def test_reader_rejects_hashblock_notification_for_orphaned_block():
    payload = block_payload(height=100, block_hash="aa" * 32)
    reader = ZeroChainBlockReader(
        lambda method, params: payload if method == "getblock" else "bb" * 32
    )
    with pytest.raises(
        ZeroChainBlockReadError, match="zerochain_block_not_canonical"
    ):
        reader.get_block_by_hash("aa" * 32)


def test_reader_rejects_hashblock_below_confirmation_threshold():
    payload = block_payload(height=100, block_hash="aa" * 32)
    payload["confirmations"] = 1
    reader = ZeroChainBlockReader(
        lambda method, params: payload if method == "getblock" else "aa" * 32
    )
    with pytest.raises(
        ZeroChainBlockReadError, match="zerochain_block_confirmations_insufficient"
    ):
        reader.get_block_by_hash("aa" * 32, min_confirmations=2)


def test_reader_rechecks_entire_range_and_rejects_reorg_during_scan():
    payloads = {
        100: block_payload(height=100, block_hash="aa" * 32),
        101: {
            **block_payload(height=101, block_hash="bb" * 32),
            "previousblockhash": "aa" * 32,
        },
    }
    canonical_checks = {100: 0, 101: 0}

    def rpc_call(method, params):
        if method == "getblock":
            return payloads[params[0]]
        height = params[0]
        canonical_checks[height] += 1
        # Height 100 changes after its first canonical check, simulating a
        # reorg that occurs while the block range is being scanned.
        if height == 100 and canonical_checks[height] > 0:
            return "ff" * 32
        return payloads[height]["hash"]

    reader = ZeroChainBlockReader(rpc_call)
    with pytest.raises(ZeroChainBlockReadError, match="zerochain_block_not_canonical"):
        reader.get_blocks(100, 101)


def test_reader_rejects_invalid_canonical_hash_during_range_validation():
    payload = block_payload(height=100, block_hash="aa" * 32)
    reader = ZeroChainBlockReader(
        lambda method, params: payload if method == "getblock" else "not-a-hash"
    )
    with pytest.raises(
        ZeroChainBlockReadError, match="zerochain_canonical_block_hash_invalid"
    ):
        reader.get_blocks(100, 100)



def test_reader_returns_latest_height_meeting_confirmation_floor():
    calls = []

    def rpc_call(method, params):
        calls.append((method, params))
        assert method == "getblockcount"
        assert params == []
        return 100

    reader = ZeroChainBlockReader(rpc_call)
    assert reader.get_confirmed_tip_height(min_confirmations=3) == 98
    assert calls == [("getblockcount", [])]


@pytest.mark.parametrize("tip_height", [-1, True, 1.5, "100"])
def test_reader_rejects_invalid_chain_tip_height(tip_height):
    reader = ZeroChainBlockReader(lambda method, params: tip_height)
    with pytest.raises(ZeroChainBlockReadError, match="chain_tip_height_invalid"):
        reader.get_confirmed_tip_height()


@pytest.mark.parametrize("confirmations", [0, True, 1.5])
def test_reader_rejects_invalid_confirmed_tip_policy(confirmations):
    reader = ZeroChainBlockReader(lambda method, params: 100)
    with pytest.raises(ValueError, match="min_confirmations_invalid"):
        reader.get_confirmed_tip_height(min_confirmations=confirmations)


def test_reader_rejects_confirmed_tip_when_chain_is_too_short():
    reader = ZeroChainBlockReader(lambda method, params: 1)
    with pytest.raises(ZeroChainBlockReadError, match="confirmed_tip_unavailable"):
        reader.get_confirmed_tip_height(min_confirmations=3)
