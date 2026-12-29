# Blockchain-first matrix state

Status: architecture decision / migration gate. This document does not change the
1-3-9 economic rules or authorize payouts.

## Decision

The ZeroChain canonical chain is the authority for confirmed Mint and matrix
distribution facts. AZVM local files are disposable projections/caches only.
A fresh AZVM instance must be able to reconstruct the same matrix state from
canonical chain data. Local storage must not be an independent ledger.

The amount of mandatory local state must not grow with the number of Mints.
The active projection may contain the current FIFO queue, per-member progress
needed by the contract, a bounded recent-event/idempotency window, and a chain
checkpoint. Historical facts remain on-chain.

## What the current implementation actually does

- `ZeroChainInsightAdapter` verifies one transparent incoming ZER output
  (txid:vout), recipient, amount, confirmations, block and main-chain status.
  It does not scan or decode a contract event journal.
- `IncomingEventProcessor` routes that verified deposit to the contract.
- `MatrixEngine` supplies `FileStateStore.snapshot()` to Lua as the state
  source of truth.
- `FileStateStore` replays an append-only local JSONL journal into memory and
  retains every processed event id, event result and payout intent. This grows
  with Mints, including on restart.
- Matrix allocations currently create `pending_review` payout intents. AZVM
  does not sign/broadcast them, and they are not confirmed ZeroChain
  distributions. Therefore today's chain data cannot prove those allocations.

Consequently, changing the current store to a small cache before the matrix
distribution facts are actually committed to ZeroChain would lose correctness.
It is explicitly forbidden to silently fall back to local history when chain
recovery fails.

## Verified ZeroChain transaction-data constraint

The public ZeroChain node source at
https://github.com/zerocurrencycoin/zero defines
`MAX_OP_RETURN_RELAY = 80` bytes and initializes
`nMaxDatacarrierBytes` from that value in `src/script/standard.h` and
`src/script/standard.cpp`. This is a relay/datacarrier policy limit in the
published source, not proof that every historical block or every deployed
node has identical policy settings. It does establish that a single ordinary
OP_RETURN is not a place to serialize four full addresses plus all Mint
metadata. The protocol must use transaction outputs and/or a compact
commitment with a separately verifiable event representation; it must not
pretend the complete matrix state fits in one memo.

The published explorer API describes address transaction pagination and
transaction lookup, but this alone does not prove that it provides a complete,
reorg-safe, efficiently pageable contract event stream. A direct full-node
RPC/indexing strategy still needs to be tested against the deployed ZeroChain
version and a real testnet transaction.

## Required chain event model

Before production migration, define and implement a versioned, canonical
ZeroChain event format. A confirmed Mint/distribution record must be
unambiguously bound to:

- protocol namespace and schema version;
- contract id and immutable contract/source version;
- unique Mint sequence and source deposit txid:vout;
- participant and referrer for this Mint;
- the actual four-or-fewer distribution outputs, each bound to its exact
  transaction output index, recipient and integer amount;
- the prior event/checkpoint commitment, so missing, duplicated, reordered or
  conflicting events are detectable.

The transaction outputs themselves are authoritative for transferred amounts
and recipients; metadata must not be allowed to contradict them. The format
must fit ZeroChain's actual consensus and relay constraints. The source deposit
and distribution transaction(s) must be linked by a deterministic protocol
identifier. Retries must resolve to the same event, never create a second
distribution.

A Mint is considered committed only after the configured finality policy is
satisfied and the event transaction is verified as canonical.

## Rebuild and steady-state algorithm

1. Query the canonical chain event index from a trusted checkpoint. If no
   checkpoint is trusted, scan from the contract's activation height.
2. Verify chain/network, canonical block membership, finality, event schema,
   contract version, source deposit identity and every referenced output.
3. Replay verified events in strict sequence into a deterministic projection.
   This reconstructs FIFO order, each participant's paid count and retirement
   after exactly 40 payments, and the duplicate-address exclusion set.
4. Persist only a compact checkpoint/projection plus chain tip hash/height and
   last verified event sequence. The projection is disposable and rebuildable.
5. For the next Mint, reconcile the checkpoint against canonical chain data,
   calculate the next allocation, and verify the four recipients/amounts.
6. Do not mark the Mint complete or advance the authoritative checkpoint until
   the distribution transaction is canonical and finalized.
7. On a reorg, missing sequence, duplicate event, conflicting output, unknown
   schema, stale indexer or failed independent-node cross-check: freeze
   processing and rebuild from the last agreed canonical checkpoint.

## Storage invariants

- No all-time `processed_event_ids`, payout-intent archive or full event
  response cache in RAM.
- No local JSONL history treated as authoritative.
- A bounded idempotency cache is an optimization only; the chain event id and
  sequence are authoritative.
- Local state may be deleted at any time without losing funds, queue order,
  participant progress or replay protection.
- A checkpoint is accepted only with a verifiable chain commitment and
  checkpoint schema version.
- Queue/progress data must be bounded by the live participant set, not by the
  total number of historical Mints. If completed-address exclusion requires
  retaining all historical addresses, that exclusion set must be derivable
  from chain history or maintained in an on-chain registry; it cannot be
  discarded merely to save memory.

## Migration gates

### Gate A — chain capability proof

- Verify transaction metadata and payload constraints against the deployed
  ZeroChain source/version and a decoded testnet transaction.
- Confirm direct-node RPC/indexing support for historical transactions and
  canonical block checks; document any required txindex/indexer.
- Demonstrate reading every matrix event and its exact output references from
  the chain without relying on AZVM local files.
- Confirm the chain can represent the duplicate-address and 40-payment
  retirement invariants, either as replayable events or an on-chain registry.
- Establish finality and independent-source/reorg handling.

### Gate B — deterministic projection

- Implement a read-only chain journal adapter and pure projection/replay code.
- Add fixtures from real decoded ZeroChain testnet transactions.
- Prove that a clean process with an empty local directory reconstructs exactly
  the same queue, paid counters, completed set and next four recipients.
- Test duplicate, reordered, missing, conflicting and reorged events.
- Load-test at 1,000, 10,000 and 100,000 Mints. Mandatory local projection
  memory must be independent of historical event count, except for the current
  live queue/registry explicitly required by the contract.

### Gate C — controlled cutover

- Keep the current local journal read-only for migration comparison.
- Compare chain-derived projection and legacy state on testnet.
- Stop and investigate any mismatch; never auto-correct chain facts from local
  state.
- Only after all gates pass, switch the active executor to chain-derived state
  and retire the local all-history journal.

## Explicit non-goals

- No change to 1-3-9 amounts, level thresholds, FIFO order, referral rules or
  the 40-payment retirement rule.
- No automatic signing or broadcasting of payouts in this migration.
- No production deployment or secrets changes.
