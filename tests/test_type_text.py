"""Tests for the action that types a text."""

import pytest
import voluptuous as vol

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.nanokvm_os.const import DOMAIN

from .conftest import URL, mock_device, ok, setup

PASTE = "/api/hid/paste"


async def _type(hass, **data) -> None:
    await hass.services.async_call(DOMAIN, "type_text", data, blocking=True)


def _posts(aioclient_mock) -> list:
    return [data for method, _, data, _ in aioclient_mock.mock_calls if method == "POST"]


@pytest.mark.parametrize(
    ("data", "body"),
    [
        (
            {"text": " echo hi\n"},
            {"content": " echo hi\n", "langue": "en", "speed": "normal"},
        ),
        (
            {"text": "ä", "layout": "en_gb", "slow": True},
            {"content": "ä", "langue": "en-GB", "speed": "slow"},
        ),
    ],
)
async def test_type(hass, entry, aioclient_mock, answers, data, body) -> None:
    mock_device(aioclient_mock, answers, role="user")
    aioclient_mock.post(URL + PASTE, json=ok())
    await setup(hass, entry)
    await _type(hass, **data)
    await _type(hass, config_entry_id=entry.entry_id, **data)
    assert _posts(aioclient_mock) == [body, body]


@pytest.mark.parametrize(
    "data", [{}, {"text": ""}, {"text": "x" * 834}, {"text": "x", "layout": "xx"}]
)
async def test_invalid(hass, entry, aioclient_mock, answers, data) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    with pytest.raises(vol.Invalid):
        await _type(hass, **data)
    assert not _posts(aioclient_mock)


@pytest.mark.parametrize(
    ("answer", "translation_key"),
    [
        ({"code": -4, "msg": "another session", "data": None}, "input_busy"),
        ({"code": -2, "msg": "the layout cannot type it", "data": None}, "request_failed"),
    ],
)
async def test_refused(
    hass, entry, aioclient_mock, answers, answer, translation_key
) -> None:
    mock_device(aioclient_mock, answers)
    aioclient_mock.post(URL + PASTE, json=answer)
    await setup(hass, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _type(hass, text="x")
    assert err.value.translation_key == translation_key
    assert len(_posts(aioclient_mock)) == 1  # never typed twice


async def test_viewers_cannot_type(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers, role="viewer")
    await setup(hass, entry)
    with pytest.raises(ServiceValidationError) as err:
        await _type(hass, text="x")
    assert err.value.translation_key == "viewer_cannot_type"
    assert not _posts(aioclient_mock)


async def test_not_loaded(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await _type(hass, text="x", config_entry_id=entry.entry_id)
