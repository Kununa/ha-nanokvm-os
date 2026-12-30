"""Base entity for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Awaitable

from homeassistant.const import CONF_URL
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import CODE_POWER_CYCLE, NanoKVMApiError, NanoKVMError
from .const import DOMAIN
from .coordinator import NanoKVMCoordinator, NanoKVMUpdatesCoordinator


async def async_send[T](
    request: Awaitable[T], code: int | None = None, translation_key: str = ""
) -> T:
    """Send a request. An answer with this code gets a message of its own."""
    try:
        return await request
    except NanoKVMError as err:
        if code and isinstance(err, NanoKVMApiError) and err.code == code:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=translation_key
            ) from err
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="request_failed",
            translation_placeholders={"error": str(err)},
        ) from err


class NanoKVMEntity(CoordinatorEntity[NanoKVMCoordinator]):
    """An entity of one device."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: NanoKVMCoordinator, description: EntityDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        info = coordinator.data.info
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))},
            name=entry.title,
            manufacturer="Sipeed",
            model=info.get("model") or "NanoKVM",
            sw_version=info.get("application"),
            configuration_url=entry.data[CONF_URL],
        )

    async def _async_run(
        self, request: Awaitable[None], code: int, translation_key: str
    ) -> None:
        """Send a request. An answer with this code gets a message of its own."""
        await async_send(request, code, translation_key)

    async def _async_request(self, request: Awaitable[None]) -> None:
        """Send a request whose errors need no message of their own."""
        await async_send(request)

    async def _async_change(self, request: Awaitable[None]) -> None:
        """Change a setting, then read what the device made of it."""
        try:
            await self._async_run(request, CODE_POWER_CYCLE, "power_cycle_required")
        finally:
            await self.coordinator.async_request_refresh()


class NanoKVMUpdatesEntity(NanoKVMEntity):
    """An entity about the firmware updates."""

    def __init__(
        self,
        coordinator: NanoKVMCoordinator,
        updates: NanoKVMUpdatesCoordinator,
        description: EntityDescription,
    ) -> None:
        super().__init__(coordinator, description)
        self.updates = updates

    @property
    def available(self) -> bool:
        """Return whether the updates could be read."""
        return super().available and self.updates.last_update_success

    async def async_added_to_hass(self) -> None:
        """Follow the updates too."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.updates.async_add_listener(self._handle_coordinator_update)
        )
