# ZeroChain capability map: fee policy, indexing, shielded data, governance

Research date: 2026-12-30
Repository inspected: https://github.com/zerocurrencycoin/Zero (public master source).
Scope: source-level review only. The deployed network's exact daemon build, runtime flags,
mempool policy and miner configuration have not been queried. Do not treat this note as
a live-network guarantee.

## 1. "Zero fee": what the code actually guarantees

The source does **not** establish that every transaction is unconditionally free.

- `src/main.h` defines `DEFAULT_MIN_RELAY_TX_FEE = 100` (comment: default
  `-minrelaytxfee`). The value is a fee rate in the chain's smallest units per
  kilobyte, not a flat fee of 100 units per transaction.
- `src/main.cpp` initializes `minRelayTxFee` from that default and explicitly
  comments: fees below this threshold are treated as zero-fee for relaying/mining.
- `DEFAULT_BLOCK_PRIORITY_SIZE` is `DEFAULT_BLOCK_MAX_SIZE / 2`. In
  `GetMinRelayFee`, if free transactions are allowed and the transaction fits
  below that priority-space threshold (minus 1000 bytes), the computed minimum
  fee becomes zero. This is a free/priority lane, not an unlimited free-for-all.
- P2P transaction admission calls `AcceptToMemoryPool(..., true, ...)`, applies
  a decaying free-transaction rate limiter (default `-limitfreerelay` is 15
  thousand bytes/minute), and may additionally enforce priority when
  `-relaypriority` is enabled. Miners still choose which eligible transactions
  to include.
- The local `sendrawtransaction` RPC calls the mempool path with
  `fLimitFree=false`; that does not prove that peers or miners will accept or
  prioritize the same transaction.
- JoinSplit transactions have a separate fee condition tied to
  `ASYNC_RPC_OPERATION_DEFAULT_MINERS_FEE`.

**Practical conclusion:** ZeroChain has a very-low-fee / priority-based free
transaction path. We must test actual mainnet/testnet node policy and miner
behavior before marketing it as "all transactions are free". The strongest
product value may be negligible-cost high-volume records, provided capacity,
anti-spam and confirmation behavior are measured.

Sources:
- `src/main.h`: `DEFAULT_BLOCK_PRIORITY_SIZE`,
  `DEFAULT_MIN_RELAY_TX_FEE`.
- `src/main.cpp`: `GetMinRelayFee`, `AcceptToMemoryPool`, P2P admission,
  free relay limiter, JoinSplit fee branch.
- `src/rpc/rawtransaction.cpp`: `sendrawtransaction`.

## 2. OP_RETURN and metadata envelope

- `src/script/standard.h` sets `MAX_OP_RETURN_RELAY = 80` bytes.
- `src/main.cpp:IsStandardTx` permits only one `TX_NULL_DATA` output in a
  standard transaction.
- OP_RETURN outputs are unspendable and excluded from the UTXO set by
  `CScript::IsUnspendable`.
- This is a relay/standardness policy boundary, not an arbitrary smart-contract
  VM. Metadata should be compact, versioned, and treated as an index hint.
  The AZVM's existing rule remains: OP_RETURN is never proof of ownership,
  authority, or network membership.

Opportunity: use a small deterministic envelope containing protocol/version,
operation, object/contract ID, sequence and compact payload hash; keep larger
documents off-chain and anchor their cryptographic hashes in the chain.

## 3. Explorer/index infrastructure already present

The daemon has a bundled `-insightexplorer` option. When enabled it turns on
three persistent indexes together:

- Address index: confirmed address activity and unspent outputs.
- Spent index: which transaction/input consumed a previous outpoint, plus
  previous-output amount and recognized address hash/type.
- Timestamp index: block lookup over time ranges.

The code exposes experimental RPCs guarded by both experimental mode and
`fInsightExplorer`:

- `getaddressmempool`
- `getaddressutxos`
- `getaddressdeltas`
- `getaddressbalance`
- `getaddresstxids`
- `getspentinfo`
- `getblockdeltas`

`getblockdeltas` is especially useful: for transparent inputs it resolves
the spent previous output and returns the source address, negative satoshi
delta, input index and previous outpoint; outputs include address, amount and
index. This is strong infrastructure for a chain-derived event indexer and
for reconstructing transparent sender candidates.

Caveats:
- `-insightexplorer` is not on by default; RPCs are also experimental-mode
  gated. Confirm actual node flags before depending on them.
- Address/spent indexes recognize supported transparent script types; do not
  infer that shielded spends have public sender addresses.
- Reorgs must be handled by canonical block identity and rollback/rebuild.
- Index availability is a node capability, not a consensus guarantee.

## 4. Shielded transaction analytics and payment disclosure

There is a separate `-zindex` feature (documented default 0). When enabled,
`getchaintxstats` adds chain-wide counters/rates for notarizations,
shielded transactions, shielded outputs, fully shielded transactions,
shielding/deshielding transactions and payment estimates.

Important source finding:
- The shielded/payment counters are explicitly described in comments as
  heuristics, with acknowledged false positives/under-counting. Changing the
  heuristics requires reindexing/resyncing to avoid mixing incompatible stats.
- `nNotarizations` is initialized to zero. The apparent OP_RETURN-based
  notarization detection code is commented out; the counter is assigned and
  accumulated but no active increment was found in the inspected path.
  Therefore the presence of a `notarizations` field is **not evidence of a
  working notarization protocol**.

The wallet also contains experimental shielded payment-disclosure support:
- `z_getpaymentdisclosure` generates a disclosure blob for a specific
  JoinSplit output.
- `z_validatepaymentdisclosure` validates a supplied disclosure blob.
- It is gated by experimental mode and `-paymentdisclosure`.
- This is a selective-disclosure primitive for a shielded payment, not a
  general-purpose notarization or a disclosure of every transaction field.

Opportunity: build an Altyn Notary workflow above ZeroChain: issue a compact
attestation record, hash/anchor the document, and keep the full document and
access policy off-chain. For shielded payments, explore selective proof only
where the wallet's disclosure feature and privacy model support it.

## 5. Governance and network feature controls

- The code contains signed Spork messages and RPC control surface
  (`spork show/active`); feature IDs include SwiftTX, Zeronode payment,
  payment enforcement, budget enforcement and superblocks.
- Spork defaults in `src/zeronode/spork.h` are set to a far-future timestamp
  (OFF) unless overridden by a signed active message.
- Zeronode budget RPCs support proposal preparation/submission and payout
  projections. Proposal submission includes a proposal fee transaction.
- This is useful precedent for network-level feature activation and governance,
  but it is not a general DAO smart-contract engine.

## 6. Priority research and implementation plan

1. **Measure zero-fee behavior:** run controlled transactions of different
   sizes and priorities on a synchronized test node; compare local RPC
   admission, P2P relay, mempool propagation and block inclusion. Record
   `getmempoolinfo`, `getrawmempool`, block templates, actual confirmations,
   node flags and miner behavior. No mainnet spam testing.
2. **Expose existing index capability to AZVM:** create a read-only RPC
   adapter for `getblockdeltas`, `getspentinfo`, `getaddressutxos` and
   `getaddressdeltas`; verify experimental-mode and `-insightexplorer`
   configuration. Rebuild canonical ranges; do not add an independent ledger.
3. **Sender authorization:** use spent-index/prevout data to derive the
   transparent spending authority only for explicitly supported script types.
   Compare it with a separately registered contract signer policy. Unknown,
   shielded or ambiguous inputs fail closed.
4. **Compact metadata standard:** define the AZVM envelope within the 80-byte
   OP_RETURN policy, and test one marker/output, duplicate markers, replay,
   sequence conflicts and hostile copied markers.
5. **Notary prototype:** define attestation schema and signature policy in
   AZVM; anchor document hash and attestation ID on-chain; maintain document
   access control off-chain. Never claim a blockchain signature is a legal
   notarial act by itself.
6. **Shielded privacy:** test payment-disclosure APIs separately from public
   transparent indexing; avoid making shielded sender identities public.

No ZeroChain consensus changes, fee-policy changes, production configuration
changes, deployments or payouts are proposed by this research note.
