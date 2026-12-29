"""Numbers for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NanoKVMClient, NanoKVMData
from .const import ROLE_ADMIN
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class NanoKVMNumberDescription(NumberEntityDescription):
    """Describes a number."""

    value_fn: Callable[[NanoKVMData], float | None]
    set_fn: Callable[[NanoKVMClient, int], Awaitable[None]]


NUMBERS = (
    NanoKVMNumberDescription(
        key="mjpeg_quality",
        translation_key="mjpeg_quality",
        entity_category=EntityCategory.CONFIG,
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        value_fn=lambda data: data.screen.get("quality"),
        set_fn=lambda client, value: client.async_set_video({"quality": value}),
    ),
    NanoKVMNumberDescription(
        key="hdmi_idle_timeout",
        translation_key="hdmi_idle_timeout",
        entity_category=EntityCategory.CONFIG,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        native_min_value=0,
        native_max_value=7 * 24 * 60,
        native_step=1,
        mode=NumberMode.BOX,
        value_fn=lambda data: data.hdmi.get("idleTimeout"),
        set_fn=lambda client, value: client.async_set_hdmi_idle_timeout(value),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the numbers, which only administrators may change."""
    coordinator = entry.runtime_data
    if coordinator.role == ROLE_ADMIN:
        async_add_entities(
            NanoKVMNumber(coordinator, description) for description in NUMBERS
        )


class NanoKVMNumber(NanoKVMEntity, NumberEntity):
    """A number setting of the device."""

    entity_description: NanoKVMNumberDescription

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator.data)

    async def async_set_native_value(self, value: float) -> None:
        """Change the setting."""
        await self._async_change(
            self.entity_description.set_fn(self.coordinator.client, int(value))
        )
