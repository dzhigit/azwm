"""Build a ZeroChain transaction request from a Lua contract result."""
from __future__ import annotations

import re
from typing import Any


_CONTRACT_ID = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")
_OPERATION = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")


class ContractOutputError(ValueError):
    pass


def _push_data(payload: bytes) -> str:
    size = len(payload)
    if size <= 75:
        prefix = bytes((size,))
    elif size <= 255:
        prefix = b"\x4c" + bytes((size,))
    elif size <= 65535:
        prefix = b"\x4d" + size.to_bytes(2, "little")
    else:
        raise ContractOutputError("contract_metadata_too_large")
    return (b"\x6a" + prefix + payload).hex()


def build_transaction_request(
    *,
    contract_id: str,
    version: str,
    sequence: int,
    source_address: str,
    result: Any,
    operation: str = "PAYOUT",
) -> dict[str, Any]:
    """Return outputs for the ZeroChain adapter; signing/broadcasting are external."""
    if not isinstance(contract_id, str) or not _CONTRACT_ID.fullmatch(contract_id):
        raise ContractOutputError("contract_output_contract_id_invalid")
    if not isinstance(version, str) or not version.isdigit() or int(version) < 1:
        raise ContractOutputError("contract_output_version_invalid")
    if type(sequence) is not int or sequence < 1:
        raise ContractOutputError("contract_output_sequence_invalid")
    if not isinstance(source_address, str) or not source_address:
        raise ContractOutputError("contract_output_source_address_invalid")
    if not isinstance(operation, str) or not _OPERATION.fullmatch(operation):
        raise ContractOutputError("contract_output_operation_invalid")
    if not isinstance(result, dict):
        raise ContractOutputError("contract_output_result_invalid")
    if result.get("accepted") is False or result.get("valid") is False:
        return {"accepted": False, "result": result}
    raw_outputs = result.get("outputs")
    if not isinstance(raw_outputs, list):
        raise ContractOutputError("contract_output_outputs_required")

    outputs = []
    for item in raw_outputs:
        if not isinstance(item, dict):
            raise ContractOutputError("contract_output_item_invalid")
        address = item.get("address")
        amount = item.get("amount_units")
        if not isinstance(address, str) or not address:
            raise ContractOutputError("contract_output_address_invalid")
        if type(amount) is not int or amount <= 0:
            raise ContractOutputError("contract_output_amount_invalid")
        outputs.append({"address": address, "amount_units": amount})

    metadata = (
        f"ALTYN:CONTRACT:{operation}:{contract_id}:{int(version)}:{sequence}"
    ).encode("ascii")
    outputs.append({
        "amount_units": 0,
        "script_hex": _push_data(metadata),
        "type": "op_return",
    })
    return {
        "accepted": True,
        "chain": "ZeroChain",
        "source_address": source_address,
        "outputs": outputs,
        "metadata": metadata.decode("ascii"),
        "transaction_state": "prepared_for_zerochain",
    }
