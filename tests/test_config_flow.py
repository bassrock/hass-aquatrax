"""Tests for the config flow."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aquatrax.api import AquaTraxAuthError, HourlyRead
from custom_components.aquatrax.const import (
    CONF_ACCOUNT,
    CONF_METER,
    CONF_UTILITY,
    DOMAIN,
)

CLIENT = "custom_components.aquatrax.api.AquaTraxClient"
USER = {"utility": "gilroy", CONF_USERNAME: "user@example.com", CONF_PASSWORD: "pw"}


async def test_single_account_meter_with_data(hass) -> None:
    async def hourly(account, meter, start, end):
        return (
            [HourlyRead(datetime(2026, 1, 1, tzinfo=UTC), 10)] if meter == "M1" else []
        )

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
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ACCOUNT] == "A1"
    assert result["data"][CONF_METER] == "M1"
    assert result["result"].unique_id == "gilroy_A1_M1"


async def test_morgan_hill_account_and_meter_selection(hass) -> None:
    primary_account = "00010001-0007"
    secondary_account = "00010002-0007"

    async def portal_response(path, params=None):
        if path == "/MVPDashboard/GetAccountList":
            return {
                "Table": [
                    {"AccountNumber": secondary_account, "IsPrimary": 0},
                    {"AccountNumber": primary_account, "IsPrimary": 1},
                ]
            }
        if path == "/MVPUsage/GetMeterDetails":
            assert params["utilityId"] == "22"
            assert params["utilityAccountNumber"] == secondary_account
            return {
                "Results": {
                    "Table": [{"meternumber": meter} for meter in ("M1", "OLD", "M2")]
                }
            }
        assert path == "/MVPUsage/GetWaterUsage"
        request = json.loads(params["request"])
        assert request["WaterAccountNumber"] == secondary_account
        if request["MeterNumber"] == "OLD":
            return {"Results": {"Table": []}}
        return {
            "Results": {
                "Table": [
                    {"UsageDate": "2026-01-01", "Hourly": "1:00 AM", "TotalValue": 10}
                ]
            }
        }

    with (
        patch(f"{CLIENT}.async_login", AsyncMock()),
        patch(f"{CLIENT}._get", side_effect=portal_response),
        patch("custom_components.aquatrax.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        flow_id = result["flow_id"]
        utility_selector = result["data_schema"].schema[CONF_UTILITY]
        assert "morganhill" in utility_selector.config["options"]

        result = await hass.config_entries.flow.async_configure(
            flow_id, {**USER, CONF_UTILITY: "morganhill"}
        )
        assert result["step_id"] == "account"
        assert result["data_schema"].schema[CONF_ACCOUNT].config["options"] == [
            primary_account,
            secondary_account,
        ]

        result = await hass.config_entries.flow.async_configure(
            flow_id, {CONF_ACCOUNT: secondary_account}
        )
        assert result["step_id"] == "meter"
        assert result["data_schema"].schema[CONF_METER].config["options"] == [
            "M1",
            "M2",
        ]

        result = await hass.config_entries.flow.async_configure(
            flow_id, {CONF_METER: "M2"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "AquaTrax City of Morgan Hill"
    assert result["data"][CONF_UTILITY] == "morganhill"
    assert result["data"][CONF_ACCOUNT] == secondary_account
    assert result["data"][CONF_METER] == "M2"
    assert result["result"].unique_id == f"morganhill_{secondary_account}_M2"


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
