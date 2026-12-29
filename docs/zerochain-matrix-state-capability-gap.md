# ZeroChain matrix-state capability gap

Status: source-code investigation; no protocol or production changes made.

## What the published node source provides

Repository inspected: `zerocurrencycoin/Zero`, branch `master`, tree
`21ac06f1bf276f3d864e3ec27771676b924404b3`.

The published source provides general chain and transaction inspection:
- `getrawtransaction` can return transaction details; its own help says historical
  lookup requires `-txindex` or a known containing block.
- Insight-oriented `getblockdeltas` and `getblockhashes` exist in
  `src/rpc/blockchain.cpp`, gated by the node's Insight/experimental mode.
- Insight explorer indexing is configured through `-insightexplorer`; source
  comments describe address, spent and timestamp indexes.
- `gettxout` reports UTXO state, not a historical matrix registry.
- The published source sets `MAX_OP_RETURN_RELAY = 80` and initializes
  `nMaxDatacarrierBytes` from it. The node also exposes
  `-datacarriersize`, so deployed relay/mining policy must be checked separately.

These facilities can help inspect transactions, outputs and address activity.
They do not, in the inspected source, expose a matrix-specific authoritative
state endpoint or a protocol-defined registry for FIFO membership, paid counts,
retired addresses, Mint sequence, or a matrix state root.

## Consequence for AZVM

The existing AZVM Insight adapter verifies an incoming transparent output.
It cannot reconstruct an authoritative matrix state from that one payment
verification call. A generic address/transaction index is not itself the
matrix state machine, and a local AZVM JSONL journal cannot be promoted to
authority merely because it can replay events.

Therefore a safe cutover is currently blocked on a ZeroChain protocol/state
capability. Do not:
- switch MatrixEngine to an empty or guessed chain state;
- use the existing FileStateStore as a fallback authority when chain reads fail;
- claim that `pending_review` payout intents are confirmed chain distributions;
- store the complete matrix queue in a single ordinary OP_RETURN;
- enable signing/broadcast as part of this migration.

## Required chain capability

Before implementation can safely switch the engine, the chain side must define
and test a canonical matrix operation representation. At minimum it must bind:
- unique contract identifier and monotonically increasing Mint sequence;
- unique source deposit outpoint (`txid:vout`);
- previous and next matrix state commitments;
- the operation's enrollment/progress/retirement transition;
- the exact expected payout set, which must agree with actual transaction outputs.

A chain-backed state reader must return a verified current projection:
active FIFO queue with each member's paid count/level, retired-address exclusion
registry, last committed sequence/event identity, state commitment, and canonical
block height/hash. The reader must prove that its projection corresponds to
the canonical chain checkpoint. A separately maintained indexer may serve this
projection only if it can independently rebuild it from canonical chain data
and expose its checkpoint/commitment for verification.

The data representation is not chosen here. An 80-byte ordinary OP_RETURN is
not enough for a complete queue snapshot; possible protocol designs must be
evaluated against deployed consensus/relay rules, transaction output semantics,
and reorg handling before selecting one.

## Safe next implementation sequence

1. Specify the ZeroChain matrix operation/event format and state transition
   invariants without changing the existing 1-3-9 economics.
2. Implement node-side validation/indexing or a separately verifiable
   chain-derived state index, including canonical checkpoint and reorg handling.
3. Test the representation against actual ZeroChain testnet transactions and
   deployed node configuration.
4. Implement AZVM's read-only `MatrixStateProvider` against that proven
   interface, with fail-closed behavior and no local-journal fallback.
5. Implement the write/confirmation/output-verification path; only after
   canonical confirmation may the chain-derived projection advance.
6. Migrate historical local state through an explicit one-time audit/bootstrap.
   Keep the old journal read-only until equivalence is established, then remove
   it from the hot path. Do not replay it for each Mint.

## Unchanged constraints

Preserve FIFO, duplicate-address exclusion, referral handling, all existing
1-3-9 amounts/levels, and exactly 40 payouts before permanent retirement.
No production deployment, secret changes, or automatic payout signing are
authorized by this work.
