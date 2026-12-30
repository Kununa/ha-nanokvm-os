"""Binary sensors for NanoKVM OS."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .api import NanoKVMData, NanoKVMError
from .const import LOGGER, ROLE_VIEWER
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity, NanoKVMUpdatesEntity

PARALLEL_UPDATES = 0

# The LED flickers. Without a hold, every flicker would be two states in the history.
DISK_HOLD_SECONDS = 30
DISK_RETRY_SECONDS = 30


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

DISK_ACTIVITY = BinarySensorEntityDescription(
    key="disk_activity", translation_key="disk_activity"
)

RESTART_NEEDED = BinarySensorEntityDescription(
    key="restart_needed",
    translation_key="restart_needed",
    entity_category=EntityCategory.DIAGNOSTIC,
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
    if coordinator.role != ROLE_VIEWER:
        async_add_entities([NanoKVMDiskActivity(coordinator, DISK_ACTIVITY)])
    if updates := coordinator.updates:
        async_add_entities([NanoKVMRestartNeeded(coordinator, updates, RESTART_NEEDED)])


class NanoKVMBinarySensor(NanoKVMEntity, BinarySensorEntity):
    """A binary sensor of the device."""

    entity_description: NanoKVMBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator.data)


class NanoKVMRestartNeeded(NanoKVMUpdatesEntity, BinarySensorEntity):
    """Whether an installed update waits for a restart of the NanoKVM."""

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.updates.data["apk"].get("reboot")


class NanoKVMDiskActivity(NanoKVMEntity, BinarySensorEntity):
    """The computer's disk LED: on until it has been dark for a while.

    It flickers too fast to poll, so the device reports every change.
    """

    _attr_is_on: bool | None = None
    _cancel_off: CALLBACK_TYPE | None = None

    async def async_added_to_hass(self) -> None:
        """Start to listen."""
        await super().async_added_to_hass()
        task = self.coordinator.config_entry.async_create_background_task(
            self.hass, self._async_listen(), "nanokvm_os disk activity"
        )
        self.async_on_remove(task.cancel)
        self.async_on_remove(self._stop_hold)

    async def _async_listen(self) -> None:
        while True:
            try:
                async for leds in self.coordinator.client.async_led_events():
                    self._handle(leds.get("hdd") if leds else None)
            except NanoKVMError as err:
                LOGGER.debug("No LED events: %s", err)
            self._handle(None)
            await asyncio.sleep(DISK_RETRY_SECONDS)

    @callback
    def _handle(self, active: bool | None) -> None:
        self._stop_hold()
        if active is False and self._attr_is_on:
            self._cancel_off = async_call_later(
                self.hass, DISK_HOLD_SECONDS, self._hold_ended
            )
        else:
            self._set(active)

    @callback
    def _hold_ended(self, _now: datetime) -> None:
        self._cancel_off = None
        self._set(False)

    @callback
    def _stop_hold(self) -> None:
        if self._cancel_off:
            self._cancel_off()
            self._cancel_off = None

    @callback
    def _set(self, active: bool | None) -> None:
        if active is not self._attr_is_on:
            self._attr_is_on = active
            self.async_write_ha_state()
