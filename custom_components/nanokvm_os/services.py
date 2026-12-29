"""Actions of NanoKVM OS."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_get_config_entry

from .api import CODE_INPUT_BUSY
from .const import DOMAIN, ROLE_VIEWER
from .coordinator import NanoKVMConfigEntry
from .entity import async_send

SERVICE_TYPE_TEXT = "type_text"
ATTR_TEXT = "text"
ATTR_LAYOUT = "layout"
ATTR_SLOW = "slow"

# The device's limit.
MAX_CHARACTERS = 833
# Option -> the device's name of the keyboard layout.
LAYOUTS = {
    "en_us": "en",
    "en_gb": "en-GB",
    "de": "de",
    "fr": "fr",
    "es": "es",
    "it": "it",
    "ru": "ru",
    "ja": "ja",
}

TYPE_TEXT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_TEXT): vol.All(
            cv.string, vol.Length(min=1, max=MAX_CHARACTERS)
        ),
        vol.Optional(ATTR_LAYOUT, default="en_us"): vol.In(LAYOUTS),
        vol.Optional(ATTR_SLOW, default=False): cv.boolean,
    }
)


async def _async_type_text(call: ServiceCall) -> None:
    """Type a text on the computer's keyboard."""
    entry: NanoKVMConfigEntry = async_get_config_entry(
        call.hass, DOMAIN, call.data.get(ATTR_CONFIG_ENTRY_ID)
    )
    coordinator = entry.runtime_data
    if coordinator.role == ROLE_VIEWER:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="viewer_cannot_type"
        )
    await async_send(
        coordinator.client.async_type_text(
            call.data[ATTR_TEXT], LAYOUTS[call.data[ATTR_LAYOUT]], call.data[ATTR_SLOW]
        ),
        CODE_INPUT_BUSY,
        "input_busy",
    )


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    hass.services.async_register(
        DOMAIN, SERVICE_TYPE_TEXT, _async_type_text, schema=TYPE_TEXT_SCHEMA
    )
