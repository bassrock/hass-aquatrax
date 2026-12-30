"""Constants for the AquaTrax integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

DOMAIN = "aquatrax"
LOGGER = logging.getLogger(__package__)

BASE_URL = "https://myaquatrax.com"


@dataclass(frozen=True)
class Utility:
    """A water utility that publishes AMI data through AquaTrax."""

    slug: str
    utility_id: int
    name: str
    time_zone: str
    base_url: str = BASE_URL
    load_login_settings: bool = False
    hour_ending: bool = True
    max_dates: int = 91


# Only utilities on the "MVP" variant of the customer portal are supported.
UTILITIES: dict[str, Utility] = {
    "gilroy": Utility("gilroy", 23, "City of Gilroy", "America/Los_Angeles"),
    "morganhill": Utility(
        "morganhill",
        22,
        "City of Morgan Hill",
        "America/Los_Angeles",
        base_url="https://www.myaquatrax.com",
        load_login_settings=True,
        hour_ending=False,
        max_dates=32,
    ),
}

CONF_UTILITY = "utility"
CONF_ACCOUNT = "account"
CONF_METER = "meter"

UPDATE_INTERVAL = timedelta(hours=1)
# AMI hours are often revised after the first publish, so every poll rewrites this
# many trailing hours of statistics.
OVERWRITE_WINDOW = timedelta(days=3)
# How far back the first run looks for history.
BACKFILL_LOOKBACK = timedelta(days=3 * 365)
