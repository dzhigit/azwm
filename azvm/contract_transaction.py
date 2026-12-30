"""Extract one contract's own transaction marker from a parsed ZeroChain tx.

This is a read-only parser, not a chain verifier or authorization decision.
Canonical inclusion and sender/output policy must be verified by the caller.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .chain_scan import ScannedOutput, ScannedTransaction


_MARKER_PREFIX = b"ALTYN:CONTRACT:"
_CONTRACT_ID_TOKEN = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")


class ContractTransactionParseError(ValueError):
    """Raised when a transaction claims this contract ambiguously or invalidly."""


@dataclass(frozen=True)
class ContractTransaction:
    """A parsed contract transaction; no state or history is persisted."""

    txid: str
    contract_id: str
    operation: str
    protocol_version: int
    sequence: int
    marker_output_index: int
    outputs: tuple[ScannedOutput, ...]


def _claims_contract(output: ScannedOutput, contract_id: str) -> bool:
    payload = output.op_return_payload
    if payload is None or not payload.startswith(_MARKER_PREFIX):
        return False
    # Read only the contract-id position. The rest may be malformed; if this
    # transaction claims our ID, malformed metadata must fail closed.
    fields = payload[len(_MARKER_PREFIX):].split(b":", 2)
    return len(fields) >= 2 and fields[1] == contract_id.encode("ascii")


def extract_contract_transaction(
    transaction: ScannedTransaction,
    *,
    contract_id: str,
) -> ContractTransaction | None:
    """Return this contract's marker transaction, or None for other txs.

    The function accepts every operation (DEPLOY, REGISTER, EVENT, PAYOUT,
    etc.). It deliberately does not infer business meaning from the operation
    name or marker. A marker only identifies a candidate for later verification.
    """
    if not isinstance(contract_id, str) or not _CONTRACT_ID_TOKEN.fullmatch(contract_id):
        raise ValueError("contract_transaction_contract_id_invalid")
    if not isinstance(transaction, ScannedTransaction):
        raise ValueError("contract_transaction_input_invalid")

    matching = [
        output for output in transaction.outputs
        if _claims_contract(output, contract_id)
    ]
    if not matching:
        return None
    if len(matching) != 1:
        raise ContractTransactionParseError(
            "contract_transaction_marker_ambiguous"
        )

    marker = matching[0]
    metadata = marker.contract_metadata
    if metadata is None or metadata.get("contract_id") != contract_id:
        raise ContractTransactionParseError(
            "contract_transaction_metadata_invalid"
        )
    if sum(1 for output in transaction.outputs
           if output.output_index == marker.output_index) != 1:
        raise ContractTransactionParseError(
            "contract_transaction_marker_output_index_ambiguous"
        )

    return ContractTransaction(
        txid=transaction.txid,
        contract_id=contract_id,
        operation=str(metadata["operation"]),
        protocol_version=int(metadata["protocol_version"]),
        sequence=int(metadata["sequence"]),
        marker_output_index=marker.output_index,
        outputs=transaction.outputs,
    )
