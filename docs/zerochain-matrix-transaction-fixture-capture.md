# Capturing canonical ZeroChain matrix transaction fixtures

Status: capture procedure only. No transaction format or matrix semantics are inferred here.

## Purpose

The AZVM matrix interpreter cannot safely assign participant/referrer roles or count payouts until the actual ZeroChain transaction layout is observed. Capture canonical raw data for a real contract registration, a candidate 150-unit Mint/EVENT, and its resulting PAYOUT. The capture is read-only.

Do not use explorer display labels as proof. The raw node responses and canonical block linkage are the evidence.

## Required node facts

Record these alongside the capture:

- node software name and exact version/commit;
- network name (mainnet/testnet/regtest) and chain identifier if exposed;
- RPC endpoint identity (hostname only; never include credentials or auth headers);
- `getblockchaininfo` response, including chain, blocks, headers, initial-sync status and warnings;
- relevant index configuration/status, especially transaction history and spent-index availability;
- capture time and the node's reported best-block hash/height.

Never include RPC passwords/tokens, wallet seed phrases, private keys, WIFs, cookies, or authorization headers.

## Canonical block capture

For each relevant transaction:

1. Obtain its containing block hash from the node's canonical chain mapping (`getblockhash <height>`) or from a transaction lookup, then independently verify the mapping.
2. Fetch the full verbose block by hash (`getblock <blockhash> 2`).
3. Preserve the complete raw JSON response, not a hand-transcribed subset.
4. Record the block hash, height, previous-block hash, confirmations, transaction index, and exact transaction object.
5. Fetch the same block's spent-index deltas (`getblockdeltas <blockhash>`) where supported. Preserve the complete response and exact txid/index/input/output rows.
6. Re-read `getblockhash <height>` after capture and confirm it still equals the captured block hash.

The RPC adapter in AZVM expects verbose block transactions with `txid`, `vin`, and `vout`; output entries include `n`, `valueZat`, and `scriptPubKey.hex`. The spent-index reader binds `getblockdeltas` rows by block hash, txid, transaction index, input index, and prevout.

## Transactions to capture

Capture, if they exist on the target network:

- contract deployment and the exact `REGISTER` transaction (including the full OP_RETURN script and all inputs/outputs);
- the candidate Mint transaction (full `EVENT` marker, all inputs/outputs, including exact output indices and integer amounts);
- the PAYOUT transaction linked to that EVENT (full marker, all inputs/outputs and exact output indices);
- any later confirmed payout for at least one participant, if available, so lifetime progress can be checked against real history.

For each transaction preserve:

- raw transaction JSON from the node;
- full containing block JSON or at minimum the exact full transaction object plus its canonical block proof;
- corresponding `getblockdeltas` entry;
- exact txid, block hash, height, transaction index, confirmations;
- every vin's prevout txid/vout and every vout's index, value and scriptPubKey;
- decoded OP_RETURN bytes, while retaining the original script hex as the authoritative captured form.

Do not redact addresses, output indices, amounts, txids, or marker bytes in the fixture intended for semantic analysis; these are the fields needed to distinguish roles. Remove credentials and unrelated personal metadata. If a transaction is shielded or does not expose a transparent input address, preserve that fact rather than filling it with an inferred identity.

## What the capture must answer

The samples must establish from observable chain data, not assumptions:

1. Which exact confirmed transaction/output constitutes a qualifying 150-unit Mint?
2. How is the participant identified and cryptographically/consensus-authoritatively bound to that Mint?
3. Where is the referrer identity encoded and what proves its assignment?
4. How are referrer allocation outputs distinguished from matrix payout outputs when both can have amount 15?
5. How do actual payout outputs map to ordered recipients and the 1–3–9 level schedule?
6. How is the EVENT/PAYOUT pair bound to the same contract, version and operation-scoped sequence?

If the existing envelope and transaction outputs do not encode a required fact, record that as a protocol gap. Do not infer the missing field from output order, amount equality, explorer labels, or a caller-supplied Lua object.

## Acceptance boundary

A captured fixture is suitable only after its block is confirmed, canonical hash is rechecked, and the exact transaction is found at its recorded block index. Synthetic fixtures remain useful for unit tests but do not prove the live wire format.

This procedure does not authorize signing, broadcasting, deployment, payout execution, or changes to the 1–3–9 economics.
