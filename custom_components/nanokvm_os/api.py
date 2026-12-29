"""Client for the NanoKVM OS HTTP API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import aiohttp
from yarl import URL

from .const import PRESS_MS, ROLE_ADMIN, ROLE_VIEWER

TIMEOUT_SECONDS = 10
# Writing the monitor's settings into the HDMI receiver takes a while.
VIDEO_EXTRA_SECONDS = 20
# The meaning of a code depends on the request.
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

    async def _request(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        extra_seconds: float = 0,
    ) -> dict[str, Any]:
        try:
            async with self._session.request(
                method,
                self._base.with_path(path),
                headers=self._headers,
                json=json,
                # A redirect (HTTP to HTTPS) means the configured URL is wrong.
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS + extra_seconds),
            ) as response:
                if response.status == 401:
                    raise NanoKVMAuthError("The API token was rejected")
                if response.status == 403:
                    raise NanoKVMForbiddenError(f"The token may not use {path}")
                if response.status == 404:
                    raise NanoKVMNotFoundError(f"The device doesn't have {path}")
                if response.status != 200:
                    raise NanoKVMError(f"HTTP {response.status} from {path}")
                body = await response.json(content_type=None)
        except aiohttp.ClientConnectorCertificateError as err:
            raise NanoKVMSSLError("The TLS certificate isn't trusted") from err
        except (aiohttp.ServerDisconnectedError, aiohttp.ClientPayloadError) as err:
            raise NanoKVMDisconnectedError("The device closed the connection") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise NanoKVMError(f"Can't reach the device: {type(err).__name__}") from err
        except ValueError as err:
            raise NanoKVMError(f"{path} didn't answer with JSON") from err

        # Most errors come with HTTP 200 and a non-zero code.
        if not isinstance(body, dict) or not isinstance(body.get("code"), int):
            raise NanoKVMError(f"Unexpected answer from {path}")
        if body["code"] != 0:
            raise NanoKVMApiError(body["code"], str(body.get("msg") or "error"))
        data = body.get("data")
        return data if isinstance(data, dict) else {}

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
            hdmi=await self._optional("/api/vm/hdmi"),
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
        )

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
