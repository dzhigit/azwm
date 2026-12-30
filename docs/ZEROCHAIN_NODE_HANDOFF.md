# ZeroChain node handoff — verified source interface

Status: reusable host runtime is assembled and CI-tested; live node connection is not configured.
Checked: 2026-12-30.

## Confirmed in the available Zero source

The upstream source repository currently referenced by the Altyn knowledge base is
`zerocurrencycoin/Zero`, branch `master`. The exact revision deployed by the
ZeroChain network/node still needs to be matched before production use.

The source exposes these ZeroMQ publish options:

- `-zmqpubhashblock=<address>`
- `-zmqpubhashtx=<address>`
- `-zmqpubrawblock=<address>`
- `-zmqpubrawtx=<address>`

The publisher sends a three-part ZeroMQ message:

1. topic/command (`hashblock`, `hashtx`, `rawblock`, or `rawtx`);
2. 32-byte block/transaction hash for hash notifications;
3. a 4-byte little-endian publisher sequence.

The source copies the internal `uint256` bytes in reverse index order into the
hash payload (`data[31 - i] = hash.begin()[i]`). Therefore the payload is
already in the displayed hexadecimal byte order and the subscriber correctly
uses `digest.hex()` without reversing it again. The 4-byte publisher sequence
is diagnostic transport metadata only.

The `hashblock` notification is emitted from the node's
`UpdatedBlockTip` callback. `hashtx` is emitted from `SyncTransaction` and
must not be treated as proof of block confirmation. The AZVM host path should
therefore use `hashblock` as its wake-up signal, then retrieve and verify the
block through the node RPC before delivering transactions to AZVM.

The existing AltynZExplorer `ZeroRpcClient` already uses the node's JSON-RPC
transport and calls:

- `getblockcount`
- `getblockhash(height)`
- `getblock(hash, 2)`

The Zero source also documents the outgoing raw-transaction RPC flow:

- `createrawtransaction` creates an unsigned transaction;
- `signrawtransaction` signs it;
- `sendrawtransaction` submits it to the local node and network.

The inspected `getrawtransaction(txid, verbose)` implementation accepts only
the TXID and verbosity arguments; it does not accept a block-hash argument.
Its help text states that historical lookup requires `-txindex` unless the
transaction is in the mempool or has an unspent output. The canonical history
provider therefore does not depend on `getrawtransaction` for spent inputs:
it proves contract spends by matching input outpoints against canonical
predecessor outputs already present in the complete Insight address history.

These are source-level findings, not proof that a particular deployed node has
the same revision, configuration, wallet availability, or RPC permissions.

## Implemented components

- `integrations/zerochain/requirements.txt`: standalone ZeroChain host dependency (`pyzmq`); install this in the node-side host environment, not as an AZVM runtime responsibility.
- `integrations/zerochain/zmq_events.py`: `ZeroChainZMQHashBlockSource`
  subscriber and strict three-frame `hashblock` decoder. The 4-byte publisher
  counter is diagnostic only. Tests: `tests/test_zerochain_zmq_events.py`.
- `integrations/zerochain/rpc_client.py`: authenticated HTTP JSON-RPC client
  compatible with `ZeroChainBlockReader`. Endpoint, username, password, and
  timeout are injected by the host; credentials are not logged. Node errors
  are mapped to stable errors without exposing credentials. Tests:
  `tests/test_zerochain_rpc_client.py`.
- `integrations/zerochain/host_worker.py`: joins a hashblock notification to
  `ZeroChainBlockReader.get_block_by_hash()` and passes the verified block's
  transactions through `ZeroChainAZVMAdapter`. It requires an injected
  `sequence_provider`; it does not invent a sequence or reuse the ZMQ counter.
  An optional `contract_context_provider` injects per-contract canonical history
  supplied by the trusted host. Tests: `tests/test_zerochain_host_worker.py`.
- `integrations/zerochain/insight_history.py`: uses the ZeroChain Insight
  address index only to discover transaction IDs, validates every pagination
  boundary against `totalItems`, then fetches each referenced block from the
  configured Zero node and verifies canonicality and transaction inclusion.
  It proves address relevance from canonical data: a transaction must either
  pay the registered address or spend an exact outpoint whose canonical
  predecessor paid that address. This includes outgoing PAYOUTs without
  trusting Insight's `vin.addr` annotation or requiring `-txindex`. It
  excludes unconfirmed entries and future transactions in the current block.
  It does not persist history. Tests:
  `tests/test_zerochain_insight_history.py`.
- `integrations/zerochain/host_runtime.py`: composition root that wires the
  ZMQ source, authenticated RPC client, canonical block reader, AZVM adapter,
  worker, and host submission callback. It can build the Insight history
  provider from a trusted Insight API URL plus the contract-ID/address map.
  `process_next()` performs one complete event handoff; closing the runtime
  closes its ZMQ source. Tests: `tests/test_zerochain_host_runtime.py`.
- `integrations/zerochain/azvm_adapter.py`: sends an authenticated
  `Authorization: Bearer` request using the host-only `AZVM_HOST_TOKEN`,
  then hands prepared AZVM requests to the host's injected
  transaction-construction callback. That callback owns funding, signing, and
  broadcast.

## Runtime wiring

The host builds `build_zerochain_host_runtime(...)` with:

- the node's configured ZMQ endpoint;
- JSON-RPC endpoint and credentials from its secret/configuration store;
- the AZVM service URL and `AZVM_HOST_TOKEN` from the host secret store
  (separate from the AZVM administrative token);
- its existing prepared-transaction submission callback;
- the agreed contract sequence provider;
- the required confirmation floor.

Then the host event loop calls `runtime.process_next()` for each event and
closes the runtime during shutdown. The host may also inject
`contract_context_provider(block, transaction)`, returning a mapping from
contract ID to read-only canonical confirmed transaction history. The adapter
passes this mapping to AZVM; ingress attaches only the matching contract's
context, and Lua receives it as `input.contract_context`. AZVM bounds the JSON
payload size and keeps no copy of this history. No credentials, live endpoints,
sequence policy, or signing keys are hard-coded in AZVM.

## Required host flow

1. Receive a `hashblock` ZMQ notification.
2. Decode the 32-byte block hash.
3. Fetch the verbose block with `getblock(hash, 2)`.
4. Require the returned hash to match, height to be valid, and confirmations to
   be at least the configured minimum.
5. Recheck `getblockhash(height)` against the same hash before delivery, so a
   reorg between notification and retrieval cannot be treated as canonical.
6. Convert each transaction to the existing AZVM host-delivery shape and call
   `ZeroChainAZVMAdapter.process_confirmed_transaction`.
7. Pass every prepared AZVM request to the existing ZeroChain transaction
   construction/signing/submission boundary. AZVM itself remains unaware of
   node RPC, ZMQ, keys, signing, and broadcast.

The reusable runtime is assembled and covered by mocked end-to-end tests, but
a live node endpoint and credentials have not been configured or exercised.
AZVM's `/transactions/incoming` endpoint rejects requests unless the
`AZVM_HOST_TOKEN` environment secret is configured and matches the host's
Bearer token. The `/contracts/address` registry write endpoint separately
requires `AZVM_ADMIN_TOKEN`; do not reuse the host token for administration.
The ZeroChain Insight API source exposes `GET /addrs/:addrs/txs` with `from`/`to` pagination and returns `totalItems` plus transaction items. The provider pages through this endpoint; unconfirmed items are excluded. This endpoint is used only as an address-to-TXID lookup accelerator. The Zero node RPC supplies the actual transaction contents and proves each TXID is present in the canonical block at the reported height/hash.

The Insight address index is a lookup accelerator, not a source of transaction
contents or canonicality. The provider checks each referenced transaction
against the active ZeroChain chain through RPC; then it builds an ephemeral
set of canonical contract-address outpoints and uses exact input references to
recognize outgoing spends. An indexed transaction that neither pays the
registered address nor spends one of those outpoints is rejected. Pagination
metadata is checked for gaps or silent short pages. The configured index must
still be a complete address-history index, because a missing predecessor
prevents safe proof of a spend. The host also needs a recovery strategy
for missed ZMQ notifications. ZMQ PUB notifications are wake-up signals, not a
durable queue; on startup/reconnect, the host must reconcile its own delivery
checkpoint against the canonical chain. That checkpoint belongs to the
ZeroChain host adapter, not AZVM.

## Sequence caveat — do not silently substitute

The 4-byte ZMQ sequence is a publisher transport counter. The source increments
it in memory after publishing a message; it is not a durable, per-contract
operation sequence and can reset when the node process restarts. It must not
be copied into AZVM's required contract `sequence` field.

AZVM currently requires a positive sequence supplied by the ZeroChain host and
passes it unchanged into Lua and the outgoing marker. The stable chain-derived
sequence mapping (for example, based on canonical block height and transaction
position) has not yet been specified or implemented. Do not invent a local
counter or silently use the ZMQ transport counter.

## Remaining live integration work

- Confirm the exact Zero source commit/build used by the target node.
- Configure and test the actual ZMQ endpoint and RPC authentication/permissions.
- Verify the configured Insight address-history index is complete for the contract addresses and covers the required historical range; the provider is implemented but has not been exercised against the deployed index service.
- Agree and implement the deterministic chain-derived operation sequence.
- Connect the prepared-output callback to the actual ZeroChain wallet funding,
  signing, and submission flow.
- Add durable reconnect recovery and integration tests for duplicate block
  notifications, reorgs, and idempotent delivery.

## Source files inspected

- `zerocurrencycoin/Zero/src/zmq/zmqpublishnotifier.cpp`
- `zerocurrencycoin/Zero/src/zmq/zmqpublishnotifier.h`
- `zerocurrencycoin/Zero/src/zmq/zmqnotificationinterface.cpp`
- `zerocurrencycoin/Zero/src/init.cpp`
- `zerocurrencycoin/Zero/src/rpc/rawtransaction.cpp`
- `AltynGroup/AltynZExplorer/src/zero-rpc.ts`
- `AltynGroup/AltynZExplorer/src/index.ts`
- `zerocurrencycoin/insight-api-zero/lib/index.js`
- `zerocurrencycoin/insight-api-zero/lib/addresses.js`
- `zerocurrencycoin/insight-api-zero/lib/transactions.js`
- `zerocurrencycoin/insight-api-zero/test/addresses.js`
