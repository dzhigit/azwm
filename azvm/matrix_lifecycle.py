"""Pure 1-3-9 participant progress derivation.

These helpers translate a lifetime count of confirmed participant payouts
into the existing 1-3-9 level tuple. They do not read or persist history,
infer whether a payout is confirmed, or establish chain authority. The caller
must derive the count by replaying the participant's actual confirmed payout
outputs from the contract's canonical ZeroChain transaction sequence.
"""
from __future__ import annotations

from typing import Any


_LEVELS: tuple[tuple[int, int], ...] = (
    (1, 1),
    (2, 3),
    (3, 9),
    (4, 27),
)
_PREFIX_PAYOUTS: tuple[int, ...] = (0, 1, 4, 13)
TOTAL_REQUIRED_PAYOUTS = 40


class MatrixProgressError(ValueError):
    """Raised when a participant progress tuple is outside the 1-3-9 rules."""


def progress_from_level(level: Any, paid_in_level: Any) -> dict[str, Any]:
    """Derive lifetime progress from a valid active Lua queue tuple.

    Active queue rows must have paid_in_level strictly below the current
    level's required count. The completed 40/40 state is never an active row.
    """
    if type(level) is not int or not 1 <= level <= len(_LEVELS):
        raise MatrixProgressError("matrix_progress_level_invalid")
    required = _LEVELS[level - 1][1]
    if type(paid_in_level) is not int or not 0 <= paid_in_level < required:
        raise MatrixProgressError("matrix_progress_level_counter_invalid")

    paid_total = _PREFIX_PAYOUTS[level - 1] + paid_in_level
    return {
        "level": level,
        "paid_in_level": paid_in_level,
        "paid_total": paid_total,
        "next_payout_number": paid_total + 1,
        "status": "active",
    }


def progress_from_paid_total(paid_total: Any) -> dict[str, Any]:
    """Derive the canonical level tuple/status from a lifetime payout count."""
    if type(paid_total) is not int or not 0 <= paid_total <= TOTAL_REQUIRED_PAYOUTS:
        raise MatrixProgressError("matrix_progress_total_invalid")

    if paid_total == TOTAL_REQUIRED_PAYOUTS:
        return {
            "level": 4,
            "paid_in_level": 27,
            "paid_total": TOTAL_REQUIRED_PAYOUTS,
            "next_payout_number": None,
            "status": "retired",
        }

    for index in range(len(_LEVELS) - 1, -1, -1):
        if paid_total >= _PREFIX_PAYOUTS[index]:
            return {
                "level": index + 1,
                "paid_in_level": paid_total - _PREFIX_PAYOUTS[index],
                "paid_total": paid_total,
                "next_payout_number": paid_total + 1,
                "status": "active",
            }

    # The zero-payout participant is level 1 with no level-local payments.
    raise AssertionError("matrix_progress_mapping_incomplete")


def validate_active_progress_record(record: Any) -> dict[str, Any]:
    """Validate a minimal active queue record and return derived progress."""
    if not isinstance(record, dict):
        raise MatrixProgressError("matrix_progress_record_invalid")
    derived = progress_from_level(record.get("level"), record.get("paid"))
    address = record.get("address")
    if (
        not isinstance(address, str)
        or not address
        or address != address.strip()
        or len(address) > 256
    ):
        raise MatrixProgressError("matrix_progress_address_invalid")
    return {"address": address, **derived}
