"""Buttons for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import CODE_INPUT_BUSY, NanoKVMApiError, NanoKVMClient, NanoKVMError
from .const import DOMAIN, FORCE_OFF_MS, ROLE_ADMIN, ROLE_USER
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class NanoKVMButtonDescription(ButtonEntityDescription):
    """Describes a button and the roles that may press it."""

    press_fn: Callable[[NanoKVMClient], Awaitable[None]]
    roles: tuple[str, ...] = (ROLE_ADMIN,)


BUTTONS = (
    NanoKVMButtonDescription(
        key="power_button",
        translation_key="power_button",
        press_fn=lambda client: client.async_press("power"),
        roles=(ROLE_ADMIN, ROLE_USER),
    ),
    NanoKVMButtonDescription(
        key="force_off",
        translation_key="force_off",
        # Cuts the power without a shutdown, so it has to be enabled first.
        entity_registry_enabled_default=False,
        press_fn=lambda client: client.async_press("power", FORCE_OFF_MS),
        roles=(ROLE_ADMIN, ROLE_USER),
    ),
    NanoKVMButtonDescription(
        key="reset_button",
        translation_key="reset_button",
        press_fn=lambda client: client.async_press("reset"),
        roles=(ROLE_ADMIN, ROLE_USER),
    ),
    NanoKVMButtonDescription(
        key="reset_hdmi",
        translation_key="reset_hdmi",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda client: client.async_reset_hdmi(),
        roles=(ROLE_ADMIN, ROLE_USER),
    ),
    NanoKVMButtonDescription(
        key="reset_hid",
        translation_key="reset_hid",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda client: client.async_reset_hid(),
    ),
    NanoKVMButtonDescription(
        key="reboot",
        translation_key="reboot",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda client: client.async_reboot(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons the token's role may press."""
    coordinator = entry.runtime_data
    async_add_entities(
        NanoKVMButton(coordinator, description)
        for description in BUTTONS
        if coordinator.role in description.roles
    )


class NanoKVMButton(NanoKVMEntity, ButtonEntity):
    """A button of the device or of the computer behind it."""

    entity_description: NanoKVMButtonDescription

    async def async_press(self) -> None:
        """Press the button."""
        try:
            await self.entity_description.press_fn(self.coordinator.client)
        except NanoKVMApiError as err:
            if err.code == CODE_INPUT_BUSY:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="input_busy"
                ) from err
            raise self._failed(err) from err
        except NanoKVMError as err:
            raise self._failed(err) from err

    @staticmethod
    def _failed(err: NanoKVMError) -> HomeAssistantError:
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="press_failed",
            translation_placeholders={"error": str(err)},
        )
