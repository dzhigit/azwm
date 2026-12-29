# AZVM: verify the current distribution against chain truth

Status: target architecture and implementation plan. No economic rules are changed.

## Core responsibility

AZVM is an execution and verification engine, not a blockchain mirror,
historical ledger, archive, or independent source of truth.

For each incoming Mint, AZVM must:
1. Read the latest authoritative matrix state from ZeroChain (or a
   chain-maintained, verifiably current state view).
2. Calculate the distribution due for this Mint using the unchanged 1-3-9
   rules, FIFO order, duplicate-address exclusion, and 40-payment retirement.
3. Check the current result: the expected four-or-fewer recipients and amounts
   must match the distribution AZVM is about to submit.
4. Submit/record the operation with a deterministic Mint/event identifier.
5. Verify that the resulting transaction is canonical and finalized, and that
   its actual outputs match the expected recipients and amounts.
6. Discard per-Mint working data. Retain no permanent local copy of the event,
   response, payout intents, or all-time processed IDs.

AZVM must not repeatedly replay or revalidate every historical Mint on every
new Mint. Historical verification is not the job of the hot path.

## Source of truth and current state

ZeroChain is authoritative for confirmed Mint/distribution facts and for the
matrix state needed to calculate the next distribution. That current state
must expose, directly or through a trusted chain-maintained state/index view:
- the active FIFO queue and each active participant's paid count/level;
- the set or registry needed to prevent an address from re-entering;
- the Mint sequence / last committed event identifier;
- the commitment/checkpoint and chain height/hash at which the state is valid.

AZVM reads this current state once for the Mint being processed. It verifies
that the view is on the canonical chain and sufficiently confirmed, then uses
it as the input to the calculation. The view must be verifiably derived from
chain facts; it is not an AZVM-owned historical database.

A local cache is optional and disposable. It may accelerate reads, but it must
be validated against the current chain checkpoint and may never override chain
data. On cache mismatch or stale checkpoint, discard/reload it. Do not scan the
entire history during every Mint.

## What the current implementation does wrong

- `FileStateStore` replays an append-only local JSONL journal into memory.
- It retains all processed event IDs, event results and payout intents.
- `MatrixEngine` supplies that local snapshot to Lua as the state source.
- This makes AZVM maintain a growing duplicate history and spend resources
  replaying information that should be authoritative on-chain.
- Current matrix allocations are `pending_review` intents; they are not yet
  confirmed ZeroChain distribution transactions. The current chain adapter
  verifies incoming deposits, not the complete matrix state or outgoing
  distribution journal.

This is the architecture to replace. Do not delete the old journal until a
chain-backed state source and safe migration comparison exist.

## One-Mint verification protocol

For each Mint, use a bounded, deterministic flow:

1. Identify the source deposit by its unique `txid:vout` and reject a deposit
   already bound to a committed Mint sequence.
2. Read the current canonical matrix state and its chain checkpoint.
3. Execute the existing Lua rules against that state exactly once.
4. Validate the resulting allocation: no duplicate recipients where
   prohibited, correct FIFO order, correct amounts, correct per-recipient
   progress, and no payout to an already completed participant.
5. Bind the expected allocation to a deterministic event ID and submit it.
6. Read back/verify the actual transaction outputs and canonical confirmation.
   Only then advance the committed sequence/state.
7. Drop transient request, response and allocation objects. Keep only a
   bounded cache/checkpoint if operationally useful.

If the write is retried, the deterministic event ID and source deposit identity
must resolve to the same Mint, never create a second distribution. If the
transaction is missing, conflicting, noncanonical, or not finalized, stop
processing that Mint; do not invent a local success record.

## Chain representation constraints

The published ZeroChain node source
https://github.com/zerocurrencycoin/zero defines
`MAX_OP_RETURN_RELAY = 80` bytes and initializes
`nMaxDatacarrierBytes` from that value in `src/script/standard.h` and
`src/script/standard.cpp`. This is a relay/datacarrier policy limit in the
published source; deployed node versions and policy configuration must still
be checked. A single ordinary OP_RETURN cannot hold four full addresses and
all matrix state.

Therefore, do not serialize the complete queue into one OP_RETURN. The chain
state design must use a suitable on-chain state/registry or a compact event
commitment plus a deterministic, independently verifiable chain-derived state
view. Actual transaction outputs remain authoritative for transferred
recipients and amounts. Metadata cannot override outputs.

## Critical distinction: no historical replay in the hot path

A full historical scan may be used:
- once to bootstrap or rebuild a state view;
- during an explicit audit;
- after a detected chain reorganization or state-view integrity failure.

It must not run for every Mint. Normal Mint processing reads the latest
verified state/checkpoint and checks only the current allocation and the
resulting transaction.

If ZeroChain cannot expose a verifiable current matrix state, this is a
missing chain capability to solve (state registry/indexer/protocol extension),
not a reason to silently make AZVM's ever-growing local journal authoritative.

## Required implementation changes

1. Introduce a chain-backed `MatrixStateProvider` returning the current
   verified queue/progress/retirement state and checkpoint.
2. Change `MatrixEngine` to consume that provider rather than treating
   `FileStateStore.snapshot()` as truth.
3. Keep local state storage only as a bounded disposable cache, or remove it
   from the execution path. No all-time event IDs, result archive or payout
   intent archive in RAM.
4. Make event processing idempotent using the chain event identifier and
   source `txid:vout`, not an ever-growing local set.
5. Verify the current Mint's expected four-or-fewer outputs against the actual
   canonical transaction, then release transient memory.
6. Add tests proving that 1,000, 10,000 and 100,000 historical Mints do not
   increase per-Mint local memory or trigger historical replay. Test restart
   with an empty local cache.
7. Preserve the current local journal read-only during migration. Cut over only
   when the chain-backed state provider has been proven against testnet chain
   data.

## Safety and invariants

- The chain is the authority; local cache can always be discarded.
- No payout or Mint is considered committed before canonical chain
  confirmation/finality and output verification.
- On stale state, missing sequence, duplicate source deposit, reorg, or
  conflicting outputs, fail closed and reconcile the current checkpoint.
- Never fall back to a local historical journal as truth.
- Preserve unchanged: 1-3-9 economics, FIFO ordering, referral handling,
  duplicate-address exclusion, and exactly 40 payouts before retirement.
- No production deployment, secret changes, or automatic payout signing in
  this migration.
