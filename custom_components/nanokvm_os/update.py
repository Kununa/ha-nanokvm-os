"""The firmware update of NanoKVM OS."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityDescription,
    UpdateEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NanoKVMAuthError, NanoKVMError
from .const import DOMAIN
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMUpdatesEntity

PARALLEL_UPDATES = 0

RELEASES_URL = "https://github.com/dormancygrace/NanoKVM-OS/releases"
RELEASE_PACKAGE = "nanokvm-release"

INSTALL_CHECK_SECONDS = 5
# The device gives up after 30 minutes.
INSTALL_TIMEOUT_SECONDS = 35 * 60

FIRMWARE = UpdateEntityDescription(
    key="firmware",
    translation_key="firmware",
    device_class=UpdateDeviceClass.FIRMWARE,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the update, which only administrators can see and install."""
    if updates := entry.runtime_data.updates:
        async_add_entities([NanoKVMUpdate(entry.runtime_data, updates, FIRMWARE)])


def release_version(package_version: str) -> str:
    """Turn a package version into the release's: 6.1.0_beta2-r0 is 6.1.0-beta.2."""
    version = re.sub(r"-r\d+$", "", package_version)
    return re.sub(r"_beta(\d+)$", r"-beta.\1", version).replace("_beta", "-beta")


class NanoKVMUpdate(NanoKVMUpdatesEntity, UpdateEntity):
    """The packages of NanoKVM OS, as the device's own daily check found them."""

    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )
    _attr_title = "NanoKVM OS"
    _installing = False

    @property
    def _notice(self) -> dict[str, Any]:
        return self.updates.data.get("notice") or {}

    @property
    def _packages(self) -> list[dict[str, str]]:
        return self._notice.get("updates") or []

    @property
    def _new_release(self) -> str | None:
        """Return the newer release, or None if only single packages are newer."""
        for package in self._packages:
            if package["name"] == RELEASE_PACKAGE:
                version = release_version(package["available"])
                return version if version != self.installed_version else None
        return None

    @property
    def installed_version(self) -> str | None:
        """Return the installed release."""
        return (self.updates.data.get("installed") or {}).get("version") or None

    @property
    def latest_version(self) -> str | None:
        """Return what an installation leads to, or None if the device can't tell.

        Some packages get updates between releases. The release stays the same
        then, so their number makes the difference.
        """
        if self._new_release:
            return self._new_release
        if count := len(self._packages):
            plural = "s" if count > 1 else ""
            return f"{self.installed_version} + {count} package update{plural}"
        notice = self._notice
        if (
            not notice.get("enabled")
            or not notice.get("checkedAt")
            or notice.get("state") == "unavailable"
        ):
            return None
        return self.installed_version

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """The device has compared them, and only reports newer packages."""
        return latest_version != installed_version

    @property
    def in_progress(self) -> bool:
        """Return whether an installation runs, also one started on the device."""
        return (
            self._installing or self.updates.data["apk"].get("state") == "installing"
        )

    @property
    def release_url(self) -> str:
        """Return the release's page. Not every beta has one."""
        if (version := self._new_release) and "-" not in version:
            return f"{RELEASES_URL}/tag/v{version}"
        return RELEASES_URL

    async def async_release_notes(self) -> str | None:
        """List the packages."""
        if not self._packages:
            return None
        return "\n".join(
            [
                "Also installs updates of the Alpine Linux packages, which aren't listed.",
                "",
                *(
                    f"- `{package['name']}`: {package['installed']} → {package['available']}"
                    for package in self._packages
                ),
            ]
        )

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Install the updates and wait until the device is done."""
        client = self.coordinator.client
        await self.updates.async_refresh()
        trial = self.updates.data.get("trial") or {}
        # Such an update is undone unless somebody confirms it within 15 minutes.
        if trial.get("state", "none") != "none" or (
            trial.get("enabled") and not trial.get("unavailable")
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="update_on_trial"
            )
        await self._async_request(client.async_install_updates())
        self._installing = True
        self.async_write_ha_state()
        try:
            async with asyncio.timeout(INSTALL_TIMEOUT_SECONDS):
                status = await self._async_wait()
        except TimeoutError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="update_timeout"
            ) from err
        finally:
            self._installing = False
            self.async_write_ha_state()
        if status["apk"].get("state") == "failed":
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={
                    "error": status["apk"].get("message") or "unknown error"
                },
            )

    async def _async_wait(self) -> dict[str, Any]:
        """Follow the installation. The device's server restarts on the way."""
        while True:
            await asyncio.sleep(INSTALL_CHECK_SECONDS)
            try:
                status = await self.coordinator.client.async_get_updates()
            except NanoKVMAuthError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="request_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            except NanoKVMError:
                continue
            if status["apk"].get("state") != "installing":
                self.updates.async_set_updated_data(status)
                return status

    async def async_added_to_hass(self) -> None:
        """Keep the version on the device's page current."""
        await super().async_added_to_hass()
        self.async_on_remove(self.updates.async_add_listener(self._update_device))

    @callback
    def _update_device(self) -> None:
        if self.device_entry and self.installed_version:
            dr.async_get(self.hass).async_update_device(
                self.device_entry.id, sw_version=self.installed_version
            )
