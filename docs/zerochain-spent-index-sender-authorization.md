# ZeroChain spent-index sender authorization prototype

Status: read-only components and unit tests added; not yet wired into the
contract execution gate or registry. No EVENT side effect is authorized by
these components alone.

## Confirmed upstream RPC schema

The public ZeroChain source's `src/rpc/blockchain.cpp` documents
`getblockdeltas <blockhash>` as returning:

- block: `hash`, `height`, `confirmations`, `previousblockhash`;
- each transaction: `txid`, `index`, `inputs`, `outputs`;
- each transparent input: `address`, negative `satoshis`, vin `index`,
  `prevtxid`, and `prevout`.

The implementation obtains each input's source address and value from the
spent index using the previous outpoint. If spent-index data is unavailable,
the RPC fails. The RPC is gated by experimental mode and `-insightexplorer`.
This is a node-index view, not a separate consensus proof.

## Added components

- `azvm/insight_deltas_reader.py` calls `getblockdeltas`, strictly parses
  transparent input records, checks contiguous input indexes and unique
  outpoints, and verifies the returned block hash against
  `getblockhash(height)`.
- `azvm/contract_event_authorization.py` binds the spent-index snapshot to
  the candidate's exact block hash/height and transaction ID/index, then
  binds every input to the scanned transaction's exact vin index and previous
  outpoint. It requires every input address to be in an explicit signer
  allowlist.
- `azvm/zerochain_address_type.py` validates Base58Check and classifies
  transparent address types using the exact prefixes inspected in
  `src/chainparams.cpp`: mainnet P2PKH `1c b8`, P2SH `1c bd`; testnet and
  regtest P2PKH `1d 25`, P2SH `1c ba`. The resolver rejects invalid
  checksums, wrong-network prefixes, shielded formats and unknown addresses.
- Tests cover exact block/transaction/input binding, unknown/mixed signers,
  unsupported script types, incomplete inputs, duplicate indexes/outpoints,
  noncanonical blocks, invalid checksums and network mismatches.

## Immutable signer policy registry added

- `azvm/contract_signer_policy.py` adds an append-only, versioned policy
  registry. Each contract identity receives one immutable schema-v1 policy:
  `ALL_INPUTS_P2PKH_ALLOWLIST`, bound to chain and network, with a canonical
  SHA-256 policy hash.
- Empty, duplicate, malformed, oversized, or non-string signer lists are
  rejected. A repeated identical registration is idempotent; a different
  policy for the same contract ID is rejected. In-place key rotation is
  intentionally unsupported until a chain-anchored policy activation/update
  protocol exists.
- The policy journal is local registration metadata, not ZeroChain truth and
  not proof that a policy was activated on-chain. Production execution must
  compare its policy hash/version with a verified on-chain registration before
  relying on it.

## Security boundary and remaining work

1. The signer allowlist is passed explicitly to the authorizer. The durable
   contract registration schema does not yet contain a versioned,
   first-class signer policy. Existing opaque `signer_ref` remains opaque and
   must not be interpreted as an address.
2. The authorizer is not yet invoked by `ContractEventExecutionGate`. The
   current execution gate therefore remains chain/sequence verified but not
   sender-authorized. No real side effect may be enabled through it.
3. `getblockdeltas` can fail for pruned/missing spent-index data. Missing
   input addresses, shielded/unsupported inputs, mixed inputs and RPC errors
   must remain fail-closed.
4. The address resolver's prefixes are confirmed from upstream source, but
   its behavior has only unit fixtures so far. The deployed node's exact
   version, network, experimental mode and `-insightexplorer`/spent-index
   availability have not been verified against a live/test node.
5. Before wiring this into execution, add a versioned immutable signer policy
   in contract registration, inject the network-specific resolver, invoke
   sender authorization inside the execution gate, and revalidate both chain
   identity and signer policy immediately before any synchronous effect.
   Keep the effect idempotent by event ID.

This prototype does not change contract economics, matrix state, or payout
behavior. It does not sign or broadcast transactions.
