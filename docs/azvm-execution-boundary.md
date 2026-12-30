# AZVM execution boundary

## Roles

- Contract approval is an admission-time decision made by AltynGroup. Approval binds an exact immutable source version. Approval does not promise that the contract's business logic is correct.
- AZVM executes the rules of the active approved version. It does not re-audit the contract's economics or replay the contract's full history during each execution.
- ZeroChain records the resulting transactions. OP_RETURN contract markers are descriptive/indexing metadata, not commands, execution triggers, or proof of authorization.

## Incoming transaction path

1. The host/node integration delivers a transaction to AZVM.
2. AZVM resolves each registered recipient output address to its contract. Address ownership, not OP_RETURN, selects the contract.
3. The transaction and the exact payment output are passed to that contract's Lua entrypoint.
4. Lua applies the approved contract rules and returns a result.
5. The host's transaction-output path serializes the result into a ZeroChain transaction and submits it.

A transaction may contain no marker, an unrelated marker, or malformed marker bytes; none of those facts changes address routing. The complete transaction's output scripts are passed through as opaque input data so contract logic may interpret descriptive metadata if its approved rules require it.

## Implemented core

- `ContractTransactionIngress` routes an already-delivered parsed transaction by registered output address. It does not scan blocks or parse OP_RETURN.
- `ApprovedContractTransactionExecutor` selects the immutable ACTIVE source version and invokes an injected Lua executor with the delivered transaction data.
- Both components are stateless with respect to contract history. They do not create a ledger, event journal, queue, or persistent contract state.

## Remaining integration work

These components are execution primitives, not a live ZeroChain integration. The repository still needs a real host/node delivery adapter that supplies incoming transactions, and an output adapter that constructs, signs through the authorized wallet boundary, and submits result transactions. Neither adapter is implied by the unit tests. The existing admin-only `POST /contracts/{contract_id}/events` matrix endpoint remains a separate prototype path; it is not the production ingress path and must not be represented as one.

Confirmation policy and transaction authenticity belong to the trusted host/node boundary and the approved protocol contract for ingress. The ingress router itself deliberately does not scan historical blocks or claim finality.

## Explicit non-goals

- No historical contract audit in AZVM.
- No block-wide OP_RETURN discovery as an execution trigger.
- No parallel contract ledger or persistent runtime state.
- No automatic correction or re-interpretation of an approved contract's business rules.
