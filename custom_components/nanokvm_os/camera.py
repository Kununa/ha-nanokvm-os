"""Camera for NanoKVM OS: the computer's screen.

Live video is WebRTC. Home Assistant only passes the signaling on, and the video
goes from the NanoKVM straight to the browser.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import re

from aiohttp import ClientError, ClientWebSocketResponse, WSMsgType, web
from webrtc_models import RTCIceCandidateInit

from homeassistant.components.camera import (
    Camera,
    CameraEntityDescription,
    CameraEntityFeature,
    WebRTCAnswer,
    WebRTCCandidate,
    WebRTCError,
    WebRTCSendMessage,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_aiohttp_proxy_stream
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import STREAM_READ_SECONDS, NanoKVMError
from .const import LOGGER
from .coordinator import NanoKVMConfigEntry, NanoKVMCoordinator
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 0

# The device doesn't answer an offer that it can't use.
ANSWER_SECONDS = 15
# Home Assistant gives up on a picture after 10 seconds.
FULL_PICTURE_SECONDS = 5
DEFAULT_CODEC = "h264"

CAMERAS = (CameraEntityDescription(key="screen", translation_key="screen"),)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the camera."""
    async_add_entities(
        NanoKVMCamera(entry.runtime_data, description) for description in CAMERAS
    )


class SignalingError(Exception):
    """A reason to end a session, for the person watching."""


@dataclass(slots=True)
class Session:
    """One browser that watches."""

    task: asyncio.Task[None] | None = None
    ws: ClientWebSocketResponse | None = None
    # The browser's candidates from before the offer was passed on.
    pending: list[RTCIceCandidateInit] = field(default_factory=list)


async def _send(ws: ClientWebSocketResponse, event: str, data: dict) -> None:
    """Send a message. Its data is JSON in a string."""
    await ws.send_json({"event": event, "data": json.dumps(data)})


async def _send_candidate(
    ws: ClientWebSocketResponse, candidate: RTCIceCandidateInit
) -> None:
    index = candidate.sdp_m_line_index or 0
    mid = candidate.sdp_mid if candidate.sdp_mid is not None else str(index)
    await _send(
        ws,
        "video-candidate",
        {"candidate": candidate.candidate, "sdpMid": mid, "sdpMLineIndex": index},
    )


def _offers(offer_sdp: str, codec: str) -> bool:
    """Whether the browser can play the codec."""
    return bool(re.search(rf"^a=rtpmap:\d+ {codec}/", offer_sdp, re.I | re.M))


class NanoKVMCamera(NanoKVMEntity, Camera):
    """The picture on the computer's HDMI output."""

    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(
        self, coordinator: NanoKVMCoordinator, description: CameraEntityDescription
    ) -> None:
        NanoKVMEntity.__init__(self, coordinator, description)
        Camera.__init__(self)
        self._sessions: dict[str, Session] = {}

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return the device's small picture, or a full one if no size is asked for."""
        client = self.coordinator.client
        try:
            # Also tells whether there is a picture at all.
            preview = await client.async_get_preview()
        except NanoKVMError as err:
            LOGGER.debug("No picture: %s", err)
            return None
        if preview is None or width is not None or height is not None:
            return preview
        try:
            async with asyncio.timeout(FULL_PICTURE_SECONDS):
                return await client.async_get_picture()
        except (NanoKVMError, TimeoutError) as err:
            LOGGER.debug("No full picture, using the small one: %r", err)
            return preview

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse | None:
        """Pass the device's MJPEG stream on, or else still pictures."""
        try:
            async with self.coordinator.client.open_mjpeg() as response:
                return await async_aiohttp_proxy_stream(
                    self.hass,
                    request,
                    response.content,
                    response.headers.get("Content-Type"),
                    timeout=STREAM_READ_SECONDS,
                )
        except NanoKVMError as err:
            LOGGER.debug("No MJPEG stream, using still pictures: %s", err)
        return await super().handle_async_mjpeg_stream(request)

    async def async_handle_async_webrtc_offer(
        self, offer_sdp: str, session_id: str, send_message: WebRTCSendMessage
    ) -> None:
        """Start a session. It ends with its task."""
        session = self._sessions[session_id] = Session()
        session.task = self.coordinator.config_entry.async_create_background_task(
            self.hass,
            self._async_run_session(session_id, session, offer_sdp, send_message),
            f"nanokvm_os webrtc {session_id}",
        )
        self._update_streaming()

    async def async_on_webrtc_candidate(
        self, session_id: str, candidate: RTCIceCandidateInit
    ) -> None:
        """Pass a candidate of the browser on."""
        if (session := self._sessions.get(session_id)) is None or not candidate.candidate:
            return
        if session.ws is None:
            session.pending.append(candidate)
            return
        try:
            await _send_candidate(session.ws, candidate)
        except (ClientError, ConnectionError) as err:
            # The session's task reports the lost connection.
            LOGGER.debug("Can't pass a candidate on: %s", err)

    @callback
    def close_webrtc_session(self, session_id: str) -> None:
        """End a session."""
        if (session := self._sessions.get(session_id)) and session.task:
            session.task.cancel()

    async def async_will_remove_from_hass(self) -> None:
        """End all sessions."""
        tasks = [session.task for session in self._sessions.values() if session.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await super().async_will_remove_from_hass()

    @callback
    def _update_streaming(self) -> None:
        self._attr_is_streaming = bool(self._sessions)
        self.async_write_ha_state()

    async def _async_run_session(
        self,
        session_id: str,
        session: Session,
        offer_sdp: str,
        send_message: WebRTCSendMessage,
    ) -> None:
        try:
            await self._async_signal(session, offer_sdp, send_message)
        except (SignalingError, NanoKVMError, ClientError, ConnectionError) as err:
            LOGGER.debug("WebRTC session ended: %s", err)
            send_message(WebRTCError("nanokvm_os_webrtc_failed", str(err)))
        finally:
            self._sessions.pop(session_id, None)
            self._update_streaming()

    async def _async_signal(
        self, session: Session, offer_sdp: str, send_message: WebRTCSendMessage
    ) -> None:
        """Pass messages between the browser and the device until one of them ends."""
        client = self.coordinator.client
        if (await client.async_get_hdmi()).get("enabled") is False:
            raise SignalingError("HDMI capture is turned off on the NanoKVM.")
        # Everyone who watches shares one codec: the device refuses another one.
        codec = await client.async_get_codec() or DEFAULT_CODEC
        if not _offers(offer_sdp, codec):
            raise SignalingError(
                f"This browser can't play {codec.upper()} over WebRTC."
                " Choose another codec for the NanoKVM."
            )
        async with client.open_signaling(codec) as ws:
            await _send(ws, "video-offer", {"type": "offer", "sdp": offer_sdp})
            session.ws = ws
            for candidate in session.pending:
                await _send_candidate(ws, candidate)
            try:
                async with asyncio.timeout(ANSWER_SECONDS) as answer_timeout:
                    async for message in ws:
                        if message.type is WSMsgType.TEXT and self._handle(
                            message.data, send_message
                        ):
                            answer_timeout.reschedule(None)
            except TimeoutError as err:
                raise SignalingError("The NanoKVM doesn't answer.") from err
        raise SignalingError("The NanoKVM ended the video.")

    @staticmethod
    def _handle(text: str, send_message: WebRTCSendMessage) -> bool:
        """Handle a message of the device. Returns whether it was the answer."""
        try:
            message = json.loads(text)
            event, data = message["event"], message["data"]
            if event == "video-answer":
                send_message(WebRTCAnswer(json.loads(data)["sdp"]))
                return True
            if event == "video-candidate":
                candidate = json.loads(data)
                send_message(
                    WebRTCCandidate(
                        RTCIceCandidateInit(
                            candidate["candidate"],
                            sdp_mid=candidate.get("sdpMid"),
                            sdp_m_line_index=candidate.get("sdpMLineIndex"),
                        )
                    )
                )
        except (KeyError, TypeError, ValueError) as err:
            raise SignalingError("The NanoKVM sent an unknown message.") from err
        if event == "video-error":
            if data == "encoder-reconfigured":
                raise SignalingError("The video settings were changed. Open it again.")
            raise SignalingError(f"The NanoKVM can't send video: {data}")
        return False
