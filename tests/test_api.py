"""Tests for payload parsing and the portal client."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from zoneinfo import ZoneInfo

import pytest

from custom_components.aquatrax.api import (
    AquaTraxAuthError,
    AquaTraxClient,
    decode_payload,
    parse_hourly,
)
from custom_components.aquatrax.const import BASE_URL, UTILITIES

LA = ZoneInfo("America/Los_Angeles")


def test_decode_double_wrapped() -> None:
    inner = {"Results": {"Table": [{"x": 1}]}}
    assert decode_payload(json.dumps(json.dumps(inner))) == inner
    assert decode_payload(json.dumps(inner)) == inner
    assert decode_payload("") is None
    assert decode_payload('""') is None


def test_hour_labels_are_hour_ending() -> None:
    rows = [
        {"UsageDate": "2026-10-23T00:00:00", "Hourly": "12:00 AM", "TotalValue": 10.0},
        {"UsageDate": "2026-10-23T00:00:00", "Hourly": " 1:00 AM", "TotalValue": 20.0},
        {"UsageDate": "2026-10-23T00:00:00", "Hourly": " 3:00 PM", "TotalValue": 0.0},
    ]
    reads = parse_hourly(rows, LA)
    # 12:00 AM on the 23rd ends at local midnight, so it is 23:00-24:00 on the 22nd.
    assert reads[0].start == datetime(2026, 10, 22, 23, tzinfo=LA).astimezone(UTC)
    assert reads[1].start == datetime(2026, 10, 23, 0, tzinfo=LA).astimezone(UTC)
    assert reads[2].start == datetime(2026, 10, 23, 14, tzinfo=LA).astimezone(UTC)
    assert [r.gallons for r in reads] == [10.0, 20.0, 0.0]


def test_fall_back_repeated_label() -> None:
    rows = [
        {"UsageDate": "2026-11-01T00:00:00", "Hourly": " 1:00 AM", "TotalValue": 10.0},
        {"UsageDate": "2026-11-01T00:00:00", "Hourly": " 1:00 AM", "TotalValue": 30.0},
        {"UsageDate": "2026-11-01T00:00:00", "Hourly": " 2:00 AM", "TotalValue": 40.0},
    ]
    reads = parse_hourly(rows, LA)
    assert len(reads) == 3
    assert [(b.start - a.start).total_seconds() for a, b in zip(reads, reads[1:])] == [
        3600,
        3600,
    ]


def test_missing_first_fall_back_hour() -> None:
    row = {"UsageDate": "2026-11-01", "Hourly": "1:00 AM"}
    reads = parse_hourly([dict(row, TotalValue=None), dict(row, TotalValue=0)], LA)
    assert [(r.start, r.gallons) for r in reads] == [(datetime(2026, 11, 1, 8, tzinfo=UTC), 0)]


def test_bad_rows_skipped() -> None:
    rows = [{"UsageDate": "garbage", "Hourly": "1:00 AM"}, {"Hourly": "2:00 AM"}]
    assert parse_hourly(rows, LA) == []


LOGIN_PAGE = (
    '<form id="ssoLoginFormID"><input name="__RequestVerificationToken" '
    'type="hidden" value="sso-token" /></form>'
    '<form id="loginFormID" method="post"><input name="__RequestVerificationToken" '
    'type="hidden" value="login-token" /></form>'
)


async def test_login_rejected(hass, aioclient_mock) -> None:
    aioclient_mock.get(f"{BASE_URL}/gilroy", text=LOGIN_PAGE)
    aioclient_mock.post(f"{BASE_URL}/Account/Login", text="bad password")
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    client = AquaTraxClient(
        async_get_clientsession(hass), UTILITIES["gilroy"], "user@example.com", "x"
    )
    with pytest.raises(AquaTraxAuthError):
        await client.async_login()
    form = aioclient_mock.mock_calls[1][2]
    assert form["__RequestVerificationToken"] == "login-token"
    assert form["utilityId"] == "23"


@pytest.mark.parametrize(
    "expired",
    [{"status": 401}, {"status": 302, "headers": {"Location": "/Account/Login?ReturnUrl=%2F"}}],
)
async def test_session_expiry_relogs(hass, aioclient_mock, monkeypatch, expired) -> None:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    client = AquaTraxClient(
        async_get_clientsession(hass), UTILITIES["gilroy"], "user@example.com", "x"
    )
    logins = 0

    async def fake_login() -> None:
        nonlocal logins
        logins += 1
        client._logged_in = True
        aioclient_mock.clear_requests()
        aioclient_mock.get(
            f"{BASE_URL}/MVPDashboard/GetAccountList",
            text=json.dumps(json.dumps({"Table": [{"AccountNumber": "1-2", "IsPrimary": 1}]})),
        )

    monkeypatch.setattr(client, "async_login", fake_login)
    client._logged_in = True
    aioclient_mock.get(f"{BASE_URL}/MVPDashboard/GetAccountList", **expired)
    assert await client.async_get_accounts() == ["1-2"]
    assert logins == 1


@pytest.mark.parametrize("login", [
    {"status": 302, "headers": {"Location": "/MvpDashboard"}},
    {"text": '<a href="/MvpUsage">Usage</a>'},
])
async def test_morgan_hill(hass, aioclient_mock, login) -> None:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    base = "https://www.myaquatrax.com"
    client = AquaTraxClient(
        async_get_clientsession(hass), UTILITIES["morganhill"], "user@example.com", "x"
    )
    aioclient_mock.get(f"{base}/morganhill", text=LOGIN_PAGE)
    settings = {
        "UtilityId": 22, "MFAEnabled": False, "IsRegistration": True,
        "ssoenable": 1, "InvoiceCoudstatus": 0,
    }
    aioclient_mock.get(
        f"{base}/common/GetMasterUtilityList", json={"Results": {"Table": [settings]}}
    )
    aioclient_mock.post(f"{base}/Account/Login", **login)
    day = datetime(2026, 1, 15).date()
    rows = [
        {"UsageDate": day.isoformat(), "Hourly": hour, "TotalValue": value}
        for hour, value in [("12:00 AM", 4.5), ("1:00 AM", 0), ("2:00 AM", None)]
    ]
    aioclient_mock.get(f"{base}/MVPUsage/GetWaterUsage", json={"Results": {"Table": rows}})
    reads = await client.async_get_hourly("A", "M", day, day)
    form = aioclient_mock.mock_calls[2][2]
    assert (form["utilityId"], form["IsSSOEnabled"], form["IsRegistration"]) == ("22", "1", "true")
    assert reads[0].start == datetime(2026, 1, 15, 8, tzinfo=UTC)
    assert [r.gallons for r in reads] == [4.5, 0]
