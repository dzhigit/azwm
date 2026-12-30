import pytest

from azvm.chain_scan import (
    ScannedBlock,
    ScannedInput,
    ScannedOutput,
    ScannedTransaction,
)
from azvm.contract_event_authorization import ContractEventSenderAuthorizer
from azvm.contract_event_router import ContractEventCandidate
from azvm.contract_registration_anchor import (
    ContractRegistrationAnchorError,
    ContractRegistrationAnchorVerifier,
    build_register_op_return_script,
)
from azvm.contract_signer_policy import (
    ContractSignerPolicyRegistry,
    contract_signer_policy_hash,
)
from azvm.insight_deltas_reader import (
    InsightBlockDeltas,
    InsightInputDelta,
    InsightTransactionDelta,
)
from azvm.registry import ContractAddressRegistry


CONTRACT = "MATRIX_139"
SIGNER = "signer-one"
CONTRACT_ADDRESS = "contract-payment-address"
PARENT = "0" * 64
REGISTER_BLOCK_HASH = "1" * 64
EVENT_BLOCK_HASH = "2" * 64
REGISTER_TXID = "3" * 64
EVENT_TXID = "4" * 64
PREV_TXID = "5" * 64


def _marker(policy_hash, *, contract_id=CONTRACT, sequence=1):
    payload = (
        f"ALTYN:CONTRACT:REGISTER:{contract_id}:1:{sequence}:".encode()
        + bytes.fromhex(policy_hash)
    )
    return ScannedOutput(
        output_index=1,
        amount_units=0,
        script_hex="6a" + bytes([len(payload)]).hex() + payload.hex(),
        address=None,
    )


def _register_tx(policy_hash, *, signer=SIGNER, contract_address=CONTRACT_ADDRESS, txid=REGISTER_TXID):
    return ScannedTransaction(
        txid=txid,
        inputs=(ScannedInput(PREV_TXID, 0, False),),
        outputs=(
            ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", contract_address),
            _marker(policy_hash),
        ),
    )


def _event_candidate(*, recipient=CONTRACT_ADDRESS, height=11, block_hash=EVENT_BLOCK_HASH, tx_index=0):
    return ContractEventCandidate(
        contract_id=CONTRACT,
        protocol_version=1,
        sequence=1,
        operation="EVENT",
        event_id=f"{EVENT_TXID}:0",
        txid=EVENT_TXID,
        output_index=0,
        recipient=recipient,
        amount_units=150,
        chain="ZeroChain",
        network="testnet",
        block_height=height,
        block_hash=block_hash,
        transaction_index=tx_index,
    )


class FakeReader:
    def __init__(self, blocks, *, tip=11, tip_values=None, canonical_hash_sequences=None):
        self.blocks = tuple(blocks)
        self.tip = tip
        self.tip_values = list(tip_values or [])
        self.canonical_hash_sequences = {
            height: list(values)
            for height, values in (canonical_hash_sequences or {}).items()
        }
        self.fresh_block_override = None

    def get_confirmed_tip_height(self, *, min_confirmations):
        if self.tip_values:
            return self.tip_values.pop(0)
        return self.tip

    def get_canonical_block_hash(self, height):
        sequence = self.canonical_hash_sequences.get(height)
        if sequence:
            if len(sequence) > 1:
                return sequence.pop(0)
            return sequence[0]
        matches = [block for block in self.blocks if block.height == height]
        if len(matches) != 1:
            raise RuntimeError("fake_canonical_height_not_found")
        return matches[0].block_hash

    def get_block_by_hash(self, block_hash, *, min_confirmations):
        if self.fresh_block_override is not None:
            return self.fresh_block_override
        matches = [block for block in self.blocks if block.block_hash == block_hash]
        if len(matches) != 1:
            raise RuntimeError("fake_block_not_found")
        block = matches[0]
        if block.confirmations < min_confirmations:
            raise RuntimeError("fake_block_confirmations_insufficient")
        return block

    def get_blocks(
        self, start_height, end_height, *, min_confirmations, expected_previous_hash
    ):
        assert expected_previous_hash == PARENT
        assert min_confirmations == 2
        return tuple(
            block for block in self.blocks
            if start_height <= block.height <= end_height
        )


class FakeInsightReader:
    def __init__(self, block_deltas):
        self.block_deltas = block_deltas

    def get_block_deltas(self, block_hash):
        assert block_hash == REGISTER_BLOCK_HASH
        return self.block_deltas


def setup(tmp_path, *, signer=SIGNER, recipient=CONTRACT_ADDRESS, registration_tx=None):
    policies = ContractSignerPolicyRegistry(tmp_path / "policies.jsonl")
    policy = policies.register(
        contract_id=CONTRACT,
        chain="ZeroChain",
        network="testnet",
        authorized_signer_addresses=(signer,),
    )["policy"]

    address_registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    address_registry.register(
        contract_id=CONTRACT,
        chain="ZeroChain",
        network="testnet",
        address=CONTRACT_ADDRESS,
    )

    registration_tx = registration_tx or _register_tx(policy["policy_hash"], signer=signer)
    register_block = ScannedBlock(
        block_hash=REGISTER_BLOCK_HASH,
        height=10,
        confirmations=5,
        previous_block_hash=PARENT,
        transactions=(registration_tx,),
    )
    event_tx = ScannedTransaction(
        txid=EVENT_TXID,
        inputs=(ScannedInput(PREV_TXID, 1, False),),
        outputs=(
            ScannedOutput(0, 150, "76a914" + "22" * 20 + "88ac", recipient),
        ),
    )
    event_block = ScannedBlock(
        block_hash=EVENT_BLOCK_HASH,
        height=11,
        confirmations=4,
        previous_block_hash=REGISTER_BLOCK_HASH,
        transactions=(event_tx,),
    )

    deltas = InsightBlockDeltas(
        block_hash=REGISTER_BLOCK_HASH,
        height=10,
        confirmations=5,
        previous_block_hash=PARENT,
        transactions=(
            InsightTransactionDelta(
                txid=registration_tx.txid,
                transaction_index=0,
                inputs=(
                    InsightInputDelta(
                        input_index=0,
                        previous_txid=PREV_TXID,
                        previous_output_index=0,
                        address=signer,
                        amount_units=200,
                    ),
                ),
            ),
        ),
    )
    verifier = ContractRegistrationAnchorVerifier(
        FakeReader((register_block, event_block)),
        address_registry,
        ContractEventSenderAuthorizer(lambda address: "p2pkh"),
        FakeInsightReader(deltas),
        chain="ZeroChain",
        network="testnet",
        registration_start_height=10,
        expected_previous_hash=PARENT,
        min_confirmations=2,
    )
    return verifier, policy




def _replace_register_transactions(verifier, transactions, signer_addresses):
    original = verifier.reader.blocks[0]
    replacement = ScannedBlock(
        block_hash=original.block_hash,
        height=original.height,
        confirmations=original.confirmations,
        previous_block_hash=original.previous_block_hash,
        transactions=tuple(transactions),
    )
    verifier.reader.blocks = (replacement, *verifier.reader.blocks[1:])
    current = verifier.insight_deltas_reader.block_deltas
    deltas = tuple(
        InsightTransactionDelta(
            txid=transaction.txid,
            transaction_index=index,
            inputs=(
                InsightInputDelta(
                    input_index=0,
                    previous_txid=PREV_TXID,
                    previous_output_index=0,
                    address=signer,
                    amount_units=200,
                ),
            ),
        )
        for index, (transaction, signer) in enumerate(
            zip(transactions, signer_addresses, strict=True)
        )
    )
    verifier.insight_deltas_reader.block_deltas = InsightBlockDeltas(
        block_hash=current.block_hash,
        height=current.height,
        confirmations=current.confirmations,
        previous_block_hash=current.previous_block_hash,
        transactions=deltas,
    )

def test_verifies_canonical_register_policy_commitment_and_input_signer(tmp_path):
    verifier, policy = setup(tmp_path)

    assert verifier(_event_candidate(), policy) is True


def test_rejects_local_policy_that_does_not_match_chain_commitment(tmp_path):
    verifier, policy = setup(tmp_path)
    altered = {
        **policy,
        "authorized_signer_addresses": ["another-valid-signer"],
    }
    altered["policy_hash"] = contract_signer_policy_hash(altered)

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_policy_commitment_mismatch",
    ):
        verifier(_event_candidate(), altered)


def test_rejects_event_to_address_not_anchored_by_register_output(tmp_path):
    verifier, policy = setup(tmp_path)

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_event_address_mismatch",
    ):
        verifier(_event_candidate(recipient="unanchored-address"), policy)


def test_rejects_registration_with_unauthorized_input(tmp_path):
    verifier, policy = setup(tmp_path)
    bad_tx = _register_tx(policy["policy_hash"], signer="attacker")

    # Replace the spent-index address while preserving exact tx/outpoint binding.
    verifier.insight_deltas_reader.block_deltas = InsightBlockDeltas(
        block_hash=REGISTER_BLOCK_HASH,
        height=10,
        confirmations=5,
        previous_block_hash=PARENT,
        transactions=(
            InsightTransactionDelta(
                txid=bad_tx.txid,
                transaction_index=0,
                inputs=(
                    InsightInputDelta(0, PREV_TXID, 0, "attacker", 200),
                ),
            ),
        ),
    )
    verifier.reader.blocks = (
        ScannedBlock(
            REGISTER_BLOCK_HASH,
            10,
            5,
            PARENT,
            (bad_tx,),
        ),
        verifier.reader.blocks[1],
    )

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_event_sender_not_authorized",
    ):
        verifier(_event_candidate(), policy)


def test_rejects_register_transaction_after_event_in_same_block(tmp_path):
    verifier, policy = setup(tmp_path)
    register_tx = _register_tx(policy["policy_hash"])
    event = _event_candidate(height=10, block_hash=REGISTER_BLOCK_HASH, tx_index=0)
    verifier.reader.blocks = (
        ScannedBlock(
            REGISTER_BLOCK_HASH,
            10,
            5,
            PARENT,
            (ScannedTransaction(EVENT_TXID, (ScannedInput(PREV_TXID, 1, False),), ()), register_tx),
        ),
    )

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_not_before_event",
    ):
        verifier(event, policy)


def test_rejects_duplicate_register_markers_for_contract(tmp_path):
    verifier, policy = setup(tmp_path)
    duplicate = _register_tx(policy["policy_hash"], txid="6" * 64)
    verifier.reader.blocks = (
        ScannedBlock(
            REGISTER_BLOCK_HASH,
            10,
            5,
            PARENT,
            (_register_tx(policy["policy_hash"]), duplicate),
        ),
        verifier.reader.blocks[1],
    )

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_not_unique",
    ):
        verifier(_event_candidate(), policy)



def test_rejects_tampered_local_signer_list_even_when_hash_field_is_copied(tmp_path):
    verifier, policy = setup(tmp_path)
    altered = {
        **policy,
        "authorized_signer_addresses": ["attacker"],
    }

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_policy_hash_invalid",
    ):
        verifier(_event_candidate(), altered)



def test_rejects_spent_index_snapshot_with_lower_confirmations(tmp_path):
    verifier, policy = setup(tmp_path)
    current = verifier.insight_deltas_reader.block_deltas
    verifier.insight_deltas_reader.block_deltas = InsightBlockDeltas(
        block_hash=current.block_hash,
        height=current.height,
        confirmations=1,
        previous_block_hash=current.previous_block_hash,
        transactions=current.transactions,
    )

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_spent_index_block_mismatch",
    ):
        verifier(_event_candidate(), policy)





def test_rejects_register_block_changed_after_spent_index_authorization(tmp_path):
    verifier, policy = setup(tmp_path)
    original = verifier.reader.blocks[0]
    changed_tx = ScannedTransaction(
        txid="9" * 64,
        inputs=original.transactions[0].inputs,
        outputs=original.transactions[0].outputs,
    )
    verifier.reader.fresh_block_override = ScannedBlock(
        block_hash=original.block_hash,
        height=original.height,
        confirmations=original.confirmations,
        previous_block_hash=original.previous_block_hash,
        transactions=(changed_tx,),
    )

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_changed_before_authorization_complete",
    ):
        verifier(_event_candidate(), policy)

def test_register_script_builder_round_trips_and_respects_80_byte_limit(tmp_path):
    verifier, policy = setup(tmp_path)
    script = bytes.fromhex(build_register_op_return_script(policy))

    assert len(script) <= 80
    output = ScannedOutput(
        output_index=1,
        amount_units=0,
        script_hex=script.hex(),
        address=None,
    )
    assert output.contract_metadata == {
        "operation": "REGISTER",
        "contract_id": CONTRACT,
        "protocol_version": 1,
        "sequence": 1,
        "policy_hash": policy["policy_hash"],
    }


def test_register_script_builder_rejects_policy_that_cannot_fit(tmp_path):
    registry = ContractSignerPolicyRegistry(tmp_path / "oversized.jsonl")
    policy = registry.register(
        contract_id="A" * 32,
        chain="ZeroChain",
        network="testnet",
        authorized_signer_addresses=(SIGNER,),
    )["policy"]

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_op_return_too_large",
    ):
        build_register_op_return_script(policy)


def test_register_script_builder_rejects_tampered_policy_document(tmp_path):
    _, policy = setup(tmp_path)
    altered = {**policy, "authorized_signer_addresses": ["attacker"]}

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_policy_hash_invalid",
    ):
        build_register_op_return_script(altered)


def test_rejects_registration_search_range_reorg_before_authorization(tmp_path):
    verifier, policy = setup(tmp_path)
    verifier.reader.canonical_hash_sequences = {
        10: ["f" * 64],
    }

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_history_block_not_canonical",
    ):
        verifier(_event_candidate(), policy)


def test_rejects_registration_search_range_reorg_during_authorization(tmp_path):
    verifier, policy = setup(tmp_path)
    verifier.reader.canonical_hash_sequences = {
        10: [REGISTER_BLOCK_HASH, "f" * 64],
    }

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_history_changed_before_authorization_complete",
    ):
        verifier(_event_candidate(), policy)


def test_rejects_confirmed_tip_change_during_registration_authorization(tmp_path):
    verifier, policy = setup(tmp_path)
    verifier.reader.tip_values = [11, 11, 12]

    with pytest.raises(
        ContractRegistrationAnchorError,
        match="contract_registration_tip_changed_before_authorization_complete",
    ):
        verifier(_event_candidate(), policy)


def test_ignores_unrelated_contract_marker_spam_in_registration_scan(tmp_path):
    verifier, policy = setup(tmp_path)
    original = verifier.reader.blocks[0]
    spam = ScannedTransaction(
        txid="7" * 64,
        inputs=(ScannedInput(PREV_TXID, 2, False),),
        outputs=(
            _marker(policy["policy_hash"], contract_id="OTHER_CONTRACT"),
            ScannedOutput(
                output_index=2,
                amount_units=0,
                script_hex=_marker(
                    policy["policy_hash"], contract_id="OTHER_CONTRACT"
                ).script_hex,
                address=None,
            ),
        ),
    )
    verifier.reader.blocks = (
        ScannedBlock(
            original.block_hash,
            original.height,
            original.confirmations,
            original.previous_block_hash,
            (spam, *original.transactions),
        ),
        verifier.reader.blocks[1],
    )
    current = verifier.insight_deltas_reader.block_deltas
    verifier.insight_deltas_reader.block_deltas = InsightBlockDeltas(
        block_hash=current.block_hash,
        height=current.height,
        confirmations=current.confirmations,
        previous_block_hash=current.previous_block_hash,
        transactions=(
            InsightTransactionDelta(
                txid=REGISTER_TXID,
                transaction_index=1,
                inputs=current.transactions[0].inputs,
            ),
        ),
    )

    assert verifier(_event_candidate(), policy) is True



def test_wrong_policy_hash_register_spam_does_not_block_valid_registration(tmp_path):
    verifier, policy = setup(tmp_path)
    fake = _register_tx("f" * 64, txid="6" * 64)
    valid = verifier.reader.blocks[0].transactions[0]
    _replace_register_transactions(
        verifier,
        (fake, valid),
        ("attacker", SIGNER),
    )

    assert verifier(_event_candidate(), policy) is True


def test_unauthorized_register_spam_does_not_block_valid_registration(tmp_path):
    verifier, policy = setup(tmp_path)
    fake = _register_tx(policy["policy_hash"], txid="6" * 64)
    valid = verifier.reader.blocks[0].transactions[0]
    _replace_register_transactions(
        verifier,
        (fake, valid),
        ("attacker", SIGNER),
    )

    assert verifier(_event_candidate(), policy) is True
