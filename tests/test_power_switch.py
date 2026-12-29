"""Tests for the power switch."""

import asyncio

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from homeassistant.exceptions import HomeAssistantError

from custom_components.nanokvm_os import switch

from .conftest import URL, entity_id_for, mock_device, ok, setup, state_of

GPIO = "/api/vm/gpio"
PRESS = {"type": "power", "duration": 800}


async def _turn(hass, state: str) -> None:
    entity_id = entity_id_for(hass, "switch", "power_switch")
    await hass.services.async_call(
        "switch", f"turn_{state}", {"entity_id": entity_id}, blocking=True
    )


def _calls(aioclient_mock, wanted: str) -> list:
    return [
        data
        for method, url, data, _ in aioclient_mock.mock_calls
        if method.upper() == wanted and url.path == GPIO
    ]


def _live(answers) -> dict:
    """Answer with the LEDs as they are when they are read."""

    async def read(method, url, data):
        return AiohttpClientMockResponse(method, url, json=ok(answers[GPIO]))

    return {GPIO: {"side_effect": read}}


async def _until_state(hass, state: str) -> None:
    async with asyncio.timeout(5):
        while state_of(hass, "switch", "power_switch") != state:
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(("before", "after"), [("off", "on"), ("on", "off")])
async def test_switch(
    hass, entry, aioclient_mock, answers, monkeypatch, before, after
) -> None:
    """The state follows the LED, not the press."""
    monkeypatch.setattr(switch, "POWER_CHECK_SECONDS", 0.02)
    answers[GPIO]["pwr"] = before == "on"
    mock_device(aioclient_mock, answers, role="user", failures=_live(answers))
    aioclient_mock.post(URL + GPIO, json=ok())
    await setup(hass, entry)
    assert state_of(hass, "switch", "power_switch") == before

    await _turn(hass, after)
    await asyncio.sleep(0.1)
    assert state_of(hass, "switch", "power_switch") == before

    answers[GPIO]["pwr"] = after == "on"
    await _until_state(hass, after)
    assert state_of(hass, "binary_sensor", "power") == after
    reads = len(_calls(aioclient_mock, "GET"))
    await asyncio.sleep(0.1)
    assert len(_calls(aioclient_mock, "GET")) == reads  # no longer followed
    assert _calls(aioclient_mock, "POST") == [PRESS]


@pytest.mark.parametrize("state", ["on", "off"])
async def test_already_there(hass, entry, aioclient_mock, answers, state) -> None:
    """Somebody else pressed since the last poll: another press would undo that."""
    answers[GPIO]["pwr"] = state != "on"
    mock_device(aioclient_mock, answers, failures=_live(answers))
    await setup(hass, entry)
    answers[GPIO]["pwr"] = state == "on"
    await _turn(hass, state)
    assert state_of(hass, "switch", "power_switch") == state
    assert not _calls(aioclient_mock, "POST")


@pytest.mark.parametrize(
    ("answer", "translation_key"),
    [
        ({"code": -1, "msg": "the LEDs are off", "data": None}, "power_unknown"),
        ({"code": -2, "msg": "monitor stopped", "data": None}, "request_failed"),
        ({"code": 0, "msg": "success", "data": {}}, "power_unknown"),
    ],
)
async def test_unknown_state_is_not_guessed(
    hass, entry, aioclient_mock, answers, answer, translation_key
) -> None:
    mock_device(aioclient_mock, answers, failures={GPIO: {"json": answer}})
    await setup(hass, entry)
    assert state_of(hass, "switch", "power_switch") == "unknown"
    with pytest.raises(HomeAssistantError) as err:
        await _turn(hass, "on")
    assert err.value.translation_key == translation_key
    assert not _calls(aioclient_mock, "POST")


async def test_refused_press(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    aioclient_mock.post(URL + GPIO, json={"code": -4, "msg": "busy", "data": None})
    await setup(hass, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _turn(hass, "off")
    assert err.value.translation_key == "input_busy"
    assert _calls(aioclient_mock, "POST") == [PRESS]


async def test_gives_up_and_survives_errors(
    hass, entry, aioclient_mock, answers, monkeypatch
) -> None:
    monkeypatch.setattr(switch, "POWER_CHECK_SECONDS", 0.01)
    monkeypatch.setattr(switch, "POWER_CHECKS", 3)
    mock_device(aioclient_mock, answers)
    pressed = False

    async def read(method, url, data):
        if pressed:
            return AiohttpClientMockResponse(method, url, status=503)
        return AiohttpClientMockResponse(method, url, json=ok(answers[GPIO]))

    async def press(method, url, data):
        nonlocal pressed
        pressed = True
        return AiohttpClientMockResponse(method, url, json=ok())

    await setup(hass, entry)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL + GPIO, side_effect=read)
    aioclient_mock.post(URL + GPIO, side_effect=press)
    await _turn(hass, "off")
    await asyncio.sleep(0.2)
    assert len(_calls(aioclient_mock, "GET")) == 1 + 3
    assert state_of(hass, "switch", "power_switch") == "on"


async def test_unload_stops_following(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    aioclient_mock.post(URL + GPIO, json=ok())
    await setup(hass, entry)
    await _turn(hass, "off")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_viewers_have_no_power_switch(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers, role="viewer")
    await setup(hass, entry)
    assert entity_id_for(hass, "switch", "power_switch") is None
