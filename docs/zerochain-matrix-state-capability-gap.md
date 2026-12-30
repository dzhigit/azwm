# ZeroChain contract transaction chain: implementation boundary

Status: corrected to the agreed blockchain-only architecture.

## Non-negotiable rule

ZeroChain is the database. Each contract's own canonical transaction sequence is its complete history and sole source of truth.

AZVM does not maintain a second ledger, participant database, FIFO journal, payout history, retired-address registry, state snapshot, permanent cursor, or state commitment database. Do not introduce a MatrixStateProvider that serves a separately stored projection. Do not require a local/indexer database to make contract execution correct.

A disposable explorer/index may help locate candidate transactions, but it is only an accelerator. It must never be required for correctness and must never override direct canonical-chain verification.

## What the current ZeroChain source offers

The inspected published Zero source provides general chain and transaction inspection:
- `getblock <height> 2` returns verbose block transactions and outputs.
- `getrawtransaction` can return transaction details; historical lookup may require `-txindex` or the containing block.
- Insight-oriented `getblockdeltas` and address/spent indexes are gated by node configuration and experimental mode.
- The published source sets `MAX_OP_RETURN_RELAY = 80`; deployed relay/mining policy still requires verification.

These facilities help locate and inspect canonical transactions. They are not a native smart-contract engine. The contract's logical chain is defined by its own validated transactions and protocol, not by a separate database endpoint.

## Execution model

For each contract execution:

1. Read the relevant canonical ZeroChain transaction range from the contract's activation boundary through the current confirmed chain tip.
2. Select transactions whose complete protocol metadata identifies this exact contract. A matching text marker alone is not enough.
3. Validate canonical inclusion, contract ID, operation, version, sequence, exact relevant outputs, and sender authority where required.
4. Interpret the contract's transactions in canonical order. Derive only temporary working variables needed to evaluate the next operation.
5. Apply the contract's immutable rules to the candidate transaction.
6. If accepted, construct the next transaction with the contract's own operation marker, sequence, flags/triggers, and transaction outputs.
7. The confirmed transaction becomes the next fact in the contract's chain. On the next execution AZVM reads the chain again.

This is replay of the contract's own blockchain history, not replay of an AZVM journal. Working memory is temporary and discarded after the decision.

## Matrix 1-3-9

The contract history must contain enough transaction facts to derive:
- enrollment and FIFO admission order;
- the referrer allocation for each Mint;
- each actual payout recipient and amount;
- each participant's confirmed payout count and level progression;
- permanent retirement after the 40th confirmed payout.

A participant's progress is counted from confirmed payout outputs, never from a proposed allocation or local payout intent. The 40th confirmed payout is the retirement fact. FIFO is derived by replaying confirmed enrollment and payout facts in canonical order.

Existing economics remain unchanged:
- Mint: 150 units;
- referrer: 15 units;
- matrix budget: up to 135 units;
- FIFO;
- levels: 1 × 5, 3 × 10, 9 × 15, 27 × 35;
- permanent exit after 40 confirmed payouts.

## Current implementation gap

`azvm/chain_reader.py` can read canonical verbose blocks, and the contract marker parser can recognize the agreed marker family. The existing EVENT router/verifier/history/gate validate a specific EVENT path. They do not yet interpret the complete sequence of all contract operations needed to reconstruct a matrix from its own transactions.

`contracts/matrix_139.lua` currently accepts a caller-supplied `state` object. `azvm/matrix.py` currently persists that object and related records through `FileStateStore`. This is prototype/test machinery only; it is not the production truth model and must not be used as a fallback when chain reads fail.

Before implementing a full interpreter, inspect the existing transaction protocol and define exactly which confirmed transaction facts encode enrollment, referrer, and payout outputs. Do not invent a new state root, commitment, snapshot, index database, or extra metadata fields as a shortcut. If the current transaction format lacks a fact required by the rules, identify that specific gap before proposing a protocol change.

## Reorganization and failure behavior

- Only canonical transactions meeting the agreed confirmation threshold are interpreted.
- Re-check the canonical block hash while reading; reject inconsistent parent links, duplicate sequences, conflicting transaction identities, missing required outputs, and unauthorized senders.
- If the chain changes during replay, discard the temporary interpretation and retry from canonical ZeroChain data.
- If a complete, canonical transaction sequence cannot be established, do not execute the next operation.
- After restart, read and interpret the chain again. There is no local history to restore.

## Explicitly rejected approaches

- Local or remote authoritative ledger/database for contract state.
- Persistent FIFO projection or retired-address table.
- Matrix state snapshot or state commitment as an independent truth source.
- Permanent local event cursor or sequence journal.
- Making AZVM correctness depend on an explorer/index service.
- Falling back to `FileStateStore` when ZeroChain is unavailable.

No economics changes, production deployment, signing, or broadcasting of real payouts are authorized by this document.
