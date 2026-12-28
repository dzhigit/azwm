# ALTYN Contract Protocol (ACP)

**Status:** AZVM project protocol specification, version 0.1 (draft).
**Namespace:** `ALTYN:CONTRACT`

This document fixes the canonical operation labels used by AZVM to identify
contract-related records and operations associated with ZeroChain transactions.
It does **not** change ZeroChain consensus, transaction serialization, OP_RETURN
rules, or node validation. A chain-level encoding must be specified and reviewed
separately before any label is emitted on-chain.

## 1. Canonical labels

The canonical form is:

```
ALTYN:CONTRACT:<OPERATION>
```

The operation token is uppercase ASCII.

| Label | Meaning |
|---|---|
| `ALTYN:CONTRACT:DEPLOY` | Publish/deploy a contract version; bind its code hash and deployment metadata. |
| `ALTYN:CONTRACT:UPDATE` | Publish a subsequent contract version or policy update. |
| `ALTYN:CONTRACT:CALL` | Request execution of a contract operation. |
| `ALTYN:CONTRACT:EVENT` | Identify a contract-produced event or event record. |
| `ALTYN:CONTRACT:PAYOUT` | Identify a payout instruction/record; not proof that funds were sent. |
| `ALTYN:CONTRACT:STATE` | Identify a state commitment/checkpoint. |
| `ALTYN:CONTRACT:CLOSE` | Request or record contract closure, subject to validation. |
| `ALTYN:CONTRACT:REGISTER` | Register a contract address or associate an address with a contract ID. |
| `ALTYN:CONTRACT:VERIFY` | Identify a verification/attestation record. |
| `ALTYN:CONTRACT:REVOKE` | Revoke or disable a contract/address/version, subject to authorization rules. |

## 2. Common record requirements

A future wire-format specification must define, at minimum:

- protocol identifier and explicit format version;
- operation label;
- contract identifier;
- relevant contract version and code hash;
- network/chain identifier;
- operation-specific payload with strict size and type limits;
- canonical serialization and validation rules.

The label alone is not authorization. AZVM must validate the transaction, network,
sender/authority, payload, contract status, and operation-specific rules before
acting. Unknown versions, malformed payloads, unsupported operations, or
ambiguous encodings must fail closed.

## 3. Trust and execution rules

- ZeroChain is the source of truth for confirmed transactions and asset movement.
- AZVM's local state and journals are derived operational records, not proof that
  a blockchain transaction occurred.
- A `PAYOUT` label or internal payout intent does not mean a payment succeeded.
  A payout is complete only after AZVM independently verifies the corresponding
  canonical ZeroChain transaction under the configured finality policy.
- `CALL` is a request/trigger, not permission to bypass transaction verification
  or contract authorization.
- Contract code is identified by a cryptographic hash. The source may be stored
  off-chain; the hash and version bind execution to the reviewed artifact.
- Replayed transaction outputs/events must be idempotent. Reorganizations and
  conflicting chain observations must suspend affected processing and trigger
  reconciliation rather than silently rewriting history.

## 4. Compatibility boundary

ACP 0.1 fixes names and semantics only. It does not yet define the byte-level
encoding, OP_RETURN layout, maximum payload, signature scheme, authority model,
fee policy, or consensus behavior. Those require a separate wire-format proposal
and compatibility review against the actual ZeroChain implementation.

Until that work is approved, these labels are canonical project identifiers for
AZVM documentation and internal code; do not assume ZeroChain nodes recognize
or enforce them natively.
