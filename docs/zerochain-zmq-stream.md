# ZeroChain block notifications for AZVM

Status: source-verified integration primitive; no node configuration or live endpoint test performed.

## Zero node support

The Zero repository contains:
- `doc/zmq.md` describing block and transaction notifications;
- `src/zmq/zmqnotificationinterface.cpp` registering `pubhashblock`, `pubhashtx`, `pubrawblock`, and `pubrawtx`;
- `src/zmq/zmqpublishnotifier.cpp` publishing the block hash and an incrementing 32-bit sequence.

The node must be built with ZeroMQ enabled and started with `-zmqpubhashblock=<endpoint>`. For example, a local-only TCP endpoint can be configured as:

```ini
zmqpubhashblock=tcp://127.0.0.1:28332
```

Do not bind the unauthenticated publisher to `0.0.0.0` or expose it publicly. The AZVM subscriber accepts only local IPC or loopback TCP endpoints. A remote node should be reached through a separately secured tunnel, not by exposing the PUB socket.

## Notification format

The Zero node's documented multipart notification contains:
1. topic: `hashblock`;
2. body: 32-byte block hash;
3. sequence: 4-byte little-endian unsigned integer.

The sequence is per publisher and wraps at uint32. AZVM detects gaps and stops normal intake until the caller reconciles from a trusted chain checkpoint. A sequence number is not a durable cursor and is not persisted.

## AZVM intake path

1. `ZeroMQHashBlockSubscriber.receive()` blocks while idle and wakes on a new block notification.
2. `HashBlockNotificationDecoder` validates topic, hash length and sequence continuity.
3. `ZeroChainBlockReader.get_block_by_hash()` fetches the verbose block by announced hash and compares it with `getblockhash(height)`.
4. `ZeroChainBlockReader.get_blocks()` can fill a bounded range from a previously verified parent hash.
5. `InMemoryTransactionBuffer` temporarily holds parsed transactions in canonical block/transaction order, with a hard transaction capacity.
6. The contract executor may consume the buffer in order only after the separate matrix event identity/format is defined and verified.

Notifications are hints, not proof. They can be lost, delayed or refer to a block that becomes orphaned. RPC canonicality checks remain mandatory. On a sequence gap or reorganization, the caller must recover from a known canonical ancestor, discard pending RAM work and reset the buffer to that verified checkpoint.

## Memory and source-of-truth boundary

The buffer contains only unprocessed transaction handoff data and one volatile accepted block tip. It is not the matrix participant FIFO, a ledger, an event archive or a persistent cursor. Restarting AZVM discards it.

A restart-safe resume point must come from a verified chain checkpoint/state provider. AZVM must not guess a checkpoint or silently skip transactions that arrived while it was offline. This module does not create or persist such a provider.

## Current non-goals

- No automatic payout signing or broadcast.
- No matrix event classification based only on recipient/amount.
- No local participant history, ledger or durable queue.
- No automatic AZVM startup wiring until a real Zero node endpoint and restart checkpoint source are configured and tested.
