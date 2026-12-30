# AZVM contract transaction chain: source of truth

Status: architectural correction. This document supersedes the earlier proposal to introduce a matrix state provider, FIFO projection, state commitment, or a local/indexed participant ledger.

## Core rule

Every contract has its own logical transaction chain inside ZeroChain: the canonical ZeroChain transactions that belong to that contract, identified and validated under the contract protocol.

That contract-specific transaction sequence is the only source of truth for the contract. The contract does not maintain its own accounting system, ledger, event journal, participant database, payout history, permanent tombstone registry, or authoritative cursor.

AZVM is an executor, not an accounting database. For each new candidate transaction, it reads the relevant canonical transactions belonging to that contract, interprets the facts they record, applies the contract's rules, and decides whether the next transaction is valid.

## Transaction-driven operation

1. Locate transactions associated with the registered contract.
2. Validate their canonical-chain inclusion and the contract protocol fields: contract ID, operation, version, sequence, outputs, and sender authority where required.
3. Interpret confirmed transactions as facts. For the 1-3-9 matrix, actual confirmed payout outputs are the evidence that a participant received a payment; a proposed payout or an AZVM response is not evidence of payment.
4. Derive the contract's current logical state from those facts by applying the contract's deterministic rules in transaction order.
5. Apply those rules to the next candidate transaction.
6. If valid, construct the next transaction with the contract's own metadata: operation marker, sequence/trigger/flags and any protocol-defined data.
7. Once confirmed on ZeroChain, that transaction becomes part of the contract's transaction chain and can be interpreted on the next execution.

The chain records what happened. The contract rules interpret those records and constrain what may happen next. AZVM does not separately record the result as its own accounting entry.

## Metadata is navigation and protocol, not a second ledger

The agreed marker family is:

`ALTYN:CONTRACT:<OPERATION>:<CONTRACT_ID>:<VERSION>:<SEQUENCE>`

Operations include `DEPLOY`, `UPDATE`, `CALL`, `EVENT`, `PAYOUT`, `STATE`, `CLOSE`, `REGISTER`, `VERIFY`, and `REVOKE`.

The contract may put flags, triggers, operation identifiers, and compact protocol data into its own transactions. These fields help identify and interpret contract activity. A marker alone is not proof of contract ownership, authorization, successful payment, or canonical confirmation. The transaction, its exact outputs, chain inclusion, and required authority checks must be validated.

An explorer may index and display arbitrary matching markers, including unrelated or spam-like transactions. Display or indexing does not make a transaction part of a contract's chain and does not cause execution.

## What AZVM may keep

- Temporary data needed while processing the current candidate.
- Reusable code and immutable contract configuration.
- Optional disposable caches or indexes that can be reconstructed from ZeroChain and are never authoritative.

What AZVM must not keep as truth:

- A local matrix queue or completed-address registry.
- A cumulative payout/accounting journal.
- A locally authoritative event history or sequence cursor.
- A snapshot that can override the canonical transaction chain after restart or reorganization.

After restart, AZVM derives the contract's state again from its ZeroChain transaction chain. A cache miss, stale index, incomplete scan, ambiguous transaction, or reorganization must not be silently treated as valid state.

## 1-3-9 matrix implications

The current `contracts/matrix_139.lua` file is a deterministic first-pass test contract. It accepts `state.matrix_queue`, `state.completed_addresses`, and cumulative counters as input and returns updated copies. That shape is a test harness convenience; it is not the production persistence architecture and must not be promoted into a local AZVM ledger or a separate state-provider database.

The existing economic rules remain unchanged:

- Mint: 150 units.
- Referrer allocation: 15 units.
- Matrix budget: up to 135 units.
- FIFO order.
- Payout levels: 1 × 5, 3 × 10, 9 × 15, 27 × 35.
- Permanent retirement after 40 confirmed payouts.

For a production chain-driven implementation, participant progress is interpreted from the contract's confirmed transaction sequence and actual payout outputs. Retirement is derived from the 40th confirmed payout, not from a local tombstone map. FIFO position and eligibility must likewise be derivable from the contract's confirmed transaction protocol.

## Engineering boundary

Do not introduce a `MatrixStateProvider`, local participant projection, state commitment scheme, snapshot journal, or permanent local cursor as a substitute for the contract's ZeroChain transaction chain.

Before implementing the production matrix interpreter, specify the exact transaction semantics needed to reconstruct FIFO enrollment/order, participant payout progress, referrer allocation, and retirement from the contract's own confirmed transactions. Then implement a read-only chain interpreter and tests against transaction fixtures, including restart/replay and reorganization cases.

Do not invent additional on-chain fields or a new commitment protocol before establishing that the existing contract transaction protocol requires them. Do not change the 1-3-9 economics or broadcast/approve real payouts as part of this work.
