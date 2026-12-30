"""The NanoKVM OS integration."""

from __future__ import annotations

from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import NanoKVMClient
from .const import DOMAIN, ROLE_ADMIN
from .coordinator import NanoKVMConfigEntry, NanoKVMCoordinator, NanoKVMUpdatesCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.UPDATE,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NanoKVMConfigEntry) -> bool:
    """Set up NanoKVM OS from a config entry."""
    client = NanoKVMClient(
        async_get_clientsession(hass, verify_ssl=entry.data[CONF_VERIFY_SSL]),
        entry.data[CONF_URL],
        entry.data[CONF_API_TOKEN],
    )
    coordinator = NanoKVMCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    if coordinator.role == ROLE_ADMIN:
        coordinator.updates = NanoKVMUpdatesCoordinator(hass, entry, client)
        # Without an answer only its entities are unavailable.
        await coordinator.updates.async_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NanoKVMConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
