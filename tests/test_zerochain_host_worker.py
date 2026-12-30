from types import SimpleNamespace

import pytest

from azvm.chain_scan import (
    ScannedBlock,
    ScannedInput,
    ScannedOutput,
    ScannedTransaction,
)
from integrations.zerochain.host_worker import ZeroChainBlockHandoffWorker
from integrations.zerochain.zmq_events import HashBlockNotification


BLOCK_HASH = "a" * 64
TXID = "b" * 64


def _block():
    tx = ScannedTransaction(
        txid=TXID,
        inputs=(ScannedInput("c" * 64, 2, False),),
        outputs=(
            ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", "Zcontract"),
        ),
    )
    return ScannedBlock(BLOCK_HASH, 123, 4, "d" * 64, (tx,))


def test_hashblock_worker_fetches_canonical_block_and_hands_off_transaction():
    calls = []
    reader = SimpleNamespace(
        get_block_by_hash=lambda block_hash, min_confirmations: (
            calls.append((block_hash, min_confirmations)) or _block()
        )
    )

    class Adapter:
        def __init__(self):
            self.calls = []

        def process_confirmed_transaction(self, **kwargs):
            self.calls.append(kwargs)
            return [{"prepared": kwargs["txid"]}]

    adapter = Adapter()
    worker = ZeroChainBlockHandoffWorker(
        reader,
        adapter,
        lambda block, index, tx: block.height * 1000 + index + 1,
        min_confirmations=2,
    )
    result = worker.process_notification(HashBlockNotification(BLOCK_HASH, 999))

    assert calls == [(BLOCK_HASH, 2)]
    assert adapter.calls == [{
        "txid": TXID,
        "sequence": 123001,
        "inputs": [{"txid": "c" * 64, "output_index": 2}],
        "outputs": [{
            "output_index": 0,
            "amount_units": 150,
            "script_hex": "76a914" + "11" * 20 + "88ac",
            "address": "Zcontract",
        }],
    }]
    assert result == [{"prepared": TXID}]


def test_hashblock_worker_never_uses_zmq_publisher_sequence_as_contract_sequence():
    reader = SimpleNamespace(get_block_by_hash=lambda *_args, **_kwargs: _block())

    class Adapter:
        def process_confirmed_transaction(self, **kwargs):
            return [kwargs["sequence"]]

    worker = ZeroChainBlockHandoffWorker(
        reader,
        Adapter(),
        lambda block, index, tx: 123001,
    )
    result = worker.process_notification(HashBlockNotification(BLOCK_HASH, 7))

    assert result == [123001]


def test_hashblock_worker_rejects_missing_sequence_policy_result():
    reader = SimpleNamespace(get_block_by_hash=lambda *_args, **_kwargs: _block())
    adapter = SimpleNamespace(process_confirmed_transaction=lambda **_: [])
    worker = ZeroChainBlockHandoffWorker(reader, adapter, lambda *_: 0)

    with pytest.raises(ValueError, match="zerochain_sequence_provider_invalid"):
        worker.process_notification(HashBlockNotification(BLOCK_HASH, 1))



def test_hashblock_worker_forwards_host_supplied_canonical_contract_history():
    reader = SimpleNamespace(get_block_by_hash=lambda *_args, **_kwargs: _block())
    observed = []

    class Adapter:
        def process_confirmed_transaction(self, **kwargs):
            observed.append(kwargs)
            return []

    history = {
        "MATRIX_139": {
            "confirmed_transactions": [
                {"txid": "1" * 64, "height": 100, "operation": "MINT", "amount_units": 150}
            ],
            "history_source": "zerochain_canonical",
        }
    }
    worker = ZeroChainBlockHandoffWorker(
        reader,
        Adapter(),
        lambda *_: 123001,
        contract_context_provider=lambda block, tx: history,
    )

    worker.process_notification(HashBlockNotification(BLOCK_HASH, 7))

    assert observed[0]["contract_context_by_id"] == history



def test_hashblock_worker_omits_optional_history_when_no_provider_is_configured():
    reader = SimpleNamespace(get_block_by_hash=lambda *_args, **_kwargs: _block())
    observed = []

    class Adapter:
        def process_confirmed_transaction(self, **kwargs):
            observed.append(kwargs)
            return []

    worker = ZeroChainBlockHandoffWorker(
        reader,
        Adapter(),
        lambda *_: 123001,
    )
    worker.process_notification(HashBlockNotification(BLOCK_HASH, 7))

    assert "contract_context_by_id" not in observed[0]
