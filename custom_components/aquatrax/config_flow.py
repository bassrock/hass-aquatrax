"""Config flow for AquaTrax."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.util import dt as dt_util

from . import create_client
from .api import AquaTraxApiError, AquaTraxAuthError, AquaTraxClient
from .const import CONF_ACCOUNT, CONF_METER, CONF_UTILITY, DOMAIN, LOGGER, UTILITIES


def _select(options: list[str]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
    )


class AquaTraxConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for AquaTrax."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._client: AquaTraxClient | None = None
        self._accounts: list[str] = []
        self._meters: list[str] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the utility and portal login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._data = dict(user_input)
            self._client = create_client(self.hass, self._data)
            try:
                await self._client.async_login()
                self._accounts = await self._client.async_get_accounts()
            except AquaTraxAuthError:
                errors["base"] = "invalid_auth"
            except AquaTraxApiError:
                errors["base"] = "cannot_connect"
            except Exception:
                LOGGER.exception("Unexpected error during AquaTrax login")
                errors["base"] = "unknown"
            else:
                if not self._accounts:
                    errors["base"] = "no_accounts"
                elif len(self._accounts) == 1:
                    return await self.async_step_account(
                        {CONF_ACCOUNT: self._accounts[0]}
                    )
                else:
                    return await self.async_step_account()

        schema = vol.Schema(
            {
                vol.Required(CONF_UTILITY, default="gilroy"): _select(list(UTILITIES)),
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick an account when the login has several."""
        if user_input is None:
            return self.async_show_form(
                step_id="account",
                data_schema=vol.Schema(
                    {vol.Required(CONF_ACCOUNT): _select(self._accounts)}
                ),
            )
        self._data[CONF_ACCOUNT] = user_input[CONF_ACCOUNT]
        assert self._client is not None
        try:
            meters = await self._client.async_get_meters(self._data[CONF_ACCOUNT])
            self._meters = [m for m in meters if await self._has_data(m)]
        except AquaTraxApiError:
            return self.async_abort(reason="cannot_connect")
        if not self._meters:
            return self.async_abort(reason="no_meter_data")
        if len(self._meters) == 1:
            return await self.async_step_meter({CONF_METER: self._meters[0]})
        return await self.async_step_meter()

    async def _has_data(self, meter: str) -> bool:
        """Only meters with recent hourly reads are worth offering."""
        assert self._client is not None
        today = dt_util.now(ZoneInfo(self._client.utility.time_zone)).date()
        reads = await self._client.async_get_hourly(
            self._data[CONF_ACCOUNT], meter, today - timedelta(days=7), today
        )
        return bool(reads)

    async def async_step_meter(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a meter when the account has several with data."""
        if user_input is None:
            return self.async_show_form(
                step_id="meter",
                data_schema=vol.Schema({vol.Required(CONF_METER): _select(self._meters)}),
            )
        self._data[CONF_METER] = user_input[CONF_METER]
        utility = self._data[CONF_UTILITY]
        await self.async_set_unique_id(
            f"{utility}_{self._data[CONF_ACCOUNT]}_{self._data[CONF_METER]}"
        )
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"AquaTrax {UTILITIES[utility].name}", data=self._data
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth after the portal rejects the stored password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            try:
                await create_client(self.hass, data).async_login()
            except AquaTraxAuthError:
                errors["base"] = "invalid_auth"
            except AquaTraxApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            errors=errors,
        )
