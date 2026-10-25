"""Client for the AquaTrax customer portal (myaquatrax.com, MVP variant)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import json
import re
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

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


def parse_hourly(rows: list[dict[str, Any]], tz: ZoneInfo) -> list[HourlyRead]:
    """Convert hourly rows into reads keyed by the UTC start of each hour.

    The portal labels each hour by its END in utility-local time ("1:00 AM" covers
    00:00-01:00), with UsageDate carrying the calendar date of that label.
    """
    by_start: dict[datetime, float] = {}
    seen: set[datetime] = set()
    for row in rows:
        try:
            day = datetime.fromisoformat(str(row["UsageDate"])[:10])
            clock = datetime.strptime(str(row["Hourly"]).strip(), "%I:%M %p")
            value = float(row.get("TotalValue") or 0.0)
        except (KeyError, TypeError, ValueError) as err:
            LOGGER.debug("Skipping unparseable hourly row %s: %s", row, err)
            continue
        label = day.replace(hour=clock.hour, minute=clock.minute)
        # A repeated label is the second pass through the fall-back hour.
        fold = 1 if label in seen else 0
        seen.add(label)
        end = label.replace(tzinfo=tz, fold=fold).astimezone(UTC)
        start = end - timedelta(hours=1)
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

    async def async_login(self) -> None:
        """Log in and keep the auth cookies in the session's jar."""
        self._session.cookie_jar.clear()
        try:
            async with self._session.get(f"{BASE_URL}/{self.utility.slug}") as resp:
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
            async with self._session.post(
                f"{BASE_URL}/Account/Login", data=form
            ) as resp:
                resp.raise_for_status()
                landed = str(resp.url)
        except aiohttp.ClientError as err:
            raise AquaTraxApiError(f"Login request failed: {err}") from err
        if "/Account/Login" in landed:
            raise AquaTraxAuthError("Invalid username or password")
        self._logged_in = True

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
                f"{BASE_URL}{path}",
                params=params,
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": f"{BASE_URL}/MvpUsage",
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
        return parse_hourly(rows, ZoneInfo(self.utility.time_zone))
