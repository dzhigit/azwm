import pytest

from azvm.registry import ContractAddressRegistry, RegistryValidationError


def test_registry_maps_generated_addresses_to_one_contract(tmp_path):
    path = tmp_path / "addresses.jsonl"
    registry = ContractAddressRegistry(path)

    first = registry.register(
        contract_id="matrix-v1", chain="ZeroChain", network="mainnet",
        address="t1generatedA", signer_ref="signer:contracts:17",
    )
    second = registry.register(
        contract_id="matrix-v1", chain="ZeroChain", network="mainnet",
        address="t1generatedB", signer_ref="signer:contracts:18",
    )

    assert first["status"] == "registered"
    assert second["status"] == "registered"
    assert registry.resolve(
        chain="ZeroChain", network="mainnet", address="t1generatedA"
    )["contract_id"] == "matrix-v1"
    assert len(registry.addresses_for("matrix-v1")) == 2


def test_registry_rejects_address_reassignment(tmp_path):
    registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    registry.register(
        contract_id="contract-A", chain="ZeroChain", network="mainnet",
        address="t1same",
    )
    with pytest.raises(RegistryValidationError, match="address_already_registered"):
        registry.register(
            contract_id="contract-B", chain="ZeroChain", network="mainnet",
            address="t1same",
        )


def test_registry_registration_is_idempotent(tmp_path):
    registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    args = dict(
        contract_id="contract-A", chain="ZeroChain", network="mainnet",
        address="t1same", signer_ref="signer:contracts:1",
    )
    assert registry.register(**args)["status"] == "registered"
    assert registry.register(**args)["status"] == "duplicate"


def test_registry_separates_chain_and_network_namespaces(tmp_path):
    registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    registry.register(
        contract_id="zero-main", chain="ZeroChain", network="mainnet",
        address="same-address",
    )
    registry.register(
        contract_id="zero-test", chain="ZeroChain", network="testnet",
        address="same-address",
    )
    assert registry.resolve(
        chain="ZeroChain", network="testnet", address="same-address"
    )["contract_id"] == "zero-test"


def test_registry_recovers_from_journal(tmp_path):
    path = tmp_path / "addresses.jsonl"
    registry = ContractAddressRegistry(path)
    registry.register(
        contract_id="contract-A", chain="ZeroChain", network="mainnet",
        address="t1same",
    )
    recovered = ContractAddressRegistry(path)
    assert recovered.resolve(
        chain="ZeroChain", network="mainnet", address="t1same"
    )["contract_id"] == "contract-A"


def test_registry_fails_closed_on_truncated_journal(tmp_path):
    path = tmp_path / "addresses.jsonl"
    path.write_text('{"contract_id":"contract-A"', encoding="utf-8")
    with pytest.raises(RuntimeError, match="address_registry_truncated:1"):
        ContractAddressRegistry(path)


def test_registry_rejects_empty_signer_reference(tmp_path):
    registry = ContractAddressRegistry(tmp_path / "addresses.jsonl")
    with pytest.raises(RegistryValidationError, match="signer_reference_invalid"):
        registry.register(
            contract_id="contract-A", chain="ZeroChain", network="mainnet",
            address="t1same", signer_ref="",
        )


def test_registry_fails_closed_after_uncertain_fsync_and_recovers(tmp_path, monkeypatch):
    import os
    import azvm.registry as registry_module

    path = tmp_path / "addresses.jsonl"
    registry = ContractAddressRegistry(path)
    original_fsync = os.fsync

    def fsync_then_fail(fd):
        original_fsync(fd)
        raise OSError("simulated_registry_fsync_failure")

    monkeypatch.setattr(registry_module.os, "fsync", fsync_then_fail)
    with pytest.raises(OSError, match="simulated_registry_fsync_failure"):
        registry.register(
            contract_id="contract-A",
            chain="ZeroChain",
            network="mainnet",
            address="t1same",
        )

    with pytest.raises(RuntimeError, match="address_registry_uncertain_restart_required"):
        registry.resolve(chain="ZeroChain", network="mainnet", address="t1same")
    with pytest.raises(RuntimeError, match="address_registry_uncertain_restart_required"):
        registry.register(
            contract_id="contract-A",
            chain="ZeroChain",
            network="mainnet",
            address="t1same",
        )

    monkeypatch.setattr(registry_module.os, "fsync", original_fsync)
    recovered = ContractAddressRegistry(path)
    assert recovered.resolve(
        chain="ZeroChain", network="mainnet", address="t1same"
    )["contract_id"] == "contract-A"
