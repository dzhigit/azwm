"""Link confirmed EVENT and PAYOUT transactions by the agreed event sequence.

The OP_RETURN envelope documents that an EVENT and its resulting PAYOUT use
the same contract ID, protocol version, and event sequence. This module only
proves that relationship and canonical ordering. It does not infer allocation
roles, payout amounts, participant enrollment, or FIFO state.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .contract_transaction_history import LocatedContractTransaction


class ContractEventPayoutLinkError(ValueError):
    """Raised when EVENT/PAYOUT transaction linkage is ambiguous or invalid."""


@dataclass(frozen=True)
class ContractEventPayoutPair:
    contract_id: str
    protocol_version: int
    sequence: int
    event: LocatedContractTransaction
    payout: LocatedContractTransaction


def _position(item: LocatedContractTransaction) -> tuple[int, int]:
    return item.block_height, item.transaction_index


def link_contract_events_to_payouts(
    history: Iterable[LocatedContractTransaction],
) -> tuple[ContractEventPayoutPair, ...]:
    """Pair PAYOUT transactions with their earlier EVENT by shared sequence.

    History must be a complete canonical transaction range already read from
    ZeroChain. An EVENT without a PAYOUT is left unpaired, omitted from the returned pairs,
    and is not treated as a completed payment. Every PAYOUT must have exactly one
    earlier EVENT with the same contract ID, protocol version, and sequence.
    """
    events: dict[tuple[str, int, int], LocatedContractTransaction] = {}
    payouts: dict[tuple[str, int, int], LocatedContractTransaction] = {}
    seen_txids: set[str] = set()

    for item in history:
        if not isinstance(item, LocatedContractTransaction):
            raise ContractEventPayoutLinkError(
                "contract_event_payout_history_item_invalid"
            )
        tx = item.transaction
        if tx.txid in seen_txids:
            raise ContractEventPayoutLinkError(
                "contract_event_payout_duplicate_txid"
            )
        seen_txids.add(tx.txid)

        if tx.operation not in {"EVENT", "PAYOUT"}:
            continue

        key = (tx.contract_id, tx.protocol_version, tx.sequence)
        target = events if tx.operation == "EVENT" else payouts
        if key in target:
            code = (
                "contract_event_payout_duplicate_event_sequence"
                if tx.operation == "EVENT"
                else "contract_event_payout_duplicate_payout_sequence"
            )
            raise ContractEventPayoutLinkError(code)
        target[key] = item

    pairs: list[ContractEventPayoutPair] = []
    for key, payout in payouts.items():
        event = events.get(key)
        if event is None:
            raise ContractEventPayoutLinkError(
                "contract_event_payout_orphan_payout"
            )
        if _position(event) >= _position(payout):
            raise ContractEventPayoutLinkError(
                "contract_event_payout_order_invalid"
            )
        pairs.append(ContractEventPayoutPair(
            contract_id=key[0],
            protocol_version=key[1],
            sequence=key[2],
            event=event,
            payout=payout,
        ))

    pairs.sort(key=lambda pair: _position(pair.event))
    return tuple(pairs)
