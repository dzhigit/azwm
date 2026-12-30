# AZVM test matrix

This matrix follows the address-first execution contract. It distinguishes
synthetic AZVM-side tests from the live ZeroChain integration, which is not
implemented yet.

## Required behavior and current tests

| Invariant | Current test coverage | Test type |
|---|---|---|
| A delivered output is routed by its registered ZeroChain address, without requiring an OP_RETURN marker. | `tests/test_contract_ingress.py::test_routes_registered_address_without_any_marker` | Unit |
| An OP_RETURN marker does not trigger execution or select a contract. | `tests/test_contract_ingress.py::test_marker_does_not_trigger_or_change_address_routing`; `tests/test_contract_output.py::test_incoming_route_ignores_unregistered_address_and_op_return_marker` | Unit + synthetic HTTP |
| An unregistered address is ignored, even if the transaction contains a contract marker. | `tests/test_contract_ingress.py::test_unregistered_transaction_is_ignored_even_with_contract_marker` | Unit |
| Each registered output is routed to its own contract. | `tests/test_contract_ingress.py::test_multiple_registered_outputs_are_delivered_independently`; `tests/test_contract_output.py::test_incoming_route_executes_each_registered_output_for_its_contract` | Unit + synthetic HTTP |
| Only the ACTIVE approved version executes. | `tests/test_contract_ingress_executor.py::test_executes_exact_active_source_with_address_routed_transaction`; `test_does_not_execute_without_active_approved_version`; `tests/test_contract_output.py::test_incoming_route_returns_conflict_for_inactive_contract` | Unit + synthetic HTTP |
| The exact version used by Lua is the version written into the outgoing marker. | `tests/test_contract_ingress_executor.py::test_executes_exact_active_source_with_address_routed_transaction`; `tests/test_contract_output.py::test_incoming_route_executes_active_lua_and_returns_labeled_transaction` | Unit + synthetic HTTP |
| ZeroChain sequence is required and passed unchanged to Lua and the marker. | `tests/test_contract_output.py::test_incoming_route_requires_zerochain_sequence`; `test_incoming_route_executes_active_lua_and_returns_labeled_transaction` | Synthetic HTTP |
| Lua outputs become the prepared ZeroChain outputs plus the canonical explorer marker. | `tests/test_contract_output.py::test_incoming_route_executes_active_lua_and_returns_labeled_transaction` | Synthetic HTTP |
| AZVM returns a prepared request only; it does not sign or broadcast. | `tests/test_contract_output.py::test_incoming_route_executes_active_lua_and_returns_labeled_transaction` | Synthetic HTTP |
| Lua timeout is returned as an execution error rather than an unhandled server error. | `tests/test_contract_output.py::test_incoming_route_maps_lua_timeout_to_execution_timeout` | Synthetic HTTP |
| Missing approved source is reported as a service-side failure. | `tests/test_contract_output.py::test_incoming_route_returns_service_error_when_approved_source_is_missing` | Synthetic HTTP |

| Host handoff forwards the canonical transaction to AZVM and only passes prepared requests to the ZeroChain callback. | `tests/test_zerochain_azvm_adapter.py::test_delivers_confirmed_transaction_and_submits_each_prepared_request`; malformed response and envelope tests in the same file | Adapter unit |

## ZeroChain node interface research

The source-level ZMQ/RPC findings and remaining live-integration requirements are recorded in [`ZEROCHAIN_NODE_HANDOFF.md`](ZEROCHAIN_NODE_HANDOFF.md). In particular, the node's 4-byte ZMQ publisher counter is not a durable contract operation sequence and must not be passed through as AZVM `sequence`.

## Explicitly not covered yet

- A live ZeroChain node event source calling the host handoff adapter with confirmed canonical transactions.
- Chain inclusion, confirmation depth, and canonical-chain checks by ZeroChain.
- A concrete ZeroChain submit callback performing funding, signing, submission, broadcast, and confirmation of outgoing prepared requests.
- End-to-end retry/idempotency behavior between the host adapter and ZeroChain.
- Production deployment and persistent multi-process operation.

The HTTP and host-handoff tests construct synthetic transactions and exercise the AZVM route and adapter boundary.
They are not evidence of live blockchain connectivity. ZeroChain remains
responsible for validating incoming transactions and signing/broadcasting
outgoing ones; the missing host adapter must connect those responsibilities
to this API without moving chain validation or wallet custody into AZVM.

## CI interpretation

The repository's full CI suite also contains tests for older subsystems,
including the legacy Matrix event engine and registration-anchor scanner.
A green full-suite result means those tests passed too; it does not by itself
prove live ZeroChain integration. Use the invariant matrix above to assess the
current address-first execution path separately.
