"""Client for the NanoKVM OS HTTP API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
import json as jsonlib
from typing import Any

import aiohttp
from yarl import URL

from .const import PRESS_MS, ROLE_ADMIN, ROLE_VIEWER

TIMEOUT_SECONDS = 10
# Writing the monitor's settings into the HDMI receiver takes a while.
VIDEO_EXTRA_SECONDS = 20
# How long a stream may be silent.
STREAM_READ_SECONDS = 60
MJPEG_PATH = "/api/stream/mjpeg"
JIGGLER_PATH = "/api/vm/mouse-jiggler"
# The longest that typing a text takes.
TYPE_SECONDS = 25
TYPE_SLOWLY_SECONDS = 50
# The meaning of a code depends on the request.
CODE_LEDS_OFF = -1
CODE_INPUT_BUSY = -4
CODE_POWER_CYCLE = -5


class NanoKVMError(Exception):
    """The device can't be reached or gave an unusable answer."""


class NanoKVMSSLError(NanoKVMError):
    """The device's TLS certificate isn't trusted."""


class NanoKVMDisconnectedError(NanoKVMError):
    """The device closed the connection before it answered."""


class NanoKVMAuthError(NanoKVMError):
    """The API token is missing, wrong, expired or revoked."""


class NanoKVMForbiddenError(NanoKVMError):
    """The token's role is too low for this request."""


class NanoKVMNotFoundError(NanoKVMError):
    """The device's version doesn't have this request."""


class NanoKVMApiError(NanoKVMError):
    """The device answered with a non-zero code."""

    def __init__(self, code: int, msg: str) -> None:
        super().__init__(f"{msg} (code {code})")
        self.code = code


@dataclass(slots=True)
class NanoKVMData:
    """One poll of the device. A part it didn't answer is an empty dict."""

    info: dict[str, Any]
    dashboard: dict[str, Any]
    hdmi: dict[str, Any]
    leds: dict[str, Any]
    gpio: dict[str, Any]
    screen: dict[str, Any]
    video: dict[str, Any]
    jiggler: dict[str, Any]


def _check_status(status: int, path: str) -> None:
    if status == 401:
        raise NanoKVMAuthError("The API token was rejected")
    if status == 403:
        raise NanoKVMForbiddenError(f"The token may not use {path}")
    if status == 404:
        raise NanoKVMNotFoundError(f"The device doesn't have {path}")
    if status != 200:
        raise NanoKVMError(f"HTTP {status} from {path}")


async def _read_data(response: aiohttp.ClientResponse, path: str) -> dict[str, Any]:
    """Return the data of an answer. Most errors come with HTTP 200 and a code."""
    try:
        body = await response.json(content_type=None)
    except ValueError as err:
        raise NanoKVMError(f"{path} didn't answer with JSON") from err
    if not isinstance(body, dict) or not isinstance(body.get("code"), int):
        raise NanoKVMError(f"Unexpected answer from {path}")
    if body["code"] != 0:
        raise NanoKVMApiError(body["code"], str(body.get("msg") or "error"))
    data = body.get("data")
    return data if isinstance(data, dict) else {}


def normalize_url(value: str) -> str:
    """Turn what the user typed into the device's base URL. Raises ValueError."""
    value = value.strip()
    if "://" not in value:
        value = f"https://{value}"
    url = URL(value)
    if url.scheme not in ("http", "https") or not url.host:
        raise ValueError("not an http(s) URL")
    return str(url.origin())


class NanoKVMClient:
    """Talks to one device with an API token."""

    def __init__(self, session: aiohttp.ClientSession, url: str, token: str) -> None:
        self._session = session
        self._base = URL(url)
        self._headers = {"Authorization": f"Bearer {token}"}

    @asynccontextmanager
    async def _open(
        self,
        method: str,
        path: str,
        timeout: aiohttp.ClientTimeout,
        json: dict[str, Any] | None = None,
        accept: str | None = None,
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        """Send a request, and turn what goes wrong into the errors above."""
        try:
            async with self._session.request(
                method,
                self._base.with_path(path),
                headers=self._headers | ({"Accept": accept} if accept else {}),
                json=json,
                # A redirect (HTTP to HTTPS) means the configured URL is wrong.
                allow_redirects=False,
                timeout=timeout,
            ) as response:
                _check_status(response.status, path)
                yield response
        except aiohttp.ClientConnectorCertificateError as err:
            raise NanoKVMSSLError("The TLS certificate isn't trusted") from err
        except (aiohttp.ServerDisconnectedError, aiohttp.ClientPayloadError) as err:
            raise NanoKVMDisconnectedError("The device closed the connection") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise NanoKVMError(f"Can't reach the device: {type(err).__name__}") from err

    async def _request(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        extra_seconds: float = 0,
    ) -> dict[str, Any]:
        timeout = aiohttp.ClientTimeout(total=TIMEOUT_SECONDS + extra_seconds)
        async with self._open(method, path, timeout, json) as response:
            return await _read_data(response, path)

    async def _optional(self, path: str) -> dict[str, Any]:
        """Read a part that a role, a board, a setting or a version can lack."""
        try:
            return await self._request("GET", path)
        except (NanoKVMApiError, NanoKVMForbiddenError, NanoKVMNotFoundError):
            return {}

    async def async_get_info(self) -> dict[str, Any]:
        """Return the addresses, version, model and key of the device."""
        return await self._request("GET", "/api/vm/info")

    async def async_get_role(self) -> str:
        """Return the role of the API token."""
        account = await self._request("GET", "/api/auth/account")
        return str(account.get("role") or ROLE_VIEWER)

    async def async_get_data(self, role: str) -> NanoKVMData:
        """Poll the device, one request at a time: it's a small board."""
        return NanoKVMData(
            info=await self.async_get_info(),
            dashboard=await self._optional("/api/vm/dashboard"),
            hdmi=await self.async_get_hdmi(),
            leds=await self._optional("/api/hid/leds"),
            # Closed to viewers. An error when "Host LEDs" is off on the device.
            gpio=await self._optional("/api/vm/gpio") if role != ROLE_VIEWER else {},
            screen=await self._optional("/api/vm/screen"),
            # The options of the settings, which only administrators can change.
            video=(
                await self._optional("/api/vm/video/capabilities")
                if role == ROLE_ADMIN
                else {}
            ),
            # Only administrators can read it.
            jiggler=await self._optional(JIGGLER_PATH) if role == ROLE_ADMIN else {},
        )

    async def async_get_gpio(self) -> dict[str, Any]:
        """Return the computer's LEDs. An error when they aren't used."""
        return await self._request("GET", "/api/vm/gpio")

    async def async_press(self, button: str, duration_ms: int = PRESS_MS) -> None:
        """Press the computer's power or reset button."""
        # The device answers when the button is released.
        await self._request(
            "POST",
            "/api/vm/gpio",
            {"type": button, "duration": duration_ms},
            extra_seconds=duration_ms / 1000,
        )

    async def async_set_hdmi(self, enabled: bool) -> None:
        """Turn HDMI capture on or off."""
        await self._request("POST", f"/api/vm/hdmi/{'enable' if enabled else 'disable'}")

    async def async_set_hdmi_idle_timeout(self, minutes: int) -> None:
        """Set how long capture runs on without viewers. 0 is forever."""
        await self._request("POST", "/api/vm/hdmi/timeout", {"minutes": minutes})

    async def async_set_video(self, settings: dict[str, Any]) -> None:
        """Change video settings. The device checks all before it applies any."""
        await self._request(
            "POST", "/api/vm/video", settings, extra_seconds=VIDEO_EXTRA_SECONDS
        )

    async def async_set_codec(self, codec: str) -> None:
        """Select the codec of the Direct and WebRTC streams."""
        await self._request("POST", "/api/stream/state", {"codec": codec})

    async def async_set_jiggler(self, enabled: bool) -> None:
        """Turn the mouse jiggler on or off."""
        # Turning it off twice is an error, and turning it on twice sets the mode.
        if (await self._request("GET", JIGGLER_PATH)).get("enabled") is enabled:
            return
        await self._request(
            "POST", f"{JIGGLER_PATH}/", {"enabled": enabled, "mode": "relative"}
        )

    async def async_type_text(self, text: str, layout: str, slow: bool) -> None:
        """Type a text on the computer's keyboard."""
        # The device answers when it has typed everything.
        await self._request(
            "POST",
            "/api/hid/paste",
            {"content": text, "langue": layout, "speed": "slow" if slow else "normal"},
            extra_seconds=TYPE_SLOWLY_SECONDS if slow else TYPE_SECONDS,
        )

    async def async_led_events(self) -> AsyncIterator[dict[str, bool] | None]:
        """Yield the computer's LEDs now and at every change.

        None means that they can't be read. Ends with an error if they aren't used.
        """
        timeout = aiohttp.ClientTimeout(
            total=None, sock_connect=TIMEOUT_SECONDS, sock_read=STREAM_READ_SECONDS
        )
        path = "/api/vm/gpio/events"
        async with self._open("GET", path, timeout) as response:
            async for line in response.content:
                if not line.startswith(b"data:"):
                    continue
                try:
                    leds = jsonlib.loads(line.removeprefix(b"data:"))
                except ValueError as err:
                    raise NanoKVMError(f"{path} didn't send JSON") from err
                yield leds if isinstance(leds, dict) else None

    async def async_reset_hdmi(self) -> None:
        """Restart HDMI capture."""
        await self._request("POST", "/api/vm/hdmi/reset")

    async def async_reset_hid(self) -> None:
        """Reconnect the emulated USB devices."""
        await self._request("POST", "/api/hid/reset")

    async def async_reboot(self) -> None:
        """Restart the NanoKVM itself, not the computer."""
        try:
            await self._request("POST", "/api/vm/system/reboot")
        except NanoKVMDisconnectedError:
            pass  # it went down before it could answer

    async def async_get_updates(self) -> dict[str, Any]:
        """Return the installed version and what the last check for updates found."""
        status = await self._request("GET", "/api/os/update")
        if not isinstance(status.get("apk"), dict):
            raise NanoKVMError("Unexpected answer from /api/os/update")
        return status

    async def async_install_updates(self) -> None:
        """Start to install all updates. The device goes on by itself."""
        await self._request("POST", "/api/os/update/apk/install")

    async def async_get_hdmi(self) -> dict[str, Any]:
        """Return the state of HDMI capture."""
        return await self._optional("/api/vm/hdmi")

    async def async_get_codec(self) -> str | None:
        """Return the codec that everyone who watches shares, if one is set."""
        return (await self._optional("/api/stream/state")).get("codec") or None

    async def async_get_preview(self) -> bytes | None:
        """Return a small JPEG of the screen, None if there is no picture."""
        path = "/api/vm/screen/preview"
        timeout = aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)
        async with self._open("GET", path, timeout, accept="image/jpeg") as response:
            if response.headers.get("Content-Type", "").startswith("image/jpeg"):
                return await response.read()
            await _read_data(response, path)  # JSON that says why there is none
            return None

    async def async_get_picture(self) -> bytes:
        """Return a full-size JPEG of the screen: the first one of the stream."""
        async with self.open_mjpeg() as response:
            try:
                part = await aiohttp.MultipartReader.from_response(response).next()
                picture = await part.read() if part else b""
            except (AssertionError, AttributeError, ValueError) as err:
                raise NanoKVMError("The stream isn't MJPEG") from err
        if not picture:
            raise NanoKVMError("The stream has no picture")
        return bytes(picture)

    @asynccontextmanager
    async def open_mjpeg(self) -> AsyncIterator[aiohttp.ClientResponse]:
        """Open the endless MJPEG stream of the screen."""
        timeout = aiohttp.ClientTimeout(
            total=None, sock_connect=TIMEOUT_SECONDS, sock_read=STREAM_READ_SECONDS
        )
        async with self._open("GET", MJPEG_PATH, timeout) as response:
            yield response

    @asynccontextmanager
    async def open_signaling(
        self, codec: str
    ) -> AsyncIterator[aiohttp.ClientWebSocketResponse]:
        """Open the WebSocket that sets up a WebRTC session."""
        path = "/api/stream/video"
        try:
            async with (
                asyncio.timeout(TIMEOUT_SECONDS) as connect_timeout,
                self._session.ws_connect(
                    self._base.with_path(path).with_query(codec=codec),
                    headers=self._headers,
                    # The device pings, so silence means that it's gone.
                    timeout=aiohttp.ClientWSTimeout(
                        ws_receive=STREAM_READ_SECONDS, ws_close=5
                    ),
                ) as ws,
            ):
                connect_timeout.reschedule(None)
                yield ws
        except aiohttp.WSServerHandshakeError as err:
            _check_status(err.status, path)
            raise NanoKVMError(f"No WebSocket at {path}") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise NanoKVMError(f"Can't reach the device: {type(err).__name__}") from err
