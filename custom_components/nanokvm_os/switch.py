"""Switches for NanoKVM OS."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ROLE_ADMIN
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 1

SWITCHES = (
    SwitchEntityDescription(key="hdmi_capture", translation_key="hdmi_capture"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches, which only administrators may use."""
    coordinator = entry.runtime_data
    if coordinator.role == ROLE_ADMIN:
        async_add_entities(
            NanoKVMHdmiSwitch(coordinator, description) for description in SWITCHES
        )


class NanoKVMHdmiSwitch(NanoKVMEntity, SwitchEntity):
    """Turns HDMI capture on and off."""

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.coordinator.data.hdmi.get("enabled")

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn HDMI capture on."""
        await self._async_change(self.coordinator.client.async_set_hdmi(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn HDMI capture off."""
        await self._async_change(self.coordinator.client.async_set_hdmi(False))
