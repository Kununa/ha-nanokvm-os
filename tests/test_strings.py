"""Tests for the texts."""

import json
from pathlib import Path

from custom_components.nanokvm_os.binary_sensor import (
    BINARY_SENSORS,
    DISK_ACTIVITY,
    RESTART_NEEDED,
)
from custom_components.nanokvm_os.button import BUTTONS
from custom_components.nanokvm_os.camera import CAMERAS
from custom_components.nanokvm_os.number import NUMBERS
from custom_components.nanokvm_os.select import SELECTS
from custom_components.nanokvm_os.sensor import SENSORS
from custom_components.nanokvm_os.switch import POWER_SWITCH, SWITCHES
from custom_components.nanokvm_os.update import FIRMWARE

ROOT = Path(__file__).parent.parent / "custom_components" / "nanokvm_os"


def test_translations() -> None:
    strings = json.loads((ROOT / "strings.json").read_text())
    assert strings == json.loads((ROOT / "translations" / "en.json").read_text())
    for platform, descriptions in (
        ("binary_sensor", (*BINARY_SENSORS, DISK_ACTIVITY, RESTART_NEEDED)),
        ("button", BUTTONS),
        ("camera", CAMERAS),
        ("number", NUMBERS),
        ("select", SELECTS),
        ("sensor", SENSORS),
        ("switch", (*SWITCHES, POWER_SWITCH)),
        ("update", (FIRMWARE,)),
    ):
        assert set(strings["entity"][platform]) == {d.translation_key for d in descriptions}
