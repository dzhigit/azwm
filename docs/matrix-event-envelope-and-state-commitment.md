# AZVM matrix event envelope and state commitment

> **Superseded proposal — do not implement.** This document explored a separate event payload and state-commitment projection. That is not the agreed AZVM architecture. The contract's own canonical ZeroChain transaction sequence is the only source of truth; the contract does not maintain a separate ledger or state commitment. Contract metadata/flags/triggers are carried in its transactions to identify and interpret operations. See [blockchain-first-matrix-state.md](./blockchain-first-matrix-state.md) and [matrix-state-scaling.md](./matrix-state-scaling.md) for the current rule.

Historical proposal retained below only as design history. Its proposed event schema, state root, payload availability scheme, and state provider are not approved requirements.

---

# Historical proposal (superseded)

The content below is retained for historical reference only. Do not implement it as the current protocol.

## Purpose

This former proposal explored a state commitment and a chain-derived projection. It is not the current architecture.
