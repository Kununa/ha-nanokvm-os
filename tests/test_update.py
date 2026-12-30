"""Tests for the firmware update."""

import asyncio

import aiohttp
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from custom_components.nanokvm_os import update

from .conftest import URL, entity_id_for, mock_device, ok, setup, state_of

PATH = "/api/os/update"
INSTALL = f"{URL}{PATH}/apk/install"
RELEASE = {"name": "nanokvm-release", "installed": "6.0.0-r0", "available": "6.0.1-r0"}
RUSTDESK = {"name": "nanokvm-rustdesk", "installed": "0.5.5-r0", "available": "0.5.6-r0"}
RELEASES = "https://github.com/dormancygrace/NanoKVM-OS/releases"


@pytest.fixture(autouse=True)
def fast(monkeypatch) -> None:
    monkeypatch.setattr(update, "INSTALL_CHECK_SECONDS", 0.01)


def _entity(hass):
    return hass.states.get(entity_id_for(hass, "update", "firmware"))


async def _install(hass) -> None:
    await hass.services.async_call(
        "update", "install", {"entity_id": _entity(hass).entity_id}, blocking=True
    )


def _installs(aioclient_mock) -> int:
    return sum(call[0].upper() == "POST" for call in aioclient_mock.mock_calls)


def _live(answers, steps: list) -> dict:
    """Answer with the current status, or first with the steps while there are any."""

    async def read(method, url, data):
        if steps and _live.started:
            step = steps.pop(0)
            if isinstance(step, Exception):
                raise step
            answers[PATH].update(step)
        return AiohttpClientMockResponse(method, url, json=ok(answers[PATH]))

    _live.started = False
    return {PATH: {"side_effect": read}}


def _accept_install(aioclient_mock) -> None:
    async def start(method, url, data):
        _live.started = True
        return AiohttpClientMockResponse(method, url, json=ok())

    aioclient_mock.post(INSTALL, side_effect=start)


@pytest.mark.parametrize(
    ("packages", "installed", "state", "latest", "url"),
    [
        ([], "6.0.0", "off", "6.0.0", RELEASES),
        ([RUSTDESK, RELEASE], "6.0.0", "on", "6.0.1", f"{RELEASES}/tag/v6.0.1"),
        ([RUSTDESK], "6.0.0", "on", "6.0.0 + 1 package update", RELEASES),
        (
            [RUSTDESK, RELEASE | {"available": "6.0.0-r1"}],
            "6.0.0",
            "on",
            "6.0.0 + 2 package updates",
            RELEASES,
        ),
        ([RELEASE | {"available": "6.1.0_beta2-r0"}], "6.1.0-beta", "on", "6.1.0-beta.2", RELEASES),
        ([RELEASE | {"available": "6.1.0_beta-r0"}], "6.0.0", "on", "6.1.0-beta", RELEASES),
        # A stable release after its beta
        (
            [RELEASE | {"available": "6.1.0-r0"}],
            "6.1.0-beta.2",
            "on",
            "6.1.0",
            f"{RELEASES}/tag/v6.1.0",
        ),
    ],
)
async def test_versions(
    hass, entry, aioclient_mock, answers, packages, installed, state, latest, url
) -> None:
    answers[PATH]["installed"]["version"] = installed
    answers[PATH]["notice"]["updates"] = packages
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    entity = _entity(hass)
    assert entity.state == state
    assert entity.attributes["installed_version"] == installed
    assert entity.attributes["latest_version"] == latest
    assert entity.attributes["release_url"] == url
    assert entity.attributes["in_progress"] is False


@pytest.mark.parametrize(
    ("notice", "state"),
    [
        ({"enabled": False}, "unknown"),
        ({"checkedAt": None, "state": "never"}, "unknown"),
        ({"state": "unavailable"}, "unknown"),
        ({"state": "failed"}, "off"),  # the last good check still counts
        ({"enabled": False, "updates": [RELEASE]}, "on"),
    ],
)
async def test_checks(hass, entry, aioclient_mock, answers, notice, state) -> None:
    """No updates found means nothing if nobody looked."""
    answers[PATH]["notice"].update(notice)
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert _entity(hass).state == state


@pytest.mark.parametrize("role", ["viewer", "user", "admin"])
async def test_roles(hass, entry, aioclient_mock, answers, role) -> None:
    mock_device(aioclient_mock, answers, role=role)
    await setup(hass, entry)
    admin = role == "admin"
    assert bool(entity_id_for(hass, "update", "firmware")) == admin
    assert bool(entity_id_for(hass, "binary_sensor", "restart_needed")) == admin
    assert (PATH in {url.path for _, url, _, _ in aioclient_mock.mock_calls}) == admin


@pytest.mark.parametrize(
    "failure", [{"status": 404}, {"exc": TimeoutError()}, {"json": ok({"new": "shape"})}]
)
async def test_unreadable(hass, entry, aioclient_mock, answers, failure) -> None:
    """The rest works without it."""
    mock_device(aioclient_mock, answers, failures={PATH: failure})
    await setup(hass, entry)
    assert _entity(hass).state == "unavailable"
    assert state_of(hass, "binary_sensor", "restart_needed") == "unavailable"
    assert state_of(hass, "binary_sensor", "power") == "on"


async def test_running_on_the_device(hass, entry, aioclient_mock, answers) -> None:
    answers[PATH]["apk"]["state"] = "installing"
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert _entity(hass).attributes["in_progress"] is True


async def test_release_notes(
    hass, entry, aioclient_mock, answers, hass_ws_client
) -> None:
    answers[PATH]["notice"]["updates"] = [RELEASE]
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "update/release_notes", "entity_id": _entity(hass).entity_id}
    )
    assert "`nanokvm-release`: 6.0.0-r0 → 6.0.1-r0" in (await client.receive_json())["result"]


async def test_install(hass, entry, aioclient_mock, answers) -> None:
    """The connection drops on the way, and a restart is needed at the end."""
    answers[PATH]["notice"]["updates"] = [RELEASE]
    done = {
        "apk": {"state": "installed", "reboot": True},
        "installed": {"version": "6.0.1"},
        "notice": answers[PATH]["notice"] | {"updates": []},
    }
    steps = [
        {"apk": {"state": "installing", "reboot": False}},
        aiohttp.ClientConnectionError(),
        TimeoutError(),
        done,
    ]
    mock_device(aioclient_mock, answers, failures=_live(answers, steps))
    _accept_install(aioclient_mock)
    await setup(hass, entry)
    assert state_of(hass, "binary_sensor", "restart_needed") == "off"

    task = hass.async_create_task(_install(hass))
    async with asyncio.timeout(5):
        while _entity(hass).attributes["in_progress"] is False:
            await asyncio.sleep(0)
    await task
    assert _installs(aioclient_mock) == 1
    assert not steps
    entity = _entity(hass)
    assert (entity.state, entity.attributes["installed_version"]) == ("off", "6.0.1")
    assert entity.attributes["in_progress"] is False
    assert state_of(hass, "binary_sensor", "restart_needed") == "on"
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.sw_version == "6.0.1"


async def test_failed_install(hass, entry, aioclient_mock, answers) -> None:
    answers[PATH]["notice"]["updates"] = [RELEASE]
    steps = [{"apk": {"state": "failed", "message": "no space", "reboot": False}}]
    mock_device(aioclient_mock, answers, failures=_live(answers, steps))
    _accept_install(aioclient_mock)
    await setup(hass, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _install(hass)
    assert err.value.translation_key == "update_failed"
    assert err.value.translation_placeholders == {"error": "no space"}
    assert _entity(hass).state == "on"


async def test_never_finishes(hass, entry, aioclient_mock, answers, monkeypatch) -> None:
    monkeypatch.setattr(update, "INSTALL_TIMEOUT_SECONDS", 0.1)
    answers[PATH]["notice"]["updates"] = [RELEASE]
    steps = [{"apk": {"state": "installing", "reboot": False}}]
    mock_device(aioclient_mock, answers, failures=_live(answers, steps))
    _accept_install(aioclient_mock)
    await setup(hass, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _install(hass)
    assert err.value.translation_key == "update_timeout"
    assert _entity(hass).attributes["in_progress"] is False


async def test_refused_install(hass, entry, aioclient_mock, answers) -> None:
    answers[PATH]["notice"]["updates"] = [RELEASE]
    mock_device(aioclient_mock, answers)
    aioclient_mock.post(
        INSTALL,
        json={"code": -1, "msg": "another update operation is in progress", "data": None},
    )
    await setup(hass, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _install(hass)
    assert err.value.translation_key == "request_failed"


@pytest.mark.parametrize(
    ("trial", "refused"),
    [
        ({"enabled": True}, True),
        ({"state": "waiting"}, True),
        ({"enabled": True, "unavailable": "space"}, False),  # installs directly
    ],
)
async def test_trial(hass, entry, aioclient_mock, answers, trial, refused) -> None:
    """An update on trial is undone if nobody confirms it."""
    answers[PATH]["notice"]["updates"] = [RELEASE]
    answers[PATH]["trial"].update(trial)
    mock_device(aioclient_mock, answers)
    aioclient_mock.post(INSTALL, json=ok())
    await setup(hass, entry)
    if refused:
        with pytest.raises(HomeAssistantError) as err:
            await _install(hass)
        assert err.value.translation_key == "update_on_trial"
    else:
        await _install(hass)
    assert _installs(aioclient_mock) == (0 if refused else 1)
