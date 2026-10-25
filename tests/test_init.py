"""End-to-end: set up the entry and check the imported statistics."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.aquatrax.api import HourlyRead
from custom_components.aquatrax.const import DOMAIN

CLIENT = "custom_components.aquatrax.api.AquaTraxClient"
DATA = {
    "utility": "gilroy",
    "username": "user@example.com",
    "password": "pw",
    "account": "A1",
    "meter": "M1",
}
STAT = "aquatrax:gilroy_m1_water"


async def test_backfill_then_overwrite(hass) -> None:
    hour0 = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(days=5)
    first = [HourlyRead(hour0 + timedelta(hours=i), 10.0) for i in range(100)]
    # On the next poll the newest hour is revised and two more are published.
    second = first[:-1] + [
        HourlyRead(first[-1].start, 50.0),
        HourlyRead(first[-1].start + timedelta(hours=1), 20.0),
        HourlyRead(first[-1].start + timedelta(hours=2), 20.0),
    ]
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="gilroy_A1_M1")
    entry.add_to_hass(hass)
    hourly = AsyncMock(return_value=first)
    with (
        patch(f"{CLIENT}.async_login", AsyncMock()),
        patch(f"{CLIENT}.async_get_hourly", hourly),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)

        hourly.return_value = second
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)

    stats = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour0 - timedelta(hours=1),
        None,
        {STAT},
        "hour",
        None,
        {"state", "sum"},
    )
    rows = stats[STAT]
    assert len(rows) == 102
    assert rows[98]["sum"] == 990.0
    assert rows[99]["state"] == 50.0
    assert rows[-1]["sum"] == 990.0 + 50 + 20 + 20
    sums = [r["sum"] for r in rows]
    assert sums == sorted(sums)

    state = hass.states.get("sensor.aquatrax_city_of_gilroy_water_meter_last_full_day_usage")
    assert state is not None
