import os
from pathlib import Path

os.environ["AZVM_ENABLE_RAW_EXECUTE"] = "true"

from fastapi.testclient import TestClient

from azvm.app import ContractEventRequest, app

client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "service": "azvm-runtime",
        "version": "0.1.0",
    }


def test_execute_lua_with_json_input():
    response = client.post(
        "/execute",
        json={
            "script": "function execute(input) return { total = input.amount * 2, source = input_json } end",
            "input": {"amount": 21},
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["result"]["total"] == 42
    assert '"amount":21' in payload["result"]["source"]
    assert payload["logs"] == []


def test_execute_returns_json_array():
    response = client.post(
        "/execute",
        json={"script": "function execute(input) return { 'alpha', 'beta', 'gamma' } end"},
    )

    assert response.status_code == 200
    assert response.json()["result"] == ["alpha", "beta", "gamma"]


def test_restricted_lua_globals_are_unavailable():
    response = client.post(
        "/execute",
        json={
            "script": (
                "function execute(input) return { io = io == nil, os = os == nil, "
                "package = package == nil, debug = debug == nil, "
                "require = require == nil, load = load == nil } end"
            )
        },
    )

    assert response.status_code == 200
    assert response.json()["result"] == {
        "io": True,
        "os": True,
        "package": True,
        "debug": True,
        "require": True,
        "load": True,
    }


def test_python_bridge_is_unavailable():
    response = client.post(
        "/execute",
        json={"script": "function execute(input) return python == nil end"},
    )

    assert response.status_code == 200
    assert response.json()["result"] is True


def test_boolean_table_keys_are_serialized_as_objects():
    response = client.post(
        "/execute",
        json={"script": "function execute(input) return { [true] = 'enabled' } end"},
    )

    assert response.status_code == 200
    assert response.json()["result"] == {"true": "enabled"}


def test_instruction_limit_is_enforced():
    response = client.post(
        "/execute",
        json={"script": "function execute(input) while true do end end"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "instruction_limit_exceeded"


def test_script_size_limit_is_enforced():
    from azvm.app import MAX_SCRIPT_BYTES

    response = client.post(
        "/execute",
        json={"script": " " * (MAX_SCRIPT_BYTES + 1)},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "script_too_large"


def test_input_size_limit_is_enforced():
    from azvm.app import MAX_INPUT_BYTES

    response = client.post(
        "/execute",
        json={"script": "function execute(input) return true end", "input": {"value": "x" * MAX_INPUT_BYTES}},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "input_too_large"


def test_non_finite_json_numbers_are_rejected_before_lua_execution():
    for value in ("NaN", "Infinity", "-Infinity"):
        response = client.post(
            "/execute",
            content=(
                '{"script":"function execute(input) return true end",'
                f'"input":{{"amount":{value}}}}}'
            ),
            headers={"content-type": "application/json"},
        )

        assert response.status_code == 422
        assert response.json()["detail"] == "invalid_json_number"


def test_invalid_request_is_rejected():
    response = client.post("/execute", json={"input": {}})

    assert response.status_code == 422

def test_execution_is_rejected_when_runtime_is_at_capacity(monkeypatch):
    import threading
    import azvm.app as azvm

    monkeypatch.setattr(azvm, "_execution_slots", threading.BoundedSemaphore(0))

    response = client.post(
        "/execute",
        json={"script": "function execute(input) return true end"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "runtime_busy"
    assert response.headers["retry-after"] == "1"

def test_cyclic_lua_result_is_rejected():
    response = client.post(
        "/execute",
        json={"script": "function execute(input) local value = {}; value.self = value; return value end"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "lua_execution_failed"


def test_excessively_deep_lua_result_is_rejected():
    nested = "function execute(input) return " + ("{" * 18) + "1" + ("}" * 18) + " end"
    response = client.post("/execute", json={"script": nested})

    assert response.status_code == 422
    assert response.json()["detail"] == "lua_execution_failed"


def test_lua_result_item_limit_is_enforced():
    response = client.post(
        "/execute",
        json={
            "script": (
                "function execute(input) local result = {}; "
                "for i = 1, 2001 do result[i] = i end; "
                "return result end"
            )
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "lua_execution_failed"



def test_contract_execute_entrypoint_receives_input():
    response = client.post(
        "/execute",
        json={
            "script": (
                "function execute(input) "
                "return { message = 'Hello, AltynGroup!', "
                "amount = input.amount } end"
            ),
            "input": {"amount": 42},
        },
    )

    assert response.status_code == 200
    assert response.json()["result"] == {
        "message": "Hello, AltynGroup!",
        "amount": 42,
    }


def test_contract_without_execute_entrypoint_is_rejected():
    response = client.post(
        "/execute",
        json={"script": "local message = 'Hello, AltynGroup!'"},
    )

    assert response.status_code == 422




TRANSFER_AMOUNT_CONTRACT = (
    Path(__file__).resolve().parents[1]
    / "contracts"
    / "examples"
    / "transfer_amount.lua"
).read_text(encoding="utf-8")


def test_transfer_amount_contract_accepts_positive_amount():
    response = client.post(
        "/execute",
        json={"script": TRANSFER_AMOUNT_CONTRACT, "input": {"amount": 12.5}},
    )

    assert response.status_code == 200
    assert response.json()["result"] == {
        "valid": True,
        "amount": 12.5,
        "status": "ready_for_transfer",
    }


def test_transfer_amount_contract_rejects_invalid_amounts():
    for input_data in ({}, {"amount": 0}, {"amount": -1}, {"amount": "10"}):
        response = client.post(
            "/execute",
            json={"script": TRANSFER_AMOUNT_CONTRACT, "input": input_data},
        )
        assert response.status_code == 200
        assert response.json()["result"] == {
            "valid": False,
            "error": "amount_must_be_positive_finite_number",
        }



def test_raw_execute_is_disabled_without_explicit_development_flag(monkeypatch):
    monkeypatch.delenv("AZVM_ENABLE_RAW_EXECUTE", raising=False)
    response = client.post(
        "/execute",
        json={"script": "function execute(input) return true end"},
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "raw_execute_disabled"

def test_contract_event_request_accepts_allocation_budget_at_asset_limit():
    from azvm.matrix import MAX_ALLOCATION_BUDGET_ASSETS

    budget = {
        f"ASSET-{index}": 1
        for index in range(MAX_ALLOCATION_BUDGET_ASSETS)
    }
    request = ContractEventRequest.model_validate({
        "event_id": "event-budget-limit",
        "event": {},
        "allocation_budget": budget,
    })
    assert request.allocation_budget == budget


def test_contract_event_request_rejects_too_many_allocation_budget_assets():
    import pytest
    from pydantic import ValidationError

    budget = {f"ASSET-{index}": 1 for index in range(65)}
    with pytest.raises(ValidationError):
        ContractEventRequest.model_validate({
            "event_id": "event-budget-limit",
            "event": {},
            "allocation_budget": budget,
        })

