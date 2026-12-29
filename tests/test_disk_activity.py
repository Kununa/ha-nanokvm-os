"""Tests for the disk activity sensor, against a server that sends LED events."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta

from aiohttp import web
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.util import dt as dt_util

from custom_components.nanokvm_os import binary_sensor
from custom_components.nanokvm_os.const import DOMAIN

from .conftest import DEVICE_KEY, TOKEN, entity_id_for, ok, setup, state_of

ON = 'data: {"pwr":true,"hdd":true}\n\n'
OFF = 'data: {"pwr":true,"hdd":false}\n\n'


class Device:
    """The LED events of NanoKVM OS, as in its source."""

    def __init__(self, answers) -> None:
        self.answers = answers
        self.role = "user"
        self.leds_used = True
        self.connections = 0
        self.stream = None
        self.closed = asyncio.Event()

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/api/vm/gpio/events", self.events)
        app.router.add_get("/{path:.*}", self.get_other)
        return app

    async def get_other(self, request):
        if request.path == "/api/auth/account":
            return web.json_response(ok({"role": self.role}))
        return web.json_response(ok(self.answers[request.path]))

    async def events(self, request):
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        self.connections += 1
        if not self.leds_used:
            return web.Response(status=204)
        self.closed.clear()
        stream = web.StreamResponse()
        stream.content_type = "text/event-stream"
        await stream.prepare(request)
        await stream.write(OFF.encode())
        self.stream = stream
        try:
            await self.closed.wait()
        finally:
            self.stream = None
            self.closed.set()
        return stream

    async def send(self, text: str) -> None:
        await self.stream.write(text.encode())


@pytest.fixture
async def device(hass, answers, socket_enabled, aiohttp_server) -> AsyncIterator[Device]:
    """Return a running device, not yet set up in Home Assistant."""
    device = Device(answers)
    server = await aiohttp_server(device.app())
    device.entry = MockConfigEntry(
        domain=DOMAIN,
        title="nanokvm",
        unique_id=DEVICE_KEY,
        data={
            CONF_URL: f"http://127.0.0.1:{server.port}",
            CONF_API_TOKEN: TOKEN,
            CONF_VERIFY_SSL: False,
        },
    )
    device.entry.add_to_hass(hass)
    yield device
    # The server waits for open connections when it stops.
    if device.entry.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(device.entry.entry_id)


async def _until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


async def _until_state(hass, state: str) -> None:
    await _until(lambda: state_of(hass, "binary_sensor", "disk_activity") == state)


async def test_activity_is_held(hass, device) -> None:
    await setup(hass, device.entry)
    await _until_state(hass, "off")

    # A keepalive and a flicker that arrive together.
    await device.send(": keepalive\n\n" + ON + OFF)
    await _until_state(hass, "on")

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=20))
    await asyncio.sleep(0.05)
    assert state_of(hass, "binary_sensor", "disk_activity") == "on"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await _until_state(hass, "off")


async def test_new_activity_extends_the_hold(hass, device) -> None:
    await setup(hass, device.entry)
    await _until_state(hass, "off")
    await device.send(ON + OFF + ON)
    await _until_state(hass, "on")
    await asyncio.sleep(0.05)
    # Longer than the hold, shorter than the silence that ends a connection.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=40))
    await asyncio.sleep(0.05)
    assert state_of(hass, "binary_sensor", "disk_activity") == "on"


@pytest.mark.parametrize("text", ["data: null\n\n", "data: no json\n\n"])
async def test_unreadable(hass, device, text) -> None:
    await setup(hass, device.entry)
    await _until_state(hass, "off")
    await device.send(ON + text)
    await _until_state(hass, "unknown")


async def test_connects_again(hass, device, monkeypatch) -> None:
    monkeypatch.setattr(binary_sensor, "DISK_RETRY_SECONDS", 0.1)
    await setup(hass, device.entry)
    await _until_state(hass, "off")
    device.closed.set()
    await _until_state(hass, "unknown")
    await _until_state(hass, "off")
    assert device.connections == 2


async def test_leds_not_used(hass, device) -> None:
    device.leds_used = False
    await setup(hass, device.entry)
    await _until(lambda: device.connections == 1)
    assert state_of(hass, "binary_sensor", "disk_activity") == "unknown"


async def test_unload_closes_the_connection(hass, device) -> None:
    await setup(hass, device.entry)
    await _until_state(hass, "off")
    await device.send(ON + OFF)
    await _until_state(hass, "on")
    assert await hass.config_entries.async_unload(device.entry.entry_id)
    await asyncio.wait_for(device.closed.wait(), 5)


async def test_viewers_have_no_disk_activity(hass, device) -> None:
    device.role = "viewer"
    await setup(hass, device.entry)
    assert entity_id_for(hass, "binary_sensor", "disk_activity") is None
    assert device.connections == 0
