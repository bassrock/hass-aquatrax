"""Turn AMI reads into long-term statistics rows."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.recorder.models import StatisticData

from .api import HourlyRead

HOUR = timedelta(hours=1)


def build_rows(
    reads: list[HourlyRead], window_start: datetime, anchor_sum: float
) -> list[StatisticData]:
    """Accumulate observed hours only. A missing reading is not a measured zero."""
    by_start = {r.start: r.gallons for r in reads if r.start >= window_start}
    rows: list[StatisticData] = []
    total = anchor_sum
    for hour, value in sorted(by_start.items()):
        total += value
        rows.append(StatisticData(start=hour, state=value, sum=total))
    return rows
