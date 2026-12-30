from azvm.chain_scan import ScannedInput, ScannedOutput, ScannedTransaction
from azvm.contract_ingress import ContractTransactionIngress
from azvm.contract_ingress_executor import ApprovedContractTransactionExecutor
from azvm.contract_lifecycle import ContractLifecycleRegistry
from azvm.contract_source_store import ContractSourceStore
from azvm.registry import ContractAddressRegistry


CONTRACT_ID = "SIMPLE_CONTRACT"
ADDRESS = "ZcontractAddress"
TXID = "a" * 64
SOURCE = "function execute(input) return { accepted = true, amount = input.delivery.amount_units } end"


def test_executes_exact_active_source_with_address_routed_transaction(tmp_path):
    sources = ContractSourceStore(tmp_path / "sources")
    stored = sources.put(SOURCE)
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    lifecycle.register_version(
        contract_id=CONTRACT_ID,
        version="1",
        source_sha=stored["source_sha"],
        artifact_sha="b" * 40,
    )
    lifecycle.transition(contract_id=CONTRACT_ID, version="1", status="VERIFYING")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1", status="APPROVED")
    lifecycle.transition(contract_id=CONTRACT_ID, version="1", status="ACTIVE")

    addresses = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    addresses.register(
        contract_id=CONTRACT_ID,
        chain="ZeroChain",
        network="testnet",
        address=ADDRESS,
    )
    tx = ScannedTransaction(
        txid=TXID,
        inputs=(ScannedInput("c" * 64, 0, False),),
        outputs=(
            ScannedOutput(0, 150, "76a914" + "11" * 20 + "88ac", ADDRESS),
            # Opaque OP_RETURN bytes are passed through, not parsed as a trigger.
            ScannedOutput(1, 0, "6a01ff", None),
        ),
    )
    delivery = ContractTransactionIngress(
        addresses, chain="ZeroChain", network="testnet"
    ).route(
        tx,
        sequence=77,
        contract_context_by_id={
            CONTRACT_ID: {
                "confirmed_transactions": [
                    {"txid": "1" * 64, "height": 90, "operation": "MINT", "amount_units": 150}
                ],
                "history_source": "zerochain_canonical",
            }
        },
    )[0]

    observed = {}

    def execute_lua(source, input_data):
        observed["source"] = source
        observed["input"] = input_data
        return {"accepted": True, "amount": input_data["delivery"]["amount_units"]}

    executor = ApprovedContractTransactionExecutor(
        lifecycle, sources, execute_lua
    )

    executed_version, result = executor.execute_with_version(delivery)

    assert executed_version == "1"
    assert result == {"accepted": True, "amount": 150}
    assert executor.execute(delivery) == result
    assert observed["source"] == SOURCE
    assert observed["input"]["contract_id"] == CONTRACT_ID
    assert observed["input"]["sequence"] == 77
    assert observed["input"]["contract_context"]["history_source"] == "zerochain_canonical"
    assert observed["input"]["contract_context"]["confirmed_transactions"][0]["height"] == 90
    assert observed["input"]["event_id"] == f"{TXID}:0"
    assert observed["input"]["delivery"] == {
        "output_index": 0,
        "recipient": ADDRESS,
        "amount_units": 150,
    }
    assert observed["input"]["transaction"]["outputs"][1]["script_hex"] == "6a01ff"


def test_does_not_execute_without_active_approved_version(tmp_path):
    sources = ContractSourceStore(tmp_path / "sources")
    lifecycle = ContractLifecycleRegistry(tmp_path / "lifecycle.jsonl")
    addresses = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    addresses.register(
        contract_id=CONTRACT_ID,
        chain="ZeroChain",
        network="testnet",
        address=ADDRESS,
    )
    tx = ScannedTransaction(
        txid=TXID,
        inputs=(),
        outputs=(ScannedOutput(0, 1, "76a914" + "11" * 20 + "88ac", ADDRESS),),
    )
    delivery = ContractTransactionIngress(
        addresses, chain="ZeroChain", network="testnet"
    ).route(tx)[0]

    called = []
    executor = ApprovedContractTransactionExecutor(
        lifecycle, sources, lambda source, data: called.append((source, data))
    )

    import pytest
    from azvm.contract_ingress_executor import ContractIngressExecutionError

    with pytest.raises(ContractIngressExecutionError, match="contract_not_active"):
        executor.execute(delivery)
    assert called == []
