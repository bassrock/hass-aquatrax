"""Tests for the config flow."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aquatrax.api import AquaTraxAuthError, HourlyRead
from custom_components.aquatrax.const import CONF_ACCOUNT, CONF_METER, DOMAIN

from datetime import UTC, datetime

CLIENT = "custom_components.aquatrax.api.AquaTraxClient"
USER = {"utility": "gilroy", CONF_USERNAME: "user@example.com", CONF_PASSWORD: "pw"}


@pytest.mark.parametrize("utility", ["gilroy", "morganhill"])
async def test_single_account_meter_with_data(hass, utility) -> None:
    async def hourly(account, meter, start, end):
        return [HourlyRead(datetime(2026, 1, 1, tzinfo=UTC), 10)] if meter == "M1" else []

    with (
        patch(f"{CLIENT}.async_login", AsyncMock()),
        patch(f"{CLIENT}.async_get_accounts", AsyncMock(return_value=["A1"])),
        patch(f"{CLIENT}.async_get_meters", AsyncMock(return_value=["M1", "OLD"])),
        patch(f"{CLIENT}.async_get_hourly", side_effect=hourly),
        patch("custom_components.aquatrax.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**USER, "utility": utility}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ACCOUNT] == "A1"
    assert result["data"][CONF_METER] == "M1"
    assert result["result"].unique_id == f"{utility}_A1_M1"


async def test_invalid_auth(hass) -> None:
    with patch(f"{CLIENT}.async_login", AsyncMock(side_effect=AquaTraxAuthError)):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_no_meter_data_aborts(hass) -> None:
    with (
        patch(f"{CLIENT}.async_login", AsyncMock()),
        patch(f"{CLIENT}.async_get_accounts", AsyncMock(return_value=["A1"])),
        patch(f"{CLIENT}.async_get_meters", AsyncMock(return_value=["M1"])),
        patch(f"{CLIENT}.async_get_hourly", AsyncMock(return_value=[])),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_meter_data"
