"""Fail-closed transparent sender authorization for contract EVENT transactions.

The spent-index address is a prevout ownership candidate, not a signature
verification by AZVM. It is accepted only when it is bound to the exact
transaction inputs from the canonical block and classified as a supported
P2PKH address by a chain/network-specific resolver. All inputs must belong to
the contract's explicit signer allowlist. P2SH, shielded, unknown and mixed
inputs are rejected.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .chain_scan import ScannedTransaction
from .contract_event_router import ContractEventCandidate
from .insight_deltas_reader import (
    InsightBlockDeltas,
    InsightTransactionDelta,
)


class ContractEventSenderAuthorizationError(ValueError):
    """Raised when a transaction does not satisfy its explicit signer policy."""


@dataclass(frozen=True)
class AuthorizedContractEventSender:
    txid: str
    signer_addresses: tuple[str, ...]
    input_count: int
    policy: str = "ALL_INPUTS_P2PKH_ALLOWLIST"


class ContractEventSenderAuthorizer:
    """Authorize a transaction against an explicit transparent signer allowlist.

    address_type_resolver must be configured for the exact ZeroChain network
    and return "p2pkh" only for supported transparent P2PKH addresses. It must
    return another value (or None) for P2SH, shielded, invalid or unknown
    address forms. This avoids treating an opaque registry signer_ref or a
    deposit/output address as an authorization identity.
    """

    def __init__(self, address_type_resolver: Callable[[str], str | None]):
        if not callable(address_type_resolver):
            raise TypeError("contract_event_address_type_resolver_required")
        self._address_type_resolver = address_type_resolver

    def authorize_candidate(
        self,
        candidate: ContractEventCandidate,
        block_deltas: InsightBlockDeltas,
        transaction: ScannedTransaction,
        *,
        authorized_signer_addresses: Iterable[str],
    ) -> AuthorizedContractEventSender:
        """Bind spent-index data to the candidate's exact canonical block/tx."""
        if not isinstance(candidate, ContractEventCandidate):
            raise ContractEventSenderAuthorizationError(
                "contract_event_candidate_required"
            )
        if not isinstance(block_deltas, InsightBlockDeltas):
            raise ContractEventSenderAuthorizationError(
                "contract_event_block_deltas_required"
            )
        if (
            block_deltas.block_hash != candidate.block_hash
            or block_deltas.height != candidate.block_height
        ):
            raise ContractEventSenderAuthorizationError(
                "contract_event_sender_block_identity_mismatch"
            )

        matches = [
            item for item in block_deltas.transactions
            if item.txid == candidate.txid
            and item.transaction_index == candidate.transaction_index
        ]
        if len(matches) != 1:
            raise ContractEventSenderAuthorizationError(
                "contract_event_sender_transaction_binding_ambiguous"
            )
        return self.authorize(
            transaction,
            matches[0],
            authorized_signer_addresses=authorized_signer_addresses,
        )

    def authorize(
        self,
        transaction: ScannedTransaction,
        input_delta: InsightTransactionDelta,
        *,
        authorized_signer_addresses: Iterable[str],
    ) -> AuthorizedContractEventSender:
        if not isinstance(transaction, ScannedTransaction):
            raise ContractEventSenderAuthorizationError(
                "contract_event_scanned_transaction_required"
            )
        if not isinstance(input_delta, InsightTransactionDelta):
            raise ContractEventSenderAuthorizationError(
                "contract_event_input_delta_required"
            )
        if transaction.txid != input_delta.txid:
            raise ContractEventSenderAuthorizationError(
                "contract_event_sender_txid_mismatch"
            )

        if isinstance(authorized_signer_addresses, (str, bytes)):
            raise ContractEventSenderAuthorizationError(
                "contract_event_signer_policy_invalid"
            )
        try:
            policy_addresses = tuple(authorized_signer_addresses)
        except TypeError as exc:
            raise ContractEventSenderAuthorizationError(
                "contract_event_signer_policy_invalid"
            ) from exc
        if (
            not policy_addresses
            or any(
                not isinstance(address, str)
                or not address
                or address != address.strip()
                for address in policy_addresses
            )
            or len(set(policy_addresses)) != len(policy_addresses)
        ):
            raise ContractEventSenderAuthorizationError(
                "contract_event_signer_policy_invalid"
            )
        allowed = frozenset(policy_addresses)

        if not transaction.inputs:
            raise ContractEventSenderAuthorizationError(
                "contract_event_sender_inputs_missing"
            )
        if any(item.coinbase for item in transaction.inputs):
            raise ContractEventSenderAuthorizationError(
                "contract_event_sender_coinbase_input"
            )
        if len(transaction.inputs) != len(input_delta.inputs):
            raise ContractEventSenderAuthorizationError(
                "contract_event_sender_input_count_mismatch"
            )

        signer_addresses: list[str] = []
        for index, (scanned_input, resolved_input) in enumerate(
            zip(transaction.inputs, input_delta.inputs, strict=True)
        ):
            if (
                scanned_input.txid != resolved_input.previous_txid
                or scanned_input.output_index != resolved_input.previous_output_index
                or resolved_input.input_index != index
            ):
                raise ContractEventSenderAuthorizationError(
                    "contract_event_sender_prevout_mismatch"
                )
            try:
                address_type = self._address_type_resolver(resolved_input.address)
            except Exception as exc:
                raise ContractEventSenderAuthorizationError(
                    "contract_event_sender_address_type_unavailable"
                ) from exc
            if address_type != "p2pkh":
                raise ContractEventSenderAuthorizationError(
                    "contract_event_sender_script_type_unsupported"
                )
            if resolved_input.address not in allowed:
                raise ContractEventSenderAuthorizationError(
                    "contract_event_sender_not_authorized"
                )
            signer_addresses.append(resolved_input.address)

        return AuthorizedContractEventSender(
            txid=transaction.txid,
            signer_addresses=tuple(sorted(set(signer_addresses))),
            input_count=len(signer_addresses),
        )
