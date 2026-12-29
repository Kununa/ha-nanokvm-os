"""Tests for the sensors, binary sensors and buttons."""

import aiohttp
import pytest

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .conftest import URL, entity_id_for, mock_device, ok, setup, state_of


async def test_states(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert {
        key: state_of(hass, "binary_sensor", key)
        for key in ("power", "hdmi_signal", "num_lock", "caps_lock", "scroll_lock")
    } == {
        "power": "on",
        "hdmi_signal": "on",
        "num_lock": "on",
        "caps_lock": "off",
        "scroll_lock": "off",
    }
    assert state_of(hass, "sensor", "ip_address") == "192.0.2.10"
    assert float(state_of(hass, "sensor", "cpu_temperature")) == 49.7
    assert float(state_of(hass, "sensor", "cpu_usage")) == 12.5
    assert float(state_of(hass, "sensor", "memory_used")) == 25
    assert float(state_of(hass, "sensor", "system_storage_used")) == 25
    assert state_of(hass, "sensor", "data_storage_used") == "unknown"
    assert hass.states.get("binary_sensor.nanokvm_computer_power")


async def test_missing_parts_are_unknown(hass, entry, aioclient_mock, answers) -> None:
    """Host LEDs off, no keyboard report, no address, a dashboard with nulls."""
    answers["/api/vm/info"]["ips"] = None
    answers["/api/hid/leds"]["known"] = False
    answers["/api/vm/dashboard"].update(memory=None)
    answers["/api/vm/dashboard"]["system"].update(uptime=None, temperature=None)
    mock_device(
        aioclient_mock,
        answers,
        failures={
            "/api/vm/gpio": {"json": {"code": -1, "msg": "LEDs are off", "data": None}},
            "/api/vm/hdmi": {"status": 403, "json": "forbidden"},
        },
    )
    await setup(hass, entry)
    for key in ("power", "hdmi_signal", "num_lock"):
        assert state_of(hass, "binary_sensor", key) == "unknown"
    for key in ("ip_address", "cpu_temperature", "memory_used", "last_boot"):
        assert state_of(hass, "sensor", key) == "unknown"


@pytest.mark.parametrize(
    ("hdmi", "state"),
    [
        ({"signal": False}, "off"),
        ({"signal": False, "idleTimeout": 5, "viewerCount": 1}, "off"),
        ({"signal": False, "idleTimeout": 5}, "unknown"),
        ({"signal": True, "idleTimeout": 5}, "on"),
        ({"signal": False, "enabled": False}, "unknown"),
    ],
)
async def test_hdmi_signal(hass, entry, aioclient_mock, answers, hdmi, state) -> None:
    answers["/api/vm/hdmi"].update(hdmi)
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert state_of(hass, "binary_sensor", "hdmi_signal") == state


@pytest.mark.parametrize(
    ("role", "buttons"),
    [
        (
            "admin",
            {"power_button", "force_off", "reset_button", "reset_hdmi", "reset_hid", "reboot"},
        ),
        ("user", {"power_button", "force_off", "reset_button", "reset_hdmi"}),
        ("viewer", set()),
    ],
)
async def test_roles(hass, entry, aioclient_mock, answers, role, buttons) -> None:
    mock_device(aioclient_mock, answers, role=role)
    await setup(hass, entry)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {
        e.unique_id.split("_", 1)[1] for e in entities if e.domain == "button"
    } == buttons
    assert bool(entity_id_for(hass, "binary_sensor", "power")) == (role != "viewer")
    polled = {str(call[1].path) for call in aioclient_mock.mock_calls}
    assert ("/api/vm/gpio" in polled) == (role != "viewer")


async def _press(hass, key: str) -> None:
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id_for(hass, "button", key)}, blocking=True
    )


@pytest.mark.parametrize(
    ("key", "path", "body"),
    [
        ("power_button", "/api/vm/gpio", {"type": "power", "duration": 800}),
        ("force_off", "/api/vm/gpio", {"type": "power", "duration": 5000}),
        ("reset_button", "/api/vm/gpio", {"type": "reset", "duration": 800}),
        ("reset_hdmi", "/api/vm/hdmi/reset", None),
        ("reset_hid", "/api/hid/reset", None),
        ("reboot", "/api/vm/system/reboot", None),
    ],
)
async def test_buttons(hass, entry, aioclient_mock, answers, key, path, body) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    if key == "force_off":
        entity_id = entity_id_for(hass, "button", key)
        registry = er.async_get(hass)
        assert registry.async_get(entity_id).disabled
        registry.async_update_entity(entity_id, disabled_by=None)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    aioclient_mock.post(URL + path, json=ok())
    await _press(hass, key)
    posts = [call for call in aioclient_mock.mock_calls if call[0].upper() == "POST"]
    assert [(str(url), data) for _, url, data, _ in posts] == [(URL + path, body)]


@pytest.mark.parametrize(
    ("failure", "translation_key"),
    [
        ({"json": {"code": -4, "msg": "busy", "data": None}}, "input_busy"),
        ({"json": {"code": -2, "msg": "buttons are off", "data": None}}, "request_failed"),
        ({"status": 403, "json": "forbidden"}, "request_failed"),
        ({"exc": aiohttp.ClientConnectionError()}, "request_failed"),
    ],
)
async def test_failed_press(
    hass, entry, aioclient_mock, answers, failure, translation_key
) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    aioclient_mock.post(f"{URL}/api/vm/gpio", **failure)
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "power_button")
    assert err.value.translation_key == translation_key


async def test_reboot_may_drop_the_connection(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    aioclient_mock.post(
        f"{URL}/api/vm/system/reboot", exc=aiohttp.ServerDisconnectedError()
    )
    await _press(hass, "reboot")


@pytest.mark.parametrize(
    ("role", "state"),
    [
        ("viewer", "viewer"),
        ("user", "user"),
        ("admin", "admin"),
        ("something new", "unknown"),
    ],
)
async def test_token_role(hass, entry, aioclient_mock, answers, role, state) -> None:
    mock_device(aioclient_mock, answers, role=role)
    await setup(hass, entry)
    assert state_of(hass, "sensor", "token_role") == state
