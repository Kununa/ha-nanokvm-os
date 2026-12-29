"""Sensors for NanoKVM OS."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfDataRate,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ROLES
from .coordinator import NanoKVMConfigEntry, NanoKVMCoordinator
from .entity import NanoKVMEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class NanoKVMSensorDescription(SensorEntityDescription):
    """Describes a sensor."""

    value_fn: Callable[[NanoKVMCoordinator], str | float | datetime | None]


def _system(coordinator: NanoKVMCoordinator) -> dict[str, Any]:
    return coordinator.data.dashboard.get("system") or {}


def _ip_address(coordinator: NanoKVMCoordinator) -> str | None:
    """Return the wired address, or else the wireless one."""
    ips = coordinator.data.info.get("ips") or []
    ips = sorted(ips, key=lambda ip: ip.get("type") != "Wired")
    return ips[0].get("addr") if ips else None


def _memory_used(coordinator: NanoKVMCoordinator) -> float | None:
    memory = coordinator.data.dashboard.get("memory") or {}
    total, used = memory.get("totalBytes"), memory.get("usedBytes")
    return used / total * 100 if total and used is not None else None


def _storage_used(path: str) -> Callable[[NanoKVMCoordinator], float | None]:
    def value(coordinator: NanoKVMCoordinator) -> float | None:
        for storage in _system(coordinator).get("storage") or []:
            if storage.get("path") == path and storage.get("available"):
                size = storage["used"] + storage["free"]
                return storage["used"] / size * 100 if size else None
        return None

    return value


def _input_resolution(coordinator: NanoKVMCoordinator) -> str | None:
    """Return the size of the computer's picture, unknown without a signal."""
    screen = coordinator.data.screen
    width, height = screen.get("inputWidth"), screen.get("inputHeight")
    return f"{width}x{height}" if width and height else None


def _token_role(coordinator: NanoKVMCoordinator) -> str | None:
    """Return the role that decided which entities there are."""
    return coordinator.role if coordinator.role in ROLES else None


SENSORS = (
    NanoKVMSensorDescription(
        key="ip_address",
        translation_key="ip_address",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_ip_address,
    ),
    NanoKVMSensorDescription(
        key="cpu_temperature",
        translation_key="cpu_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda coordinator: _system(coordinator).get("temperature"),
    ),
    *(
        NanoKVMSensorDescription(
            key=key,
            translation_key=key,
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=0,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=value_fn,
        )
        for key, value_fn in (
            ("cpu_usage", lambda coordinator: _system(coordinator).get("cpuUsage")),
            ("memory_used", _memory_used),
            ("system_storage_used", _storage_used("/")),
            ("data_storage_used", _storage_used("/data")),
        )
    ),
    NanoKVMSensorDescription(
        key="last_boot",
        translation_key="last_boot",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda coordinator: coordinator.boot_time,
    ),
    NanoKVMSensorDescription(
        key="input_resolution",
        translation_key="input_resolution",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_input_resolution,
    ),
    NanoKVMSensorDescription(
        key="stream_frame_rate",
        translation_key="stream_frame_rate",
        native_unit_of_measurement="fps",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda coordinator: coordinator.data.screen.get("measuredFps"),
    ),
    NanoKVMSensorDescription(
        key="stream_bitrate",
        translation_key="stream_bitrate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda coordinator: coordinator.data.screen.get("measuredKbps"),
    ),
    NanoKVMSensorDescription(
        key="viewers",
        translation_key="viewers",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda coordinator: coordinator.data.hdmi.get("viewerCount"),
    ),
    NanoKVMSensorDescription(
        key="token_role",
        translation_key="token_role",
        device_class=SensorDeviceClass.ENUM,
        options=list(ROLES),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_token_role,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NanoKVMConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    async_add_entities(
        NanoKVMSensor(entry.runtime_data, description) for description in SENSORS
    )


class NanoKVMSensor(NanoKVMEntity, SensorEntity):
    """A sensor of the device."""

    entity_description: NanoKVMSensorDescription

    @property
    def native_value(self) -> str | float | datetime | None:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator)
