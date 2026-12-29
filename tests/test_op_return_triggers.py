import pytest

from azvm.chain_scan import ScannedOutput


def output(script_hex):
    return ScannedOutput(0, 0, script_hex, None)


def test_op_return_direct_push_decodes_payload_and_contract_trigger():
    item = output("6a" + "13" + b"ALTYN:CONTRACT:MINT".hex())
    assert item.is_op_return
    assert item.op_return_payload == b"ALTYN:CONTRACT:MINT"
    assert item.op_return_script_valid
    assert item.has_contract_marker
    assert item.contract_operation == "MINT"
    assert item.trigger_flags == frozenset({
        "op_return", "op_return_valid", "altyn_contract_marker",
        "contract_operation:MINT",
    })


@pytest.mark.parametrize(
    ("script_hex", "expected"),
    [
        ("6a00", b""),
        ("6a4c13" + b"ALTYN:CONTRACT:MINT".hex(), b"ALTYN:CONTRACT:MINT"),
        ("6a4d1300" + b"ALTYN:CONTRACT:MINT".hex(), b"ALTYN:CONTRACT:MINT"),
        ("6a4e13000000" + b"ALTYN:CONTRACT:MINT".hex(), b"ALTYN:CONTRACT:MINT"),
    ],
)
def test_op_return_pushdata_variants(script_hex, expected):
    item = output(script_hex)
    assert item.op_return_script_valid
    assert item.op_return_payload == expected


def test_non_contract_op_return_is_valid_but_not_a_contract_trigger():
    item = output("6a03616263")
    assert item.trigger_flags == frozenset({"op_return", "op_return_valid"})
    assert item.contract_operation is None


@pytest.mark.parametrize("script_hex", ["6a4c", "6a4d01", "6a4e010000", "6a01ff51"])
def test_malformed_or_non_push_op_return_is_flagged_not_executed(script_hex):
    item = output(script_hex)
    assert item.is_op_return
    assert not item.op_return_script_valid
    assert item.op_return_payload is None
    assert item.trigger_flags == frozenset({"op_return", "op_return_malformed"})


def test_contract_marker_with_invalid_operation_has_marker_but_no_operation_flag():
    item = output("6a" + bytes([len(b"ALTYN:CONTRACT:") + 1]).hex()
                  + b"ALTYN:CONTRACT:!".hex())
    assert item.has_contract_marker
    assert item.contract_operation is None
    assert "altyn_contract_marker" in item.trigger_flags
    assert not any(flag.startswith("contract_operation:") for flag in item.trigger_flags)


def test_non_op_return_has_no_trigger_flags():
    item = output("76a914" + "00" * 20 + "88ac")
    assert not item.is_op_return
    assert item.trigger_flags == frozenset()



def test_op_return_opcode_without_push_is_valid_empty_payload():
    item = output("6a")
    assert item.op_return_script_valid
    assert item.op_return_payload == b""
    assert item.trigger_flags == frozenset({"op_return", "op_return_valid"})
