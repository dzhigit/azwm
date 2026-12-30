# ZeroChain contract OP_RETURN envelope

Status: implemented parser format for read-only recognition. This document does not
enable transaction signing, broadcasting, or automatic contract execution.

## Compact envelope

The versioned envelope is ASCII:

```text
ALTYN:CONTRACT:<OPERATION>:<CONTRACT_ID>:<VERSION>:<SEQUENCE>
```

Example:

```text
ALTYN:CONTRACT:EVENT:MATRIX_139:1:123
ALTYN:CONTRACT:PAYOUT:MATRIX_139:1:123
```

Fields:

- `ALTYN:CONTRACT` — namespace marker used by the explorer/indexer and AZVM.
- `OPERATION` — operation category, for example `DEPLOY`, `UPDATE`, `CALL`,
  `EVENT`, `PAYOUT`, `STATE`, `CLOSE`, `REGISTER`, `VERIFY`, or
  `REVOKE`.
- `CONTRACT_ID` — stable uppercase contract identifier (1–32 characters;
  letters, digits, underscore and hyphen).
- `VERSION` — decimal protocol version, currently `1`.
- `SEQUENCE` — decimal sequence interpreted within the operation protocol (1–20 digits). It is not a global counter shared by every operation.

The parser retains compatibility with the earlier marker-only form
`ALTYN:CONTRACT:<OPERATION>`. A marker-only payload is recognizable but does
not provide a valid versioned event envelope.

## Matrix 1–3–9 use

- `EVENT` marks a contract operation/state-transition transaction.
- `PAYOUT` marks a transaction carrying the actual payout outputs.
- Both use the same contract ID, protocol version, and event sequence when they
  represent the same logical matrix event. `REGISTER` has its own registration
  sequence (currently `1`); it does not consume the matrix `EVENT` sequence.
  Other operations require their own explicit sequence rules.
- The chain transaction identity (txid and output index) remains the unique
  observed transaction/output identity; the sequence is an ordering field,
  not a substitute for transaction verification.

A reader must compare the actual confirmed transaction outputs with the
expected recipients and integer amounts. The OP_RETURN text describes the
operation; it does not prove that the transaction is valid, authorized, or
eligible for the matrix. AZVM's contract handler still applies its registered
contract routing and event/replay rules.

## Size and data availability

The envelope is intentionally compact and fits within the ordinary 80-byte
ZeroChain datacarrier policy for the example above. It is not a serialization
of the full FIFO queue or the complete logical matrix event.

Actual transfers remain represented by transaction outputs. Every other
state fact must be deterministically derived by replaying the contract's
confirmed canonical ZeroChain transactions. There is no separately stored
authoritative projection, checkpoint, or state database. A hash or short marker
alone cannot recover data whose preimage is unavailable. Do not claim that
this compact OP_RETURN envelope by itself stores the entire matrix history.

## Parser flags

The read-only block scanner exposes:

- `op_return`, `op_return_valid`, `op_return_malformed`
- `altyn_contract_marker`
- `contract_operation:<OPERATION>`
- `contract_metadata_valid`
- `contract_id:<CONTRACT_ID>`
- `contract_protocol_version:<VERSION>`
- `contract_sequence`
- `contract_metadata_absent_or_invalid`

These are recognition/indexing flags only. They do not authorize execution.
Malformed or incomplete metadata remains visible to the explorer but must not
be promoted to a verified contract event by the AZVM processing path.
