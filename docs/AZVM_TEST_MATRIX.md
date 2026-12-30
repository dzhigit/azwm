# AZVM test matrix

This matrix follows the address-first execution contract. It distinguishes
synthetic AZVM-side tests, mocked host-pipeline tests, and live ZeroChain
integration, which is not yet configured against a production node.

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
| The ZeroChain adapter forwards a confirmed transaction to AZVM and passes prepared requests to the injected host callback. | `tests/test_zerochain_azvm_adapter.py::test_delivers_confirmed_transaction_and_submits_each_prepared_request`; malformed response and envelope tests in the same file | Adapter unit |
| A hashblock notification is decoded and never reused as contract sequence. | `tests/test_zerochain_zmq_events.py`; `tests/test_zerochain_host_worker.py` | Host unit |
| RPC block retrieval checks hash, confirmation floor, and active-chain hash mapping before handoff. | `tests/test_zerochain_block_reader.py::test_reader_fetches_hashblock_notification_and_checks_active_chain` and rejection tests | RPC reader unit |
| Authenticated JSON-RPC transport works with the canonical block reader. | `tests/test_zerochain_rpc_client.py::test_rpc_transport_plugs_into_reader_and_checks_canonical_block` | Mocked integration |
| ZMQ → RPC → AZVM → host submission callback is wired end-to-end, including optional canonical history context. | `tests/test_zerochain_host_runtime.py::test_host_runtime_composes_zmq_rpc_azvm_and_submit_callback`; `tests/test_zerochain_host_worker.py::test_hashblock_worker_forwards_host_supplied_canonical_contract_history`; `tests/test_contract_ingress_executor.py::test_executes_exact_active_source_with_address_routed_transaction` | Mocked integration + Lua input |

| The 1–3–9 payout arithmetic (150 Mint, 15 referrer, FIFO 5/10/15/35 ladder, 40 payouts) is exercised as a draft simulator only. | `tests/test_matrix_139.py`; `tests/test_matrix_139_http_flow.py` | Legacy FileStateStore/MatrixEngine simulation; NOT chain-only production coverage |

## ZeroChain node interface research

The source-level ZMQ/RPC findings and remaining live-integration requirements
are recorded in [ZEROCHAIN_NODE_HANDOFF.md](ZEROCHAIN_NODE_HANDOFF.md). The
1–3–9 contract migration gates are recorded in
[MATRIX_139_CHAIN_MIGRATION.md](MATRIX_139_CHAIN_MIGRATION.md).
The node's 4-byte ZMQ publisher counter is not a durable contract operation
sequence and must not be passed through as AZVM `sequence`.

## Explicitly not covered yet

- A live connection to the target ZeroChain node using its deployed revision,
  configured ZMQ endpoint, and RPC credentials.
- The production chain-derived contract sequence policy.
- A production 1–3–9 Lua reducer deriving queue/progress solely from canonical ZeroChain history. The existing matrix_139.lua remains a legacy arithmetic simulator and must not be activated.
- A concrete ZeroChain submit callback performing funding, signing, submission,
  broadcast, and confirmation of outgoing prepared requests.
- Durable reconnect recovery and end-to-end retry/idempotency behavior.
- Live verification that the configured Insight address-history index is
  complete for the contract addresses and required historical range. The
  provider is implemented and tests canonical RPC verification, pagination,
  unconfirmed filtering, and no future-transaction leakage; deployed index
  completeness still needs a live check. AZVM must not create a local ledger,
  event journal, or competing state store.
- Production deployment and persistent multi-process operation.

The host pipeline tests use mocked RPC/ZMQ responses and synthetic
transactions. They prove the composition and validation boundaries, not live
blockchain connectivity. ZeroChain remains responsible for incoming
transaction validation and outgoing wallet custody/signing/broadcast.

## CI interpretation

The repository's full CI suite also contains tests for older subsystems,
including the legacy Matrix event engine and registration-anchor scanner.
A green full-suite result means those tests passed too; it does not by itself
prove live ZeroChain integration. Use the invariant matrix above to assess the
current address-first execution path separately.
