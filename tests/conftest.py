"""Common fixtures for the NanoKVM OS tests."""

import copy
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.nanokvm_os.const import DOMAIN

pytest_plugins = "pytest_homeassistant_custom_component"

URL = "https://nanokvm.local"
TOKEN = "nkt_test"
DEVICE_KEY = "0123456789abcdef"
ENTRY_DATA = {CONF_URL: URL, CONF_API_TOKEN: TOKEN, CONF_VERIFY_SSL: True}

# Shaped like the answers of NanoKVM OS, see its web/public/openapi.json.
ANSWERS: dict[str, dict[str, Any]] = {
    "/api/vm/info": {
        "ips": [
            {"name": "wlan0", "addr": "192.0.2.11", "version": "IPv4", "type": "Wireless"},
            {"name": "eth0", "addr": "192.0.2.10", "version": "IPv4", "type": "Wired"},
        ],
        "mdns": "nanokvm.local",
        "application": "6.0.0",
        "deviceKey": DEVICE_KEY,
        "model": "NanoKVM PCIe",
    },
    "/api/vm/dashboard": {
        "application": "6.0.0",
        "hardware": "PCIE",
        "memory": {"totalBytes": 200, "availableBytes": 150, "usedBytes": 50},
        "system": {
            "uptime": 3600.5,
            "cpuUsage": 12.5,
            "temperature": 49.7,
            "storage": [
                {"path": "/", "available": True, "total": 1000, "free": 600, "used": 200},
                {"path": "/boot", "available": True, "total": 10, "free": 5, "used": 5},
                {"path": "/data", "available": False, "total": 0, "free": 0, "used": 0},
            ],
        },
    },
    "/api/vm/hdmi": {"enabled": True, "signal": True, "viewerCount": 0, "idleTimeout": 0},
    "/api/hid/leds": {
        "keyboardEnabled": True,
        "numLock": True,
        "capsLock": False,
        "scrollLock": False,
        "known": True,
        "updatedAt": "",
    },
    "/api/os/update": {
        "apk": {"state": "idle", "reboot": False, "kernel": "7.2.11"},
        "installed": {"version": "6.0.0"},
        "notice": {"enabled": True, "state": "ok", "checkedAt": 1798500000, "updates": []},
        "trial": {"enabled": False, "unavailable": "", "state": "none"},
    },
    "/api/vm/gpio": {"pwr": True, "hdd": False},
    "/api/vm/mouse-jiggler": {"enabled": False, "mode": "relative"},
    "/api/vm/screen": {
        "bitRate": 20000,
        "bitRateAuto": True,
        "codec": "h264",
        "fps": 60,
        "height": 0,
        "inputHeight": 1080,
        "inputWidth": 1920,
        "measuredFps": 58,
        "measuredKbps": 4200,
        "quality": 80,
        "transport": "direct",
    },
    "/api/vm/video/capabilities": {
        "monitor": {
            "followsStreamRate": True,
            "modes": [
                {"id": 0, "width": 0, "height": 0, "rates": [90, 60, 30], "available": True},
                {"id": 2160, "width": 3840, "height": 2160, "rates": [30], "available": False},
                {
                    "id": 1080,
                    "width": 1920,
                    "height": 1080,
                    "rates": [90, 75, 60, 30],
                    "available": True,
                },
                {
                    "id": 2560,
                    "width": 2560,
                    "height": 1080,
                    "rates": [60, 50, 30],
                    "available": True,
                },
            ],
            "portrait": {
                "enabled": False,
                "resolution": 1920,
                "profiles": [{"resolution": 1920, "width": 1080, "rates": [90, 30]}],
            },
            "programmable": True,
            "selected": 1080,
        },
        "stream": {
            "limits": [
                {"height": 0, "available": True},
                {"height": 2160, "available": False},
                {"height": 1080, "available": True},
                {"height": 720, "available": True},
            ],
        },
        "transports": {
            "direct": ["h264", "h265"],
            "mjpeg": ["mjpeg"],
            "webrtc": ["h264", "h265"],
        },
    },
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components."""


@pytest.fixture
def answers() -> dict[str, dict[str, Any]]:
    """Return the device's answers, to change in a test."""
    return copy.deepcopy(ANSWERS)


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return a config entry added to Home Assistant."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="nanokvm", unique_id=DEVICE_KEY, data=ENTRY_DATA
    )
    entry.add_to_hass(hass)
    return entry


def ok(data: Any = None) -> dict[str, Any]:
    """Return a successful answer."""
    return {"code": 0, "msg": "success", "data": data}


def mock_device(
    aioclient_mock: AiohttpClientMocker,
    answers: dict[str, dict[str, Any]],
    role: str = "admin",
    failures: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Register the device's answers. failures: path -> arguments that replace them."""
    aioclient_mock.clear_requests()
    account = {"/api/auth/account": {"username": "admin", "role": role}}
    for path, data in (answers | account).items():
        kwargs = (failures or {}).get(path, {"json": ok(data)})
        aioclient_mock.get(URL + path, **kwargs)
    aioclient_mock.get(f"{URL}/api/vm/gpio/events", status=204)


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set the entry up."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def entity_id_for(hass: HomeAssistant, platform: str, key: str) -> str | None:
    """Look an entity up by its unique ID."""
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{DEVICE_KEY}_{key}")


def state_of(hass: HomeAssistant, platform: str, key: str) -> str | None:
    """Return the state of an entity."""
    entity_id = entity_id_for(hass, platform, key)
    assert entity_id, f"no {platform} {key}"
    state = hass.states.get(entity_id)
    return state.state if state else None
