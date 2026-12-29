"""Config flow for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from yarl import URL

from homeassistant.config_entries import ConfigEntryState, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import (
    NanoKVMAuthError,
    NanoKVMClient,
    NanoKVMError,
    NanoKVMSSLError,
    normalize_url,
)
from .const import DOMAIN, LOGGER

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _schema(url: str | None = None, verify_ssl: bool = False) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_URL, default=url or vol.UNDEFINED): str,
            vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
            vol.Required(CONF_VERIFY_SSL, default=verify_ssl): bool,
        }
    )


DISCOVERY_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
        vol.Required(CONF_VERIFY_SSL, default=False): bool,
    }
)


def _token_url(url: str) -> str:
    """Return the page of the device's web interface where tokens are made."""
    return f"{url}/#/settings/system-users"


def _hostname(value: str | None) -> str:
    """Return a hostname in the form it's compared in."""
    return (value or "").rstrip(".").lower()


class NanoKVMConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for NanoKVM OS."""

    VERSION = 1

    _name: str
    _model: str
    _urls: list[str]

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
                return self._create_entry(data, info)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_schema(), user_input),
            errors=errors,
        )

    def _create_entry(
        self, data: dict[str, Any], info: dict[str, Any]
    ) -> ConfigFlowResult:
        """Add the device, and drop its discovery if that's still waiting."""
        hostname = _hostname(info.get("mdns"))
        for flow in self._async_in_progress(include_uninitialized=True):
            if hostname and flow["context"].get("unique_id") == hostname:
                self.hass.config_entries.flow.async_abort(flow["flow_id"])
        title = hostname.removesuffix(".local")
        return self.async_create_entry(title=title or "NanoKVM", data=data)

    def _is_configured(self, hosts: set[str]) -> bool:
        """Tell whether an entry already uses one of these names or addresses."""
        for entry in self._async_current_entries(include_ignore=False):
            known = {_hostname(URL(entry.data[CONF_URL]).host)}
            if entry.state is ConfigEntryState.LOADED:
                info = entry.runtime_data.data.info
                known.add(_hostname(info.get("mdns")))
                known.update(ip.get("addr") for ip in info.get("ips") or [])
            if known & hosts:
                return True
        return False

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle a device that announced itself.

        The announcement has no device key and anyone on the network can send one.
        So it never changes an entry, and no stored token is sent to its address.
        """
        hostname = _hostname(discovery_info.hostname)
        # Replaced by the device key once a token gives access to it.
        await self.async_set_unique_id(hostname)
        self._abort_if_unique_id_configured()
        addresses = {str(address) for address in discovery_info.ip_addresses}
        if self._is_configured({hostname, *addresses}):
            return self.async_abort(reason="already_configured")

        scheme = "http" if discovery_info.properties.get("proto") == "http" else "https"
        # The name first: it stays the same when the address changes.
        self._urls = [
            str(URL.build(scheme=scheme, host=host, port=discovery_info.port).origin())
            for host in (hostname, discovery_info.host)
        ]
        self._name = hostname.removesuffix(".local")
        # Shown as Markdown, and anyone can announce anything.
        model = discovery_info.properties.get("model") or ""
        self._model = model if model.isalnum() else "unknown model"
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the API token of a discovered device."""
        errors: dict[str, str] = {}
        if user_input is not None:
            for url in self._urls:
                errors, data, info = await self._validate({CONF_URL: url, **user_input})
                # Home Assistant may not be able to look the name up.
                if errors != {"base": "cannot_connect"}:
                    break
            if not errors:
                await self.async_set_unique_id(info["deviceKey"])
                # A known device at a new address, proven by its device key.
                self._abort_if_unique_id_configured(updates=data)
                return self._create_entry(data, info)
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=self.add_suggested_values_to_schema(DISCOVERY_SCHEMA, user_input),
            description_placeholders={
                "name": self._name,
                "model": self._model,
                "url": self._urls[0],
                "token_url": _token_url(self._urls[0]),
            },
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
            description_placeholders={"token_url": _token_url(entry.data[CONF_URL])},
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
            description_placeholders={"token_url": _token_url(entry.data[CONF_URL])},
            errors=errors,
        )
