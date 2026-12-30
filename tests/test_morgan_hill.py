"""Verify Morgan Hill backfill and corrections through the recorder."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import accumulate, pairwise
from unittest.mock import AsyncMock, patch

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfVolume
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.aquatrax.api import HourlyRead
from custom_components.aquatrax.const import BACKFILL_LOOKBACK, DOMAIN

CLIENT = "custom_components.aquatrax.api.AquaTraxClient"
STATISTIC_ID = "aquatrax:morganhill_m1_water"


async def test_morgan_hill_backfill_and_revision(hass, freezer) -> None:
    """Fetch contiguous local date ranges and replace revised hourly readings."""
    freezer.move_to(datetime(2026, 1, 17, 2, tzinfo=UTC))
    hass.config.units = US_CUSTOMARY_SYSTEM
    today = date(2026, 1, 16)
    yesterday = today - timedelta(days=1)
    # Midnight Pacific on the previous local day.
    first_hour = datetime(2026, 1, 15, 8, tzinfo=UTC)
    readings = [
        HourlyRead(first_hour + timedelta(hours=hour), float(hour + 1))
        for hour in range(24)
    ]
    omitted_hours: set[datetime] = set()

    def fetch_hourly(
        account: str, meter: str, start: date, end: date
    ) -> list[HourlyRead]:
        assert (account, meter) == ("A1", "M1")
        assert timedelta(0) <= end - start <= timedelta(days=31)
        return [
            read
            for read in readings
            if start <= yesterday <= end and read.start not in omitted_hours
        ]

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "utility": "morganhill",
            "username": "user@example.com",
            "password": "pw",
            "account": "A1",
            "meter": "M1",
        },
        unique_id="morganhill_A1_M1",
    )
    entry.add_to_hass(hass)
    hourly = AsyncMock(side_effect=fetch_hourly)

    async def assert_usage() -> None:
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)
        stats = await get_instance(hass).async_add_executor_job(
            statistics_during_period,
            hass,
            first_hour - timedelta(hours=1),
            None,
            {STATISTIC_ID},
            "hour",
            None,
            {"state", "sum"},
        )
        rows = stats[STATISTIC_ID]
        gallons = [read.gallons for read in readings]
        assert [row["start"] for row in rows] == [
            read.start.timestamp() for read in readings
        ]
        assert [row["state"] for row in rows] == gallons
        assert [row["sum"] for row in rows] == list(accumulate(gallons))

        entity_id = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{entry.unique_id}_last_full_day"
        )
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.attributes["date"] == yesterday.isoformat()
        assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == UnitOfVolume.GALLONS
        assert float(state.state) == sum(gallons)

    with (
        patch(f"{CLIENT}.async_login", AsyncMock()),
        patch(f"{CLIENT}.async_get_hourly", hourly),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert entry.runtime_data.client.utility.utility_id == 22
        windows = [call.args[2:] for call in hourly.await_args_list]
        assert len(windows) > 1
        assert windows[0][0] == today - BACKFILL_LOOKBACK
        assert windows[-1][1] == today
        for (_, end), (next_start, _) in pairwise(windows):
            assert next_start == end + timedelta(days=1)

        await assert_usage()
        readings[12] = HourlyRead(readings[12].start, 53.0)
        await entry.runtime_data.async_refresh()
        await assert_usage()

        # A partial response can omit stored readings and still revise another to zero.
        omitted_hours.update((readings[8].start, readings[-1].start))
        readings[4] = HourlyRead(readings[4].start, 0.0)
        await entry.runtime_data.async_refresh()
        await assert_usage()
