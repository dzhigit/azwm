import pytest

from azvm.chain_scan import (
    ZeroChainBlockParseError,
    parse_verbose_block,
)


BLOCK_HASH = "ab" * 32
PREVIOUS_HASH = "cd" * 32
COINBASE_TXID = "11" * 32
MINT_TXID = "22" * 32
SOURCE_TXID = "33" * 32
RECIPIENT = "t1matrixrecipient"


def verbose_block():
    return {
        "hash": BLOCK_HASH,
        "height": 12345,
        "confirmations": 7,
        "previousblockhash": PREVIOUS_HASH,
        "tx": [
            {
                "txid": COINBASE_TXID,
                "vin": [{"coinbase": "abcd"}],
                "vout": [
                    {
                        "n": 0,
                        "valueZat": 5_000_000_000,
                        "scriptPubKey": {
                            "hex": "76a914" + "44" * 20 + "88ac",
                            "addresses": ["t1miner"],
                        },
                    }
                ],
            },
            {
                "txid": MINT_TXID,
                "vin": [{"txid": SOURCE_TXID, "vout": 2}],
                "vout": [
                    {
                        "n": 0,
                        "valueZat": 150,
                        "scriptPubKey": {
                            "hex": "76a914" + "55" * 20 + "88ac",
                            "addresses": [RECIPIENT],
                        },
                    },
                    {
                        "n": 1,
                        "valueZat": 0,
                        "scriptPubKey": {"hex": "6a01ab", "addresses": []},
                    },
                ],
            },
        ],
    }


def test_parses_verbose_block_and_preserves_integer_outputs_and_scripts():
    block = parse_verbose_block(verbose_block())

    assert block.block_hash == BLOCK_HASH
    assert block.height == 12345
    assert block.confirmations == 7
    assert block.previous_block_hash == PREVIOUS_HASH
    assert len(block.transactions) == 2

    coinbase = block.transactions[0]
    assert coinbase.inputs[0].coinbase is True
    assert coinbase.inputs[0].txid is None

    mint = block.transactions[1]
    assert mint.txid == MINT_TXID
    assert mint.inputs == (type(mint.inputs[0])(SOURCE_TXID, 2, False),)
    assert mint.outputs[0].amount_units == 150
    assert mint.outputs[0].address == RECIPIENT
    assert mint.outputs[1].amount_units == 0
    assert mint.outputs[1].is_op_return is True
    assert mint.outputs[1].script_hex == "6a01ab"


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (lambda block: block.update(hash="not-a-hash"), "zerochain_block_hash_invalid"),
        (lambda block: block.update(height=True), "zerochain_block_height_invalid"),
        (lambda block: block.update(confirmations=0), "zerochain_block_confirmations_invalid"),
        (lambda block: block.update(confirmations=-1), "zerochain_block_confirmations_invalid"),
        (lambda block: block.update(tx=[]), "zerochain_block_transactions_invalid"),
    ],
)
def test_rejects_invalid_block_envelope(mutate, error):
    payload = verbose_block()
    mutate(payload)
    with pytest.raises(ZeroChainBlockParseError, match=error):
        parse_verbose_block(payload)


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (
            lambda tx: tx["vout"][0].update(valueZat=1.5),
            "zerochain_output_amount_invalid",
        ),
        (
            lambda tx: tx["vout"][0].update(valueZat=True),
            "zerochain_output_amount_invalid",
        ),
        (
            lambda tx: tx["vout"][0]["scriptPubKey"].update(hex="0xz1"),
            "zerochain_output_script_hex_invalid",
        ),
        (
            lambda tx: tx["vout"][0].update(n=False),
            "zerochain_output_index_invalid",
        ),
        (
            lambda tx: tx["vin"][0].update(vout=-1),
            "zerochain_prevout_index_invalid",
        ),
    ],
)
def test_rejects_malformed_transaction_fields(mutate, error):
    payload = verbose_block()
    mutate(payload["tx"][1])
    with pytest.raises(ZeroChainBlockParseError, match=error):
        parse_verbose_block(payload)


def test_rejects_duplicate_txids_and_output_indexes():
    payload = verbose_block()
    payload["tx"].append(payload["tx"][1])
    with pytest.raises(ZeroChainBlockParseError, match="zerochain_duplicate_txid"):
        parse_verbose_block(payload)

    payload = verbose_block()
    payload["tx"][1]["vout"].append(dict(payload["tx"][1]["vout"][0]))
    with pytest.raises(ZeroChainBlockParseError, match="zerochain_duplicate_output_index"):
        parse_verbose_block(payload)


def test_rejects_malformed_non_coinbase_input_outpoint():
    payload = verbose_block()
    payload["tx"][1]["vin"][0]["txid"] = "invalid"
    with pytest.raises(ZeroChainBlockParseError, match="zerochain_prev_txid_invalid"):
        parse_verbose_block(payload)



def _op_return_script(payload: bytes) -> str:
    if len(payload) <= 75:
        push = bytes([len(payload)])
    elif len(payload) <= 255:
        push = b"\\x4c" + bytes([len(payload)])
    else:
        raise ValueError("test pushdata exceeds PUSHDATA1 range")
    return "6a" + push.hex() + payload.hex()


def test_parses_register_marker_with_binary_policy_hash_within_op_return_limit():
    policy_hash = bytes(range(0x20, 0x40))
    payload = (
        b"ALTYN:CONTRACT:REGISTER:MATRIX_139:1:1:"
        + policy_hash
    )
    assert len(payload) <= 80

    output = type(parse_verbose_block(verbose_block()).transactions[1].outputs[1])(
        output_index=1,
        amount_units=0,
        script_hex=_op_return_script(payload),
        address=None,
    )

    assert output.has_contract_marker is True
    assert output.contract_operation == "REGISTER"
    assert output.contract_metadata == {
        "operation": "REGISTER",
        "contract_id": "MATRIX_139",
        "protocol_version": 1,
        "sequence": 1,
        "policy_hash": policy_hash.hex(),
    }


@pytest.mark.parametrize(
    "payload",
    [
        b"ALTYN:CONTRACT:REGISTER:MATRIX_139:1:1",
        b"ALTYN:CONTRACT:REGISTER:MATRIX_139:1:1:" + b"\x11" * 31,
        b"ALTYN:CONTRACT:REGISTER:MATRIX_139:1:1:" + b"\\x11" * 33,
        b"ALTYN:CONTRACT:EVENT:MATRIX_139:1:1:" + b"\\x11" * 32,
        b"ALTYN:CONTRACT:REGISTER:A:1:1:" + b"\\x11" * 32 + b":extra",
    ],
)
def test_rejects_invalid_register_policy_commitment(payload):
    output = type(parse_verbose_block(verbose_block()).transactions[1].outputs[1])(
        output_index=1,
        amount_units=0,
        script_hex=_op_return_script(payload),
        address=None,
    )
    assert output.contract_metadata is None
