# ZeroChain contract transaction chain: implementation boundary

Status: stateless transaction-chain reader implemented; full matrix semantic interpreter remains in progress.

## Non-negotiable rule

ZeroChain is the database. Each contract's own canonical transaction sequence is its complete history and sole source of truth.

AZVM does not maintain a second ledger, participant database, FIFO journal, payout history, retired-address registry, state snapshot, permanent cursor, or state commitment database. Do not introduce a MatrixStateProvider that serves a separately stored projection. Do not require a local/indexer database to make contract execution correct.

A disposable explorer/index may help locate candidate transactions, but it is only an accelerator. It must never be required for correctness and must never override direct canonical-chain verification.

## Execution model

For each contract execution:

1. Read the canonical ZeroChain block range from the contract activation boundary through the confirmed tip.
2. Select transactions whose complete metadata identifies this exact contract. A matching text marker alone is not enough.
3. Validate canonical inclusion, contract ID, operation, version, sequence, exact outputs, and sender authority where required.
4. Interpret the contract's transactions in canonical order, using only temporary working variables.
5. Apply the contract's rules to the candidate transaction.
6. If accepted, construct the next transaction with the contract's operation marker, sequence, flags/triggers, and actual outputs.
7. Once confirmed, the transaction becomes a new fact in the contract chain. The next execution reads it from ZeroChain again.

No replay journal exists outside the chain. Temporary memory is discarded after execution.

## Implemented read-only primitives

- `azvm/chain_reader.py` reads verbose canonical ZeroChain blocks and rechecks block hashes and parent links.
- `azvm/chain_scan.py` parses block transactions, inputs, outputs, and OP_RETURN payloads.
- `azvm/contract_transaction.py` extracts a transaction for one exact contract ID across operation types. It is a parser only, not proof of canonicality or authorization.
- `azvm/contract_transaction_history.py` re-reads the activation-to-confirmed-tip range in bounded chunks, filters the contract's own transactions, preserves canonical block/transaction order, checks range completeness and parent links, rechecks every height against the active chain after replay, and verifies the confirmed tip did not change. The caller must pin activation to the exact confirmed REGISTER txid and transaction index in the first block; contract-looking markers earlier in that same block are excluded. It retains each operation's sequence metadata; sequence validation belongs to operation-specific verifiers. It stores no cursor or history.
- `azvm/contract_registration_anchor.py` verifies the REGISTER policy commitment and sender authorization from the chain. It rechecks every height in the registration search range and the confirmed tip both after scanning and after signer authorization. Marker parsing is scoped to the exact target contract ID: unrelated contract markers, including multiple unrelated markers in one transaction, do not affect this contract's scan. Malformed or ambiguous markers that claim this exact contract still fail closed.
- `azvm/contract_event_payout_linker.py` pairs a confirmed `PAYOUT` with the earlier `EVENT` that shares its contract ID, protocol version, and event sequence. It rejects orphan payouts, duplicate sequence use, duplicate txids, and payout-before-event ordering. An `EVENT` without a `PAYOUT` is not treated as a completed payment. This proves linkage only; it does not yet interpret payout output roles or matrix participant progress.

The history reader requires the caller to supply the real activation block, its canonical parent hash, and the exact REGISTER transaction identity and transaction index within that block. It verifies that the pinned transaction is a version-1, sequence-1 REGISTER for this contract and excludes all earlier transactions in the activation block, preventing copied pre-registration markers from being replayed as contract history. The separate registration-anchor verifier remains responsible for proving the REGISTER policy commitment, contract output, sender authorization, and canonical inclusion. The reader does not discover or invent activation values. It is currently a read-only primitive, not yet connected to Lua execution or payout construction.

## Matrix 1-3-9

The confirmed transaction chain must encode enough facts to derive enrollment/FIFO order, referrer allocation, actual payout recipients and amounts, each participant's confirmed payout count, and retirement after payout 40.

A proposed allocation, local payout intent, Lua result, OP_RETURN marker alone, explorer row, or unconfirmed transaction is not a completed payout. Only the confirmed transaction's actual relevant output counts.

Unchanged economics:
- Mint: 150 units;
- referrer: 15 units;
- matrix budget: up to 135 units;
- FIFO;
- levels: 1 × 5, 3 × 10, 9 × 15, 27 × 35;
- permanent exit after 40 confirmed payouts.

## Remaining protocol gap

`contracts/matrix_139.lua` currently accepts a caller-supplied `state` object. `azvm/matrix.py` currently persists that object and related records through `FileStateStore`. These are prototype/test mechanisms only, not the production truth model. They must not be used as fallback when ZeroChain reads fail.

The complete transaction-chain reader and EVENT/PAYOUT sequence linker now exist as read-only primitives. The current code inspection narrows the gap:

- The existing `EVENT` router recognizes one contract marker and one registered-contract output. It records that output's address and amount, but does not put the payer/participant or referrer into `ContractEventCandidate`.
- The current wire-operation list does not define a separate `MINT` operation. In the prototype path, the 150-unit Mint is expected to arrive as a qualifying `EVENT` deposit; the exact on-chain rule distinguishing it from other `EVENT` calls is not yet complete.
- `getblockdeltas` can expose transparent input prevout addresses. The existing authorizer uses them to check the contract's registered signer allowlist; that is not yet a rule assigning the Mint participant or referrer.
- The OP_RETURN envelope explicitly says an `EVENT` and its resulting `PAYOUT` share contract ID, protocol version, and event sequence. The new linker enforces that relation and requires the PAYOUT to follow the EVENT.
- The `PAYOUT` transaction exposes actual outputs, but the current protocol docs do not define which output is the 15-unit referrer allocation versus a matrix payout. Amount 15 is ambiguous because it is also the level-3 payout amount. Output order/role must not be guessed.
- The Lua prototype receives `event.participant` and `event.referrer` from caller-supplied input. Those values are not proven by the current on-chain event envelope.
- The repository currently contains synthetic `ScannedTransaction` test fixtures, not captured raw ZeroChain block/transaction responses for an actual matrix Mint and its PAYOUT. No live testnet transaction layout has been demonstrated.

The current transaction protocol and real fixtures still need to establish exactly how confirmed transactions encode:
- participant enrollment and referrer identity;
- the distinction between a qualifying Mint and unrelated transfers;
- which PAYOUT outputs are referrer allocations versus matrix participant payouts, and how those outputs bind to ordered recipients and amounts;
- how contract sequence and operation metadata are bound to the outputs and sender authority.

Do not invent state roots, snapshots, an external state database, or extra wire fields as a shortcut. If a required fact is absent from the agreed transaction format, document that exact gap before proposing a protocol change. Do not connect this reader to the old stateful MatrixEngine as if that made it blockchain-first.

## Reorganization and failure behavior

- Only canonical transactions meeting the confirmation threshold are interpreted.
- Verify parent links, block hashes, transaction identities, exact outputs, sequence, and sender authority.
- If the chain changes during replay, discard temporary interpretation and retry from canonical ZeroChain data.
- If a complete canonical sequence cannot be established, do not execute the next operation.
- After restart, read the chain again. There is no local history to restore.

## Explicitly rejected

- Any authoritative local or remote ledger/database for contract state.
- Persistent FIFO projections or retired-address tables.
- State snapshots/commitments as independent truth.
- Permanent local event cursors or sequence journals.
- Making correctness depend on an explorer/index service.
- Falling back to `FileStateStore` when ZeroChain is unavailable.

No economics changes, production deployment, signing, or broadcasting of real payouts are authorized by this document.
