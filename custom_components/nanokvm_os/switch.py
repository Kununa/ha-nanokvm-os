"""Switches for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NanoKVMClient, NanoKVMData
from .const import ROLE_ADMIN
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class NanoKVMSwitchDescription(SwitchEntityDescription):
    """Describes a switch."""

    value_fn: Callable[[NanoKVMData], bool | None]
    set_fn: Callable[[NanoKVMClient, bool], Awaitable[None]]


SWITCHES = (
    NanoKVMSwitchDescription(
        key="hdmi_capture",
        translation_key="hdmi_capture",
        value_fn=lambda data: data.hdmi.get("enabled"),
        set_fn=lambda client, enabled: client.async_set_hdmi(enabled),
    ),
    NanoKVMSwitchDescription(
        key="mouse_jiggler",
        translation_key="mouse_jiggler",
        value_fn=lambda data: data.jiggler.get("enabled"),
        set_fn=lambda client, enabled: client.async_set_jiggler(enabled),
    ),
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
            NanoKVMSwitch(coordinator, description) for description in SWITCHES
        )


class NanoKVMSwitch(NanoKVMEntity, SwitchEntity):
    """Turns something on the device on and off."""

    entity_description: NanoKVMSwitchDescription

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator.data)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn it on."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn it off."""
        await self._async_set(False)

    async def _async_set(self, enabled: bool) -> None:
        await self._async_change(
            self.entity_description.set_fn(self.coordinator.client, enabled)
        )
