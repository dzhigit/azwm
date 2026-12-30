# Matrix 1–3–9: chain-only migration checkpoint

Status: arithmetic simulator retained; production contract is not yet safe to activate.
Branch: GPT/lua-runtime-github-ci.
Checked: 2026-12-30.

## Confirmed rules

- A Mint is an ordinary ZeroChain transaction paying the registered contract address.
- The reference Mint amount is exactly 150 ZER base units (satoshi/atomic units).
- No OP_RETURN is required to route the payment to the contract. Address registration is the routing authority.
- The arithmetic draft allocates 15 units to the referrer and up to 135 units to the matrix; the unallocated remainder is retained by the system.
- Matrix payouts are FIFO and follow the draft ladder: 1 × 5, 3 × 10, 9 × 15, 27 × 35.
- A participant exits after 40 successful payouts and must not re-enter.
- ZeroChain is the only source of truth. AZVM must not keep a local ledger, queue, event journal, or parallel state.

## Current script is not production-compatible

contracts/matrix_139.lua is explicitly marked as a legacy arithmetic simulator.
It consumes input.event and input.state; its old tests exercise MatrixEngine
and FileStateStore. Those tests preserve the arithmetic draft only. They do
not prove address-first execution, canonical history reconstruction, or
production payout correctness.

Do not approve or activate that script as the address-first production contract.
The legacy MatrixEngine HTTP test names its contract `ALTYN:CONTRACT:MATRIX_139`,
while the address-first ingress examples use `MATRIX_139`. These are test fixtures,
not proof of the production REGISTER contract ID; take the exact ID from the
confirmed REGISTER transaction and address registry.
The new ingress path supplies transaction, delivery, sequence, and
contract_context. The canonical history provider is now available to the
trusted host runtime, but the production Lua reducer has not yet been written.

## Implemented chain path

- Registered output address selects the contract; OP_RETURN is never used to
  select or trigger execution.
- ZeroMQ hashblock is only a wake-up signal.
- ZeroChain RPC verifies block hash, confirmation floor, and active-chain
  mapping before transaction delivery.
- The host can use the Insight address-history index to discover candidate
  transaction IDs, then re-fetch every candidate from the Zero node and verify
  canonical block membership.
- Canonical membership alone does not prove that an indexed transaction belongs
  to the contract address. The provider builds an ephemeral set of outpoints
  whose outputs pay the registered address, using only verified canonical
  transactions. An indexed transaction is accepted only if it pays the address
  itself or spends one of those exact outpoints. This proves outgoing PAYOUT
  linkage without trusting Insight's input-address labels or requiring the
  Zero node's optional transaction index. The address-history index must still
  be complete; a missing predecessor causes a fail-closed rejection.
- Confirmed history is passed to Lua as input.contract_context; it is not
  persisted by AZVM. The context also carries the exact cutoff block hash,
  height, and transaction index, so later transactions in the same block are
  excluded and the boundary is auditable.
- Unconfirmed entries and transactions later than the current transaction
  (including later transactions in the same block) are excluded.
- The address index is only a lookup accelerator. Its completeness for the
  registered contract addresses still requires a live check. The context
  labels distinguish the lookup source (Insight address index) from canonical
  transaction verification (ZeroChain RPC).

## Evidence still required before implementing production Mint semantics

The exact participant/referrer derivation and transaction envelope must not be
guessed. Obtain full verbose RPC records for real confirmed transactions:

1. The contract REGISTER transaction, including its registered address and
   policy commitment.
2. A real 150-unit Mint sent to that registered address.
3. The corresponding referrer allocation transaction, if separate.
4. The first matrix PAYOUT transaction or transactions.
5. Later PAYOUTs across the 5 → 10 → 15 → 35 levels, including the final
   payout that retires a participant.

For each record retain the TXID, block hash/height, confirmation count, every
input and output, scriptPubKey hex/address/valueZat, and every OP_RETURN
payload. The sample set must establish how the participant is identified,
where the referrer comes from, how a Mint is distinguished from unrelated
payments, and how each payout is linked to the triggering event and contract
version/sequence.

A 150-unit payment alone proves only that value reached the contract address;
it does not prove who the participant or referrer is. The presence of a
transaction in an explorer or graph is not proof that it belongs to this
contract unless its registered address and canonical transaction history
establish that relationship.

## Remaining production gates

- Bind the AZVM admin-written address mapping to the exact confirmed,
  chain-anchored REGISTER transaction. Admin authentication protects the local
  registry write; it is not proof that ZeroChain assigned the address or that
  a REGISTER operation is canonical.
- Verify the configured Insight address-history index returns the complete
  confirmed history for the contract address and does not truncate pages.
- Confirm the target Zero node's deployed source revision and actual RPC/ZMQ
  settings.
- Define the deterministic host-supplied operation sequence. Do not use the
  ZMQ publisher counter or an invented local counter.
- Implement the Lua state reducer exclusively from canonical confirmed
  transaction history once the real Mint/referrer/PAYOUT encoding is proven.
- Connect prepared payout outputs to the existing ZeroChain wallet funding,
  signing, submission, broadcast, and confirmation boundary.
- Add duplicate-notification, reorg, missed-event recovery, idempotency, and
  end-to-end payout tests.

No live transaction has been signed or broadcast by this work.
