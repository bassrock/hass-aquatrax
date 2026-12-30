"""Tests for statistics rows and daily summaries."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from typing import cast
from zoneinfo import ZoneInfo

import pytest

from custom_components.aquatrax.api import HourlyRead
from custom_components.aquatrax.coordinator import AquaTraxCoordinator, statistic_id_for
from custom_components.aquatrax.statistics import build_rows

T0 = datetime(2026, 10, 20, 7, tzinfo=UTC)
H = timedelta(hours=1)
LA = ZoneInfo("America/Los_Angeles")


def test_rows_preserve_reported_zeroes_and_skip_missing_hours() -> None:
    reads = [HourlyRead(T0, 10), HourlyRead(T0 + H, 0), HourlyRead(T0 + 3 * H, 30)]
    rows = build_rows(reads, T0, anchor_sum=100)
    assert [r["start"] for r in rows] == [T0, T0 + H, T0 + 3 * H]
    assert [r["state"] for r in rows] == [10, 0, 30]
    assert [r["sum"] for r in rows] == [110, 110, 140]


def test_reads_before_window_ignored() -> None:
    reads = [HourlyRead(T0 - H, 999), HourlyRead(T0, 10)]
    rows = build_rows(reads, T0, anchor_sum=0)
    assert [r["sum"] for r in rows] == [10]


def test_nothing_new() -> None:
    assert build_rows([HourlyRead(T0, 10)], T0 + H, 5) == []


def test_statistic_id_is_valid() -> None:
    assert statistic_id_for("gilroy", "AB-12") == "aquatrax:gilroy_ab_12_water"


@pytest.mark.parametrize(
    ("day", "hours", "missing_hour", "gallons"),
    [
        pytest.param(date(2025, 1, 8), 24, 12, 2.0, id="ordinary-day-with-gap"),
        pytest.param(date(2025, 1, 8), 24, None, 0.0, id="ordinary-zero-usage-day"),
        pytest.param(date(2025, 3, 9), 23, None, 2.0, id="spring-forward"),
        pytest.param(date(2025, 11, 2), 25, None, 2.0, id="fall-back"),
        pytest.param(date(2025, 11, 2), 25, 2, 2.0, id="fall-back-with-missing-fold"),
    ],
)
def test_summary_requires_every_real_hour_of_the_local_day(
    day: date, hours: int, missing_hour: int | None, gallons: float
) -> None:
    start = datetime.combine(day, time.min, tzinfo=LA).astimezone(UTC)
    reads = [
        HourlyRead(start + index * H, gallons)
        for index in range(hours)
        if index != missing_hour
    ]
    coordinator = cast(AquaTraxCoordinator, SimpleNamespace(tz=LA))

    summary = AquaTraxCoordinator._summarize(coordinator, reads, len(reads))

    assert summary.latest_hour_end == start + hours * H
    assert summary.hours_imported == len(reads)
    if missing_hour is None:
        assert summary.last_full_day == day
        assert summary.last_full_day_gallons == hours * gallons
    else:
        assert summary.last_full_day is None
        assert summary.last_full_day_gallons is None
