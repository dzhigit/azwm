import pytest

from azvm.contract_event_router import ContractEventCandidate
from azvm.contract_event_verifier import VerifiedContractEvent
from azvm.contract_event_sequence import (
    ContractEventSequenceError,
    ContractEventSequenceGuard,
    SequenceDisposition,
)


def verified(sequence, tx_char):
    txid = tx_char * 64
    candidate = ContractEventCandidate(
        contract_id="MATRIX_139",
        protocol_version=1,
        sequence=sequence,
        operation="EVENT",
        event_id=f"{txid}:0",
        txid=txid,
        output_index=0,
        recipient="Zcontract",
        amount_units=150,
        chain="ZeroChain",
        network="testnet",
        block_height=100 + sequence,
        block_hash=("%x" % sequence).rjust(64, "0"),
        transaction_index=0,
    )
    return VerifiedContractEvent(candidate=candidate, confirmations=3)


def test_accepts_only_next_sequence_from_chain_history():
    guard = ContractEventSequenceGuard()
    result = guard.evaluate(
        verified(3, "c"),
        accepted_events=(verified(1, "a"), verified(2, "b")),
    )
    assert result.disposition is SequenceDisposition.ACCEPT
    assert result.expected_sequence == 3
    assert result.reason == "next_chain_sequence"


def test_exact_event_replay_is_idempotent_duplicate():
    event = verified(2, "b")
    result = ContractEventSequenceGuard().evaluate(
        event, accepted_events=(verified(1, "a"), event)
    )
    assert result.disposition is SequenceDisposition.DUPLICATE
    assert result.reason == "event_id_already_confirmed"


def test_rejects_sequence_reuse_by_different_event():
    result = ContractEventSequenceGuard().evaluate(
        verified(2, "c"),
        accepted_events=(verified(1, "a"), verified(2, "b")),
    )
    assert result.disposition is SequenceDisposition.CONFLICT


def test_detects_gap_without_advancing_sequence():
    result = ContractEventSequenceGuard().evaluate(
        verified(4, "d"),
        accepted_events=(verified(1, "a"), verified(2, "b")),
    )
    assert result.disposition is SequenceDisposition.GAP
    assert result.expected_sequence == 3


def test_detects_stale_sequence():
    result = ContractEventSequenceGuard().evaluate(
        verified(1, "z"),
        accepted_events=(verified(1, "a"), verified(2, "b")),
    )
    assert result.disposition is SequenceDisposition.STALE


def test_rejects_incomplete_chain_history_with_gap():
    with pytest.raises(ContractEventSequenceError, match="contract_event_chain_history_gap"):
        ContractEventSequenceGuard().evaluate(
            verified(3, "c"), accepted_events=(verified(1, "a"), verified(3, "b"))
        )


def test_rejects_history_from_another_contract():
    other = verified(1, "a")
    other_candidate = ContractEventCandidate(
        **{**other.candidate.__dict__, "contract_id": "OTHER"}
    )
    with pytest.raises(ContractEventSequenceError, match="contract_event_chain_history_scope_mismatch"):
        ContractEventSequenceGuard().evaluate(
            verified(2, "b"),
            accepted_events=(VerifiedContractEvent(other_candidate, confirmations=3),),
        )


def test_guard_does_not_mutate_input_history():
    history = (verified(1, "a"),)
    before = tuple(history)
    ContractEventSequenceGuard().evaluate(verified(2, "b"), accepted_events=history)
    assert history == before


def test_rejects_duplicate_event_identity_in_chain_history():
    event = verified(1, "a")
    with pytest.raises(ContractEventSequenceError, match="contract_event_chain_history_duplicate_event_id"):
        ContractEventSequenceGuard().evaluate(
            verified(2, "b"), accepted_events=(event, event)
        )
