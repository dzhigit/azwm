import json
import logging
import math
import multiprocessing
import threading
import time
import hmac
import os
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt
from lupa import LuaMemoryError, LuaRuntime

from .chain_scan import ScannedInput, ScannedOutput, ScannedTransaction
from .contract_ingress import ContractTransactionIngress
from .contract_ingress_executor import (
    ApprovedContractTransactionExecutor,
    ContractIngressExecutionError,
)
from .contract_lifecycle import ContractLifecycleError, ContractLifecycleRegistry
from .contract_output import ContractOutputError, build_transaction_request
from .contract_source_store import ContractSourceError, ContractSourceStore
from .registry import ContractAddressRegistry
from .matrix import (
    FileStateStore,
    MatrixEngine,
    MatrixValidationError,
    MAX_ALLOCATION_BUDGET_ASSETS,
)

logger = logging.getLogger("azvm")

app = FastAPI(title="AZVM Runtime", version="0.1.0")


@app.exception_handler(RequestValidationError)
async def request_validation_error_handler(request, exc):
    # Do not echo rejected input values: malformed Unicode (e.g. lone
    # surrogates) cannot be encoded by Starlette's default JSON response.
    errors = [
        {
            "loc": list(error.get("loc", ())),
            "msg": error.get("msg", "Invalid request"),
            "type": error.get("type", "validation_error"),
        }
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})

MAX_SCRIPT_BYTES = 64 * 1024
MAX_INPUT_BYTES = 64 * 1024
LUA_MEMORY_BYTES = 8 * 1024 * 1024
MAX_INSTRUCTIONS = 200_000
EXECUTION_TIMEOUT_SECONDS = 2.0
MAX_RESULT_DEPTH = 16
MAX_RESULT_ITEMS = 2_000
MAX_CONCURRENT_EXECUTIONS = 2
_execution_slots = threading.BoundedSemaphore(MAX_CONCURRENT_EXECUTIONS)


class ContractRegistrationRequest(BaseModel):
    contract_id: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=128)
    source_sha: str = Field(pattern=r"^[0-9a-f]{64}$")
    artifact_sha: str = Field(pattern=r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


class ContractTransitionRequest(BaseModel):
    status: str
    reason: str | None = Field(default=None, max_length=512)


class ContractSourceUploadRequest(BaseModel):
    source: str = Field(min_length=1, max_length=MAX_SCRIPT_BYTES)


class ContractEventRequest(BaseModel):
    event_id: str = Field(min_length=1, max_length=256)
    event: dict[str, Any] = Field(default_factory=dict)
    allocation_budget: dict[str, StrictInt] | None = Field(default=None, max_length=MAX_ALLOCATION_BUDGET_ASSETS)


class ExecuteRequest(BaseModel):
    script: str = Field(min_length=1)
    input: dict[str, Any] = Field(default_factory=dict)


class ContractAddressRequest(BaseModel):
    contract_id: str = Field(min_length=1, max_length=128)
    chain: str = Field(default="ZeroChain", min_length=1, max_length=64)
    network: str = Field(default_factory=lambda: os.environ.get("AZVM_ZEROCHAIN_NETWORK", "testnet"))
    address: str = Field(min_length=1, max_length=256)
    signer_ref: str | None = Field(default=None, max_length=256)


class IncomingTransactionRequest(BaseModel):
    txid: str = Field(min_length=64, max_length=64)
    sequence: StrictInt = Field(gt=0)
    inputs: list[dict[str, Any]] = Field(default_factory=list)
    outputs: list[dict[str, Any]] = Field(min_length=1)
    contract_context_by_id: dict[str, dict[str, Any]] = Field(default_factory=dict)


def lua_to_json(value, depth=0, seen=None, budget=None):
    if seen is None:
        seen = set()
    if budget is None:
        budget = [MAX_RESULT_ITEMS]

    if depth > MAX_RESULT_DEPTH:
        raise ValueError("result_too_deep")

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non_finite_number")
        return value

    if isinstance(value, tuple):
        budget[0] -= len(value)
        if budget[0] < 0:
            raise ValueError("result_too_large")
        return [lua_to_json(item, depth + 1, seen, budget) for item in value]

    if hasattr(value, "items"):
        identity = id(value)
        if identity in seen:
            raise ValueError("cyclic_result")
        seen.add(identity)
        items = list(value.items())
        budget[0] -= len(items)
        if budget[0] < 0:
            raise ValueError("result_too_large")

        keys = [key for key, _ in items]
        is_array = (
            all(type(key) is int and key >= 1 for key in keys)
            and len(keys) == max(keys, default=0)
            and len(keys) <= MAX_RESULT_ITEMS
        )
        if is_array:
            result = [None] * len(keys)
            for key, item in items:
                result[key - 1] = lua_to_json(item, depth + 1, seen, budget)
        else:
            result = {
                ("true" if key is True else "false" if key is False else str(key)):
                    lua_to_json(item, depth + 1, seen, budget)
                for key, item in items
            }
        seen.remove(identity)
        return result

    raise ValueError("unsupported_result_type")


def python_to_lua(value, runtime, depth=0):
    if depth > MAX_RESULT_DEPTH:
        raise ValueError("input_too_deep")
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    table = runtime.table()
    if isinstance(value, list):
        for index, item in enumerate(value, start=1):
            if item is not None:
                table[index] = python_to_lua(item, runtime, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            if item is not None:
                table[str(key)] = python_to_lua(item, runtime, depth + 1)
    return table


def execute_lua(script: str, input_data: dict[str, Any]):
    runtime = LuaRuntime(
        max_memory=LUA_MEMORY_BYTES,
        register_eval=False,
        register_builtins=False,
        unpack_returned_tuples=True,
    )
    runtime.globals().input = python_to_lua(input_data, runtime)
    runtime.globals().input_json = json.dumps(
        input_data, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )

    runtime.execute(
        f"""
        local remaining = {MAX_INSTRUCTIONS}
        debug.sethook(function()
            remaining = remaining - 1000
            if remaining <= 0 then
                error("instruction_limit_exceeded", 0)
            end
        end, "", 1000)

        io = nil
        os = nil
        package = nil
        debug = nil
        python = nil
        coroutine = nil
        dofile = nil
        loadfile = nil
        load = nil
        require = nil
        collectgarbage = nil
        """
    )

    runtime.execute(script)
    entrypoint = runtime.globals().execute
    if entrypoint is None:
        raise ValueError("contract_entrypoint_missing")
    if not callable(entrypoint):
        raise ValueError("contract_entrypoint_invalid")
    return lua_to_json(entrypoint(runtime.globals().input))


def _lua_worker(script: str, input_data: dict[str, Any], output) -> None:
    try:
        output.send({"ok": True, "result": execute_lua(script, input_data)})
    except LuaMemoryError:
        logger.warning("AZVM Lua memory limit exceeded")
        output.send({"ok": False, "error": "memory_limit_exceeded"})
    except Exception as exc:
        message = str(exc).lower()
        if "instruction_limit_exceeded" in message:
            error = "instruction_limit_exceeded"
            logger.warning("AZVM Lua instruction limit exceeded")
        elif message in {"result_too_large", "result_too_deep"}:
            error = message
            logger.warning("AZVM Lua result limit exceeded: %s", error)
        else:
            error = "lua_execution_failed"
            logger.exception("AZVM Lua worker execution failed")
        output.send({"ok": False, "error": error})
    finally:
        output.close()


def execute_isolated(script, input_data):
    # A one-way Pipe avoids Queue's feeder thread and semaphore lifecycle.
    # The parent reads while the worker sends, so large results cannot fill
    # the pipe and deadlock the child during process shutdown.
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_lua_worker, args=(script, input_data, sender))
    started = False

    try:
        process.start()
        started = True
        sender.close()
        deadline = time.monotonic() + EXECUTION_TIMEOUT_SECONDS

        remaining = max(0.0, deadline - time.monotonic())
        if not receiver.poll(remaining):
            raise TimeoutError("execution_timeout")

        try:
            result = receiver.recv()
        except EOFError as exc:
            raise RuntimeError("runtime_process_failed") from exc

        process.join(max(0.0, deadline - time.monotonic()))
        if process.is_alive():
            raise TimeoutError("execution_timeout")
    finally:
        sender.close()
        receiver.close()
        if started:
            if process.is_alive():
                process.terminate()
            process.join()
            process.close()

    if not result["ok"]:
        raise ValueError(result["error"])
    return result["result"]


@app.get("/health")
def health():
    return {"ok": True, "service": "azvm-runtime", "version": "0.1.0"}


@app.post("/execute")
def execute(request: ExecuteRequest):
    if os.environ.get("AZVM_ENABLE_RAW_EXECUTE") != "true":
        raise HTTPException(status_code=404, detail="raw_execute_disabled")
    if len(request.script.encode("utf-8")) > MAX_SCRIPT_BYTES:
        raise HTTPException(status_code=413, detail="script_too_large")

    input_size = _json_size_bytes(request.input)
    if input_size > MAX_INPUT_BYTES:
        raise HTTPException(status_code=413, detail="input_too_large")

    if not _execution_slots.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="runtime_busy",
            headers={"Retry-After": "1"},
        )

    try:
        result = execute_isolated(request.script, request.input)
        return {"success": True, "result": result, "logs": []}
    except TimeoutError:
        raise HTTPException(status_code=422, detail="execution_timeout")
    except Exception as exc:
        message = str(exc)
        if message in {
            "instruction_limit_exceeded",
            "memory_limit_exceeded",
            "lua_execution_failed",
            "runtime_process_failed",
        }:
            raise HTTPException(status_code=422, detail=message)
        raise HTTPException(status_code=422, detail="lua_execution_failed")
    finally:
        _execution_slots.release()



_registry_path = os.environ.get("AZVM_CONTRACT_REGISTRY_PATH", "/tmp/azvm-contracts-lifecycle.jsonl")
_source_path = os.environ.get("AZVM_CONTRACT_SOURCES_PATH", "/tmp/azvm-contract-sources")
_state_path = os.environ.get("AZVM_MATRIX_STATE_PATH", "/tmp/azvm-matrix-state.jsonl")
contract_registry = ContractLifecycleRegistry(_registry_path)
contract_sources = ContractSourceStore(_source_path)
_address_registry_path = os.environ.get(
    "AZVM_CONTRACT_ADDRESSES_PATH", "/tmp/azvm-contract-addresses.jsonl"
)
contract_addresses = ContractAddressRegistry(_address_registry_path)
_zerochain_network = os.environ.get("AZVM_ZEROCHAIN_NETWORK", "testnet")
contract_ingress = ContractTransactionIngress(
    contract_addresses, chain="ZeroChain", network=_zerochain_network
)
contract_ingress_executor = ApprovedContractTransactionExecutor(
    contract_registry, contract_sources, execute_isolated
)
from .contract_executor import ActiveContractExecutor, ContractExecutionError

matrix_engine = MatrixEngine(FileStateStore(_state_path))
contract_executor = ActiveContractExecutor(matrix_engine, contract_registry, contract_sources)


def _json_size_bytes(value: Any) -> int:
    try:
        return len(
            json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="invalid_json_number") from exc


def require_admin(authorization: str | None) -> None:
    expected = os.environ.get("AZVM_ADMIN_TOKEN")
    if not expected:
        raise HTTPException(status_code=503, detail="contract_admin_not_configured")
    supplied = authorization or ""
    if not supplied.startswith("Bearer ") or not hmac.compare_digest(supplied[7:], expected):
        raise HTTPException(status_code=401, detail="unauthorized")


def require_host(authorization: str | None) -> None:
    expected = os.environ.get("AZVM_HOST_TOKEN")
    if not expected:
        raise HTTPException(status_code=503, detail="zerochain_host_not_configured")
    supplied = authorization or ""
    if not supplied.startswith("Bearer ") or not hmac.compare_digest(supplied[7:], expected):
        raise HTTPException(status_code=401, detail="unauthorized")


def lifecycle_http_error(exc: ContractLifecycleError) -> HTTPException:
    code = str(exc)
    if code == "contract_version_not_found":
        return HTTPException(status_code=404, detail=code)
    if code in {"contract_transition_invalid", "contract_version_already_active"}:
        return HTTPException(status_code=409, detail=code)
    return HTTPException(status_code=422, detail=code)


@app.post("/contracts/source")
def upload_contract_source(
    request: ContractSourceUploadRequest,
    authorization: str | None = Header(default=None),
):
    require_admin(authorization)
    try:
        return contract_sources.put(request.source)
    except ContractSourceError as exc:
        code = str(exc)
        status = 413 if code == "contract_source_too_large" else 422
        raise HTTPException(status_code=status, detail=code) from exc


@app.post("/contracts/{contract_id}/events")
def process_active_contract_event(
    contract_id: str,
    request: ContractEventRequest,
    authorization: str | None = Header(default=None),
):
    require_admin(authorization)
    input_size = _json_size_bytes(request.event)
    if input_size > MAX_INPUT_BYTES:
        raise HTTPException(status_code=413, detail="input_too_large")
    try:
        replayed = contract_executor.replay_event(
            contract_id,
            request.event_id,
            request.event,
            allocation_budget=request.allocation_budget,
        )
    except MatrixValidationError as exc:
        code = str(exc)
        status = 409 if code in {
            "event_id_payload_conflict", "event_id_legacy_unverifiable"
        } else 422
        raise HTTPException(status_code=status, detail=code) from exc
    if replayed is not None:
        return replayed
    if not _execution_slots.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="runtime_busy",
            headers={"Retry-After": "1"},
        )
    try:
        return contract_executor.process_event(
            contract_id,
            request.event_id,
            request.event,
            allocation_budget=request.allocation_budget,
        )
    except ContractExecutionError as exc:
        code = str(exc)
        status = 409 if code == "contract_not_active" else 422
        if code == "contract_source_not_found":
            status = 503
        raise HTTPException(status_code=status, detail=code) from exc
    except ContractLifecycleError as exc:
        raise lifecycle_http_error(exc) from exc
    except Exception as exc:
        code = str(exc)
        if code in {"event_id_payload_conflict", "event_id_legacy_unverifiable"}:
            raise HTTPException(status_code=409, detail=code) from exc
        if code in {
            "event_payload_invalid",
            "matrix_event_rejected",
            "matrix_result_invalid",
            "matrix_allocation_invalid",
            "matrix_recipient_invalid",
            "matrix_asset_invalid",
            "matrix_amount_units_invalid",
            "matrix_state_update_invalid",
            "matrix_allocation_budget_invalid",
            "matrix_allocation_exceeds_budget",
            "event_must_be_object",
        }:
            raise HTTPException(status_code=422, detail=code) from exc
        logger.exception("Active contract execution failed")
        raise HTTPException(status_code=422, detail="contract_execution_failed") from exc
    finally:
        _execution_slots.release()


@app.post("/contracts/register")
def register_contract(
    request: ContractRegistrationRequest,
    authorization: str | None = Header(default=None),
):
    require_admin(authorization)
    if not contract_sources.contains(request.source_sha):
        raise HTTPException(status_code=409, detail="contract_source_not_uploaded")
    try:
        return contract_registry.register_version(**request.model_dump())
    except ContractLifecycleError as exc:
        raise lifecycle_http_error(exc) from exc


@app.get("/contracts/{contract_id}/versions")
def list_contract_versions(contract_id: str):
    try:
        return {
            "contract_id": contract_id,
            "versions": contract_registry.versions(contract_id=contract_id),
        }
    except ContractLifecycleError as exc:
        raise lifecycle_http_error(exc) from exc


@app.get("/contracts/{contract_id}/{version}")
def get_contract_version(contract_id: str, version: str):
    try:
        contract = contract_registry.get(contract_id=contract_id, version=version)
    except ContractLifecycleError as exc:
        raise lifecycle_http_error(exc) from exc
    if contract is None:
        raise HTTPException(status_code=404, detail="contract_version_not_found")
    return contract


@app.post("/contracts/{contract_id}/{version}/status")
def update_contract_status(
    contract_id: str,
    version: str,
    request: ContractTransitionRequest,
    authorization: str | None = Header(default=None),
):
    require_admin(authorization)
    try:
        return contract_registry.transition(
            contract_id=contract_id,
            version=version,
            status=request.status,
            reason=request.reason,
        )
    except ContractLifecycleError as exc:
        raise lifecycle_http_error(exc) from exc

@app.post("/contracts/address")
def register_contract_address(
    request: ContractAddressRequest,
    authorization: str | None = Header(default=None),
):
    require_admin(authorization)
    return contract_addresses.register(**request.model_dump())


@app.post("/transactions/incoming")
def process_incoming_transaction(
    request: IncomingTransactionRequest,
    authorization: str | None = Header(default=None),
):
    """Receive a transaction already delivered by the authenticated ZeroChain host adapter."""
    require_host(authorization)
    try:
        transaction = ScannedTransaction(
            txid=request.txid,
            inputs=tuple(
                ScannedInput(
                    item.get("txid"),
                    item.get("output_index"),
                    item.get("coinbase", False),
                )
                for item in request.inputs
            ),
            outputs=tuple(
                ScannedOutput(
                    output_index=item["output_index"],
                    amount_units=item["amount_units"],
                    script_hex=item["script_hex"],
                    address=item.get("address"),
                )
                for item in request.outputs
            ),
        )
        context_size = _json_size_bytes(request.contract_context_by_id)
        if context_size > MAX_INPUT_BYTES:
            raise HTTPException(status_code=413, detail="contract_context_too_large")
        deliveries = contract_ingress.route(
            transaction,
            sequence=request.sequence,
            contract_context_by_id=request.contract_context_by_id,
        )
        results = []
        for delivery in deliveries:
            if not _execution_slots.acquire(blocking=False):
                raise HTTPException(
                    status_code=503,
                    detail="runtime_busy",
                    headers={"Retry-After": "1"},
                )
            try:
                executed_version, result = (
                    contract_ingress_executor.execute_with_version(delivery)
                )
            finally:
                _execution_slots.release()

            if not isinstance(result, dict) or result.get("accepted") is False or result.get("valid") is False:
                results.append({
                    "contract_id": delivery.contract_id,
                    "input_txid": delivery.txid,
                    "result": result,
                    "transaction_request": None,
                })
                continue

            transaction_request = build_transaction_request(
                contract_id=delivery.contract_id,
                version=executed_version,
                sequence=request.sequence,
                source_address=delivery.recipient,
                result=result,
                operation=result.get("operation", "PAYOUT"),
            )
            results.append({
                "contract_id": delivery.contract_id,
                "input_txid": delivery.txid,
                "result": result,
                "transaction_request": transaction_request,
            })
        return {"deliveries": results}
    except HTTPException:
        raise
    except ContractIngressExecutionError as exc:
        code = str(exc)
        if code == "contract_not_active":
            status = 409
        elif code in {
            "contract_source_not_found",
            "contract_source_hash_mismatch",
            "contract_source_encoding_invalid",
        }:
            status = 503
        else:
            status = 422
        raise HTTPException(status_code=status, detail=code) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=422, detail="execution_timeout") from exc
    except (KeyError, TypeError, ValueError, ContractOutputError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

