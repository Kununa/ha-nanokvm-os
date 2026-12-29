"""Tests for setup, unloading and failures."""

from datetime import timedelta

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.nanokvm_os.const import DOMAIN, SCAN_INTERVAL

from .conftest import DEVICE_KEY, TOKEN, URL, mock_device, setup, state_of


async def test_setup_and_unload(hass, entry, aioclient_mock, answers) -> None:
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (device.name, device.model, device.sw_version, device.configuration_url) == (
        "nanokvm",
        "NanoKVM PCIe",
        "6.0.0",
        URL,
    )
    for _, _, _, headers in aioclient_mock.mock_calls:
        assert headers["Authorization"] == f"Bearer {TOKEN}"

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(
    "failure",
    [
        {"exc": aiohttp.ClientConnectionError()},
        {"exc": TimeoutError()},
        {"status": 307},
        {"status": 500},
        {"text": "<html>"},
        {"json": ["not an envelope"]},
        {"json": {"code": -1, "msg": "failed", "data": None}},
    ],
)
async def test_retries_when_info_fails(
    hass, entry, aioclient_mock, answers, failure
) -> None:
    mock_device(aioclient_mock, answers, failures={"/api/vm/info": failure})
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_rejected_token_starts_reauth(hass, entry, aioclient_mock, answers) -> None:
    mock_device(
        aioclient_mock,
        answers,
        failures={"/api/auth/account": {"status": 401, "json": "unauthorized"}},
    )
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == "reauth"


async def test_goes_unavailable_and_recovers(
    hass, entry, aioclient_mock, answers, freezer: FrozenDateTimeFactory
) -> None:
    # Disabled, the disk activity sensor doesn't listen. That would never be done.
    er.async_get(hass).async_get_or_create(
        "binary_sensor",
        DOMAIN,
        f"{DEVICE_KEY}_disk_activity",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    mock_device(aioclient_mock, answers)
    await setup(hass, entry)
    boot = state_of(hass, "sensor", "last_boot")

    async def next_poll() -> None:
        freezer.tick(SCAN_INTERVAL + timedelta(seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    mock_device(aioclient_mock, answers, failures={"/api/vm/info": {"exc": TimeoutError()}})
    await next_poll()
    assert state_of(hass, "binary_sensor", "power") == "unavailable"

    # 62 s later, minus 5 s of delay: still the same boot
    answers["/api/vm/dashboard"]["system"]["uptime"] += 57
    mock_device(aioclient_mock, answers)
    await next_poll()
    assert state_of(hass, "binary_sensor", "power") == "on"
    assert state_of(hass, "sensor", "last_boot") == boot

    answers["/api/vm/dashboard"]["system"]["uptime"] = 5
    mock_device(aioclient_mock, answers)
    await next_poll()
    assert state_of(hass, "sensor", "last_boot") != boot
