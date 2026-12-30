"""Polls AquaTrax and imports hourly usage as external statistics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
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
    BACKFILL_CHUNK,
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
        # Morgan Hill accepts at most 32 calendar dates, including both endpoints.
        chunk = timedelta(days=31) if self.client.utility.slug == "morganhill" else BACKFILL_CHUNK
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(end, chunk_start + chunk)
            reads.extend(
                await self.client.async_get_hourly(
                    self.account, self.meter, chunk_start, chunk_end
                )
            )
            chunk_start = chunk_end + timedelta(days=1)
        # Chunks share boundary days, so de-duplicate by hour.
        return sorted({r.start: r for r in reads}.values(), key=lambda r: r.start)

    async def _anchor(self, window_start: datetime) -> tuple[datetime, float] | None:
        """Return (hour, sum) of the last stored row before window_start."""
        stats = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            window_start - timedelta(days=365),
            window_start,
            {self.statistic_id},
            "hour",
            None,
            {"sum"},
        )
        rows = stats.get(self.statistic_id) or []
        if not rows:
            return None
        last = rows[-1]
        return dt_util.utc_from_timestamp(last["start"]), float(last.get("sum") or 0.0)

    async def _async_update_data(self) -> AquaTraxData:
        now = dt_util.utcnow()
        today = now.astimezone(self.tz).date()
        last = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, self.statistic_id, True, {"sum"}
        )
        try:
            if not last:
                LOGGER.info("No AquaTrax statistics yet, backfilling history")
                reads = await self._fetch(today - BACKFILL_LOOKBACK, today)
                window_start = reads[0].start if reads else None
                anchor_sum = 0.0
            else:
                last_start = dt_util.utc_from_timestamp(last[self.statistic_id][0]["start"])
                window_start = min(
                    now.replace(minute=0, second=0, microsecond=0) - OVERWRITE_WINDOW,
                    last_start + HOUR,
                )
                fetch_from = (window_start.astimezone(self.tz) - timedelta(days=1)).date()
                reads = await self._fetch(fetch_from, today)
                anchor = await self._anchor(window_start)
                if anchor is None:
                    # Nothing stored before the window: treat as a fresh history.
                    window_start = reads[0].start if reads else None
                    anchor_sum = 0.0
                else:
                    window_start = anchor[0] + HOUR
                    anchor_sum = anchor[1]
        except AquaTraxAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AquaTraxApiError as err:
            raise UpdateFailed(str(err)) from err

        rows = build_rows(reads, window_start, anchor_sum) if window_start else []
        if rows:
            async_add_external_statistics(self.hass, self.metadata, rows)
        return self._summarize(reads, len(rows))

    def _summarize(self, reads: list[HourlyRead], imported: int) -> AquaTraxData:
        if not reads:
            return AquaTraxData(None, None, None, imported)
        latest_end = reads[-1].start + HOUR
        # The newest local day whose final hour has been published.
        last_day = (latest_end.astimezone(self.tz) - HOUR).date()
        if latest_end.astimezone(self.tz).hour != 0:
            last_day -= timedelta(days=1)
        day_total = sum(
            r.gallons for r in reads if r.start.astimezone(self.tz).date() == last_day
        )
        has_day = any(r.start.astimezone(self.tz).date() == last_day for r in reads)
        return AquaTraxData(
            latest_end,
            last_day if has_day else None,
            day_total if has_day else None,
            imported,
        )
