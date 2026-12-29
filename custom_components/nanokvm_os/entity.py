"""Base entity for NanoKVM OS."""

from __future__ import annotations

from homeassistant.const import CONF_URL
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NanoKVMCoordinator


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
            model=f"NanoKVM {info['model']}" if info.get("model") else "NanoKVM",
            sw_version=info.get("application"),
            configuration_url=entry.data[CONF_URL],
        )
