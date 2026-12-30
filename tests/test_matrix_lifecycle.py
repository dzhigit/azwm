import pytest

from azvm.matrix_lifecycle import (
    MatrixProgressError,
    progress_from_level,
    progress_from_paid_total,
    validate_active_progress_record,
)


@pytest.mark.parametrize(
    ("paid_total", "level", "paid_in_level", "status", "next_number"),
    [
        (0, 1, 0, "active", 1),
        (1, 2, 0, "active", 2),
        (4, 3, 0, "active", 5),
        (13, 4, 0, "active", 14),
        (14, 4, 1, "active", 15),
        (39, 4, 26, "active", 40),
        (40, 4, 27, "retired", None),
    ],
)
def test_lifetime_progress_boundaries(
    paid_total, level, paid_in_level, status, next_number
):
    result = progress_from_paid_total(paid_total)
    assert result == {
        "level": level,
        "paid_in_level": paid_in_level,
        "paid_total": paid_total,
        "next_payout_number": next_number,
        "status": status,
    }


@pytest.mark.parametrize("paid_total", range(40))
def test_active_level_tuple_round_trips_to_lifetime_count(paid_total):
    canonical = progress_from_paid_total(paid_total)
    derived = progress_from_level(
        canonical["level"], canonical["paid_in_level"]
    )
    assert derived["paid_total"] == paid_total
    assert derived["status"] == "active"


@pytest.mark.parametrize(
    ("level", "paid"),
    [
        (0, 0),
        (5, 0),
        (True, 0),
        (1, -1),
        (1, 1),
        (2, 3),
        (3, 9),
        (4, 27),
        (4, False),
    ],
)
def test_active_queue_rejects_invalid_or_completed_level_tuple(level, paid):
    with pytest.raises(MatrixProgressError):
        progress_from_level(level, paid)


@pytest.mark.parametrize("paid_total", [-1, 41, True, 1.0, "1", None])
def test_lifetime_count_rejects_non_integer_or_out_of_range_values(paid_total):
    with pytest.raises(MatrixProgressError, match="matrix_progress_total_invalid"):
        progress_from_paid_total(paid_total)


def test_active_queue_record_requires_exact_nonblank_address():
    assert validate_active_progress_record(
        {"address": "ZERO-ADDR", "level": 4, "paid": 26}
    )["next_payout_number"] == 40
    for address in ("", " ", " padded "):
        with pytest.raises(MatrixProgressError, match="matrix_progress_address_invalid"):
            validate_active_progress_record(
                {"address": address, "level": 1, "paid": 0}
            )


def test_retired_progress_has_no_next_payout_and_is_not_an_active_row():
    retired = progress_from_paid_total(40)
    assert retired["status"] == "retired"
    assert retired["next_payout_number"] is None
    with pytest.raises(MatrixProgressError):
        progress_from_level(retired["level"], retired["paid_in_level"])
