"""Tests for the HDMI switch and the video settings."""

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .conftest import URL, entity_id_for, mock_device, ok, setup, state_of

VIDEO = "/api/vm/video"
CODEC = "/api/stream/state"
SCREEN = "/api/vm/screen"
CAPABILITIES = "/api/vm/video/capabilities"


def _options(hass, key: str) -> list[str]:
    return hass.states.get(entity_id_for(hass, "select", key)).attributes["options"]


async def _call(hass, platform: str, service: str, key: str, **data) -> None:
    await hass.services.async_call(
        platform,
        service,
        {"entity_id": entity_id_for(hass, platform, key), **data},
        blocking=True,
    )


def _posts(aioclient_mock) -> list[tuple]:
    return [
        (url.path, data)
        for method, url, data, _ in aioclient_mock.mock_calls
        if method.upper() == "POST"
    ]


async def test_states(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert state_of(hass, "switch", "hdmi_capture") == "on"
    assert float(state_of(hass, "number", "mjpeg_quality")) == 80
    assert float(state_of(hass, "number", "hdmi_idle_timeout")) == 0
    expected = {
        "monitor_resolution": ("1920x1080", ["auto", "1920x1080", "2560x1080"]),
        "stream_resolution": ("input", ["input", "1080p", "720p"]),
        "frame_rate": ("60 fps", ["90 fps", "75 fps", "60 fps", "30 fps"]),
        "codec": ("h264", ["h264", "h265"]),
        "transport": ("direct", ["direct", "webrtc", "mjpeg"]),
    }
    for key, (state, options) in expected.items():
        assert (state_of(hass, "select", key), _options(hass, key)) == (state, options)
    assert state_of(hass, "select", "bitrate") == "auto"
    assert _options(hass, "bitrate")[:2] == ["auto", "20 Mbit/s"]
    assert state_of(hass, "sensor", "input_resolution") == "1920x1080"
    assert state_of(hass, "sensor", "stream_frame_rate") == "58"
    assert state_of(hass, "sensor", "stream_bitrate") == "4200"
    assert state_of(hass, "sensor", "viewers") == "0"


async def test_values_outside_the_usual_options(
    hass, entry, aioclient_mock, answers
) -> None:
    """Values set elsewhere, no signal, no codec yet, a fixed refresh rate."""
    answers[SCREEN].update(
        bitRate=2500, bitRateAuto=False, fps=25, codec="", inputWidth=0, inputHeight=0
    )
    answers[CAPABILITIES]["monitor"]["followsStreamRate"] = False
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert state_of(hass, "select", "bitrate") == "2.5 Mbit/s"
    assert state_of(hass, "select", "frame_rate") == "25 fps"
    assert _options(hass, "frame_rate")[0] == "90 fps"
    assert state_of(hass, "select", "codec") == "unknown"
    assert state_of(hass, "sensor", "input_resolution") == "unknown"


@pytest.mark.parametrize(
    ("key", "option", "posts"),
    [
        ("monitor_resolution", "auto", [(VIDEO, {"monitor": 0})]),
        ("monitor_resolution", "2560x1080", [(VIDEO, {"monitor": 2560})]),
        ("stream_resolution", "input", [(VIDEO, {"height": 0})]),
        ("stream_resolution", "720p", [(VIDEO, {"height": 720})]),
        ("frame_rate", "30 fps", [(VIDEO, {"fps": 30})]),
        ("bitrate", "auto", [(VIDEO, {"bitRate": 0})]),
        ("bitrate", "8 Mbit/s", [(VIDEO, {"bitRate": 8000})]),
        ("codec", "h265", [(VIDEO, {"type": 2}), (CODEC, {"codec": "h265"})]),
        ("transport", "webrtc", [(VIDEO, {"transport": "webrtc", "type": 1})]),
        ("transport", "mjpeg", [(VIDEO, {"transport": "mjpeg", "type": 0})]),
    ],
)
async def test_selects(hass, entry, aioclient_mock, answers, key, option, posts) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    aioclient_mock.post(URL + VIDEO, json=ok())
    aioclient_mock.post(URL + CODEC, json=ok())
    await _call(hass, "select", "select_option", key, option=option)
    assert _posts(aioclient_mock) == posts


async def test_codec_while_mjpeg_is_used(hass, entry, aioclient_mock, answers) -> None:
    """The stream stays MJPEG."""
    answers[SCREEN]["transport"] = "mjpeg"
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    aioclient_mock.post(URL + CODEC, json=ok())
    await _call(hass, "select", "select_option", "codec", option="h265")
    assert _posts(aioclient_mock) == [(CODEC, {"codec": "h265"})]


async def test_portrait(hass, entry, aioclient_mock, answers) -> None:
    """Choosing a landscape mode turns portrait off."""
    answers[CAPABILITIES]["monitor"]["portrait"]["enabled"] = True
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert state_of(hass, "select", "monitor_resolution") == "unknown"
    assert _options(hass, "frame_rate") == ["90 fps", "60 fps", "30 fps"]
    aioclient_mock.post(URL + VIDEO, json=ok())
    await _call(hass, "select", "select_option", "monitor_resolution", option="1920x1080")
    assert _posts(aioclient_mock) == [(VIDEO, {"monitor": 1080, "portrait": False})]


@pytest.mark.parametrize(
    ("key", "value", "post"),
    [
        ("mjpeg_quality", 60, (VIDEO, {"quality": 60})),
        ("hdmi_idle_timeout", 5, ("/api/vm/hdmi/timeout", {"minutes": 5})),
    ],
)
async def test_numbers(hass, entry, aioclient_mock, answers, key, value, post) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    aioclient_mock.post(URL + post[0], json=ok())
    await _call(hass, "number", "set_value", key, value=value)
    assert _posts(aioclient_mock) == [post]


@pytest.mark.parametrize(("service", "state"), [("turn_on", "on"), ("turn_off", "off")])
async def test_hdmi_switch(hass, entry, aioclient_mock, answers, service, state) -> None:
    """The switch shows the new state at once, not after the next poll."""
    answers["/api/vm/hdmi"]["enabled"] = state == "off"
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert state_of(hass, "switch", "hdmi_capture") != state
    answers["/api/vm/hdmi"]["enabled"] = state == "on"
    mock_device(aioclient_mock, answers)
    path = f"/api/vm/hdmi/{'enable' if state == 'on' else 'disable'}"
    aioclient_mock.post(URL + path, json=ok())
    await _call(hass, "switch", service, "hdmi_capture")
    await hass.async_block_till_done()
    assert _posts(aioclient_mock) == [(path, None)]
    assert state_of(hass, "switch", "hdmi_capture") == state


@pytest.mark.parametrize(
    ("answer", "translation_key"),
    [
        ({"json": {"code": -5, "msg": "power cycle", "data": None}}, "power_cycle_required"),
        ({"json": {"code": -3, "msg": "H.264 is too small", "data": None}}, "request_failed"),
        ({"status": 503, "json": {"code": 503}}, "request_failed"),
    ],
)
async def test_refused_change(
    hass, entry, aioclient_mock, answers, answer, translation_key
) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    aioclient_mock.post(URL + VIDEO, **answer)
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "select", "select_option", "frame_rate", option="30 fps")
    assert err.value.translation_key == translation_key
    assert _posts(aioclient_mock) == [(VIDEO, {"fps": 30})]  # not confirmed, not repeated


@pytest.mark.parametrize("role", ["user", "viewer"])
async def test_only_administrators_get_settings(
    hass, entry, aioclient_mock, answers, role
) -> None:
    mock_device(aioclient_mock, answers, role=role)
    await setup(hass, entry)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    settings = {
        e.unique_id.split("_", 1)[1]
        for e in entities
        if e.domain in ("number", "select", "switch")
    }
    assert settings == ({"power_switch"} if role == "user" else set())
    assert state_of(hass, "sensor", "input_resolution") == "1920x1080"
    assert CAPABILITIES not in {call[1].path for call in aioclient_mock.mock_calls}


async def test_other_versions_and_boards(hass, entry, aioclient_mock, answers) -> None:
    """Requests that a version lacks don't break the rest."""
    mock_device(
        aioclient_mock,
        answers,
        failures={SCREEN: {"status": 404}, CAPABILITIES: {"status": 404}},
    )
    await setup(hass, entry)
    assert state_of(hass, "binary_sensor", "power") == "on"
    for key in ("monitor_resolution", "stream_resolution", "frame_rate", "bitrate"):
        assert state_of(hass, "select", key) == "unknown"


async def test_fixed_monitor(hass, entry, aioclient_mock, answers) -> None:
    answers[CAPABILITIES]["monitor"]["programmable"] = False
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert not entity_id_for(hass, "select", "monitor_resolution")


@pytest.mark.parametrize(
    ("before", "service", "after", "posts"),
    [
        (False, "turn_on", True, [{"enabled": True, "mode": "relative"}]),
        (True, "turn_off", False, [{"enabled": False, "mode": "relative"}]),
        # The device refuses a second "off", and a second "on" would reset the mode.
        (False, "turn_off", False, []),
        (True, "turn_on", True, []),
    ],
)
async def test_mouse_jiggler(
    hass, entry, aioclient_mock, answers, before, service, after, posts
) -> None:
    path = "/api/vm/mouse-jiggler"
    answers[path]["enabled"] = before
    mock_device(aioclient_mock, answers)

    async def change(method, url, data):
        answers[path]["enabled"] = data["enabled"]
        return AiohttpClientMockResponse(method, url, json=ok())

    aioclient_mock.post(f"{URL}{path}/", side_effect=change)
    await setup(hass, entry)
    assert state_of(hass, "switch", "mouse_jiggler") == ("on" if before else "off")
    await _call(hass, "switch", service, "mouse_jiggler")
    assert _posts(aioclient_mock) == [(f"{path}/", body) for body in posts]
    mock_device(aioclient_mock, answers)
    await entry.runtime_data.async_refresh()
    assert state_of(hass, "switch", "mouse_jiggler") == ("on" if after else "off")
