"""Selects for NanoKVM OS: the video settings.

The options are the ones the device says it supports, as on its own settings page.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NanoKVMClient, NanoKVMData
from .const import ROLE_ADMIN
from .coordinator import NanoKVMConfigEntry
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 1

AUTO = "auto"
SAME_AS_INPUT = "input"
MJPEG = "mjpeg"
# The choices of the device's own page. It accepts other bit rates too.
BITRATES = (20000, 15000, 12000, 10000, 8000, 5000, 3000, 2000, 1000)
FRAME_RATES = (120, 100, 90, 75, 60, 50, 40, 30)
STREAM_TYPES = {MJPEG: 0, "h264": 1, "h265": 2}


@dataclass(frozen=True, kw_only=True)
class NanoKVMSelectDescription(SelectEntityDescription):
    """Describes a select."""

    # Option -> the device's value.
    options_fn: Callable[[NanoKVMData], dict[str, Any]]
    current_fn: Callable[[NanoKVMData], str | None]
    select_fn: Callable[[NanoKVMClient, NanoKVMData, Any], Awaitable[None]]
    supported_fn: Callable[[NanoKVMData], bool] = lambda data: True


def _monitor(data: NanoKVMData) -> dict[str, Any]:
    return data.video.get("monitor") or {}


def _modes(data: NanoKVMData) -> list[dict[str, Any]]:
    return _monitor(data).get("modes") or []


def _portrait(data: NanoKVMData) -> dict[str, Any]:
    return _monitor(data).get("portrait") or {}


def _mode_label(mode: dict[str, Any]) -> str:
    return f"{mode['width']}x{mode['height']}" if mode["id"] else AUTO


def _monitor_options(data: NanoKVMData) -> dict[str, int]:
    return {_mode_label(mode): mode["id"] for mode in _modes(data) if mode["available"]}


def _monitor_current(data: NanoKVMData) -> str | None:
    """Return the landscape mode, or unknown while a portrait one is used."""
    if _portrait(data).get("enabled"):
        return None
    selected = _monitor(data).get("selected")
    return next((_mode_label(m) for m in _modes(data) if m["id"] == selected), None)


async def _select_monitor(client: NanoKVMClient, data: NanoKVMData, value: int) -> None:
    settings: dict[str, Any] = {"monitor": value}
    if _portrait(data).get("enabled"):
        settings["portrait"] = False
    await client.async_set_video(settings)


def _limit_label(height: int) -> str:
    return f"{height}p" if height else SAME_AS_INPUT


def _limit_options(data: NanoKVMData) -> dict[str, int]:
    limits = (data.video.get("stream") or {}).get("limits") or []
    return {_limit_label(x["height"]): x["height"] for x in limits if x["available"]}


def _limit_current(data: NanoKVMData) -> str | None:
    height = data.screen.get("height")
    return None if height is None else _limit_label(height)


def _rate_label(rate: int) -> str:
    return f"{rate} fps"


def _rate_options(data: NanoKVMData) -> dict[str, int]:
    """Offer the refresh rates of the monitor's mode, and keep the current rate."""
    portrait = _portrait(data)
    if portrait.get("enabled"):
        profiles, key, selected = (
            portrait.get("profiles") or [],
            "resolution",
            portrait.get("resolution"),
        )
    else:
        profiles, key, selected = _modes(data), "id", _monitor(data).get("selected")
    rates = next((p.get("rates") or [] for p in profiles if p[key] == selected), [])
    if rates and _monitor(data).get("followsStreamRate"):
        offered = set(rates)
    else:
        offered = {rate for rate in FRAME_RATES if not rates or rate <= max(rates)}
    if current := data.screen.get("fps"):
        offered.add(current)
    return {_rate_label(rate): rate for rate in sorted(offered, reverse=True)}


def _rate_current(data: NanoKVMData) -> str | None:
    fps = data.screen.get("fps")
    return _rate_label(fps) if fps else None


def _bitrate_label(kbps: int) -> str:
    return f"{kbps / 1000:g} Mbit/s"


def _bitrate_options(data: NanoKVMData) -> dict[str, int]:
    offered = set(BITRATES)
    if (current := data.screen.get("bitRate")) and not data.screen.get("bitRateAuto"):
        offered.add(current)
    return {AUTO: 0} | {_bitrate_label(x): x for x in sorted(offered, reverse=True)}


def _bitrate_current(data: NanoKVMData) -> str | None:
    if data.screen.get("bitRateAuto"):
        return AUTO
    kbps = data.screen.get("bitRate")
    return _bitrate_label(kbps) if kbps else None


async def _select_codec(client: NanoKVMClient, data: NanoKVMData, value: str) -> None:
    # The type is what the device encodes now, so it stays while that is MJPEG.
    if data.screen.get("transport") != MJPEG:
        await client.async_set_video({"type": STREAM_TYPES[value]})
    await client.async_set_codec(value)


async def _select_transport(
    client: NanoKVMClient, data: NanoKVMData, value: str
) -> None:
    settings: dict[str, Any] = {"transport": value}
    stream = MJPEG if value == MJPEG else data.screen.get("codec")
    if stream in STREAM_TYPES:
        settings["type"] = STREAM_TYPES[stream]
    await client.async_set_video(settings)


def _transport_options(data: NanoKVMData) -> dict[str, str]:
    """Leave out the ones without a codec: some models only stream MJPEG."""
    transports = data.video.get("transports") or {}
    return {x: x for x in ("direct", "webrtc", MJPEG) if transports.get(x)}


SELECTS = (
    NanoKVMSelectDescription(
        key="monitor_resolution",
        translation_key="monitor_resolution",
        options_fn=_monitor_options,
        current_fn=_monitor_current,
        select_fn=_select_monitor,
        supported_fn=lambda data: _monitor(data).get("programmable") is not False,
    ),
    NanoKVMSelectDescription(
        key="stream_resolution",
        translation_key="stream_resolution",
        options_fn=_limit_options,
        current_fn=_limit_current,
        select_fn=lambda client, _, value: client.async_set_video({"height": value}),
    ),
    NanoKVMSelectDescription(
        key="frame_rate",
        translation_key="frame_rate",
        options_fn=_rate_options,
        current_fn=_rate_current,
        select_fn=lambda client, _, value: client.async_set_video({"fps": value}),
    ),
    NanoKVMSelectDescription(
        key="bitrate",
        translation_key="bitrate",
        options_fn=_bitrate_options,
        current_fn=_bitrate_current,
        select_fn=lambda client, _, value: client.async_set_video({"bitRate": value}),
    ),
    NanoKVMSelectDescription(
        key="codec",
        translation_key="codec",
        options_fn=lambda _: {"h264": "h264", "h265": "h265"},
        # Empty until one was selected or a stream runs.
        current_fn=lambda data: data.screen.get("codec") or None,
        select_fn=_select_codec,
    ),
    NanoKVMSelectDescription(
        key="transport",
        translation_key="transport",
        options_fn=_transport_options,
        current_fn=lambda data: data.screen.get("transport"),
        select_fn=_select_transport,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the video settings, which only administrators may change."""
    coordinator = entry.runtime_data
    if coordinator.role == ROLE_ADMIN:
        async_add_entities(
            NanoKVMSelect(coordinator, description)
            for description in SELECTS
            if description.supported_fn(coordinator.data)
        )


class NanoKVMSelect(NanoKVMEntity, SelectEntity):
    """A video setting of the device."""

    entity_description: NanoKVMSelectDescription
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def options(self) -> list[str]:
        """Return what the device supports now."""
        return list(self.entity_description.options_fn(self.coordinator.data))

    @property
    def current_option(self) -> str | None:
        """Return the state."""
        return self.entity_description.current_fn(self.coordinator.data)

    async def async_select_option(self, option: str) -> None:
        """Change the setting."""
        data = self.coordinator.data
        value = self.entity_description.options_fn(data)[option]
        await self._async_change(
            self.entity_description.select_fn(self.coordinator.client, data, value)
        )
