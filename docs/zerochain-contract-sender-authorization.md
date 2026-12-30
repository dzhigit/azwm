# Contract EVENT sender authorization gap

Status: design finding only. No sender authorization is implemented by the
current event router, verifier, sequence guard, or execution gate.

## What the current pipeline proves

The current read-only path establishes that:

- a verbose block was read from the configured ZeroChain RPC;
- the block and transaction are in the canonical confirmed range checked by
  the reader/verifier;
- the transaction contains one well-formed versioned
  `ALTYN:CONTRACT:EVENT:...` marker;
- the transaction contains exactly one output to an address registered for
  the contract;
- the exact output amount/index, event identity (`txid:vout`), and per-contract
  sequence satisfy the current checks.

It does **not** establish that the transaction was issued by an address
authorized to invoke that contract. A valid OP_RETURN marker and a payment to
a registered contract address are not authorization.

## What the current data model does not provide

- `ScannedInput` retains only previous `txid`, previous `vout`, and the
  coinbase flag. The parser currently discards any input script/signature data
  returned by the node.
- `ContractAddressRegistry` stores a contract ID, chain, network, address,
  and optional opaque `signer_ref`. The meaning of `signer_ref` is not defined
  as a ZeroChain address or a signer policy and must not be silently treated
  as one.
- The event router does not inspect transaction inputs or resolve their
  previous outputs.

The address currently registered in the router is the contract payment/output
address. It must not automatically be treated as the authorized wallet signer.

## Candidate transparent-input verification model

A future implementation may support a deliberately narrow initial policy:

1. Contract registration explicitly records an authorized transparent
   ZeroChain signer address (or a versioned signer policy), separately from
   the contract's deposit/output address.
2. For every non-coinbase input, resolve the referenced previous output
   (`prev_txid:prev_vout`) from trusted canonical chain data.
3. Parse only explicitly supported transparent script types and derive the
   spending authority address from the previous output's locking script and
   the corresponding input witness/script data as required by that script
   type.
4. Require the resolved signer set to satisfy the contract's explicit policy.
   The first version should reject mixed/ambiguous/multi-party inputs unless
   the policy explicitly defines them.
5. Bind the verified signer result to the exact txid and canonical block
   identity; fail closed on missing prevouts, unsupported scripts, stale
   prevout data, or inconsistent node responses.

The node's consensus validation proves that inputs satisfy their locking
scripts. AZVM still has to map those spending authorities to the contract's
separately registered authorization policy.

## RPC and script-format blockers to resolve first

- The current Zero source's `getblock <height> 2` path calls `TxToJSON`, which
  includes each transparent input's `scriptSig.hex` as well as its prevout
  outpoint. AZVM's current `ScannedInput` parser discards that scriptSig, so
  the data is available from the RPC but not yet retained by our scanner.
- `TxToJSON` does not include the previous output's locking script. The
  verbose `getrawtransaction <txid> 1` path uses `TxToJSONExpanded`; that
  serializer adds input address/value when `spentindex` is enabled. However,
  historical lookup of a spent previous transaction may require `txindex`;
  the RPC help explicitly says `getrawtransaction` is not guaranteed without
  `-txindex`. The current `getblock 2` path does not use the expanded
  serializer. Do not assume either index is enabled on the deployed node.
- A block-scanning alternative may reconstruct prevout ownership by building
  a temporary UTXO view from earlier canonical blocks, but that is a separate
  bounded/rebuildable index design and must handle spends, reorgs, and pruning.
- P2PKH, P2SH, multisig, and any shielded input forms have different ownership
  semantics. No support is assumed for P2SH, multisig, or shielded inputs.
- The source-level RPC behavior is now confirmed against the public
  `zerocurrencycoin/Zero` master source: `blockchain.cpp` routes verbosity 2
  through `blockToJSON(..., true)`, which calls `TxToJSON`; `rawtransaction.cpp`
  shows `TxToJSON` serializing `vin[].scriptSig.hex`, and the verbose
  `getrawtransaction` implementation calling `TxToJSONExpanded`, which adds
  spent-index input address/value fields when available.
- The upstream `qa/rpc-tests/spentindex.py` test starts nodes with both
  `-txindex` and `-insightexplorer`; its comments state that
  `-insightexplorer` enables `spentindex`. It verifies that verbose
  `getrawtransaction` exposes the input `address` and value, and that
  `getspentinfo({txid,index})` returns the spending txid, input index, and
  spending block height. `getspentinfo` identifies the spender but does not
  itself return the signer address.
- The exact deployed ZeroChain node version, enabled `txindex`/`insightexplorer`
  settings, and live/test RPC response have not yet been demonstrated in this
  project. Source and upstream QA inspection are not a live-node test.

## Safe implementation order

1. Inspect the exact ZeroChain source/version and RPC serialization for
   `getblock 2`, `getrawtransaction`, and supported transparent script types.
2. Confirm whether the target node has `txindex`, whether previous transactions
   remain available, and whether the RPC can return the required prevout data.
3. Specify the initial supported signer policy and script types in writing.
4. Add a read-only prevout resolver interface with strict validation and fake
   fixtures for every supported and rejected script type.
5. Extend the event candidate/verification path to require an explicit
   authorization decision before the execution gate can invoke an effect.
6. Test unknown signer, wrong signer, mixed inputs, missing prevout, unsupported
   script, duplicate inputs, and reorg between prevout resolution and final
   authorization.

Until these steps are complete, contract EVENT execution must remain blocked
from any real side effect. This design gap does not change the 1–3–9 economics
or make OP_RETURN an authority signal.
