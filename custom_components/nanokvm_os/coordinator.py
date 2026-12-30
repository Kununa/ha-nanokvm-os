"""Data update coordinator for NanoKVM OS."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import NanoKVMAuthError, NanoKVMClient, NanoKVMData, NanoKVMError
from .const import DOMAIN, LOGGER, ROLE_VIEWER, SCAN_INTERVAL, UPDATES_INTERVAL

type NanoKVMConfigEntry = ConfigEntry[NanoKVMCoordinator]

BOOT_TIME_TOLERANCE = timedelta(minutes=1)


class NanoKVMCoordinator(DataUpdateCoordinator[NanoKVMData]):
    """Polls one device."""

    config_entry: NanoKVMConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: NanoKVMConfigEntry, client: NanoKVMClient
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self.role = ROLE_VIEWER
        self.boot_time: datetime | None = None
        # Only administrators can read it.
        self.updates: NanoKVMUpdatesCoordinator | None = None

    async def _async_setup(self) -> None:
        """Read the token's role, which decides what can be polled and pressed."""
        try:
            self.role = await self.client.async_get_role()
        except NanoKVMAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except NanoKVMError as err:
            raise UpdateFailed(str(err)) from err

    async def _async_update_data(self) -> NanoKVMData:
        try:
            data = await self.client.async_get_data(self.role)
        except NanoKVMAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except NanoKVMError as err:
            raise UpdateFailed(str(err)) from err
        self._update_boot_time(data)
        return data

    async def async_update_power(self) -> bool | None:
        """Read only whether the computer is on, and tell the entities."""
        self.data.gpio = await self.client.async_get_gpio()
        self.async_update_listeners()
        return self.data.gpio.get("pwr")

    def _update_boot_time(self, data: NanoKVMData) -> None:
        """Keep the boot time steady: network delays move it a little every poll."""
        uptime = (data.dashboard.get("system") or {}).get("uptime")
        if uptime is None:
            self.boot_time = None
            return
        boot = dt_util.utcnow().replace(microsecond=0) - timedelta(seconds=int(uptime))
        if self.boot_time is None or abs(boot - self.boot_time) > BOOT_TIME_TOLERANCE:
            self.boot_time = boot


class NanoKVMUpdatesCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Reads what the device knows about its firmware updates."""

    config_entry: NanoKVMConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: NanoKVMConfigEntry, client: NanoKVMClient
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} updates",
            update_interval=UPDATES_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.async_get_updates()
        except NanoKVMAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except NanoKVMError as err:
            raise UpdateFailed(str(err)) from err
