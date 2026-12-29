"""Tests for the camera, against a small HTTP server that acts as the device."""

import asyncio
import json

from aiohttp import WSMsgType, web
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.camera import async_get_image
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

from custom_components.nanokvm_os import api, camera
from custom_components.nanokvm_os.const import DOMAIN

from .conftest import DEVICE_KEY, TOKEN, entity_id_for, ok, setup, state_of

SMALL = b"\xff\xd8small\xff\xd9"
FULL = b"\xff\xd8full\r\n\xff\xd9"
OFFER = "v=0\r\na=rtpmap:96 H264/90000\r\n"
CANDIDATE = {"candidate": "candidate:1 1 UDP 1 192.0.2.1 5000 typ host", "sdpMid": "0"}


class Device:
    """The parts of NanoKVM OS that the camera uses, as in its source."""

    def __init__(self, answers) -> None:
        self.answers = answers
        self.preview = "ok"
        self.mjpeg_status = 200
        self.codec = "h264"
        self.answer = True
        self.events = [
            ("video-answer", json.dumps({"type": "answer", "sdp": "answer sdp"})),
            ("video-candidate", json.dumps(CANDIDATE | {"usernameFragment": None})),
        ]
        self.received: list[tuple] = []
        self.requested_codec = None
        self.mjpeg_requests = 0
        self.ws = None
        self.closed = asyncio.Event()

    @web.middleware
    async def auth(self, request, handler):
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return web.json_response("unauthorized", status=401)
        return await handler(request)

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self.auth])
        app.router.add_get("/api/vm/screen/preview", self.get_preview)
        app.router.add_get("/api/stream/mjpeg", self.get_mjpeg)
        app.router.add_get("/api/stream/video", self.signaling)
        app.router.add_get("/{path:.*}", self.get_other)
        return app

    async def get_other(self, request):
        if request.path == "/api/auth/account":
            return web.json_response(ok({"role": "viewer"}))
        if request.path == "/api/stream/state":
            return web.json_response(ok({"codec": self.codec}))
        return web.json_response(ok(self.answers[request.path]))

    async def get_preview(self, request):
        assert request.headers["Accept"] == "image/jpeg"
        if self.preview != "ok":
            return web.json_response(ok({"state": self.preview}))
        return web.Response(body=SMALL, content_type="image/jpeg")

    async def get_mjpeg(self, request):
        self.mjpeg_requests += 1
        if self.mjpeg_status != 200:
            return web.json_response({"code": -3, "msg": "4K"}, status=self.mjpeg_status)
        response = web.StreamResponse()
        response.content_type = "multipart/x-mixed-replace; boundary=frame"
        await response.prepare(request)
        header = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
        await response.write(header)
        try:
            while True:
                await response.write(FULL + b"\r\n" + header)
                await asyncio.sleep(0.02)
        except ConnectionError:
            return response

    async def signaling(self, request):
        assert "Origin" not in request.headers
        self.requested_codec = request.query["codec"]
        self.ws = web.WebSocketResponse()
        await self.ws.prepare(request)
        await self.ws.send_json({"event": "ice-servers", "data": "[]"})
        async for message in self.ws:
            assert message.type is WSMsgType.TEXT
            message = json.loads(message.data)
            self.received.append((message["event"], json.loads(message["data"])))
            if message["event"] == "video-offer" and self.answer:
                for event, data in self.events:
                    await self.ws.send_json({"event": event, "data": data})
        self.closed.set()
        return self.ws


@pytest.fixture
async def device(hass, answers, socket_enabled, aiohttp_server) -> Device:
    """Return a running device that is set up in Home Assistant."""
    assert await async_setup_component(hass, "http", {})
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
    await setup(hass, device.entry)
    return device


async def _until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


async def _offer(hass, hass_ws_client, sdp: str = OFFER):
    """Offer a session as the frontend does. Returns the client and session ID."""
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "camera/webrtc/offer",
            "entity_id": entity_id_for(hass, "camera", "screen"),
            "offer": sdp,
        }
    )
    response = await client.receive_json()
    assert response["success"]
    event = (await client.receive_json())["event"]
    assert event["type"] == "session"
    return client, event["session_id"], response["id"]


async def _event(client) -> dict:
    async with asyncio.timeout(5):
        return (await client.receive_json())["event"]


async def test_pictures(hass, device) -> None:
    """Dashboards get the small picture, snapshots the full one."""
    entity_id = entity_id_for(hass, "camera", "screen")
    entity = hass.data["camera"].get_entity(entity_id)
    assert await entity.async_camera_image(width=320, height=180) == SMALL
    assert device.mjpeg_requests == 0
    assert (await async_get_image(hass, entity_id)).content == FULL


async def test_4k_snapshot_is_small(hass, device) -> None:
    device.mjpeg_status = 409
    image = await async_get_image(hass, entity_id_for(hass, "camera", "screen"))
    assert image.content == SMALL


@pytest.mark.parametrize("state", ["disabled", "no-signal", "unavailable"])
async def test_no_picture(hass, device, state) -> None:
    device.preview = state
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, entity_id_for(hass, "camera", "screen"))
    assert device.mjpeg_requests == 0


async def test_mjpeg(hass, device, hass_client) -> None:
    client = await hass_client()
    entity_id = entity_id_for(hass, "camera", "screen")
    response = await client.get(f"/api/camera_proxy_stream/{entity_id}")
    assert response.headers["Content-Type"] == "multipart/x-mixed-replace; boundary=frame"
    assert FULL in await response.content.readuntil(b"\xff\xd9")
    response.close()


async def test_webrtc(hass, device, hass_ws_client) -> None:
    client, session_id, subscription = await _offer(hass, hass_ws_client)
    assert await _event(client) == {"type": "answer", "answer": "answer sdp"}
    event = await _event(client)
    assert event["type"] == "candidate"
    assert event["candidate"]["candidate"] == CANDIDATE["candidate"]
    assert event["candidate"]["sdpMid"] == "0"
    assert device.requested_codec == "h264"
    assert state_of(hass, "camera", "screen") == "streaming"

    await client.send_json_auto_id(
        {
            "type": "camera/webrtc/candidate",
            "entity_id": entity_id_for(hass, "camera", "screen"),
            "session_id": session_id,
            "candidate": CANDIDATE,
        }
    )
    assert (await client.receive_json())["success"]
    await _until(lambda: len(device.received) == 2)
    assert device.received == [
        ("video-offer", {"type": "offer", "sdp": OFFER}),
        ("video-candidate", CANDIDATE | {"sdpMLineIndex": 0}),
    ]

    # Closing the card ends the session on the device too.
    await client.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": subscription}
    )
    await asyncio.wait_for(device.closed.wait(), 5)
    await _until(lambda: state_of(hass, "camera", "screen") == "idle")


async def test_unload_ends_sessions(hass, device, hass_ws_client) -> None:
    client, _, _ = await _offer(hass, hass_ws_client)
    await _event(client)
    assert await hass.config_entries.async_unload(device.entry.entry_id)
    await asyncio.wait_for(device.closed.wait(), 5)


async def test_lost_connection(hass, device, hass_ws_client) -> None:
    client, _, _ = await _offer(hass, hass_ws_client)
    await _event(client)
    await _event(client)
    await device.ws.close()
    event = await _event(client)
    assert (event["type"], event["message"]) == ("error", "The NanoKVM ended the video.")
    await _until(lambda: state_of(hass, "camera", "screen") == "idle")


async def test_silent_device(hass, device, hass_ws_client, monkeypatch) -> None:
    """A device that vanished doesn't keep the session open."""
    monkeypatch.setattr(api, "STREAM_READ_SECONDS", 0.3)
    client, _, _ = await _offer(hass, hass_ws_client)
    await _event(client)
    await _event(client)
    assert (await _event(client))["type"] == "error"
    await _until(lambda: state_of(hass, "camera", "screen") == "idle")


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"codec": "h265"}, "can't play H265"),
        ({"answer": False}, "doesn't answer"),
        ({"events": [("video-error", "encoder is in use")]}, "encoder is in use"),
        ({"events": [("video-error", "encoder-reconfigured")]}, "settings were changed"),
        ({"events": [("video-answer", "no json")]}, "unknown message"),
    ],
)
async def test_webrtc_errors(
    hass, device, hass_ws_client, monkeypatch, change, text
) -> None:
    monkeypatch.setattr(camera, "ANSWER_SECONDS", 0.2)
    for key, value in change.items():
        setattr(device, key, value)
    client, _, _ = await _offer(hass, hass_ws_client)
    event = await _event(client)
    assert event["type"] == "error"
    assert text in event["message"]
    await _until(lambda: state_of(hass, "camera", "screen") == "idle")


async def test_h265(hass, device, hass_ws_client) -> None:
    device.codec = "h265"
    client, _, _ = await _offer(hass, hass_ws_client, OFFER + "a=rtpmap:98 H265/90000\r\n")
    assert (await _event(client))["type"] == "answer"
    assert device.requested_codec == "h265"


async def test_webrtc_while_hdmi_is_off(hass, device, hass_ws_client) -> None:
    device.answers["/api/vm/hdmi"]["enabled"] = False
    client, _, _ = await _offer(hass, hass_ws_client)
    assert "turned off" in (await _event(client))["message"]
    assert device.requested_codec is None
