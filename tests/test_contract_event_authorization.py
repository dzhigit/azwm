import pytest

from azvm.chain_scan import ScannedInput, ScannedOutput, ScannedTransaction
from azvm.contract_event_authorization import (
    ContractEventSenderAuthorizer,
    ContractEventSenderAuthorizationError,
)
from azvm.contract_event_router import ContractEventCandidate
from azvm.insight_deltas_reader import (
    InsightBlockDeltas,
    InsightInputDelta,
    InsightTransactionDelta,
)


TXID = "11" * 32
PREV_TXID_A = "22" * 32
PREV_TXID_B = "33" * 32
SIGNER_A = "t1AuthorizedA"
SIGNER_B = "t1AuthorizedB"
OTHER = "t1Other"
BLOCK_HASH = "aa" * 32


def scanned_transaction():
    return ScannedTransaction(
        txid=TXID,
        inputs=(
            ScannedInput(PREV_TXID_A, 0, False),
            ScannedInput(PREV_TXID_B, 2, False),
        ),
        outputs=(
            ScannedOutput(0, 150, "76a914" + "44" * 20 + "88ac", "t1contract"),
        ),
    )


def insight_delta(addresses=(SIGNER_A, SIGNER_B), *, txid=TXID, tx_index=7):
    return InsightTransactionDelta(
        txid=txid,
        transaction_index=tx_index,
        inputs=(
            InsightInputDelta(0, PREV_TXID_A, 0, addresses[0], 100),
            InsightInputDelta(1, PREV_TXID_B, 2, addresses[1], 50),
        ),
    )


def candidate():
    return ContractEventCandidate(
        contract_id="MATRIX_139",
        protocol_version=1,
        sequence=1,
        operation="EVENT",
        event_id=f"{TXID}:0",
        txid=TXID,
        output_index=0,
        recipient="t1contract",
        amount_units=150,
        chain="ZeroChain",
        network="testnet",
        block_height=321,
        block_hash=BLOCK_HASH,
        transaction_index=7,
    )


def block_deltas(tx_delta=None, *, block_hash=BLOCK_HASH, height=321):
    return InsightBlockDeltas(
        block_hash=block_hash,
        height=height,
        confirmations=8,
        previous_block_hash="bb" * 32,
        transactions=(tx_delta or insight_delta(),),
    )


def p2pkh_resolver(address):
    return "p2pkh" if address.startswith("t1") else "p2sh"


def test_authorizer_accepts_all_exact_p2pkh_inputs_in_explicit_allowlist():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)

    result = authorizer.authorize(
        scanned_transaction(),
        insight_delta(),
        authorized_signer_addresses=(SIGNER_A, SIGNER_B),
    )

    assert result.txid == TXID
    assert result.signer_addresses == (SIGNER_A, SIGNER_B)
    assert result.input_count == 2
    assert result.policy == "ALL_INPUTS_P2PKH_ALLOWLIST"


def test_authorizer_candidate_binds_block_tx_and_input_outpoints():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)

    result = authorizer.authorize_candidate(
        candidate(),
        block_deltas(),
        scanned_transaction(),
        authorized_signer_addresses=(SIGNER_A, SIGNER_B),
    )

    assert result.txid == TXID
    assert result.input_count == 2


def test_authorizer_candidate_rejects_block_identity_mismatch():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_block_identity_mismatch",
    ):
        authorizer.authorize_candidate(
            candidate(),
            block_deltas(block_hash="cc" * 32),
            scanned_transaction(),
            authorized_signer_addresses=(SIGNER_A, SIGNER_B),
        )


def test_authorizer_candidate_rejects_wrong_transaction_index():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_transaction_binding_ambiguous",
    ):
        authorizer.authorize_candidate(
            candidate(),
            block_deltas(insight_delta(tx_index=8)),
            scanned_transaction(),
            authorized_signer_addresses=(SIGNER_A, SIGNER_B),
        )


def test_authorizer_rejects_unlisted_input_even_if_another_input_is_allowed():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_not_authorized",
    ):
        authorizer.authorize(
            scanned_transaction(),
            insight_delta((SIGNER_A, OTHER)),
            authorized_signer_addresses=(SIGNER_A, SIGNER_B),
        )


def test_authorizer_rejects_prevout_mismatch():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)
    delta = InsightTransactionDelta(
        txid=TXID,
        transaction_index=7,
        inputs=(
            InsightInputDelta(0, PREV_TXID_B, 0, SIGNER_A, 100),
            InsightInputDelta(1, PREV_TXID_B, 2, SIGNER_B, 50),
        ),
    )

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_prevout_mismatch",
    ):
        authorizer.authorize(
            scanned_transaction(),
            delta,
            authorized_signer_addresses=(SIGNER_A, SIGNER_B),
        )


def test_authorizer_rejects_unsupported_p2sh_or_shielded_address_type():
    authorizer = ContractEventSenderAuthorizer(
        lambda address: "p2sh" if address == "t3ScriptHash" else "p2pkh"
    )

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_script_type_unsupported",
    ):
        authorizer.authorize(
            scanned_transaction(),
            insight_delta(("t3ScriptHash", SIGNER_B)),
            authorized_signer_addresses=("t3ScriptHash", SIGNER_B),
        )


def test_authorizer_rejects_incomplete_spent_index_inputs():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)
    delta = InsightTransactionDelta(
        txid=TXID,
        transaction_index=7,
        inputs=(InsightInputDelta(0, PREV_TXID_A, 0, SIGNER_A, 100),),
    )

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_input_count_mismatch",
    ):
        authorizer.authorize(
            scanned_transaction(),
            delta,
            authorized_signer_addresses=(SIGNER_A,),
        )


def test_authorizer_rejects_coinbase_inputs():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)
    tx = ScannedTransaction(
        txid=TXID,
        inputs=(ScannedInput(None, None, True),),
        outputs=(),
    )
    delta = InsightTransactionDelta(TXID, 7, ())

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_coinbase_input",
    ):
        authorizer.authorize(
            tx,
            delta,
            authorized_signer_addresses=(SIGNER_A,),
        )


@pytest.mark.parametrize("policy", [(), ("",), (" " + SIGNER_A,), (SIGNER_A, SIGNER_A), SIGNER_A, None])
def test_authorizer_rejects_invalid_or_empty_signer_policy(policy):
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_signer_policy_invalid",
    ):
        authorizer.authorize(
            scanned_transaction(),
            insight_delta(),
            authorized_signer_addresses=policy,
        )


def test_authorizer_rejects_unavailable_address_type_resolver():
    authorizer = ContractEventSenderAuthorizer(lambda _: None)

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_script_type_unsupported",
    ):
        authorizer.authorize(
            scanned_transaction(),
            insight_delta(),
            authorized_signer_addresses=(SIGNER_A, SIGNER_B),
        )


def test_authorizer_rejects_transaction_identity_mismatch():
    authorizer = ContractEventSenderAuthorizer(p2pkh_resolver)
    delta = InsightTransactionDelta("ff" * 32, 7, insight_delta().inputs)

    with pytest.raises(
        ContractEventSenderAuthorizationError,
        match="contract_event_sender_txid_mismatch",
    ):
        authorizer.authorize(
            scanned_transaction(),
            delta,
            authorized_signer_addresses=(SIGNER_A, SIGNER_B),
        )
