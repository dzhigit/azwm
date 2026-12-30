import pytest
from types import SimpleNamespace

from azvm.contract_event_execution_gate import (
    ContractEventExecutionGate,
    ContractEventExecutionGateError,
)
from azvm.contract_event_router import ContractEventCandidate
from azvm.contract_event_verifier import VerifiedContractEvent


CONTRACT = "MATRIX_139"


def candidate(sequence, tx_char, *, height=None):
    return ContractEventCandidate(
        contract_id=CONTRACT,
        protocol_version=1,
        sequence=sequence,
        operation="EVENT",
        event_id=f"{tx_char * 64}:0",
        txid=tx_char * 64,
        output_index=0,
        recipient="Zcontract",
        amount_units=150,
        chain="ZeroChain",
        network="testnet",
        block_height=height if height is not None else 10 + sequence - 1,
        block_hash=f"{(height if height is not None else 10 + sequence - 1):064x}",
        transaction_index=0,
    )


class FakeVerifier:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def verify(self, item):
        self.calls.append(item)
        if self.error:
            raise self.error
        return VerifiedContractEvent(item, confirmations=4)


class FakeHistory:
    def __init__(self, events, verification_error=None, tip_sequence=None):
        self.events = tuple(events)
        self.reader = FakeBlockReader(self.events)
        self.min_confirmations = 2
        self.verifier = FakeVerifier(verification_error)
        self.calls = []
        self.tip_sequence = list(tip_sequence or [])
        self.tip_calls = 0
        self.default_tip = (
            self.events[-1].candidate.block_height if self.events else 10
        )

    def confirmed_tip_height(self):
        index = self.tip_calls
        self.tip_calls += 1
        if self.tip_sequence:
            return self.tip_sequence[min(index, len(self.tip_sequence) - 1)]
        return self.default_tip

    def load(self, **kwargs):
        self.calls.append(kwargs)
        return self.events



class FakeBlockReader:
    def __init__(self, events):
        self.events = tuple(events)

    def get_block_by_hash(self, block_hash, *, min_confirmations):
        event = next(item.candidate for item in self.events if item.candidate.block_hash == block_hash)
        return SimpleNamespace(
            block_hash=event.block_hash,
            height=event.block_height,
            transactions=(SimpleNamespace(txid=event.txid),),
        )


class FakePolicyRegistry:
    def resolve(self, *, contract_id, chain, network):
        return {
            "schema_version": 1,
            "policy_version": 1,
            "mode": "ALL_INPUTS_P2PKH_ALLOWLIST",
            "policy_hash": "a" * 64,
            "contract_id": contract_id,
            "chain": chain,
            "network": network,
            "authorized_signer_addresses": ("signer-address",),
        }


class FakeDeltasReader:
    def get_block_deltas(self, block_hash):
        return SimpleNamespace(block_hash=block_hash)


def fake_policy_anchor_verifier(candidate, policy):
    return (
        policy.get("policy_hash") == "a" * 64
        and policy.get("contract_id") == candidate.contract_id
        and policy.get("chain") == candidate.chain
        and policy.get("network") == candidate.network
    )


class FakeSenderAuthorizer:
    def __init__(self):
        self.calls = []

    def authorize_candidate(self, candidate, block_deltas, transaction, *, authorized_signer_addresses):
        self.calls.append((candidate, block_deltas, transaction, authorized_signer_addresses))


def authorized_gate(history):
    authorizer = FakeSenderAuthorizer()
    gate = ContractEventExecutionGate(
        history,
        sender_authorizer=authorizer,
        signer_policy_registry=FakePolicyRegistry(),
        insight_deltas_reader=FakeDeltasReader(),
        policy_anchor_verifier=fake_policy_anchor_verifier,
    )
    return gate, authorizer


def verified(item):
    return VerifiedContractEvent(item, confirmations=4)


def test_runs_effect_after_history_sequence_and_final_verification():
    first = candidate(1, "a")
    history = FakeHistory([verified(first)])
    gate, authorizer = authorized_gate(history)
    calls = []

    result = gate.run_if_authorized(
        first,
        start_height=10,
        end_height=10,
        expected_previous_hash="0" * 64,
        effect=lambda event: calls.append(event.candidate.event_id) or "committed",
    )

    assert result == "committed"
    assert calls == [first.event_id]
    assert len(history.verifier.calls) == 2
    assert len(authorizer.calls) == 1
    assert history.calls == [{
        "contract_id": CONTRACT,
        "start_height": 10,
        "end_height": 10,
        "expected_previous_hash": "0" * 64,
    }]


def test_does_not_run_effect_when_candidate_is_not_current_chain_tip():
    first = candidate(1, "a")
    second = candidate(2, "b")
    history = FakeHistory([verified(first), verified(second)])
    calls = []

    with pytest.raises(ContractEventExecutionGateError, match="not_chain_tip"):
        ContractEventExecutionGate(history).run_if_authorized(
            first,
            start_height=10,
            end_height=11,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert calls == []
    assert history.verifier.calls == []


def test_does_not_run_effect_when_candidate_is_not_in_rebuilt_history():
    item = candidate(1, "a")
    other = candidate(1, "b")
    history = FakeHistory([verified(other)])
    calls = []

    with pytest.raises(ContractEventExecutionGateError, match="not_in_canonical_history"):
        ContractEventExecutionGate(history).run_if_authorized(
            item,
            start_height=10,
            end_height=10,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert calls == []


def test_final_reorg_check_blocks_effect():
    item = candidate(1, "a")
    history = FakeHistory(
        [verified(item)],
        verification_error=ValueError("zerochain_block_not_canonical"),
    )
    calls = []
    gate, authorizer = authorized_gate(history)

    with pytest.raises(ContractEventExecutionGateError, match="not_canonical"):
        gate.run_if_authorized(
            item,
            start_height=10,
            end_height=10,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert len(history.verifier.calls) == 1
    assert calls == []


def test_sequence_gap_blocks_effect():
    second = candidate(2, "b")
    history = FakeHistory([verified(second)])
    calls = []

    with pytest.raises(ContractEventExecutionGateError, match="contract_event_sequence_gap"):
        ContractEventExecutionGate(history).run_if_authorized(
            second,
            start_height=10,
            end_height=11,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert calls == []
    assert history.verifier.calls == []



def test_tip_change_after_final_verification_blocks_effect():
    item = candidate(1, "a")
    history = FakeHistory([verified(item)], tip_sequence=[10, 10, 11])
    calls = []
    gate, authorizer = authorized_gate(history)

    with pytest.raises(ContractEventExecutionGateError, match="tip_changed_before_effect"):
        gate.run_if_authorized(
            item,
            start_height=10,
            end_height=10,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    # The tip-change guard fires after the first final EVENT verification,
    # before the second verification that follows REGISTER revalidation.
    assert len(history.verifier.calls) == 1
    assert calls == []


def test_rejects_stale_end_height_before_scanning():
    item = candidate(1, "a")
    history = FakeHistory([verified(item)])
    calls = []

    with pytest.raises(ContractEventExecutionGateError, match="tip_not_current"):
        ContractEventExecutionGate(history).run_if_authorized(
            item,
            start_height=10,
            end_height=9,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert history.calls == []
    assert history.verifier.calls == []



def test_rejects_async_effect_before_chain_reads():
    item = candidate(1, "a")
    history = FakeHistory([verified(item)])
    calls = []

    async def effect(event):
        calls.append(event)

    with pytest.raises(ContractEventExecutionGateError, match="effect_must_be_synchronous"):
        ContractEventExecutionGate(history).run_if_authorized(
            item,
            start_height=10,
            end_height=10,
            expected_previous_hash="0" * 64,
            effect=effect,
        )

    assert history.tip_calls == 0
    assert history.calls == []
    assert calls == []


def test_sender_authorization_is_mandatory_before_effect():
    item = candidate(1, "a")
    history = FakeHistory([verified(item)])
    calls = []

    with pytest.raises(
        ContractEventExecutionGateError,
        match="contract_event_sender_authorization_unconfigured",
    ):
        ContractEventExecutionGate(history).run_if_authorized(
            item,
            start_height=10,
            end_height=10,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert calls == []
    assert len(history.verifier.calls) == 0


def test_chain_anchor_is_required_for_signer_policy():
    history = FakeHistory([verified(candidate(1, "a"))])

    with pytest.raises(
        ValueError,
        match="contract_event_sender_authorization_dependencies_incomplete",
    ):
        ContractEventExecutionGate(
            history,
            sender_authorizer=FakeSenderAuthorizer(),
            signer_policy_registry=FakePolicyRegistry(),
            insight_deltas_reader=FakeDeltasReader(),
        )





def test_same_height_event_reorg_during_register_recheck_blocks_effect():
    item = candidate(1, "a")
    history = FakeHistory([verified(item)])
    calls = []

    class ReorgOnSecondVerification(FakeVerifier):
        def verify(self, candidate):
            self.calls.append(candidate)
            if len(self.calls) == 2:
                raise ValueError("zerochain_block_not_canonical")
            return VerifiedContractEvent(candidate, confirmations=4)

    history.verifier = ReorgOnSecondVerification()
    gate, _ = authorized_gate(history)

    with pytest.raises(
        ContractEventExecutionGateError,
        match="zerochain_block_not_canonical",
    ):
        gate.run_if_authorized(
            item,
            start_height=10,
            end_height=10,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert len(history.verifier.calls) == 2
    assert calls == []

def test_registration_anchor_is_rechecked_after_final_event_verification():
    item = candidate(1, "a")
    history = FakeHistory([verified(item)])
    calls = []
    anchor_calls = 0

    def changing_anchor(candidate, policy):
        nonlocal anchor_calls
        anchor_calls += 1
        return anchor_calls == 1

    gate = ContractEventExecutionGate(
        history,
        sender_authorizer=FakeSenderAuthorizer(),
        signer_policy_registry=FakePolicyRegistry(),
        insight_deltas_reader=FakeDeltasReader(),
        policy_anchor_verifier=changing_anchor,
    )

    with pytest.raises(
        ContractEventExecutionGateError,
        match="contract_event_signer_policy_anchor_changed_before_effect",
    ):
        gate.run_if_authorized(
            item,
            start_height=10,
            end_height=10,
            expected_previous_hash="0" * 64,
            effect=lambda event: calls.append(event),
        )

    assert anchor_calls == 2
    assert len(history.verifier.calls) == 1
    assert calls == []
