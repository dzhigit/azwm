# Contract EVENT sender authorization

Status: implemented as a fail-closed, read-only authorization path. It is
covered by automated fixtures, but has not yet been validated against a live
ZeroChain testnet/deployed node. No transaction signing, broadcasting, Lua
execution, MatrixEngine mutation, or payout is enabled by this work.

## What is implemented

The execution gate requires all four dependencies together:
- `ContractEventSenderAuthorizer`;
- `ContractSignerPolicyRegistry`;
- `ZeroChainInsightDeltasReader`;
- a chain-backed `ContractRegistrationAnchorVerifier` (or equivalent
  policy-anchor verifier).

If any dependency is missing, the gate refuses the effect. It resolves the
immutable policy for the exact contract/chain/network, verifies that the
policy digest is anchored by a unique earlier `REGISTER` transaction, and
then authorizes the EVENT sender before allowing the synchronous callback.

The signer policy is versioned and currently supports only
`ALL_INPUTS_P2PKH_ALLOWLIST`. The canonical policy digest commits to schema,
contract ID, chain, network, policy version, mode, and the sorted signer
addresses. The REGISTER OP_RETURN carries the raw 32-byte SHA-256 digest after
the compact ASCII envelope; the complete script is checked against the
80-byte standard relay-policy limit.

## How sender authorization is bound

1. The EVENT candidate is already tied to its exact confirmed canonical block,
   transaction index, marker, contract output, amount, and sequence.
2. `getblockdeltas` is read for that block. Its block hash/height and
   confirmation count are checked against the canonical block reader.
3. The spent-index transaction is matched by exact txid and transaction index.
4. Every input is matched in order to the scanned transaction's exact
   previous txid/vout and input index. Duplicate or missing inputs fail.
5. Each resolved prevout address must classify as a supported transparent
   P2PKH address and must be in the registered allowlist. Every input must
   satisfy the policy; a single unknown, unauthorized, shielded, or unsupported
   input rejects the transaction.
6. The REGISTER verifier independently rebuilds the full bounded canonical
   search range, validates block order/parent links/confirmations, filters
   marker parsing by the exact target contract ID (unrelated contract marker
   spam cannot invalidate this contract's scan), rechecks every scanned height
   against the active chain, and verifies the confirmed tip is stable. It requires one earlier REGISTER for this contract, checks
   the exact registered contract output, verifies all REGISTER inputs against
   the committed policy, then rechecks the full search range and confirmed tip
   again after spent-index authorization. This second range pass protects the
   uniqueness decision from a reorg in an earlier scanned block; the exact
   REGISTER block is also re-fetched by hash after authorization.
7. The execution gate performs fresh EVENT verification after sender
   authorization, rechecks REGISTER, verifies EVENT again to catch same-height
   reorgs, and checks the confirmed tip before invoking a synchronous effect.

The final chain read and an external callback cannot be made atomic with chain
consensus. Any downstream effect must therefore be idempotent by event ID.
The gate narrows the race window; it does not eliminate a reorg occurring
after the final RPC read.

## What this does and does not prove

The spent-index address is a prevout ownership candidate, not an independent
cryptographic signature verification performed by AZVM. The trust basis is
the ZeroChain node's consensus validation of the confirmed spend, exact
prevout/input binding, supported script classification, and the chain-anchored
signer policy. The contract's deposit/output address remains distinct from
the authorized signer identity.

A local policy file alone is not authoritative. Its digest must match the
confirmed REGISTER marker and the registration transaction must satisfy the
same signer authorization policy. Policy changes are immutable in-place in
version 1; changing authority requires a new contract identity until an
on-chain policy-rotation operation is specified and verified.

## Operational limitations

- `getblockdeltas` requires the relevant ZeroChain experimental/Insight and
  spent-index facilities. Their availability and sync status on the actual
  target node have not been demonstrated.
- Historical prevout resolution depends on node/index configuration; source
  inspection is not proof that deployed RPC flags are enabled.
- P2SH, multisig, shielded, coinbase, unknown, mixed, incomplete, or ambiguous
  input forms are intentionally rejected by this first policy.
- The current registration verifier supports one chain-anchored contract
  payment address per contract identity.
- Automated tests use controlled fixtures. They do not constitute a live
  ZeroChain RPC test, an audit, or proof of production readiness.

## Remaining work

1. Validate `getblockdeltas`, canonical block reads, and prevout address data
   against an actual ZeroChain testnet node with known configuration.
2. Verify the node's index completeness and behavior during reorg/reindex.
3. Exercise the complete REGISTER-to-EVENT gate against real canonical testnet
   transactions, including unsupported-input and reorg cases.
4. Keep all effects read-only/review-only until that integration is proven.

This authorization work does not change FIFO, referral handling, the 1–3–9
amounts, or the 40-confirmed-payout retirement rule. It does not make an
OP_RETURN marker an authority signal: the marker is only a discovery and
commitment aid.
