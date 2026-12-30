# AZVM participant lifecycle: entry transaction and 40-payment progress

Status: design specification; no protocol encoding or production behavior changed.

## User requirement

Treat **40 confirmed matrix payouts per participant** as the lifecycle template. For any address, the system must be able to answer:

1. Which confirmed Mint/deposit transaction first enrolled this address?
2. How many of its 40 required matrix payouts have actually been completed?
3. What is the next payout number (for example, 18 of 40)?
4. Which confirmed transaction/output proves each completed payout?
5. Has payout 40 completed and the address been permanently retired?

The number must count **payouts received by that participant**, not global Mint sequence, queue position, or the current level-local counter.

## Existing contract interpretation (do not change)

The current `contracts/matrix_139.lua` defines four payout levels:

| Level | Payouts required at level | Amount per payout | Cumulative payout range |
|---|---:|---:|---:|
| 1 | 1 | 5 units | 1 |
| 2 | 3 | 10 units | 2–4 |
| 3 | 9 | 15 units | 5–13 |
| 4 | 27 | 35 units | 14–40 |
| **Total** | **40** | — | **1–40** |

This table describes the current code's progression counters. It does not authorize changing amounts, FIFO, referral allocation, or other economics.

The Lua state stores `level` and `paid`, where `paid` is only the counter inside the current level and resets to zero when the participant advances. Therefore `paid` alone is not the lifetime payout number.

Derive the cumulative number as:

```text
paid_total = required_before_current_level + paid_in_current_level
required_before_current_level = [0, 1, 4, 13][level]
```

Examples:
- `level=1, paid=0` => 0 of 40;
- `level=2, paid=0` => 1 of 40;
- `level=3, paid=4` => 8 of 40;
- `level=4, paid=0` => 13 of 40;
- `level=4, paid=27` => 40 of 40, retired.

The last row is a completed state, not a valid active-queue member. The active queue must not contain a participant whose total is 40.

## Canonical participant lifecycle record

The chain-derived state view should expose one current record per address:

| Field | Meaning |
|---|---|
| `address` | Exact ZeroChain payout address |
| `entry_source_txid` | Confirmed incoming Mint transaction that first enrolled the address |
| `entry_source_vout` | Exact deposit output index (`vout`) |
| `entry_mint_sequence` | Global matrix Mint sequence at enrollment |
| `paid_total` | Confirmed matrix payouts received, integer 0..40 |
| `level` | Current level 1..4 while active |
| `paid_in_level` | Confirmed payouts within current level |
| `next_payout_number` | `paid_total + 1` while active; null when retired |
| `last_payout_txid` | Transaction proving the most recent payout; null at zero |
| `last_payout_vout` | Output index proving the most recent payout |
| `last_payout_mint_sequence` | Mint sequence whose distribution paid this participant |
| `status` | `active` or `retired` |
| `state_checkpoint` | Canonical block height/hash and matrix state commitment for this view |

The enrollment transaction is not automatically payout #1. The current Lua contract first processes the existing queue and only then appends a new participant. A newly enrolled address therefore starts at **0 of 40**, unless a later confirmed distribution transaction actually pays it.

For a participant's full audit trail, the index may additionally return payout entries ordered by canonical Mint sequence:
`{ payout_number, mint_sequence, txid, vout, amount_units }`.
This is a queryable, rebuildable chain-derived index—not a second authority and not an AZVM in-memory all-time history.

## Event and transaction model

Keep the logical event schema independent from its eventual ZeroChain wire encoding. Do not assume a smart-contract facility or a custom transaction type exists.

A logical matrix transition must bind:

- `protocol_version`
- `matrix_contract_id`
- `mint_sequence` (strictly increasing for this matrix)
- `source_deposit`: `{ txid, vout }`
- `previous_state_commitment`
- `next_state_commitment`
- `enrollment`: address and entry source outpoint, if a new participant is admitted
- `participant_progress`: for every paid recipient, address, prior payout number, resulting payout number, level transition and amount in integer base units
- `payout_commitment`: commitment to the ordered expected recipient/amount set
- `distribution_txid` and canonical block reference once broadcast and confirmed

The transaction's **actual transparent outputs**, not metadata claims, determine whether money was paid. For each expected payout, validation must match the exact output index, decoded recipient script/address, and integer amount. A commitment or index record cannot turn a missing or wrong output into a payment.

For each participant:
- first enrollment is immutable;
- payout numbers must be consecutive: 1, 2, ... 40;
- one distribution transaction can increase that participant's count by at most one for this matrix event;
- a payout is counted only after the containing transaction is canonical and meets the configured confirmation/finality policy;
- payout 40 changes status to retired and permanently excludes the address from future enrollment;
- no active participant may have `paid_total >= 40`;
- duplicate addresses in the active FIFO queue are invalid.

## State projection and read API

A chain-derived index/state reader should support two bounded queries:

1. `get_matrix_checkpoint(contract_id)` — sequence, state commitment, canonical block height/hash, index sync status.
2. `get_participant_progress(contract_id, address)` — lifecycle record above, optionally with the 40-or-fewer payout proofs.

The current matrix snapshot query used for the next Mint must return active FIFO order, each participant's `level` and `paid_in_level`, retired-address exclusion information, last sequence/event identity, and checkpoint. The per-address lifecycle query is for inspection/audit; it must not force AZVM to load all participants' complete payout histories into RAM.

The index must be independently rebuildable from canonical chain transactions and validate each checkpoint/commitment. If it is stale, behind the canonical tip, inconsistent, or recovering from a reorg, it must report unavailable and AZVM must fail closed. Never silently substitute `FileStateStore` as authority.

## Candidate ZeroChain encodings (not selected)

### A. Compact OP_RETURN marker + output-derived payouts + rebuildable index

A compact marker could identify protocol/version, contract, sequence and event commitments; the actual payout list is recovered from transaction outputs. The indexer applies the deterministic transition and publishes a checkpointed projection.

Advantages:
- small AZVM changes once a canonical marker format exists;
- outputs remain the evidence of payment;
- index can be rebuilt without retaining AZVM's local journal.

Risks/blockers:
- published Zero source declares `MAX_OP_RETURN_RELAY = 80` bytes; deployed policy/configuration still needs live verification;
- a complete set of state roots, source outpoint and payout commitment may not fit in 80 bytes;
- marker format, hash domains, contract identity and transaction construction are not defined;
- ordinary metadata is not consensus validation. A malicious or malformed marker must not be accepted as a valid state transition merely because it is present.

### B. Deterministic transaction/output pattern + chain-derived index

Identify matrix events through a rigorously specified transaction pattern, with payout recipients and amounts read from actual outputs. The indexer reconstructs queue transitions from those events.

Advantages:
- may avoid storing a large queue snapshot on-chain;
- actual outputs are directly inspectable.

Risks/blockers:
- no qualifying unique pattern has been established in current ZeroChain source;
- ordinary transfers can accidentally resemble a pattern unless there is a collision-resistant, unambiguous event identifier;
- output ordering, change outputs, fees, dust/minimum-output policy and multiple same-address outputs must be specified and tested;
- cannot assume the index can distinguish a matrix payment from an unrelated payment without an authenticated event marker.

### C. Node-side protocol/state registry or index extension

Add a protocol-defined matrix event validator and state index to ZeroChain nodes. It validates sequence, previous state commitment, transition rules, and correspondence with transaction outputs; it serves the current checkpointed state projection.

Advantages:
- strongest place to enforce canonical transition rules;
- one consistent interpretation for all index consumers.

Risks/blockers:
- requires ZeroChain implementation and governance/release work;
- compatibility, consensus-vs-policy boundaries, upgrade activation and reorg behavior need design;
- no such matrix registry was found in the inspected published source.

### D. Custom consensus transaction/state transition

Introduce a native matrix operation with validation in consensus rules.

Advantages:
- protocol-level validation rather than trusting an external indexer.

Risks/blockers:
- largest protocol change and coordination burden;
- not justified until the lighter options are proven insufficient.

**Current recommendation:** do not select a wire encoding yet. First prove the event-identification and transaction-output semantics against the deployed ZeroChain version and testnet. In parallel, design a deterministic, rebuildable index with explicit checkpoint/reorg behavior. If an ordinary transaction cannot unambiguously and safely represent a matrix transition, a node-side protocol extension is preferable to pretending an off-chain database is the source of truth.

## Reorganization and bootstrap rules

- An event is provisional until the configured finality threshold is met.
- If its block leaves the active chain, roll back the derived projection to the last common valid checkpoint and replay canonical events after that checkpoint.
- Any affected participant's payout number and retirement status must roll back with the event; a removed payout must no longer count.
- The index must expose its tip/checkpoint and sync/reorg status. AZVM must refuse new Mint processing while the view is stale or reconciling.
- Initial bootstrap may scan history once, verify sequence continuity and output matches, then publish a checkpoint. This is not repeated per Mint.
- After bootstrap, each new Mint advances the projection by one verified transition; AZVM reads the latest bounded state and verifies only the current operation.

## Acceptance tests

1. New enrollment records its exact source `txid:vout`, sequence and starts at 0/40.
2. Enrollment Mint does not count as payout #1 unless a real matching output pays that address.
3. Progress maps correctly at boundaries: 0, 1, 4, 13, 14, 39 and 40.
4. Every increment has a canonical transaction/output proof; missing, wrong-address or wrong-amount output does not increment progress.
5. The 40th confirmed payout retires the address; it is absent from active FIFO and cannot re-enter.
6. Duplicate source deposit and duplicate matrix event are idempotently rejected.
7. Reorg removing payout #k rolls progress back from k to k-1 and restores active status if needed.
8. Rebuilding the index from canonical chain data reproduces the same state commitment and per-address records.
9. A stale/unavailable index fails closed; no local journal fallback.
10. Processing 1,000, 10,000 and 100,000 historical Mints does not increase AZVM per-Mint memory or require replay in the hot path.

## Additional source-level transaction facts

The inspected published Zero source (`zerocurrencycoin/Zero`, branch `master`) confirms:

- `src/amount.h`: `CAmount` is `int64_t`; `COIN = 100000000`. Thus the code's integer amount unit is 1e-8 ZER (satoshi/zatoshi terminology in RPC fields). The exact deployed network version still needs confirmation.
- `src/rpc/rawtransaction.cpp`: verbose transaction JSON includes each output's `n` index, `value`, `valueZat` and decoded `scriptPubKey`; transparent payout verification can bind the exact vout, integer value and script/address rather than trusting display decimals.
- `src/script/standard.cpp`: default `nMaxDatacarrierBytes` is initialized from `MAX_OP_RETURN_RELAY`; `src/script/standard.h` declares that default as 80 bytes. Runtime configuration and deployed node version remain unverified.
- `src/rpc/rawtransaction.cpp`: `getrawtransaction` documentation states that historical lookup requires `-txindex`, unless the transaction is in mempool or an unspent output remains in UTXO. Therefore an indexer cannot assume arbitrary historical txid lookup is available from every node.
- `src/rpc/blockchain.cpp`: `getblockdeltas` is gated by both experimental mode and Insight explorer mode. This is not a universal RPC capability.

These source facts support integer/output-level validation, but do not prove that mainnet/testnet nodes expose the required indexes or runtime flags. No dust/minimum payout threshold, deployed datacarrier setting, or current RPC configuration is inferred here.

## Additional address-history index research

The public ZeroChain Wallet/Explorer source (`ZeroChaininfo/ZeroChainWallet`, `main`) was inspected:

- Its `config_api.php` randomly selects among three Insight-compatible backends: `insight.zerocurrency.io/insight-api-zero`, `zeroapi.cryptonode.cloud/insight-api-zero`, and `explorer.zer.zelcore.io/api`.
- `address.php` queries `/addr/{address}` for address summary and `/txs?address={address}&pageNum={n}` for paginated transaction history. The UI displays the total transaction appearance count and Prev/Next pagination.
- For each history row it requests `/tx/{txid}` and displays inputs, outputs, amount, block height/hash and confirmations.
- The public wrapper's `api.php` exposes address summary endpoints, but does not itself expose a dedicated matrix lifecycle endpoint.
- A live example `/api/addressinfo/{address}` response was readable and returned `addrStr`, balances, `txApperances`, and a transaction-ID list (example address only; not a project participant). This demonstrates that the public explorer has an address-to-transaction index.

Operational test limitation:
- The previously passing Lua lifecycle test used the synthetic participant `ALICE` and verified retirement after payout 40; it did not include a real ZeroChain address or real transaction IDs. It is a contract-logic test, not a live-chain audit.
- Direct requests to the three Insight backend hosts through the available web retrieval path returned inaccessible/internal errors. The `zerochain.info` address summary endpoint worked, but it does not return complete transaction outputs or provide a cryptographic proof.
- No participant address or source deposit outpoint was supplied in this task, so no real participant lifecycle was scanned.
- The explorer's source shows paginated history and per-tx details, but this is still an explorer/indexer service. It is not proof that the returned transaction list is complete, current, independently verified, or reorg-safe. It must be cross-checked against an independently operated ZeroChain node before it can be used for authoritative accounting.
- The backend list is selected randomly by the explorer frontend; this does not establish that all three services are currently healthy or independent.

Practical consequence: address history is a viable discovery input for a read-only audit tool. It can identify candidate entry and payout transactions, after which every candidate must be checked by txid/vout, exact recipient script, integer base-unit amount, block canonicality and confirmation policy. It cannot by itself determine that a matching transfer is a matrix payout; event identity/protocol semantics are still required.

## Required live-chain evidence before implementation

The published source is not proof of the current deployed node configuration. Before selecting A or B, obtain:
- deployed ZeroChain node version/commit and relevant runtime flags;
- actual mainnet/testnet RPC capabilities and index sync status;
- transaction examples showing transparent output serialization, scripts, output ordering and integer amount precision;
- actual relay/mining datacarrier policy and any minimum output/dust constraints;
- chain reorganization/finality operating assumptions;
- independent node access for cross-checking canonical transaction and block data.

If RPC access or credentials are unavailable, record that as a blocker. Do not infer deployed behavior from source defaults.

## Scope and safety

This document does not change the 1-3-9 economics, the 40-payment retirement rule, FIFO, referral rules, or current AZVM execution behavior. It does not implement a provider, sign or broadcast transactions, remove the local journal, change secrets, or deploy anything. Existing `pending_review` intents remain unconfirmed accounting records until actual ZeroChain outputs are independently verified.

## Implemented pure progress derivation (2026-12-30)

`azvm.matrix_lifecycle` now contains pure helpers for translating between the
existing Lua queue tuple (`level`, `paid`) and lifetime payout count
(`paid_total`). It covers all boundaries from 0/40 through 40/40 and marks
40/40 as retired with no next payout. Active queue validation rejects a
completed level-4 tuple and malformed/non-integer counters.

This helper is deliberately not a state provider and does not prove that any
payout occurred. It only interprets a progress tuple supplied by a caller;
canonical transaction/output verification and chain-derived state remain
prerequisites. It does not change the Lua contract, economics, queue order, or
payout status.
