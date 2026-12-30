"""Client for the AquaTrax customer portal (myaquatrax.com, MVP variant)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import json
import re
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
from yarl import URL

from .const import BASE_URL, LOGGER, Utility

_TOKEN_RE = re.compile(
    r'id="loginFormID".*?name="__RequestVerificationToken"[^>]*value="([^"]+)"',
    re.S,
)
_DATE_FMT = "%m/%d/%Y"


class AquaTraxError(Exception):
    """Base error."""


class AquaTraxAuthError(AquaTraxError):
    """Credentials were rejected."""


class AquaTraxApiError(AquaTraxError):
    """The portal returned something unexpected."""


class _SessionExpired(AquaTraxError):
    """The portal redirected a data call to the login page."""


@dataclass(frozen=True)
class HourlyRead:
    """One hour of metered usage."""

    start: datetime  # UTC, start of the hour
    gallons: float


def decode_payload(body: str) -> Any:
    """Decode a portal response, which is usually JSON wrapped in a JSON string."""
    if not body.strip():
        return None
    value = json.loads(body)
    if isinstance(value, str):
        value = json.loads(value) if value.strip() else None
    return value


def parse_hourly(
    rows: list[dict[str, Any]], tz: ZoneInfo, *, hour_ending: bool = True
) -> list[HourlyRead]:
    """Convert hourly rows into reads keyed by the UTC start of each hour.

    Gilroy labels each hour by its END in utility-local time ("1:00 AM" covers
    00:00-01:00), with UsageDate carrying the calendar date of that label.
    """
    by_start: dict[datetime, float] = {}
    seen: set[datetime] = set()
    for row in rows:
        try:
            day = datetime.fromisoformat(str(row["UsageDate"])[:10])
            clock = datetime.strptime(str(row["Hourly"]).strip(), "%I:%M %p")
            label = day.replace(hour=clock.hour, minute=clock.minute)
            # A missing first reading still occupies its fall-back hour.
            fold = 1 if label in seen else 0
            seen.add(label)
            if isinstance(row["TotalValue"], bool):
                continue
            value = float(row["TotalValue"])
        except (KeyError, TypeError, ValueError):
            LOGGER.debug("Skipping invalid hourly reading")
            continue
        instant = label.replace(tzinfo=tz, fold=fold).astimezone(UTC)
        start = instant - timedelta(hours=1) if hour_ending else instant
        by_start[start] = by_start.get(start, 0.0) + value
    return [HourlyRead(start, gallons) for start, gallons in sorted(by_start.items())]


class AquaTraxClient:
    """Cookie-authenticated client for one portal login."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        utility: Utility,
        username: str,
        password: str,
    ) -> None:
        self._session = session
        self.utility = utility
        self._username = username
        self._password = password
        self._logged_in = False
        self._morgan_hill = utility.slug == "morganhill"
        self._base_url = "https://www.myaquatrax.com" if self._morgan_hill else BASE_URL

    async def _morgan_hill_fields(self) -> dict[str, str]:
        """Match the sign-in fields populated by the portal's utility selector."""
        try:
            data = await self._get_once("/common/GetMasterUtilityList", None)
            row = next(
                r for r in data["Results"]["Table"]
                if str(r["UtilityId"]) == str(self.utility.utility_id)
            )
            if row["MFAEnabled"] is not False or row["IsRegistration"] is not True:
                raise AquaTraxAuthError("Check the utility sign-in method")
            return {
                "Mfe": "false",
                "IsRegistration": "true",
                "IsSSOEnabled": str(row["ssoenable"]),
                "InvoiceCoudstatus": str(row["InvoiceCoudstatus"]),
                "RememberMe": "false",
            }
        except (KeyError, TypeError, StopIteration, _SessionExpired) as err:
            raise AquaTraxApiError("Missing Morgan Hill login settings") from err

    async def async_login(self) -> None:
        """Log in and keep the auth cookies in the session's jar."""
        self._logged_in = False
        self._session.cookie_jar.clear()
        login_page = f"{self._base_url}/{self.utility.slug}"
        try:
            async with self._session.get(login_page) as resp:
                resp.raise_for_status()
                html = await resp.text()
            match = _TOKEN_RE.search(html)
            if not match:
                raise AquaTraxApiError("Login form token not found")
            form = {
                "__RequestVerificationToken": match.group(1),
                "Mfe": "False",
                "utilityId": str(self.utility.utility_id),
                "InvoiceCoudstatus": "",
                "IsRegistration": "False",
                "IsSSOEnabled": "0",
                "UserName": self._username,
                "Password": self._password,
                "RememberMe": "true",
            }
            headers = None
            if self._morgan_hill:
                form.update(await self._morgan_hill_fields())
                headers = {"Origin": self._base_url, "Referer": login_page}
            async with self._session.post(
                f"{self._base_url}/Account/Login", data=form, headers=headers,
                allow_redirects=not self._morgan_hill,
            ) as resp:
                resp.raise_for_status()
                if self._morgan_hill:
                    await self._check_morgan_hill_login(resp)
                elif "/Account/Login" in str(resp.url):
                    raise AquaTraxAuthError("Invalid username or password")
        except aiohttp.ClientError as err:
            raise AquaTraxApiError(f"Login request failed: {err}") from err
        self._logged_in = True

    async def _check_morgan_hill_login(self, resp: aiohttp.ClientResponse) -> None:
        """Check the landing page or local redirect without forwarding credentials."""
        if resp.status == 200:
            html = (await resp.text()).lower()
            if 'href="/mvpusage"' in html and 'id="loginformid"' not in html:
                return
        elif resp.status in (302, 303) and resp.headers.get("Location"):
            target = resp.url.join(URL(resp.headers["Location"]))
            challenge = r"login|verify|challenge|otp|mfa|twofactor|resetpassword"
            if target.origin() == URL(self._base_url) and not re.search(
                challenge, target.path, re.I
            ):
                return
        raise AquaTraxAuthError("Check sign-in in the AquaTrax portal")

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        if not self._logged_in:
            await self.async_login()
        try:
            return await self._get_once(path, params)
        except _SessionExpired:
            LOGGER.debug("AquaTrax session expired, logging in again")
            await self.async_login()
            return await self._get_once(path, params)

    async def _get_once(self, path: str, params: dict[str, str] | None) -> Any:
        try:
            async with self._session.get(
                f"{self._base_url}{path}",
                params=params,
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": f"{self._base_url}/MvpUsage",
                },
                allow_redirects=False,
            ) as resp:
                # Expired sessions get a 401 on XHR calls, or a redirect to login.
                if resp.status == 401:
                    self._logged_in = False
                    raise _SessionExpired
                if resp.status in (301, 302, 303, 307):
                    if "Account/Login" in resp.headers.get("Location", ""):
                        self._logged_in = False
                        raise _SessionExpired
                    raise AquaTraxApiError(f"Unexpected redirect from {path}")
                resp.raise_for_status()
                body = await resp.text()
        except aiohttp.ClientError as err:
            raise AquaTraxApiError(f"Request to {path} failed: {err}") from err
        try:
            return decode_payload(body)
        except ValueError as err:
            raise AquaTraxApiError(f"Invalid JSON from {path}") from err

    async def async_get_accounts(self) -> list[str]:
        """Return the utility account numbers on this login, primary first."""
        data = await self._get("/MVPDashboard/GetAccountList") or {}
        rows = sorted(data.get("Table") or [], key=lambda r: -int(r.get("IsPrimary") or 0))
        return [str(r["AccountNumber"]) for r in rows if r.get("AccountNumber")]

    async def async_get_meters(self, account: str) -> list[str]:
        """Return the meter numbers listed for an account."""
        data = await self._get(
            "/MVPUsage/GetMeterDetails",
            {
                "utilityId": str(self.utility.utility_id),
                "utilityAccountNumber": account,
                "mode": "",
            },
        ) or {}
        rows = (data.get("Results") or {}).get("Table") or []
        return [str(r["meternumber"]) for r in rows if r.get("meternumber")]

    async def _usage(
        self, account: str, meter: str | None, mode: str, start: date, end: date
    ) -> list[dict[str, Any]]:
        request = {
            "WaterAccountNumber": account,
            "Mode": mode,
            "Type": "G",  # gallons
            "Year": None,
            "FromDate": start.strftime(_DATE_FMT),
            "ToDate": end.strftime(_DATE_FMT),
            "MeterNumber": meter,
            "UtilityName": None,
        }
        data = await self._get(
            "/MVPUsage/GetWaterUsage",
            {"request": json.dumps(request, separators=(",", ":"))},
        ) or {}
        return (data.get("Results") or {}).get("Table") or []

    async def async_get_hourly(
        self, account: str, meter: str | None, start: date, end: date
    ) -> list[HourlyRead]:
        """Return hourly gallons between two local dates, inclusive."""
        rows = await self._usage(account, meter, "H", start, end)
        return parse_hourly(
            rows, ZoneInfo(self.utility.time_zone), hour_ending=not self._morgan_hill
        )
