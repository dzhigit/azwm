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
- `azvm/contract_event_authorization.py` binds the spent-index input records
  to the exact scanned transaction by txid, input count, vin index and
  previous outpoint. It requires every input address to be in an explicit
  signer allowlist and to be classified as supported `p2pkh` by a
  chain/network-specific address-type resolver.
- Tests cover exact binding, unknown/mixed signers, unsupported script types,
  incomplete inputs, duplicate indexes/outpoints, noncanonical blocks and
  malformed RPC data.

## Security boundary and remaining work

1. The address-type resolver is not supplied by this prototype. It must be
   implemented from the exact ZeroChain chain parameters/address codec and
   tested for each supported network. It must distinguish P2PKH from P2SH;
   prefix guessing is not acceptable.
2. The signer allowlist is passed explicitly to the authorizer. The durable
   contract registration schema does not yet contain a versioned,
   first-class signer policy. Existing opaque `signer_ref` remains opaque and
   must not be interpreted as an address.
3. The authorizer is not yet invoked by `ContractEventExecutionGate`. The
   current execution gate therefore remains chain/sequence verified but not
   sender-authorized. No real side effect may be enabled through it.
4. `getblockdeltas` can fail for pruned/missing spent-index data. Missing
   input addresses, shielded/unsupported inputs, mixed inputs and RPC errors
   must remain fail-closed.
5. The deployed node's exact version and runtime flags have not been verified
   against a live/test node. Unit fixtures validate the inspected upstream
   schema only.
6. Before wiring this into execution, add a canonical block/transaction
   binding check for the delta snapshot, a versioned immutable signer policy
   in contract registration, and revalidate both immediately before any
   synchronous effect. Keep the effect idempotent by event ID.

This prototype does not change contract economics, matrix state, or payout
behavior. It does not sign or broadcast transactions.
