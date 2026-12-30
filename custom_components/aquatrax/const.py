"""Constants for the AquaTrax integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging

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


# Only utilities on the "MVP" variant of the customer portal are supported.
# Add more here once their utilityId and portal slug are known.
UTILITIES: dict[str, Utility] = {
    "gilroy": Utility("gilroy", 23, "City of Gilroy", "America/Los_Angeles"),
    "morganhill": Utility("morganhill", 22, "City of Morgan Hill", "America/Los_Angeles"),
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
BACKFILL_CHUNK = timedelta(days=90)

