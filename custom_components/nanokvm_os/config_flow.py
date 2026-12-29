"""Config flow for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    NanoKVMAuthError,
    NanoKVMClient,
    NanoKVMError,
    NanoKVMSSLError,
    normalize_url,
)
from .const import DOMAIN, LOGGER

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _schema(url: str | None = None, verify_ssl: bool = True) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_URL, default=url or vol.UNDEFINED): str,
            vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
            vol.Required(CONF_VERIFY_SSL, default=verify_ssl): bool,
        }
    )


class NanoKVMConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for NanoKVM OS."""

    VERSION = 1

    async def _validate(
        self, user_input: Mapping[str, Any]
    ) -> tuple[dict[str, str], dict[str, Any], dict[str, Any]]:
        """Return errors, the data to store and the device's info."""
        try:
            url = normalize_url(user_input[CONF_URL])
        except ValueError:
            return {CONF_URL: "invalid_url"}, {}, {}
        data = {
            CONF_URL: url,
            CONF_API_TOKEN: user_input[CONF_API_TOKEN].strip(),
            CONF_VERIFY_SSL: user_input[CONF_VERIFY_SSL],
        }
        client = NanoKVMClient(
            async_get_clientsession(self.hass, verify_ssl=data[CONF_VERIFY_SSL]),
            url,
            data[CONF_API_TOKEN],
        )
        error = None
        info: dict[str, Any] = {}
        try:
            info = await client.async_get_info()
        except NanoKVMAuthError:
            error = "invalid_auth"
        except NanoKVMSSLError:
            error = "invalid_certificate"
        except NanoKVMError:
            error = "cannot_connect"
        except Exception:  # noqa: BLE001
            LOGGER.exception("Unexpected error connecting to NanoKVM OS")
            error = "unknown"
        else:
            if not info.get("deviceKey"):
                error = "no_device_key"
        return ({"base": error} if error else {}), data, info

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address and the API token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, data, info = await self._validate(user_input)
            if not errors:
                await self.async_set_unique_id(info["deviceKey"])
                self._abort_if_unique_id_configured()
                title = (info.get("mdns") or "").removesuffix(".local")
                return self.async_create_entry(title=title or "NanoKVM", data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_schema(), user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address, the token or the certificate check."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, data, info = await self._validate(user_input)
            if not errors:
                await self.async_set_unique_id(info["deviceKey"])
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _schema(entry.data[CONF_URL], entry.data[CONF_VERIFY_SSL]), user_input
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth when the token stops working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new API token."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, data, info = await self._validate({**entry.data, **user_input})
            if not errors:
                await self.async_set_unique_id(info["deviceKey"])
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR}),
            errors=errors,
        )
