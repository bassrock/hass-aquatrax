"""Tests for payload parsing and the portal client."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.aquatrax.api import (
    AquaTraxAuthError,
    AquaTraxClient,
    HourlyRead,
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
    assert [(b.start - a.start).total_seconds() for a, b in pairwise(reads)] == [
        3600,
        3600,
    ]


def test_null_first_fold_does_not_move_second_reading() -> None:
    label = {"UsageDate": "2026-11-01", "Hourly": "1:00 AM"}
    rows = [dict(label, TotalValue=None), dict(label, TotalValue=2)]
    assert parse_hourly(rows, LA, hour_ending=False) == [
        HourlyRead(datetime(2026, 11, 1, 9, tzinfo=UTC), 2)
    ]


def test_bad_rows_skipped() -> None:
    rows = [{"UsageDate": "garbage", "Hourly": "1:00 AM"}, {"Hourly": "2:00 AM"}]
    assert parse_hourly(rows, LA) == []


LOGIN_PAGE = (
    '<form id="ssoLoginFormID"><input name="__RequestVerificationToken" '
    'type="hidden" value="sso-token" /></form>'
    '<form id="loginFormID" method="post"><input name="__RequestVerificationToken" '
    'type="hidden" value="login-token" /></form>'
)
MORGAN_HILL_URL = "https://www.myaquatrax.com"


def mock_morgan_hill_login_page(aioclient_mock, *, mfa_enabled: bool) -> None:
    aioclient_mock.get(f"{MORGAN_HILL_URL}/morganhill", text=LOGIN_PAGE)
    utility_list = {
        "Results": {
            "Table": [
                {"UtilityId": 23, "Name": "City of Gilroy", "MFAEnabled": True},
                {
                    "UtilityId": 22,
                    "Name": "City of Morgan Hill",
                    "MFAEnabled": mfa_enabled,
                    "IsRegistration": True,
                    "ssoenable": 1,
                    "InvoiceCoudstatus": 0,
                },
            ]
        }
    }
    aioclient_mock.get(
        f"{MORGAN_HILL_URL}/common/GetMasterUtilityList",
        text=json.dumps(json.dumps(utility_list)),
    )


@pytest.mark.parametrize(
    "login",
    [
        {"status": 302, "headers": {"Location": "/MvpDashboard"}},
        {"status": 200, "text": '<a href="/MvpUsage">Track Usage</a>'},
    ],
)
async def test_morgan_hill_login(hass, aioclient_mock, login) -> None:
    mock_morgan_hill_login_page(aioclient_mock, mfa_enabled=False)
    aioclient_mock.post(
        f"{MORGAN_HILL_URL}/Account/Login",
        **login,
    )
    aioclient_mock.get(
        f"{MORGAN_HILL_URL}/MVPDashboard/GetAccountList",
        text=json.dumps(
            json.dumps({"Table": [{"AccountNumber": "1-2", "IsPrimary": 1}]})
        ),
    )

    client = AquaTraxClient(
        async_get_clientsession(hass), UTILITIES["morganhill"], "user@example.com", "x"
    )
    assert await client.async_get_accounts() == ["1-2"]

    login_url = f"{MORGAN_HILL_URL}/Account/Login"
    [form] = [
        data
        for method, url, data, _ in aioclient_mock.mock_calls
        if method == "POST" and str(url) == login_url
    ]
    assert form == {
        "__RequestVerificationToken": "login-token",
        "Mfe": "false",
        "utilityId": "22",
        "InvoiceCoudstatus": "0",
        "IsRegistration": "true",
        "IsSSOEnabled": "1",
        "UserName": "user@example.com",
        "Password": "x",
        "RememberMe": "false",
    }


async def test_morgan_hill_mfa_blocks_login(hass, aioclient_mock) -> None:
    mock_morgan_hill_login_page(aioclient_mock, mfa_enabled=True)
    client = AquaTraxClient(
        async_get_clientsession(hass), UTILITIES["morganhill"], "user@example.com", "x"
    )
    with pytest.raises(AquaTraxAuthError):
        await client.async_login()
    assert [method for method, *_ in aioclient_mock.mock_calls] == ["GET", "GET"]


async def test_login_rejected(hass, aioclient_mock) -> None:
    aioclient_mock.get(f"{BASE_URL}/gilroy", text=LOGIN_PAGE)
    aioclient_mock.post(f"{BASE_URL}/Account/Login", text="bad password")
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
    [
        {"status": 401},
        {"status": 302, "headers": {"Location": "/Account/Login?ReturnUrl=%2F"}},
    ],
)
async def test_session_expiry_relogs(
    hass, aioclient_mock, monkeypatch, expired
) -> None:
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
            text=json.dumps(
                json.dumps({"Table": [{"AccountNumber": "1-2", "IsPrimary": 1}]})
            ),
        )

    monkeypatch.setattr(client, "async_login", fake_login)
    client._logged_in = True
    aioclient_mock.get(f"{BASE_URL}/MVPDashboard/GetAccountList", **expired)
    assert await client.async_get_accounts() == ["1-2"]
    assert logins == 1


@pytest.mark.parametrize(
    ("status", "location"),
    [
        (302, "/Account/VerifyCode"),
        (302, "https://example.org/"),
        (307, "/MvpDashboard"),
    ],
)
async def test_morgan_hill_rejects_login_redirects(
    hass, aioclient_mock, status, location
):
    mock_morgan_hill_login_page(aioclient_mock, mfa_enabled=False)
    aioclient_mock.post(
        f"{MORGAN_HILL_URL}/Account/Login",
        status=status,
        headers={"Location": location},
    )
    client = AquaTraxClient(
        async_get_clientsession(hass), UTILITIES["morganhill"], "user@example.com", "x"
    )
    with pytest.raises(AquaTraxAuthError):
        await client.async_login()


async def test_morgan_hill_uses_local_labels_and_preserves_zero(
    hass, monkeypatch
) -> None:
    client = AquaTraxClient(
        async_get_clientsession(hass), UTILITIES["morganhill"], "user@example.com", "x"
    )
    day = date(2026, 1, 15)

    async def usage(account, meter, mode, start, end):
        assert (mode, start, end) == ("H", day, day)
        return [
            {"UsageDate": day.isoformat(), "Hourly": label, "TotalValue": value}
            for label, value in [
                ("12:00 AM", 4.5),
                ("1:00 AM", None),
                ("2:00 AM", "0"),
                ("3:00 AM", ""),
                ("4:00 AM", False),
                ("11:00 PM", 1),
            ]
        ]

    monkeypatch.setattr(client, "_usage", usage)
    assert await client.async_get_hourly("A1", "M1", day, day) == [
        HourlyRead(datetime(2026, 1, 15, 8, tzinfo=UTC), 4.5),
        HourlyRead(datetime(2026, 1, 15, 10, tzinfo=UTC), 0),
        HourlyRead(datetime(2026, 1, 16, 7, tzinfo=UTC), 1),
    ]
