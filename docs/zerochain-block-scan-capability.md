# ZeroChain block-scan capability (historical research)

> **Superseded for AZVM state architecture.** This note is retained as source-level RPC research only. Do not implement its proposed MatrixStateProvider, checkpoint, state commitment, incremental projection, or local state store. The agreed rule is that each contract's complete canonical ZeroChain transaction sequence is the only source of truth; AZVM replays it using temporary memory. Explorer/index services may accelerate discovery but cannot be required for correctness.

Status: source-code feasibility review only. No live node configuration or testnet proof has been performed. No protocol format is selected.

## Finding

The published `zerocurrencycoin/Zero` source exposes a stronger primitive for a chain-derived index than address-history APIs alone: `getblock` supports verbosity 2 and returns every transaction in the selected block in the same verbose structure as `getrawtransaction`, including each transaction's `vin`, `vout`, output amount in `valueZat`, and `scriptPubKey.hex`.

The RPC accepts either a block hash or a numeric block height. The implementation reads the block from disk and returns the verbose transaction data. This makes it possible for an independent scanner to walk canonical blocks by height and inspect complete transaction outputs, including scripts that an address index cannot classify.

Source:
- `src/rpc/blockchain.cpp`, `getblock`: verbosity 2 is documented as block metadata plus every transaction in `getrawtransaction` format; numeric height is accepted and resolved through the active chain; block data is read from disk.
- `src/rpc/rawtransaction.cpp`, transaction JSON serialization: outputs include `value`, `valueZat`, output index `n`, and `scriptPubKey.hex`.
- `src/rpc/blockchain.cpp`, `blockToDeltasJSON` / `getblockdeltas`: provides block txids, transparent input outpoints and output address/amount/index, but does not expose output script hex or OP_RETURN payload. It also depends on spent-index data for input resolution.
- `getblockdeltas` is gated by both `-experimentalfeatures` and `-insightexplorer`, and rejects orphan blocks.
- `src/script/standard.h`: `MAX_OP_RETURN_RELAY = 80` bytes by default.
- `src/init.cpp`: enabling/disabling `-insightexplorer` changes the stored index flag and triggers a reindex. The source also shows the txindex flag is independently tracked; do not assume it is enabled on a deployed node.
- `getblock` itself reads block data by height/hash and does not require `getrawtransaction` to look up each txid through txindex. Pruned block data can make old blocks unavailable.

## Practical consequence

A node-side or independently operated read-only scanner can, in principle:

1. Obtain the active chain height and tip hash.
2. Walk block heights from a contract bootstrap height/checkpoint to the current tip.
3. Fetch each block with `getblock <height> 2`.
4. Inspect each transaction's complete `vout` list and script hex, not merely address-index rows.
5. Identify only transactions carrying the agreed matrix event marker/format.
6. Parse the marker and compare it with the actual transaction outputs.
7. Apply the deterministic transition to a temporary/rebuildable state projection.
8. Store a checkpoint containing height, block hash, last matrix sequence/event ID, and resulting state commitment.
9. On new blocks, scan only heights after the last verified checkpoint. On a reorg, roll back to the last checkpoint on the common canonical ancestor and rebuild descendants.

This is a one-time bootstrap / audit / reorg rebuild plus incremental block scanning, not a full-chain replay on every Mint.

## Why getblockdeltas alone is insufficient

The source implementation of `blockToDeltasJSON` builds outputs from address hashes and values. It does not return the raw `scriptPubKey.hex` for each output, so it cannot by itself reveal an OP_RETURN event marker or arbitrary script bytes. It is useful for transparent flow analytics, but a matrix event scanner must use verbose full transaction data (for example `getblock <height> 2`) or a separate raw-transaction path that is proven to work for every transaction.

## Remaining hard blockers

### 1. Event discovery and identity

The existing AZVM contract currently creates allocations and local state updates; there is no established ZeroChain matrix event marker in the chain. A scanner cannot reliably classify ordinary transfers as matrix payouts just because recipient and amount happen to match a level amount.

The event protocol must bind at least:
- stable contract ID and rules/schema version;
- monotonically increasing Mint sequence;
- unique source deposit outpoint `txid:vout`;
- previous and next state commitments;
- exact expected payout roles/recipients/assets/integer amounts;
- enrollment and retirement transitions.

The scanner must compare the event's expected payout set to the complete relevant transaction outputs and reject missing, extra, duplicate, wrong-recipient, or wrong-amount outputs according to the eventual transaction layout.

### 2. Event payload availability

A digest on-chain is not enough if the event preimage is stored only in an AZVM file. The complete payload must be independently retrievable and verifiably committed, or all data required for deterministic reconstruction must be encoded in canonical chain transactions.

The default datacarrier payload limit in source is 80 bytes. The runtime flag `-datacarriersize` can configure a different relay/mining policy, but changing it on one node does not prove network-wide relay/mining acceptance or consensus support. Do not assume a large event fits one OP_RETURN, and do not assume multiple OP_RETURN outputs are standard/accepted without testing the actual ZeroChain policy.

### 3. Canonicality, pruning and independent trust

- The scanner must verify each block hash against the canonical active chain and bind checkpoints to height/hash.
- A single Insight endpoint is not an independent proof.
- A pruned node may not retain old block data; bootstrap needs an archival node or independently verified historical source.
- The actual deployed node's flags, index state, block retention and RPC access are unknown.
- A second independently operated node should reproduce the same event sequence and state commitment.

## Proposed testnet proof-of-concept

Do not deploy or broadcast a production Mint. On an isolated ZeroChain testnet/regtest environment:

1. Confirm `getblock <height> 2` works on the selected node and exposes script hex for all outputs.
2. Create controlled transactions with transparent outputs and a harmless test marker in a data-carrier output; verify raw scripts are present in block verbosity 2.
3. Determine empirically whether one or multiple data-carrier outputs are relayed/mined, and the exact effective payload limit under the target node/network policy.
4. Build a throwaway scanner that walks a short block range and emits normalized transaction/output records. It must not persist a competing authoritative state.
5. Add a test event format only after event identity and payload availability have been selected.
6. Rebuild the same test matrix projection from a fresh second node and compare event sequence and state commitment.
7. Simulate a reorg and prove that the indexer discards descendants of the orphaned checkpoint.

## Current conclusion

**A chain-derived block scanner appears feasible using existing source-level RPC capabilities, without immediately requiring a ZeroChain consensus extension.** This is a promising candidate for the read-only MatrixStateProvider's backing index.

However, this is not yet a complete solution: there is no agreed on-chain matrix event format, no demonstrated event payload availability, no testnet proof, and no evidence about deployed-node configuration. The next implementation step should be a non-production block-scan proof-of-concept, not a production provider or a switch away from `FileStateStore`.
