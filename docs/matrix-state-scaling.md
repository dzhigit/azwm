# AZVM matrix state scaling: FIFO projection and bounded execution

Status: engineering finding and design boundary; no runtime behavior, matrix economics, or ZeroChain wire format changed.

## Finding

The current `contracts/matrix_139.lua` consumes two complete historical structures on every Mint:

- `state.matrix_queue`: the full active FIFO queue;
- `state.completed_addresses`: every permanently retired address.

It copies and validates the entire queue, checks every address against the retired registry, processes at most four FIFO positions, then returns the complete updated queue and retired-address map.

The current Python state validator also has fixed limits (`MAX_STATE_ITEMS = 2000`, `MAX_STATE_DEPTH = 16`). The existing `tests/test_matrix_139_scenarios.py::test_matrix_139_large_participant_queue_fails_closed_at_state_limit` deliberately grows the queue until the state limit is reached and asserts that execution rejects the next Mint without a partial commit. The test establishes that the current representation has a finite participant-capacity ceiling; it does not establish a production-safe maximum.

The retired-address map is independently unbounded: each participant who completes 40 payouts adds a permanent tombstone. The participant's 40-payment cap does not cap the total number of participants or the lifetime size of this registry.

## Consequences

1. Raising `MAX_STATE_ITEMS` only moves the failure boundary. It does not remove the O(N) copy, validation, serialization, and Lua input cost per Mint.
2. Increasing queue capacity also increases the cost of every later Mint, including Mints that pay only the first few FIFO entries.
3. Dropping old completed addresses is unsafe: a retired participant could be enrolled again.
4. Keeping the entire state in a local AZVM journal is not a valid scaling fix. ZeroChain remains the sole source of truth.
5. The current Lua contract is a deterministic test implementation, not a scalable chain-backed matrix processor.

## Required scalable execution shape

A future chain-derived state provider should expose bounded reads for one Mint:

- canonical matrix checkpoint: contract ID, sequence, block height/hash, state commitment, and sync/reorg status;
- FIFO head page: only the next eligible positions needed for this Mint (currently at most four, respecting the 135-unit budget and stop-at-first-unaffordable rule);
- membership/retirement lookup for the incoming participant address;
- a proof or independently verifiable binding of those bounded results to the checkpoint.

The transition should consume those bounded inputs and emit a deterministic delta: expected FIFO head advances, updated progress for paid participants, optional new tail enrollment, retirement changes, exact expected payouts, and the next state commitment.

The provider/index may cache data for performance, but it must be rebuildable from canonical ZeroChain history and must fail closed when stale, incomplete, inconsistent, or reorging. AZVM must not silently fall back to `FileStateStore` as authority.

## Unresolved protocol requirements

This is not yet an implementation specification. Before coding the provider, establish:

- how ZeroChain transactions unambiguously identify a matrix Mint and its sequence;
- how the previous and next matrix state commitments are bound to canonical transactions;
- how an ordered FIFO page and address membership/retirement result are proven against that commitment;
- how a transition's actual transparent outputs are matched to each expected recipient and integer amount;
- how the projection rolls back and replays on reorg;
- whether the required data can be validated using deployed ZeroChain RPC/index capabilities, or requires a node-side protocol/index extension.

An ordinary OP_RETURN label, explorer search result, or unverified database row is not a proof of matrix state.

## Acceptance criteria before replacing the current representation

1. A test with a large active queue processes one Mint using bounded queue data rather than loading the whole queue into AZVM.
2. A retired participant cannot re-enter even when the full tombstone registry is not loaded into AZVM.
3. FIFO order and stop-at-first-unaffordable behavior are identical to the current contract.
4. Each participant receives exactly the existing 1, 3, 9, 27 payout progression and retires after payout 40.
5. A stale checkpoint, missing page, invalid membership proof, changed block hash, or reorg prevents execution.
6. Rebuilding the projection from canonical chain data reproduces the same state commitment.
7. No local AZVM journal is treated as the authoritative state after restart.

## Scope guard

Do not change the current Mint amount, referrer allocation, 135-unit matrix budget, level payout amounts, FIFO policy, or 40-payment retirement rule as part of this work. Do not broadcast or approve real payouts.