import pytest

from azvm.events import (
    IncomingEventError,
    IncomingEventProcessor,
    VerifiedIncomingEvent,
)
from azvm.matrix import FileStateStore, MatrixEngine
from azvm.registry import ContractAddressRegistry


PAY_ALL_CONTRACT = """
function execute(input)
    return {
        accepted = true,
        allocations = {
            { recipient = "recipient-A", asset = input.event.asset,
              amount_units = input.event.amount_units }
        },
        state_updates = { last_tx = input.event.tx_id }
    }
end
"""


def setup_processor(tmp_path, script=PAY_ALL_CONTRACT):
    registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    registry.register(
        contract_id="contract-A",
        chain="ZeroChain",
        network="mainnet",
        address="t1contract",
    )
    engine = MatrixEngine(FileStateStore(tmp_path / "state.jsonl"))
    return IncomingEventProcessor(registry, engine), engine, script


def incoming(**overrides):
    values = dict(
        event_id="tx-1:out-0",
        tx_id="tx-1",
        chain="ZeroChain",
        network="mainnet",
        to_address="t1contract",
        asset="ZER",
        amount_units=1500,
        finalized=True,
    )
    values.update(overrides)
    return VerifiedIncomingEvent(**values)


def test_verified_incoming_event_routes_to_registered_contract(tmp_path):
    processor, engine, script = setup_processor(tmp_path)
    result = processor.process(incoming(), script=script)

    assert result["status"] == "processed"
    assert result["state"]["balance:ZER:recipient-A"] == 1500
    assert result["state"]["last_tx"] == "tx-1"
    assert engine.store.has_processed("contract-A", "tx-1:out-0")


def test_incoming_event_requires_finality(tmp_path):
    processor, _, script = setup_processor(tmp_path)
    with pytest.raises(IncomingEventError, match="incoming_event_not_finalized"):
        processor.process(incoming(finalized=False), script=script)


def test_incoming_event_requires_registered_address(tmp_path):
    processor, _, script = setup_processor(tmp_path)
    with pytest.raises(IncomingEventError, match="contract_address_unknown"):
        processor.process(incoming(to_address="t1unknown"), script=script)


def test_contract_cannot_allocate_more_than_verified_incoming_amount(tmp_path):
    too_much = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "recipient-A", asset = input.event.asset,
                  amount_units = input.event.amount_units + 1 }
            },
            state_updates = {}
        }
    end
    """
    processor, engine, _ = setup_processor(tmp_path)
    with pytest.raises(IncomingEventError, match="matrix_allocation_exceeds_budget"):
        processor.process(incoming(), script=too_much)
    assert not engine.store.has_processed("contract-A", "tx-1:out-0")
    assert engine.store.snapshot("contract-A") == {}


def test_contract_cannot_allocate_unfunded_asset(tmp_path):
    wrong_asset = """
    function execute(input)
        return {
            accepted = true,
            allocations = {
                { recipient = "recipient-A", asset = "ALT",
                  amount_units = 1 }
            },
            state_updates = {}
        }
    end
    """
    processor, _, _ = setup_processor(tmp_path)
    with pytest.raises(IncomingEventError, match="matrix_allocation_exceeds_budget"):
        processor.process(incoming(), script=wrong_asset)


def test_incoming_event_processing_is_idempotent(tmp_path):
    processor, engine, script = setup_processor(tmp_path)
    first = processor.process(incoming(), script=script)
    second = processor.process(incoming(), script=script)

    assert first["status"] == "processed"
    assert second == {"status": "duplicate", "event_id": "tx-1:out-0"}
    assert engine.store.snapshot("contract-A")["balance:ZER:recipient-A"] == 1500
