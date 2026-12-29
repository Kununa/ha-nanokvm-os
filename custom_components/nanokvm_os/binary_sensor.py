"""Binary sensors for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NanoKVMData
from .const import ROLE_VIEWER
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class NanoKVMBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a binary sensor. A value of None means unknown."""

    value_fn: Callable[[NanoKVMData], bool | None]
    viewer: bool = True


def _lock_key(name: str) -> Callable[[NanoKVMData], bool | None]:
    """Read a lock key, unknown until the computer has reported them."""
    return lambda data: data.leds.get(name) if data.leds.get("known") else None


def _hdmi_signal(data: NanoKVMData) -> bool | None:
    """Read the signal, unknown while the device may not be looking for one.

    With an idle timeout, capture stops when nobody watches. The device then
    reports no signal, whatever the computer sends.
    """
    hdmi = data.hdmi
    if not hdmi.get("enabled"):
        return None
    if not hdmi.get("signal") and hdmi.get("idleTimeout") and not hdmi.get("viewerCount"):
        return None
    return hdmi.get("signal")


BINARY_SENSORS = (
    NanoKVMBinarySensorDescription(
        key="power",
        translation_key="power",
        device_class=BinarySensorDeviceClass.POWER,
        value_fn=lambda data: data.gpio.get("pwr"),
        viewer=False,
    ),
    NanoKVMBinarySensorDescription(
        key="hdmi_signal",
        translation_key="hdmi_signal",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=_hdmi_signal,
    ),
    *(
        NanoKVMBinarySensorDescription(
            key=key,
            translation_key=key,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=_lock_key(name),
        )
        for key, name in (
            ("num_lock", "numLock"),
            ("caps_lock", "capsLock"),
            ("scroll_lock", "scrollLock"),
        )
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors the token's role can read."""
    coordinator = entry.runtime_data
    async_add_entities(
        NanoKVMBinarySensor(coordinator, description)
        for description in BINARY_SENSORS
        if description.viewer or coordinator.role != ROLE_VIEWER
    )


class NanoKVMBinarySensor(NanoKVMEntity, BinarySensorEntity):
    """A binary sensor of the device."""

    entity_description: NanoKVMBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator.data)
