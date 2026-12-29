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
