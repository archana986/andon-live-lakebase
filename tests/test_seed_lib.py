import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from andon_lakebase import seed_lib as s  # noqa: E402

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)
STATIONS = ["BS-01", "BS-02", "BS-03", "GA-01"]
REASONS = ["MECH-ROBOT", "MAT-STARVE", "QUAL-HOLD"]
TEMPLATES = [
    {"station_id": "BS-03", "reason_code": "MECH-ROBOT", "downtime_min": 8.0},
    {"station_id": "GA-01", "reason_code": "MAT-STARVE", "downtime_min": 3.0},
    {"station_id": "BS-01", "reason_code": "MECH-JAM", "downtime_min": None},
]


def gen(**kw):
    args = dict(templates=TEMPLATES, stations=STATIONS, reasons=REASONS, now=NOW)
    args.update(kw)
    return s.generate_stops(**args)


def test_default_count_is_about_200():
    assert len(gen()) == 200


def test_exact_count_is_respected():
    assert len(gen(n=37)) == 37


def test_deterministic_for_the_same_seed():
    assert gen(seed=1) == gen(seed=1)


def test_different_seed_changes_the_data():
    assert gen(seed=1) != gen(seed=2)


def test_all_stops_are_in_the_last_seven_days_and_not_in_the_future():
    for r in gen():
        assert NOW - timedelta(days=7) <= r["raised_at"] <= NOW


def test_stations_and_reasons_come_from_the_dimension_lists():
    for r in gen():
        assert r["station_id"] in STATIONS
        assert r["reason_code"] in REASONS


def test_exactly_open_count_stops_are_open_and_recent():
    rows = gen(open_count=6)
    open_rows = [r for r in rows if r["status"] == "OPEN"]
    assert len(open_rows) == 6
    for r in open_rows:
        assert r["closed_at"] is None
        assert NOW - r["raised_at"] <= timedelta(minutes=40)


def test_closed_stops_close_after_they_are_raised_and_not_in_the_future():
    for r in gen():
        if r["status"] == "CLOSED":
            assert r["raised_at"] < r["closed_at"] <= NOW


def test_no_personal_data_in_raised_by():
    for r in gen():
        assert re.fullmatch(r"Operator \d{1,2}", r["raised_by"])


def test_rows_are_sorted_by_raised_at():
    rows = gen()
    assert [r["raised_at"] for r in rows] == sorted(r["raised_at"] for r in rows)


def test_unknown_template_codes_fall_back_to_dimension_lists():
    # MECH-JAM is not in REASONS, so it must never appear.
    assert all(r["reason_code"] != "MECH-JAM" for r in gen())


def test_missing_downtime_still_gives_a_positive_duration():
    for r in gen(templates=[{"station_id": "BS-01", "reason_code": "MECH-ROBOT", "downtime_min": None}]):
        if r["status"] == "CLOSED":
            assert r["closed_at"] > r["raised_at"]


def test_empty_inputs_are_rejected():
    with pytest.raises(ValueError):
        gen(stations=[])
    with pytest.raises(ValueError):
        gen(reasons=[])
    with pytest.raises(ValueError):
        gen(open_count=500, n=10)


def test_naive_now_is_rejected():
    with pytest.raises(ValueError, match="timezone"):
        gen(now=datetime(2026, 11, 24, 15, 0))
