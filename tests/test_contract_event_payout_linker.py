import pytest

from azvm.chain_scan import ScannedInput, ScannedOutput, ScannedTransaction
from azvm.contract_transaction import extract_contract_transaction
from azvm.contract_transaction_history import LocatedContractTransaction
from azvm.contract_event_payout_linker import (
    ContractEventPayoutLinkError,
    link_contract_events_to_payouts,
)


CONTRACT = "MATRIX_139"


def located(tx_char, operation, sequence, *, version=1, height=10, index=0):
    payload = f"ALTYN:CONTRACT:{operation}:{CONTRACT}:{version}:{sequence}".encode()
    marker = ScannedOutput(
        1, 0, "6a" + bytes([len(payload)]).hex() + payload.hex(), None
    )
    payment = ScannedOutput(
        0, 150, "76a914" + "11" * 20 + "88ac", "t1recipient"
    )
    raw = ScannedTransaction(
        tx_char * 64,
        (ScannedInput("ff" * 32, 0, False),),
        (payment, marker),
    )
    parsed = extract_contract_transaction(raw, contract_id=CONTRACT)
    assert parsed is not None
    return LocatedContractTransaction(
        block_height=height,
        block_hash=f"{height + 1:064x}",
        transaction_index=index,
        transaction=parsed,
    )


def test_links_event_and_payout_by_contract_version_and_sequence():
    event = located("a", "EVENT", 7, height=10)
    payout = located("b", "PAYOUT", 7, height=11)

    pairs = link_contract_events_to_payouts([event, payout])

    assert len(pairs) == 1
    assert pairs[0].contract_id == CONTRACT
    assert pairs[0].protocol_version == 1
    assert pairs[0].sequence == 7
    assert pairs[0].event == event
    assert pairs[0].payout == payout


def test_does_not_pair_different_operation_sequences_or_versions():
    history = [
        located("a", "EVENT", 7, version=1),
        located("b", "PAYOUT", 8, version=1, height=11),
        located("c", "PAYOUT", 7, version=2, height=12),
    ]

    with pytest.raises(
        ContractEventPayoutLinkError,
        match="contract_event_payout_orphan_payout",
    ):
        link_contract_events_to_payouts(history)


def test_event_without_payout_is_not_a_completed_payment():
    event = located("a", "EVENT", 7)

    assert link_contract_events_to_payouts([event]) == ()


def test_rejects_payout_that_precedes_its_event():
    payout = located("a", "PAYOUT", 7, height=10)
    event = located("b", "EVENT", 7, height=10, index=1)

    with pytest.raises(
        ContractEventPayoutLinkError,
        match="contract_event_payout_order_invalid",
    ):
        link_contract_events_to_payouts([payout, event])


@pytest.mark.parametrize(
    ("history", "error"),
    [
        (
            [located("a", "EVENT", 7), located("b", "EVENT", 7, height=11)],
            "contract_event_payout_duplicate_event_sequence",
        ),
        (
            [located("a", "EVENT", 7), located("b", "PAYOUT", 7, height=11),
             located("c", "PAYOUT", 7, height=12)],
            "contract_event_payout_duplicate_payout_sequence",
        ),
        (
            [located("a", "EVENT", 7), located("a", "PAYOUT", 7, height=11)],
            "contract_event_payout_duplicate_txid",
        ),
    ],
)
def test_rejects_ambiguous_history(history, error):
    with pytest.raises(ContractEventPayoutLinkError, match=error):
        link_contract_events_to_payouts(history)
