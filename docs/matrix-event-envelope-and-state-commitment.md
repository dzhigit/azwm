# AZVM matrix event envelope and state commitment

Status: design proposal for review. This document does not select or deploy a ZeroChain protocol format and does not change matrix economics.

## Purpose

Define the minimum facts a canonical matrix operation must bind so that a chain-derived state reader can rebuild the active queue and participant lifecycle without treating AZVM's local journal as authority.

The event must make it possible to answer, from independently verifiable chain data:

- Which contract and Mint sequence does this operation belong to?
- Which unique incoming deposit output triggered it?
- What was the prior matrix state commitment?
- Which existing queue members were paid, in FIFO order, and what changed in their progress?
- Was a new participant enrolled, and was any participant retired?
- What exact transfers were expected, and do they match the transaction's actual outputs?
- What is the resulting matrix state commitment?

## Candidate logical event schema

The following is a logical schema, not a chosen wire encoding:

```json
{
  "schema": "altyn.matrix.event",
  "version": 1,
  "contract_id": "stable-contract-id",
  "sequence": 123,
  "source_deposit": {
    "txid": "64-lowercase-hex",
    "vout": 0
  },
  "previous_state_commitment": "sha256:...",
  "next_state_commitment": "sha256:...",
  "mint": {
    "participant": "ZeroChain address",
    "referrer": "ZeroChain address",
    "amount_units": 150
  },
  "transitions": [
    {
      "address": "existing queue member",
      "queue_position_before": 0,
      "level_before": 1,
      "paid_in_level_before": 0,
      "level_paid": 1,
      "amount_units": 5,
      "lifetime_paid_before": 0,
      "lifetime_paid_after": 1,
      "level_after": 2,
      "paid_in_level_after": 0,
      "status_after": "active"
    }
  ],
  "enrollment": {
    "address": "new participant",
    "status": "enrolled",
    "initial_lifetime_paid": 0
  },
  "retirements": [],
  "expected_transfers": [
    {
      "role": "referrer",
      "recipient": "ZeroChain address",
      "asset": "ZER",
      "amount_units": 15
    },
    {
      "role": "matrix",
      "recipient": "ZeroChain address",
      "asset": "ZER",
      "amount_units": 5
    }
  ]
}
```

The example values are illustrative only. The existing contract and approved economic rules remain authoritative for actual amounts and transitions. The schema must support zero to four matrix queue recipients per Mint plus the separate referrer transfer; it must not silently treat the referrer as a queue position.

## Progress semantics

The Lua queue stores `level` and `paid`, where `paid` is the count within the current level and resets on level advancement. It is not the lifetime count.

For the current four-level contract, the lifetime count is derived as:

| Level | Completed payouts before this level | Active `paid` range | Lifetime count |
|---|---:|---:|---:|
| 1 | 0 | 0 | 0 |
| 2 | 1 | 0–2 | 1–3 |
| 3 | 4 | 0–8 | 4–12 |
| 4 | 13 | 0–26 while active | 13–39 |

Formula: `lifetime_paid = [0, 1, 4, 13][level] + paid_in_level`, using one-based level indexing. The completed state is exactly 40 payouts and must be represented as retired, not as an active queue row. An address that is retired must remain in the exclusion registry and must never be re-enrolled.

Enrollment is not a payout. Under the current Lua order, the existing queue is processed first and the new participant is appended afterward; a newly enrolled participant therefore starts at 0/40.

## State commitment

The committed state projection must include at least:

1. contract identity and schema/rules version;
2. Mint sequence;
3. active FIFO queue in exact order, with address, level and paid-in-level count;
4. retired-address exclusion registry;
5. any additional contract state that can affect future distribution calculations.

The canonical state encoding must be deterministic. It must not depend on map iteration order, locale, floating-point formatting, or host-specific JSON serialization. Amounts and counters are integers in protocol base units; floats are forbidden.

A candidate commitment is:

`SHA256("ALTYN-MATRIX-STATE-V1" || canonical_state_bytes)`

The exact canonical encoding (for example deterministic CBOR or a rigorously specified canonical JSON profile) remains an open protocol decision. Address normalization rules must also be explicit; the implementation must not silently lowercase or otherwise rewrite addresses unless ZeroChain defines that as canonical.

## Event commitment and transaction binding

A candidate event digest is:

`SHA256("ALTYN-MATRIX-EVENT-V1" || canonical_event_bytes)`

The canonical event bytes include the contract ID, sequence, source deposit outpoint, previous and next state commitments, transitions, enrollment/retirement changes, and expected transfers. The event digest must not include the transaction ID of the transaction carrying that digest, because that would create a circular dependency.

A chain transaction must bind the event digest to its actual transfer outputs. A verifier must compare the complete relevant output set, not merely find one matching recipient. It must reject:

- missing, extra, duplicated, or reordered outputs when order is part of the protocol;
- wrong recipient script/address;
- wrong integer amount or asset;
- outputs inconsistent with the event digest;
- a source deposit already consumed by another committed event;
- a sequence gap, duplicate sequence, or previous-state commitment mismatch.

The exact transaction layout is still open. If the event digest is placed in OP_RETURN, the complete payload is not thereby made available on-chain. The published ZeroChain source has an 80-byte default datacarrier limit, so the full logical event and queue must not be assumed to fit in one OP_RETURN.

## Data availability is a hard requirement

A hash proves integrity only when the committed preimage can be obtained. A design that puts only an event hash on-chain but leaves the event payload in an AZVM-only file does not meet the blockchain-first requirement.

Before choosing an event format, prove that an independent verifier can obtain every event payload and reconstruct the same state from canonical chain data. Acceptable directions to investigate include:

- a ZeroChain protocol/native state registry with deterministic validation;
- a chain-maintained index whose complete event payloads are independently rebuildable from canonical transactions;
- a compact on-chain event plus a publicly available, content-addressed payload, provided the chain commits to it and independent availability/rebuild guarantees are specified.

An ordinary explorer address index is not sufficient by itself. A separately operated indexer is acceptable only if it can rebuild from canonical chain transactions and expose a checkpoint/state commitment that can be independently checked.

## Reorg and sequence rules

- An event is provisional until its anchor transaction and relevant outputs meet the configured canonicality/finality policy.
- A state projection must identify the exact canonical block height/hash and last committed event sequence.
- A reorg invalidating an event invalidates all descendant state commitments until the projection is rebuilt from the new canonical chain.
- A sequence is committed once. A retry for the same source `txid:vout` resolves to the same event; it must never create a second Mint.
- If the event payload is missing, its digest mismatches, a sequence is missing, or the index checkpoint cannot be verified, the provider fails closed.

## Required independent-verifier test

Given only a fresh ZeroChain node (or independently rebuildable chain data), the published protocol/index specification, and the canonical chain:

1. Rebuild the contract's event sequence from its genesis/bootstrap point.
2. Verify each source deposit outpoint is unique.
3. Verify each event digest and prior-state commitment.
4. Recalculate each transition using the unchanged contract rules.
5. Verify the actual transaction outputs against the event's expected transfers.
6. Recalculate the next-state commitment.
7. Produce the exact current FIFO queue, lifetime progress for every active member, and retired-address exclusion registry.
8. Match the state commitment and checkpoint reported by the live state reader.

The rebuild is a bootstrap/audit/reorg operation, not a per-Mint AZVM hot-path task.

## Open protocol decisions / blockers

- Where and how the complete event payload is made available and committed.
- Whether ZeroChain needs a native consensus/state extension or can support a deterministic chain-derived index without consensus changes.
- How contract identity and rules-version activation are registered and protected from ambiguity.
- Exact transaction/output layout and treatment of fees/change.
- Canonical state/event serialization and address normalization.
- Deployed node support, index availability, reorg behavior, and independent testnet validation.

Until these are resolved and tested, do not implement a production state provider, switch MatrixEngine away from its current store, sign/broadcast payouts, or claim that chain-derived matrix state exists.
