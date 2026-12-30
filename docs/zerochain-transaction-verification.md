# ZeroChain transaction verification

AZVM treats ZeroChain as the source of truth for asset movement. Internal state,
Lua results and payout intents are accounting records, not proof that a
transaction happened.

## Current adapter

The azvm.chain.ZeroChainInsightAdapter is a read-only adapter for transparent
ZER outputs exposed by the ZeroChain Insight API used by AltynZ Wallet:

https://insight.zerocurrency.io/insight-api-zero/

For each candidate output it checks:

1. Insight's historical index reports sync.status == "finished".
2. status?q=getInfo reports the configured mainnet/testnet.
3. /tx/{txid} returns the requested txid and a mined transaction with
   sufficient confirmations.
4. /block/{blockhash} reports the expected block height and
   isMainChain == true.
5. /block-index/{height} maps the height back to the same block hash.
6. The exact transparent output index pays the registered contract address.
7. The amount is converted from decimal ZER to integer satoshis without
   floating-point arithmetic.

The adapter returns an event only after every check succeeds. Unconfirmed,
under-confirmed or unsynced observations remain pending; mismatches fail closed.
Each output is identified by txid:vout, so separate outputs in one transaction
are independently auditable and idempotent.

## Important trust boundary

This first adapter uses one Insight service. Insight is the ZeroChain data/index
service backed by zerod; it exposes confirmations, canonical block lookup
and main-chain membership. However, one remote index endpoint is not an
independent cryptographic proof and can be stale or compromised.

Before real payouts are enabled, AZVM must cross-check the same transaction,
block hash, height, output and chain tip against a second independently operated
ZeroChain full node (preferably direct node RPC or a separately administered
Insight instance). A disagreement, unavailable source, chain reorganization,
or incomplete index must freeze the affected event and dependent payouts.

## Finality policy

min_confirmations is mandatory when constructing the adapter. It is an AZVM
risk policy, not a ZeroChain consensus constant. The deployment must explicitly
choose and document its threshold.

## Historical adapter journal boundary

This adapter's audit-journal description belongs to the earlier stateful event-processing prototype. It is not an authoritative contract ledger and must not be used to restore matrix queues, participant progress, payout history, or completion status. Under the current blockchain-first architecture, confirmed ZeroChain transactions are the only source of truth; any diagnostic record or cache is disposable and cannot override chain replay.

## Scope limitations

- This adapter verifies transparent native ZER outputs only.
- It does not interpret shielded Sapling transfers as contract deposits.
- It does not sign or broadcast transactions.
- It does not mark a payout as paid; the payout must later be located and
  independently verified on ZeroChain.
- The adapter is not a production authorization to transfer funds.
