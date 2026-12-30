import json

import pytest

from azvm.contract_signer_policy import (
    ContractSignerPolicyError,
    ContractSignerPolicyRegistry,
)

CONTRACT = "ALTYN:CONTRACT:MATRIX_139"
SIGNERS = ("1D25AuthorizedSigner111111111111111",)


def register(registry, signers=SIGNERS, *, chain="ZeroChain", network="testnet"):
    return registry.register(
        contract_id=CONTRACT,
        chain=chain,
        network=network,
        authorized_signer_addresses=signers,
    )


def test_policy_registers_canonical_hash_and_recovers(tmp_path):
    path = tmp_path / "signer-policies.jsonl"
    registry = ContractSignerPolicyRegistry(path)

    result = register(registry)
    policy = result["policy"]
    assert result["status"] == "registered"
    assert policy["schema_version"] == 1
    assert policy["policy_version"] == 1
    assert policy["mode"] == "ALL_INPUTS_P2PKH_ALLOWLIST"
    assert policy["authorized_signer_addresses"] == list(SIGNERS)
    assert len(policy["policy_hash"]) == 64

    recovered = ContractSignerPolicyRegistry(path)
    assert recovered.resolve(
        contract_id=CONTRACT, chain="ZeroChain", network="testnet"
    ) == policy


def test_identical_policy_registration_is_idempotent(tmp_path):
    registry = ContractSignerPolicyRegistry(tmp_path / "policies.jsonl")
    assert register(registry)["status"] == "registered"
    assert register(registry)["status"] == "duplicate"


def test_policy_is_immutable_for_contract_identity(tmp_path):
    registry = ContractSignerPolicyRegistry(tmp_path / "policies.jsonl")
    register(registry)

    with pytest.raises(
        ContractSignerPolicyError, match="contract_signer_policy_immutable"
    ):
        register(registry, ("1D25DifferentSigner111111111111111",))


def test_policy_is_bound_to_chain_and_network(tmp_path):
    registry = ContractSignerPolicyRegistry(tmp_path / "policies.jsonl")
    register(registry)

    with pytest.raises(
        ContractSignerPolicyError, match="contract_signer_policy_network_mismatch"
    ):
        registry.resolve(
            contract_id=CONTRACT, chain="ZeroChain", network="mainnet"
        )


@pytest.mark.parametrize(
    "signers",
    [
        (),
        ("",),
        (" signer ",),
        ("one", "one"),
        "not-a-sequence",
        None,
        tuple(f"signer-{index}" for index in range(65)),
    ],
)
def test_invalid_signer_lists_are_rejected(tmp_path, signers):
    registry = ContractSignerPolicyRegistry(tmp_path / "policies.jsonl")
    with pytest.raises(ContractSignerPolicyError):
        register(registry, signers)


def test_recovery_rejects_tampered_policy_hash(tmp_path):
    path = tmp_path / "policies.jsonl"
    registry = ContractSignerPolicyRegistry(path)
    register(registry)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["authorized_signer_addresses"] = ["1D25Attacker111111111111111111111"]
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="contract_signer_policy_invalid:1"):
        ContractSignerPolicyRegistry(path)


def test_recovery_rejects_truncated_journal(tmp_path):
    path = tmp_path / "policies.jsonl"
    path.write_text('{"contract_id":"truncated"', encoding="utf-8")
    with pytest.raises(RuntimeError, match="contract_signer_policy_truncated:1"):
        ContractSignerPolicyRegistry(path)


def test_recovery_rejects_boolean_schema_version(tmp_path):
    path = tmp_path / "policies.jsonl"
    registry = ContractSignerPolicyRegistry(path)
    register(registry)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["schema_version"] = True
    path.write_text(json.dumps(record) + "\\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="contract_signer_policy_invalid:1"):
        ContractSignerPolicyRegistry(path)
