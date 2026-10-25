"""Turn AMI reads into long-term statistics rows."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.recorder.models import StatisticData

from .api import HourlyRead

HOUR = timedelta(hours=1)


def build_rows(
    reads: list[HourlyRead], window_start: datetime, anchor_sum: float
) -> list[StatisticData]:
    """Build contiguous hourly rows from window_start to the newest read.

    Hours the portal skipped inside that range are written as zero, so the running
    sum never has holes. anchor_sum is the sum at the end of the hour before
    window_start (0 on a fresh backfill).
    """
    by_start = {r.start: r.gallons for r in reads if r.start >= window_start}
    if not by_start:
        return []
    rows: list[StatisticData] = []
    total = anchor_sum
    hour = window_start
    last = max(by_start)
    while hour <= last:
        value = by_start.get(hour, 0.0)
        total += value
        rows.append(StatisticData(start=hour, state=value, sum=total))
        hour += HOUR
    return rows
