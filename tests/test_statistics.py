"""Tests for statistics row building."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.aquatrax.api import HourlyRead
from custom_components.aquatrax.coordinator import statistic_id_for
from custom_components.aquatrax.statistics import build_rows

T0 = datetime(2026, 10, 20, 7, tzinfo=UTC)
H = timedelta(hours=1)


def test_rows_are_contiguous_and_cumulative() -> None:
    reads = [HourlyRead(T0, 10), HourlyRead(T0 + 3 * H, 30)]
    rows = build_rows(reads, T0, anchor_sum=100)
    assert [r["start"] for r in rows] == [T0 + i * H for i in range(4)]
    assert [r["state"] for r in rows] == [10, 0, 0, 30]
    assert [r["sum"] for r in rows] == [110, 110, 110, 140]


def test_reads_before_window_ignored() -> None:
    reads = [HourlyRead(T0 - H, 999), HourlyRead(T0, 10)]
    rows = build_rows(reads, T0, anchor_sum=0)
    assert [r["sum"] for r in rows] == [10]


def test_nothing_new() -> None:
    assert build_rows([HourlyRead(T0, 10)], T0 + H, 5) == []


def test_statistic_id_is_valid() -> None:
    assert statistic_id_for("gilroy", "AB-12") == "aquatrax:gilroy_ab_12_water"
