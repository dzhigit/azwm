# AZVM participant lifecycle: facts derived from the contract transaction chain

Status: interpretation rules only. ZeroChain remains the sole source of truth.

## Core rule

Participant lifecycle is not stored in an AZVM database. It is reconstructed by interpreting the contract's own confirmed canonical ZeroChain transactions in order.

For any participant, the contract can derive:
- the transaction that enrolled the participant;
- the confirmed payout transactions and exact outputs received;
- the number of confirmed payouts (0 through 40);
- current level and next payout amount under the existing rules;
- whether the 40th confirmed payout has permanently retired the participant.

A local payout intent, Lua result, OP_RETURN marker by itself, explorer row, or unconfirmed transaction does not count as a completed payout.

## Existing 1-3-9 progression

| Level | Payouts at level | Amount per payout | Cumulative payout range |
|---|---:|---:|---:|
| 1 | 1 | 5 units | 1 |
| 2 | 3 | 10 units | 2–4 |
| 3 | 9 | 15 units | 5–13 |
| 4 | 27 | 35 units | 14–40 |
| **Total** | **40** | — | **1–40** |

The current Lua test contract uses level-local `level` and `paid` counters. The cumulative count is derived as:

```text
paid_total = required_before_current_level + paid_in_current_level
required_before_current_level = [0, 1, 4, 13][level]
```

Examples:
- level 1, paid 0: 0/40;
- level 2, paid 0: 1/40;
- level 3, paid 4: 8/40;
- level 4, paid 0: 13/40;
- level 4, paid 27: 40/40, retired.

The enrollment transaction is not automatically payout #1. Only a confirmed output that actually pays the participant advances their payout count.

## How the contract derives the lifecycle

Replay the contract's own canonical transactions in chain order. For each transaction, validate its contract identity and operation metadata, canonical block inclusion, sequence, sender authority, and relevant outputs. Interpret enrollment facts and confirmed payout outputs according to the contract rules.

For every payout, verify the actual transparent output: exact vout, recipient script/address, and integer base-unit amount. Count no payout unless the transaction is canonical and meets the confirmation policy.

FIFO order comes from confirmed enrollment order, with participants removed from active eligibility after their 40th confirmed payout. Do not keep a second queue, completion map, or permanent tombstone registry in AZVM.

## Protocol facts still requiring inspection

The current Lua test contract receives `event.participant`, `event.referrer`, and a caller-supplied `state`. The existing ZeroChain block scanner parses OP_RETURN metadata and transparent outputs. Before implementing the full chain interpreter, establish from the existing protocol and actual transaction fixtures exactly how:
- enrollment participant and referrer are identified;
- a Mint is distinguished from an unrelated transfer;
- ordered payout recipients/amounts are represented and matched to actual outputs;
- the contract's operation sequence is bound to the canonical transaction sequence.

Do not assume those facts exist just because a marker is present. Do not add state roots, snapshots, external state databases, or new wire fields without first proving a specific protocol gap and agreeing on its resolution.

## Runtime boundary

AZVM may hold temporary replay variables for one execution and discard them afterwards. Immutable contract code/configuration may remain available. An optional cache may only accelerate lookup; correctness must work without it and every selected transaction must be checked against canonical ZeroChain.

If the relevant chain range is unavailable, incomplete, ambiguous, non-canonical, or changing during replay, AZVM must refuse the operation and retry later. It must not restore or consult a local journal as an alternate truth.

## Unchanged economics

Mint 150 units; referrer 15; up to 135 for matrix distribution; FIFO; levels 1×5, 3×10, 9×15, 27×35; permanent retirement after 40 confirmed payouts. This document changes no economics and authorizes no live signing or payout broadcast.
