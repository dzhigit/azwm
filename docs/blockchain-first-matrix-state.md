# AZVM blockchain-first contract execution

Status: current architectural rule. The contract's own canonical ZeroChain transaction sequence is the sole source of truth.

## Contract-specific transaction chain

Each registered contract has its own logical chain of transactions inside ZeroChain. It is the ordered set of canonical ZeroChain transactions that belong to that contract under the contract protocol.

The contract does not maintain a separate ledger, accounting database, event journal, participant registry, payout history, permanent tombstone table, or authoritative cursor. AZVM does not mirror the contract's history.

For every new candidate operation, AZVM reads and validates the contract's relevant confirmed transactions, interprets the facts recorded by them, applies the contract rules, and determines whether the candidate is allowed to become the next transaction in that contract's chain.

## Execution cycle

1. Identify the registered contract and locate its associated transactions.
2. Validate canonical-chain inclusion, contract ID, operation, version, sequence, exact outputs, and required sender authority.
3. Interpret confirmed transactions as facts. A payout is established by its actual confirmed outputs, not by an intent, local response, or marker alone.
4. Apply the contract's deterministic rules to the contract-specific transaction sequence to derive the facts needed for the next decision.
5. Validate the next candidate against those rules.
6. If valid, construct the next ZeroChain transaction and put the contract's own protocol metadata in it: operation marker, sequence, flags, triggers, and other fields only where the agreed protocol defines them.
7. After canonical confirmation, that transaction becomes part of the contract's transaction chain. The next execution reads the chain again.

The chain records what happened. The contract's rules interpret those transactions and constrain what may happen next. AZVM does not separately persist the result as its own accounting entry.

## Contract metadata

Agreed marker family:

`ALTYN:CONTRACT:<OPERATION>:<CONTRACT_ID>:<VERSION>:<SEQUENCE>`

Operations include `DEPLOY`, `UPDATE`, `CALL`, `EVENT`, `PAYOUT`, `STATE`, `CLOSE`, `REGISTER`, `VERIFY`, and `REVOKE`.

Metadata, flags, and triggers help locate and interpret contract transactions. They are not a second ledger and are not proof by themselves of ownership, authorization, payment, or canonical confirmation. Validate the transaction, its exact outputs, chain inclusion, and authority.

Explorer indexing is separate. An explorer may display arbitrary transactions with similar markers; that does not make them part of a contract's transaction chain and does not trigger AZVM execution.

## AZVM memory boundary

Allowed:
- temporary data for the current execution;
- immutable contract code and configuration;
- optional disposable caches that can be reconstructed from ZeroChain and never override it.

Not allowed as authoritative state:
- local matrix queue or completed-address registry;
- cumulative accounting or payout journal;
- locally authoritative event history or sequence cursor;
- snapshots that override the canonical transaction chain after restart or reorganization.

After restart, AZVM reads the contract's chain again. A stale index, incomplete scan, ambiguous transaction, or reorganization must be handled by re-reading/revalidating canonical ZeroChain data, not by falling back to local history.

## 1-3-9 matrix

The current `contracts/matrix_139.lua` and `azvm/matrix.py` are prototype/test machinery. They currently pass a state object to Lua and persist updates in `FileStateStore`. That implementation is not the agreed production architecture and must not be treated as a blockchain-backed matrix.

Production participant progress, FIFO order, enrollment, and retirement must be interpreted from the contract's confirmed transaction sequence and actual payout outputs. A participant is retired when the 40th payout is confirmed in that sequence, not because AZVM wrote a local tombstone.

The economic rules remain unchanged:
- Mint: 150 units;
- referrer: 15 units;
- matrix budget: up to 135 units;
- FIFO;
- levels: 1 × 5, 3 × 10, 9 × 15, 27 × 35;
- permanent exit after 40 confirmed payouts.

## Implementation boundary

The published ZeroChain inspection RPCs and Insight indexes are useful for locating and checking transactions, but current research has not established a native matrix state endpoint or all deployed node capabilities. This is an implementation gap, not permission to invent a parallel local ledger.

Next engineering task: specify and test the exact semantics for identifying a contract's transactions and reconstructing the matrix rules from their confirmed facts. Start with read-only transaction fixtures and a chain interpreter. Do not introduce a separate state provider/database, state commitment protocol, or local cursor unless a specific missing protocol requirement is first demonstrated and explicitly agreed.

Do not change matrix economics, deploy production, or sign/broadcast real payouts as part of this work.
