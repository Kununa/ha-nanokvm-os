"""Switches for NanoKVM OS."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import (
    CODE_INPUT_BUSY,
    CODE_LEDS_OFF,
    NanoKVMClient,
    NanoKVMData,
    NanoKVMError,
)
from .const import DOMAIN, LOGGER, ROLE_ADMIN, ROLE_VIEWER
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity, async_send

PARALLEL_UPDATES = 1

# A shutdown can take minutes. Meanwhile, the power LED is read this often.
POWER_CHECK_SECONDS = 5
POWER_CHECKS = 60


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

POWER_SWITCH = SwitchEntityDescription(
    key="power_switch", translation_key="power_switch"
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches the token's role may use."""
    coordinator = entry.runtime_data
    if coordinator.role != ROLE_VIEWER:
        async_add_entities([NanoKVMPowerSwitch(coordinator, POWER_SWITCH)])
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


class NanoKVMPowerSwitch(NanoKVMEntity, SwitchEntity):
    """Presses the power button briefly if the computer isn't in the wanted state.

    Off is a request to shut down, which the computer can take a while for, or ignore.
    """

    _follow_task: asyncio.Task[None] | None = None

    @property
    def is_on(self) -> bool | None:
        """Return the state of the power LED."""
        return self.coordinator.data.gpio.get("pwr")

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start the computer."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Ask the computer to shut down."""
        await self._async_set(False)

    async def async_will_remove_from_hass(self) -> None:
        """Stop to follow the state."""
        self._stop_following()
        await super().async_will_remove_from_hass()

    async def _async_set(self, on: bool) -> None:
        # The same press turns it on and off, so an old or unknown state won't do.
        state = await async_send(
            self.coordinator.async_update_power(), CODE_LEDS_OFF, "power_unknown"
        )
        if state is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="power_unknown"
            )
        if state is on:
            return
        await async_send(
            self.coordinator.client.async_press("power"), CODE_INPUT_BUSY, "input_busy"
        )
        self._stop_following()
        self._follow_task = self.coordinator.config_entry.async_create_background_task(
            self.hass, self._async_follow(on), "nanokvm_os power"
        )

    def _stop_following(self) -> None:
        if self._follow_task:
            self._follow_task.cancel()
            self._follow_task = None

    async def _async_follow(self, on: bool) -> None:
        """Read the state until it's the wanted one."""
        for _ in range(POWER_CHECKS):
            try:
                if await self.coordinator.async_update_power() is on:
                    return
            except NanoKVMError as err:
                LOGGER.debug("Can't read the power LED: %s", err)
            await asyncio.sleep(POWER_CHECK_SECONDS)
