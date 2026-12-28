import json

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


def test_source_chain_metadata_is_persisted_and_recovered(tmp_path):
    processor, engine, script = setup_processor(tmp_path)
    tx_id = "ab" * 32
    event = incoming(
        event_id=f"{tx_id}:0",
        tx_id=tx_id,
        block_hash="cd" * 32,
        block_height=500_000,
        confirmations=12,
        output_index=0,
    )

    processor.process(event, script=script)

    record = json.loads((tmp_path / "state.jsonl").read_text().splitlines()[0])
    assert record["source_event"] == {
        "tx_id": tx_id,
        "chain": "ZeroChain",
        "network": "mainnet",
        "to_address": "t1contract",
        "asset": "ZER",
        "amount_units": 1500,
        "finalized": True,
        "block_hash": "cd" * 32,
        "block_height": 500_000,
        "confirmations": 12,
        "output_index": 0,
        "event_id": f"{tx_id}:0",
    }

    recovered = FileStateStore(tmp_path / "state.jsonl")
    assert recovered.snapshot("contract-A") == engine.store.snapshot("contract-A")
    assert recovered.has_processed("contract-A", f"{tx_id}:0")


def test_chain_event_id_must_bind_exact_transaction_output(tmp_path):
    processor, engine, script = setup_processor(tmp_path)
    tx_id = "ab" * 32
    event = incoming(
        event_id=f"{tx_id}:1",
        tx_id=tx_id,
        block_hash="cd" * 32,
        block_height=500_000,
        confirmations=12,
        output_index=0,
    )

    with pytest.raises(IncomingEventError, match="incoming_event_id_mismatch"):
        processor.process(event, script=script)

    assert engine.store.snapshot("contract-A") == {}


def test_partial_chain_metadata_is_rejected(tmp_path):
    processor, _, script = setup_processor(tmp_path)
    with pytest.raises(IncomingEventError, match="incoming_chain_metadata_invalid"):
        processor.process(incoming(block_hash="ab" * 32), script=script)
