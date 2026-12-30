"""Verify a contract's signer-policy commitment from canonical ZeroChain history.

The local policy registry supplies the full policy document; the chain's
confirmed REGISTER marker commits to its SHA-256 digest. The policy is trusted
only when the exact REGISTER transaction is canonical, precedes the EVENT,
pays the registered contract address, and its every transparent P2PKH input
belongs to the committed signer allowlist.
"""
from __future__ import annotations

from typing import Any
import re

from .chain_reader import ZeroChainBlockReader
from .contract_event_authorization import (
    ContractEventSenderAuthorizer,
    ContractEventSenderAuthorizationError,
)
from .contract_event_router import ContractEventCandidate
from .contract_transaction import (
    ContractTransactionParseError,
    extract_contract_transaction,
)
from .insight_deltas_reader import (
    ZeroChainInsightDeltasReader,
    ZeroChainInsightDeltasError,
)
from .registry import ContractAddressRegistry
from .contract_signer_policy import (
    ContractSignerPolicyError,
    contract_signer_policy_hash,
)


class ContractRegistrationAnchorError(ValueError):
    """Raised when no unique, valid chain-anchored registration exists."""


_REGISTER_CONTRACT_ID = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")


def build_register_op_return_script(
    policy: dict[str, Any],
    *,
    protocol_version: int = 1,
    sequence: int = 1,
) -> str:
    """Build the standard OP_RETURN script committing to a canonical policy.

    The complete script (OP_RETURN opcode + push encoding + payload) must fit
    ZeroChain's 80-byte relay-policy limit. Returns lowercase script hex.
    """
    if (
        not isinstance(policy, dict)
        or not isinstance(policy.get("contract_id"), str)
        or not _REGISTER_CONTRACT_ID.fullmatch(policy["contract_id"])
        or type(protocol_version) is not int
        or not 1 <= protocol_version <= 999
        or type(sequence) is not int
        or not 1 <= sequence <= 10**20 - 1
    ):
        raise ContractRegistrationAnchorError("contract_registration_envelope_invalid")
    try:
        policy_hash = contract_signer_policy_hash(policy)
    except ContractSignerPolicyError as exc:
        raise ContractRegistrationAnchorError(str(exc)) from exc
    if policy.get("policy_hash") != policy_hash:
        raise ContractRegistrationAnchorError(
            "contract_registration_policy_hash_invalid"
        )

    payload = (
        f"ALTYN:CONTRACT:REGISTER:{policy['contract_id']}:"
        f"{protocol_version}:{sequence}:"
    ).encode("ascii") + bytes.fromhex(policy_hash)

    if len(payload) <= 75:
        push = bytes((len(payload),))
    elif len(payload) <= 255:
        push = b"\x4c" + bytes((len(payload),))
    else:
        raise ContractRegistrationAnchorError(
            "contract_registration_op_return_too_large"
        )
    script = b"\x6a" + push + payload
    if len(script) > 80:
        raise ContractRegistrationAnchorError(
            "contract_registration_op_return_too_large"
        )
    return script.hex()


class ContractRegistrationAnchorVerifier:
    """Callable policy-anchor verifier for ContractEventExecutionGate.

    The first version intentionally supports one chain-anchored contract
    payment address per contract identity. Additional addresses require their
    own versioned on-chain registration operation; local-only addresses do not
    become eligible merely by appearing in ContractAddressRegistry.
    """

    def __init__(
        self,
        reader: ZeroChainBlockReader,
        address_registry: ContractAddressRegistry,
        sender_authorizer: ContractEventSenderAuthorizer,
        insight_deltas_reader: ZeroChainInsightDeltasReader,
        *,
        chain: str,
        network: str,
        registration_start_height: int,
        expected_previous_hash: str,
        min_confirmations: int = 2,
    ):
        if not isinstance(chain, str) or not chain.strip():
            raise ValueError("contract_registration_chain_invalid")
        if not isinstance(network, str) or not network.strip():
            raise ValueError("contract_registration_network_invalid")
        if type(registration_start_height) is not int or registration_start_height < 0:
            raise ValueError("contract_registration_start_height_invalid")
        if (
            not isinstance(expected_previous_hash, str)
            or len(expected_previous_hash) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in expected_previous_hash)
        ):
            raise ValueError("contract_registration_parent_hash_invalid")
        if type(min_confirmations) is not int or min_confirmations < 1:
            raise ValueError("contract_registration_confirmations_invalid")
        self.reader = reader
        self.address_registry = address_registry
        self.sender_authorizer = sender_authorizer
        self.insight_deltas_reader = insight_deltas_reader
        self.chain = chain
        self.network = network
        self.registration_start_height = registration_start_height
        self.expected_previous_hash = expected_previous_hash.lower()
        self.min_confirmations = min_confirmations

    def __call__(self, candidate: ContractEventCandidate, policy: dict[str, Any]) -> bool:
        if not isinstance(candidate, ContractEventCandidate):
            raise ContractRegistrationAnchorError("contract_registration_candidate_invalid")
        if not isinstance(policy, dict):
            raise ContractRegistrationAnchorError("contract_registration_policy_invalid")
        if candidate.chain != self.chain or candidate.network != self.network:
            raise ContractRegistrationAnchorError("contract_registration_network_mismatch")
        if (
            policy.get("contract_id") != candidate.contract_id
            or policy.get("chain") != self.chain
            or policy.get("network") != self.network
            or type(policy.get("schema_version")) is not int
            or policy.get("schema_version") != 1
            or type(policy.get("policy_version")) is not int
            or policy.get("policy_version") != 1
            or policy.get("mode") != "ALL_INPUTS_P2PKH_ALLOWLIST"
            or not isinstance(policy.get("policy_hash"), str)
            or len(policy["policy_hash"]) != 64
            or any(char not in "0123456789abcdef" for char in policy["policy_hash"])
        ):
            raise ContractRegistrationAnchorError("contract_registration_policy_invalid")
        try:
            if contract_signer_policy_hash(policy) != policy["policy_hash"]:
                raise ContractRegistrationAnchorError(
                    "contract_registration_policy_hash_invalid"
                )
        except ContractSignerPolicyError as exc:
            raise ContractRegistrationAnchorError(str(exc)) from exc

        try:
            confirmed_tip = self.reader.get_confirmed_tip_height(
                min_confirmations=self.min_confirmations
            )
            if type(confirmed_tip) is not int or confirmed_tip < 0:
                raise ContractRegistrationAnchorError(
                    "contract_registration_confirmed_tip_invalid"
                )
            if candidate.block_height > confirmed_tip:
                raise ContractRegistrationAnchorError(
                    "contract_registration_event_above_confirmed_tip"
                )
            if candidate.block_height < self.registration_start_height:
                raise ContractRegistrationAnchorError(
                    "contract_registration_range_invalid"
                )
            max_blocks = getattr(self.reader, "max_blocks", 1_000)
            canonical_hash_reader = getattr(
                self.reader, "get_canonical_block_hash", None
            )
            if not callable(canonical_hash_reader):
                raise ContractRegistrationAnchorError(
                    "contract_registration_canonical_hash_unavailable"
                )
            if type(max_blocks) is not int or max_blocks < 1:
                raise ContractRegistrationAnchorError(
                    "contract_registration_reader_batch_limit_invalid"
                )
        except ContractRegistrationAnchorError:
            raise
        except (ValueError, RuntimeError) as exc:
            raise ContractRegistrationAnchorError(str(exc)) from exc

        registrations: list[tuple[Any, Any, int, dict[str, Any]]] = []
        scanned_block_hashes: list[tuple[int, str]] = []
        scan_height = self.registration_start_height
        expected_parent = self.expected_previous_hash
        while scan_height <= candidate.block_height:
            chunk_end = min(candidate.block_height, scan_height + max_blocks - 1)
            try:
                blocks = self.reader.get_blocks(
                    scan_height,
                    chunk_end,
                    min_confirmations=self.min_confirmations,
                    expected_previous_hash=expected_parent,
                )
            except (ValueError, RuntimeError) as exc:
                raise ContractRegistrationAnchorError(str(exc)) from exc
            expected_count = chunk_end - scan_height + 1
            if len(blocks) != expected_count:
                raise ContractRegistrationAnchorError(
                    "contract_registration_history_incomplete"
                )
            for block_offset, block in enumerate(blocks):
                expected_block_height = scan_height + block_offset
                if (
                    block.height != expected_block_height
                    or block.previous_block_hash != expected_parent
                    or type(block.confirmations) is not int
                    or block.confirmations < self.min_confirmations
                    or not isinstance(block.block_hash, str)
                    or len(block.block_hash) != 64
                    or any(char not in "0123456789abcdefABCDEF" for char in block.block_hash)
                ):
                    raise ContractRegistrationAnchorError(
                        "contract_registration_history_chain_invalid"
                    )
                scanned_block_hashes.append((block.height, block.block_hash.lower()))
                for transaction_index, transaction in enumerate(block.transactions):
                    try:
                        parsed = extract_contract_transaction(
                            transaction, contract_id=candidate.contract_id
                        )
                    except ContractTransactionParseError:
                        # Malformed/ambiguous marker spam is not a registration.
                        # It must not invalidate a separate valid REGISTER.
                        continue
                    if parsed is None or parsed.operation != "REGISTER":
                        continue
                    register_markers = [
                        output for output in transaction.outputs
                        if output.output_index == parsed.marker_output_index
                    ]
                    if len(register_markers) != 1:
                        raise ContractRegistrationAnchorError(
                            "contract_registration_marker_ambiguous"
                        )
                    metadata = register_markers[0].contract_metadata
                    if metadata is None:
                        raise ContractRegistrationAnchorError(
                            "contract_registration_metadata_invalid"
                        )
                    registrations.append((block, transaction, transaction_index, metadata))
                expected_parent = block.block_hash
            scan_height = chunk_end + 1

        # Re-check every scanned height, not only the REGISTER block. A reorg
        # in an earlier part of the search range could hide a competing
        # registration and invalidate the uniqueness decision.
        for height, expected_hash in scanned_block_hashes:
            try:
                canonical_hash = canonical_hash_reader(height)
            except Exception as exc:
                raise ContractRegistrationAnchorError(str(exc)) from exc
            if (
                not isinstance(canonical_hash, str)
                or len(canonical_hash) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in canonical_hash)
                or canonical_hash.lower() != expected_hash
            ):
                raise ContractRegistrationAnchorError(
                    "contract_registration_history_block_not_canonical"
                )
        try:
            confirmed_tip_after = self.reader.get_confirmed_tip_height(
                min_confirmations=self.min_confirmations
            )
        except Exception as exc:
            raise ContractRegistrationAnchorError(str(exc)) from exc
        if (
            type(confirmed_tip_after) is not int
            or confirmed_tip_after < 0
        ):
            raise ContractRegistrationAnchorError(
                "contract_registration_confirmed_tip_invalid"
            )
        if confirmed_tip_after != confirmed_tip:
            raise ContractRegistrationAnchorError(
                "contract_registration_confirmed_tip_changed"
            )

        registered = self.address_registry.addresses_for(candidate.contract_id)
        registered_addresses = {
            item["address"]
            for item in registered
            if item.get("chain") == self.chain and item.get("network") == self.network
        }
        if not registered_addresses:
            raise ContractRegistrationAnchorError(
                "contract_registration_address_not_registered"
            )

        valid_registrations: list[tuple[Any, Any, int, dict[str, Any]]] = []
        registration_errors: list[str] = []
        for block, transaction, transaction_index, metadata in registrations:
            # A REGISTER marker after the event cannot anchor that event.
            if (block.height, transaction_index) >= (
                candidate.block_height, candidate.transaction_index
            ):
                raise ContractRegistrationAnchorError(
                    "contract_registration_not_before_event"
                )
            if metadata.get("protocol_version") != 1 or metadata.get("sequence") != 1:
                continue
            if metadata.get("policy_hash") != policy["policy_hash"]:
                # A REGISTER marker with a different commitment is unrelated
                # spam, not a reason to hide a later valid registration.
                registration_errors.append(
                    "contract_registration_policy_commitment_mismatch"
                )
                continue

            matching_outputs = [
                output for output in transaction.outputs
                if output.address in registered_addresses
            ]
            if len(matching_outputs) != 1 or matching_outputs[0].amount_units <= 0:
                continue
            registration_output = matching_outputs[0]
            if candidate.recipient != registration_output.address:
                raise ContractRegistrationAnchorError(
                    "contract_registration_event_address_mismatch"
                )

            registration_candidate = ContractEventCandidate(
                contract_id=candidate.contract_id,
                protocol_version=1,
                sequence=1,
                operation="REGISTER",
                event_id=f"{transaction.txid}:{registration_output.output_index}",
                txid=transaction.txid,
                output_index=registration_output.output_index,
                recipient=registration_output.address,
                amount_units=registration_output.amount_units,
                chain=self.chain,
                network=self.network,
                block_height=block.height,
                block_hash=block.block_hash,
                transaction_index=transaction_index,
            )
            try:
                deltas = self.insight_deltas_reader.get_block_deltas(block.block_hash)
                if (
                    deltas.block_hash != block.block_hash
                    or deltas.height != block.height
                    or deltas.confirmations < self.min_confirmations
                    or deltas.confirmations != block.confirmations
                    or deltas.previous_block_hash != block.previous_block_hash
                ):
                    raise ContractRegistrationAnchorError(
                        "contract_registration_spent_index_block_mismatch"
                    )
                self.sender_authorizer.authorize_candidate(
                    registration_candidate,
                    deltas,
                    transaction,
                    authorized_signer_addresses=policy["authorized_signer_addresses"],
                )
                # Re-fetch the exact REGISTER block after authorization.
                fresh_block = self.reader.get_block_by_hash(
                    block.block_hash,
                    min_confirmations=self.min_confirmations,
                )
                if (
                    fresh_block.block_hash != block.block_hash
                    or fresh_block.height != block.height
                    or fresh_block.previous_block_hash != block.previous_block_hash
                    or fresh_block.confirmations < self.min_confirmations
                    or transaction_index >= len(fresh_block.transactions)
                    or fresh_block.transactions[transaction_index] != transaction
                ):
                    raise ContractRegistrationAnchorError(
                        "contract_registration_changed_before_authorization_complete"
                    )
            except ContractEventSenderAuthorizationError as exc:
                # Ignore an unauthorized marker when another registration is
                # valid; if none is valid, surface this precise rejection.
                registration_errors.append(str(exc))
                continue
            except (
                ZeroChainInsightDeltasError,
                ValueError,
                RuntimeError,
            ) as exc:
                raise ContractRegistrationAnchorError(str(exc)) from exc

            valid_registrations.append(
                (block, transaction, transaction_index, metadata)
            )

        # Authorization can take time. Revalidate the complete uniqueness
        # search range and confirmed tip after all REGISTER candidates.
        for height, expected_hash in scanned_block_hashes:
            try:
                canonical_hash = canonical_hash_reader(height)
            except Exception as exc:
                raise ContractRegistrationAnchorError(str(exc)) from exc
            if (
                not isinstance(canonical_hash, str)
                or len(canonical_hash) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in canonical_hash)
                or canonical_hash.lower() != expected_hash
            ):
                raise ContractRegistrationAnchorError(
                    "contract_registration_history_changed_before_authorization_complete"
                )
        try:
            final_tip = self.reader.get_confirmed_tip_height(
                min_confirmations=self.min_confirmations
            )
        except Exception as exc:
            raise ContractRegistrationAnchorError(str(exc)) from exc
        if type(final_tip) is not int or final_tip != confirmed_tip:
            raise ContractRegistrationAnchorError(
                "contract_registration_tip_changed_before_authorization_complete"
            )

        if len(valid_registrations) > 1:
            raise ContractRegistrationAnchorError(
                "contract_registration_not_unique"
            )
        if not valid_registrations:
            if registration_errors:
                raise ContractRegistrationAnchorError(registration_errors[0])
            raise ContractRegistrationAnchorError(
                "contract_registration_not_unique"
            )
        return True
