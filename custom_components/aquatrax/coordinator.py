"""Polls AquaTrax and imports hourly usage as external statistics."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from .api import AquaTraxApiError, AquaTraxAuthError, AquaTraxClient, HourlyRead
from .const import (
    BACKFILL_LOOKBACK,
    CONF_ACCOUNT,
    CONF_METER,
    DOMAIN,
    LOGGER,
    OVERWRITE_WINDOW,
    UPDATE_INTERVAL,
)
from .statistics import HOUR, build_rows

type AquaTraxConfigEntry = ConfigEntry[AquaTraxCoordinator]


@dataclass
class AquaTraxData:
    """What the sensors show after a poll."""

    latest_hour_end: datetime | None
    last_full_day: date | None
    last_full_day_gallons: float | None
    hours_imported: int


def statistic_id_for(utility_slug: str, meter: str) -> str:
    """Return the external statistic id for a meter."""
    object_id = re.sub(r"[^a-z0-9]+", "_", f"{utility_slug}_{meter}_water".lower())
    return f"{DOMAIN}:{object_id.strip('_')}"


class AquaTraxCoordinator(DataUpdateCoordinator[AquaTraxData]):
    """Fetch AMI reads and keep the external statistic up to date."""

    config_entry: AquaTraxConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: AquaTraxConfigEntry, client: AquaTraxClient
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.account: str = entry.data[CONF_ACCOUNT]
        self.meter: str = entry.data[CONF_METER]
        self.tz = ZoneInfo(client.utility.time_zone)
        self.statistic_id = statistic_id_for(client.utility.slug, self.meter)
        self.metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"AquaTrax {client.utility.name} water",
            source=DOMAIN,
            statistic_id=self.statistic_id,
            unit_class=VolumeConverter.UNIT_CLASS,
            unit_of_measurement=UnitOfVolume.GALLONS,
        )

    async def _fetch(self, start: date, end: date) -> list[HourlyRead]:
        reads: list[HourlyRead] = []
        chunk_start = start
        # Both endpoints are inclusive.
        span = timedelta(days=self.client.utility.max_dates - 1)
        while chunk_start <= end:
            chunk_end = min(end, chunk_start + span)
            reads.extend(
                await self.client.async_get_hourly(
                    self.account, self.meter, chunk_start, chunk_end
                )
            )
            chunk_start = chunk_end + timedelta(days=1)
        return sorted({r.start: r for r in reads}.values(), key=lambda r: r.start)

    async def _async_update_data(self) -> AquaTraxData:
        now = dt_util.utcnow()
        today = now.astimezone(self.tz).date()
        # Include the preceding cumulative sum and keep native gallons.
        limit = OVERWRITE_WINDOW // HOUR + 2
        stats = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics,
            self.hass,
            limit,
            self.statistic_id,
            False,
            {"state", "sum"},
        )
        stored = sorted(stats.get(self.statistic_id, []), key=lambda row: row["start"])
        anchor_sum = 0.0
        by_hour: dict[datetime, HourlyRead] = {}
        if stored:
            last_start = dt_util.utc_from_timestamp(stored[-1]["start"])
            window_start = min(
                now.replace(minute=0, second=0, microsecond=0) - OVERWRITE_WINDOW,
                last_start + HOUR,
            )
            if len(stored) == limit and stored[0]["start"] >= window_start.timestamp():
                raise UpdateFailed("Missing cumulative sum before the update window")
            fetch_from = window_start.astimezone(self.tz).date() - timedelta(days=1)
            for row in stored:
                start = dt_util.utc_from_timestamp(row["start"])
                if start < window_start:
                    anchor_sum = float(row["sum"])
                elif start + HOUR <= now and row.get("state") is not None:
                    by_hour[start] = HourlyRead(start, float(row["state"]))
        else:
            LOGGER.info("No AquaTrax statistics yet, backfilling history")
            fetch_from = today - BACKFILL_LOOKBACK
            window_start = datetime.min.replace(tzinfo=UTC)

        try:
            fetched = await self._fetch(fetch_from, today)
        except AquaTraxAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AquaTraxApiError as err:
            raise UpdateFailed(str(err)) from err

        # A partial response can revise some hours and omit others. Preserve
        # omitted observations and recompute later sums from the same anchor.
        by_hour.update((r.start, r) for r in fetched if r.start + HOUR <= now)
        reads = sorted(by_hour.values(), key=lambda r: r.start)
        rows = build_rows(reads, window_start, anchor_sum)
        if rows:
            async_add_external_statistics(self.hass, self.metadata, rows)
        return self._summarize(reads, len(rows))

    def _summarize(self, reads: list[HourlyRead], imported: int) -> AquaTraxData:
        if not reads:
            return AquaTraxData(None, None, None, imported)
        latest_end = reads[-1].start + HOUR
        days: dict[date, dict[datetime, float]] = {}
        for read in reads:
            day = read.start.astimezone(self.tz).date()
            days.setdefault(day, {})[read.start] = read.gallons

        for day, hours in reversed(days.items()):
            # Count elapsed hours between local midnights, including DST changes.
            midnight = datetime.combine(day, time.min, self.tz)
            following = midnight + timedelta(days=1)
            duration = following.astimezone(UTC) - midnight.astimezone(UTC)
            if len(hours) == duration // HOUR:
                return AquaTraxData(latest_end, day, sum(hours.values()), imported)
        return AquaTraxData(latest_end, None, None, imported)
