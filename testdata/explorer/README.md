# AZVM Explorer Fixtures

This folder contains deterministic **simulation fixtures** for the D3 explorer prototype.

These records are not blockchain transactions:
- `network` is `simulation`, not ZeroChain mainnet/testnet.
- `txid` and block fields are null because nothing has been broadcast or confirmed.
- `simulated: true` must remain visible in the UI.
- Amounts are integer ZER base units (1 ZER = 100,000,000 units).

## Current fixture

One simulated Mint of 150 units (0.00000150 ZER):
- 10% referral allocation: 15 units.
- 90% matrix pool: 135 units.
- Minimum on-chain output: 54 units.
- No payout transactions are generated. Referral/matrix payout details and exact matrix cell rules are not yet fully recovered, so the pool is shown as pending distribution.

The older 5 + 15 + 45 + 70 test fixture is intentionally not used as the business matrix rule.

## D3 integration

Load `transactions.json`. Render `transactions` as explorer-like rows and use `allocations` as linked ledger movements. Keep simulated records visually distinct from verified chain transactions. Do not display a simulated identifier as a txid or link it to a real explorer.
