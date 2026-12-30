# ZeroChain contract REGISTER policy commitment

## Wire envelope

The existing event marker remains unchanged:

`ALTYN:CONTRACT:EVENT:<CONTRACT_ID>:<PROTOCOL_VERSION>:<SEQUENCE>`

A signer-policy registration uses the same ASCII prefix and appends one
binary SHA-256 digest:

`ALTYN:CONTRACT:REGISTER:<CONTRACT_ID>:<PROTOCOL_VERSION>:<SEQUENCE>:` + 32 raw digest bytes.

The parser exposes the final 32 bytes as a lowercase 64-character
`policy_hash`. They are binary bytes, not 64 ASCII hex characters.
`build_register_op_return_script(policy)` creates the push script, recomputes
the canonical policy hash, and refuses any script larger than the 80-byte
relay-policy limit. This keeps
the marker compact: for `MATRIX_139`, the payload is 71 bytes, with its push opcode and length prefix still below
ZeroChain's 80-byte standard OP_RETURN relay-policy limit.

## What the hash commits to

The digest is SHA-256 over the canonical JSON policy payload produced by
`ContractSignerPolicyRegistry` (schema version, contract ID, chain, network,
policy version, mode, and sorted signer addresses). The full signer list
remains local policy data; the confirmed REGISTER transaction anchors its
exact digest. A local policy whose canonical digest differs from the chain
marker must never be accepted.

## Verification requirements

The concrete registration verifier must:

1. Rebuild the canonical confirmed chain range from the contract activation
   boundary, anchored to the known parent block hash.
2. Find exactly one well-formed REGISTER marker for the contract identity.
3. Require its policy hash to equal the locally resolved canonical policy
   digest, and bind the registration transaction to the exact registered
   contract output/address.
4. Bind the transaction's full input set to `getblockdeltas` and the scanned
   block transaction, then require every transparent P2PKH input address to
   belong to the committed signer allowlist.
5. Re-read the exact REGISTER block by hash after spent-index authorization,
   compare the full transaction at its original index, and fail closed if the
   block or transaction changed.
6. After the second REGISTER validation, re-verify the EVENT block itself;
   a same-height reorg does not change the confirmed tip height.

The marker is only a commitment/discovery aid. It does not independently
prove ownership, signature validity, canonicality, or activation. The chain's
consensus validation of a confirmed spend plus exact prevout binding and the
committed signer policy provide the authorization basis. Unsupported P2SH,
shielded, missing-index, ambiguous, or noncanonical cases fail closed.

## Current implementation boundary

`chain_scan.py` now parses this compact REGISTER envelope and tests its
length and malformed variants. The concrete read-only registration history verifier is implemented as
`ContractRegistrationAnchorVerifier`. It rebuilds the range in bounded,
parent-hash-linked chunks (without persisting a local cursor) and can be injected into
`ContractEventExecutionGate`. It also recomputes the local policy digest before
using the signer list and compares the spent-index block identity and
confirmations with the canonical block snapshot. The execution gate now runs
the anchor verifier a second time after final EVENT verification and before
the effect, so REGISTER history and signer authorization are re-read at the
last authorization boundary. It requires a unique earlier REGISTER, matches
the policy digest, binds the contract payment output, and authorizes every
registration input against the committed P2PKH allowlist. The second anchor pass narrows the registration-to-effect race but cannot make
the external callback atomic with chain consensus. Live/test-node RPC
validation and production wiring remain pending. No live effects, Lua
execution, matrix mutation, signing, broadcasts, or payouts are enabled.
