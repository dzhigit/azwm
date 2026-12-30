"""Strict parser for ZeroChain getblock(height, 2) responses.

This is a read-only parsing primitive for an isolated block-scan proof of
concept. It does not fetch blocks, persist an index, identify matrix events,
or authorize any transaction.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


_HEX_256 = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_BYTES = re.compile(r"^(?:[0-9a-fA-F]{2})*$")
MAX_MONEY_UNITS = (2**63) - 1


_CONTRACT_MARKER = b"ALTYN:CONTRACT:"
_OPERATION_TOKEN = re.compile(rb"^[A-Z][A-Z0-9_]{0,31}$")
_CONTRACT_ID_TOKEN = re.compile(rb"^[A-Z0-9][A-Z0-9_-]{0,31}$")
_SEQUENCE_TOKEN = re.compile(rb"^[0-9]{1,20}$")
_PROTOCOL_VERSION_TOKEN = re.compile(rb"^[0-9]{1,3}$")


def _decode_op_return(script_hex: str) -> tuple[bytes | None, bool]:
    """Decode pushed bytes after OP_RETURN; malformed scripts remain inspectable."""
    raw = bytes.fromhex(script_hex)
    if not raw or raw[0] != 0x6A:
        return None, False

    cursor = 1
    chunks: list[bytes] = []
    while cursor < len(raw):
        opcode = raw[cursor]
        cursor += 1
        if opcode == 0x00:
            size = 0
        elif 1 <= opcode <= 75:
            size = opcode
        elif opcode == 0x4C:
            if cursor >= len(raw):
                return None, False
            size = raw[cursor]
            cursor += 1
        elif opcode == 0x4D:
            if cursor + 2 > len(raw):
                return None, False
            size = int.from_bytes(raw[cursor:cursor + 2], "little")
            cursor += 2
        elif opcode == 0x4E:
            if cursor + 4 > len(raw):
                return None, False
            size = int.from_bytes(raw[cursor:cursor + 4], "little")
            cursor += 4
        else:
            return None, False

        if cursor + size > len(raw):
            return None, False
        chunks.append(raw[cursor:cursor + size])
        cursor += size

    return b"".join(chunks), True


class ZeroChainBlockParseError(ValueError):
    """Raised when a verbose ZeroChain block response is malformed."""


@dataclass(frozen=True)
class ScannedInput:
    txid: str | None
    output_index: int | None
    coinbase: bool


@dataclass(frozen=True)
class ScannedOutput:
    output_index: int
    amount_units: int
    script_hex: str
    address: str | None

    @property
    def is_op_return(self) -> bool:
        return self.script_hex.startswith("6a")

    @property
    def op_return_payload(self) -> bytes | None:
        payload, valid = _decode_op_return(self.script_hex)
        return payload if valid else None

    @property
    def op_return_script_valid(self) -> bool:
        _, valid = _decode_op_return(self.script_hex)
        return valid

    @property
    def has_contract_marker(self) -> bool:
        payload = self.op_return_payload
        return payload is not None and payload.startswith(_CONTRACT_MARKER)

    @property
    def contract_operation(self) -> str | None:
        payload = self.op_return_payload
        if payload is None or not payload.startswith(_CONTRACT_MARKER):
            return None
        token = payload[len(_CONTRACT_MARKER):].split(b":", 1)[0]
        if not _OPERATION_TOKEN.fullmatch(token):
            return None
        return token.decode("ascii")

    @property
    def contract_metadata(self) -> dict[str, str | int] | None:
        """Parse the compact, versioned contract event envelope.

        Base wire form: ALTYN:CONTRACT:<OP>:<CONTRACT_ID>:<VERSION>:<SEQUENCE>.
        REGISTER additionally appends a colon and exactly 32 raw bytes holding
        the SHA-256 signer-policy commitment. Other operations cannot append it.
        Older marker-only payloads remain recognizable but have no metadata.
        """
        payload = self.op_return_payload
        if payload is None or not payload.startswith(_CONTRACT_MARKER):
            return None
        fields = payload[len(_CONTRACT_MARKER):].split(b":", 3)
        if len(fields) != 4:
            return None
        operation, contract_id, version, sequence_and_extension = fields
        if not _OPERATION_TOKEN.fullmatch(operation):
            return None
        if not _CONTRACT_ID_TOKEN.fullmatch(contract_id):
            return None
        if not _PROTOCOL_VERSION_TOKEN.fullmatch(version) or int(version) < 1:
            return None

        policy_hash_bytes = None
        if operation == b"REGISTER":
            if b":" not in sequence_and_extension:
                return None
            sequence, policy_hash_bytes = sequence_and_extension.split(b":", 1)
            if len(policy_hash_bytes) != 32:
                return None
        else:
            if b":" in sequence_and_extension:
                return None
            sequence = sequence_and_extension
        if not _SEQUENCE_TOKEN.fullmatch(sequence):
            return None

        metadata: dict[str, str | int] = {
            "operation": operation.decode("ascii"),
            "contract_id": contract_id.decode("ascii"),
            "protocol_version": int(version),
            "sequence": int(sequence),
        }
        # Split only the ASCII header: the raw digest may itself contain 0x3a.
        if policy_hash_bytes is not None:
            metadata["policy_hash"] = policy_hash_bytes.hex()
        return metadata

    @property
    def trigger_flags(self) -> frozenset[str]:
        """Cheap recognition flags only; never an authorization decision."""
        flags: set[str] = set()
        if not self.is_op_return:
            return frozenset()
        flags.add("op_return")
        if not self.op_return_script_valid:
            flags.add("op_return_malformed")
            return frozenset(flags)
        flags.add("op_return_valid")
        if self.has_contract_marker:
            flags.add("altyn_contract_marker")
            operation = self.contract_operation
            if operation is not None:
                flags.add("contract_operation:" + operation)
            metadata = self.contract_metadata
            if metadata is not None:
                flags.add("contract_metadata_valid")
                flags.add("contract_id:" + str(metadata["contract_id"]))
                flags.add("contract_protocol_version:" + str(metadata["protocol_version"]))
                flags.add("contract_sequence")
            elif len(self.op_return_payload[len(_CONTRACT_MARKER):].split(b":")) > 1:
                flags.add("contract_metadata_absent_or_invalid")
        return frozenset(flags)


@dataclass(frozen=True)
class ScannedTransaction:
    txid: str
    inputs: tuple[ScannedInput, ...]
    outputs: tuple[ScannedOutput, ...]


@dataclass(frozen=True)
class ScannedBlock:
    block_hash: str
    height: int
    confirmations: int
    previous_block_hash: str | None
    transactions: tuple[ScannedTransaction, ...]


def _mapping(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ZeroChainBlockParseError(code)
    return value


def _integer(value: Any, code: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ZeroChainBlockParseError(code)
    return value


def _hash(value: Any, code: str) -> str:
    if not isinstance(value, str) or not _HEX_256.fullmatch(value):
        raise ZeroChainBlockParseError(code)
    return value.lower()


def parse_verbose_block(payload: Any) -> ScannedBlock:
    """Parse a canonical verbose block response (getblock <height> 2).

    The caller remains responsible for obtaining the block from a trusted
    node and comparing the returned hash/height with its canonical chain tip.
    """
    block = _mapping(payload, "zerochain_block_invalid")
    block_hash = _hash(block.get("hash"), "zerochain_block_hash_invalid")
    height = _integer(block.get("height"), "zerochain_block_height_invalid")
    confirmations = _integer(
        block.get("confirmations"),
        "zerochain_block_confirmations_invalid",
        minimum=1,
    )

    previous = block.get("previousblockhash")
    previous_hash = (
        _hash(previous, "zerochain_previous_block_hash_invalid")
        if previous is not None
        else None
    )

    raw_transactions = block.get("tx")
    if not isinstance(raw_transactions, list) or not raw_transactions:
        raise ZeroChainBlockParseError("zerochain_block_transactions_invalid")

    transactions: list[ScannedTransaction] = []
    seen_txids: set[str] = set()
    for raw_tx in raw_transactions:
        tx = _mapping(raw_tx, "zerochain_transaction_invalid")
        txid = _hash(tx.get("txid"), "zerochain_txid_invalid")
        if txid in seen_txids:
            raise ZeroChainBlockParseError("zerochain_duplicate_txid")
        seen_txids.add(txid)

        raw_inputs = tx.get("vin")
        raw_outputs = tx.get("vout")
        if not isinstance(raw_inputs, list) or not isinstance(raw_outputs, list):
            raise ZeroChainBlockParseError("zerochain_transaction_io_invalid")

        inputs: list[ScannedInput] = []
        for raw_input in raw_inputs:
            item = _mapping(raw_input, "zerochain_input_invalid")
            if "coinbase" in item:
                if not isinstance(item["coinbase"], str):
                    raise ZeroChainBlockParseError("zerochain_coinbase_input_invalid")
                inputs.append(ScannedInput(None, None, True))
                continue

            prev_txid = _hash(item.get("txid"), "zerochain_prev_txid_invalid")
            prev_index = _integer(
                item.get("vout"), "zerochain_prevout_index_invalid"
            )
            inputs.append(ScannedInput(prev_txid, prev_index, False))

        outputs: list[ScannedOutput] = []
        seen_indexes: set[int] = set()
        for raw_output in raw_outputs:
            output = _mapping(raw_output, "zerochain_output_invalid")
            output_index = _integer(
                output.get("n"), "zerochain_output_index_invalid"
            )
            if output_index in seen_indexes:
                raise ZeroChainBlockParseError("zerochain_duplicate_output_index")
            seen_indexes.add(output_index)

            amount_units = _integer(
                output.get("valueZat"), "zerochain_output_amount_invalid"
            )
            if amount_units > MAX_MONEY_UNITS:
                raise ZeroChainBlockParseError("zerochain_output_amount_invalid")

            script = _mapping(
                output.get("scriptPubKey"), "zerochain_output_script_invalid"
            )
            script_hex = script.get("hex")
            if not isinstance(script_hex, str) or not _HEX_BYTES.fullmatch(script_hex):
                raise ZeroChainBlockParseError("zerochain_output_script_hex_invalid")

            addresses = script.get("addresses")
            address = None
            if addresses is not None:
                if (
                    not isinstance(addresses, list)
                    or any(not isinstance(entry, str) for entry in addresses)
                ):
                    raise ZeroChainBlockParseError("zerochain_output_addresses_invalid")
                if len(addresses) == 1:
                    address = addresses[0]

            outputs.append(
                ScannedOutput(
                    output_index=output_index,
                    amount_units=amount_units,
                    script_hex=script_hex.lower(),
                    address=address,
                )
            )

        transactions.append(
            ScannedTransaction(
                txid=txid,
                inputs=tuple(inputs),
                outputs=tuple(sorted(outputs, key=lambda output: output.output_index)),
            )
        )

    return ScannedBlock(
        block_hash=block_hash,
        height=height,
        confirmations=confirmations,
        previous_block_hash=previous_hash,
        transactions=tuple(transactions),
    )
