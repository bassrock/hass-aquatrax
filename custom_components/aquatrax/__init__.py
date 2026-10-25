"""The AquaTrax integration."""

from __future__ import annotations

import aiohttp

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import AquaTraxClient
from .const import CONF_UTILITY, UTILITIES
from .coordinator import AquaTraxConfigEntry, AquaTraxCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


def create_client(hass: HomeAssistant, data: dict) -> AquaTraxClient:
    """Build a client with its own cookie jar so logins don't leak across entries."""
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    return AquaTraxClient(
        session, UTILITIES[data[CONF_UTILITY]], data[CONF_USERNAME], data[CONF_PASSWORD]
    )


async def async_setup_entry(hass: HomeAssistant, entry: AquaTraxConfigEntry) -> bool:
    """Set up AquaTrax from a config entry."""
    coordinator = AquaTraxCoordinator(hass, entry, create_client(hass, dict(entry.data)))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AquaTraxConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
