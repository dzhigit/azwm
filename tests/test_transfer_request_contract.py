from pathlib import Path

from fastapi.testclient import TestClient

from azvm.app import app

client = TestClient(app)

TRANSFER_REQUEST_CONTRACT = (
    Path(__file__).resolve().parents[1]
    / "contracts"
    / "examples"
    / "transfer_request.lua"
).read_text(encoding="utf-8")


def test_transfer_request_contract_accepts_structurally_valid_request():
    response = client.post(
        "/execute",
        json={
            "script": TRANSFER_REQUEST_CONTRACT,
            "input": {
                "from": "sender-address",
                "to": "recipient-address",
                "amount": 12.5,
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["result"] == {
        "valid": True,
        "from": "sender-address",
        "to": "recipient-address",
        "amount": 12.5,
        "status": "ready_for_transfer",
    }


def test_transfer_request_contract_rejects_invalid_sender():
    for sender in (None, "", "   ", 123):
        response = client.post(
            "/execute",
            json={
                "script": TRANSFER_REQUEST_CONTRACT,
                "input": {"from": sender, "to": "recipient-address", "amount": 1},
            },
        )
        assert response.status_code == 200
        assert response.json()["result"] == {
            "valid": False,
            "error": "from_must_be_non_empty_string",
        }


def test_transfer_request_contract_rejects_invalid_recipient():
    for recipient in (None, "", "   ", 123):
        response = client.post(
            "/execute",
            json={
                "script": TRANSFER_REQUEST_CONTRACT,
                "input": {"from": "sender-address", "to": recipient, "amount": 1},
            },
        )
        assert response.status_code == 200
        assert response.json()["result"] == {
            "valid": False,
            "error": "to_must_be_non_empty_string",
        }


def test_transfer_request_contract_rejects_same_sender_and_recipient():
    response = client.post(
        "/execute",
        json={
            "script": TRANSFER_REQUEST_CONTRACT,
            "input": {"from": "same-address", "to": "same-address", "amount": 1},
        },
    )

    assert response.status_code == 200
    assert response.json()["result"] == {
        "valid": False,
        "error": "from_and_to_must_differ",
    }


def test_transfer_request_contract_rejects_invalid_amount():
    for amount in (None, 0, -1, "10"):
        response = client.post(
            "/execute",
            json={
                "script": TRANSFER_REQUEST_CONTRACT,
                "input": {
                    "from": "sender-address",
                    "to": "recipient-address",
                    "amount": amount,
                },
            },
        )
        assert response.status_code == 200
        assert response.json()["result"] == {
            "valid": False,
            "error": "amount_must_be_positive_finite_number",
        }
