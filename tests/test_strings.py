"""Tests for the texts."""

import json
from pathlib import Path

from custom_components.nanokvm_os.binary_sensor import BINARY_SENSORS
from custom_components.nanokvm_os.button import BUTTONS
from custom_components.nanokvm_os.sensor import SENSORS

ROOT = Path(__file__).parent.parent / "custom_components" / "nanokvm_os"


def test_translations() -> None:
    strings = json.loads((ROOT / "strings.json").read_text())
    assert strings == json.loads((ROOT / "translations" / "en.json").read_text())
    for platform, descriptions in (
        ("binary_sensor", BINARY_SENSORS),
        ("button", BUTTONS),
        ("sensor", SENSORS),
    ):
        assert set(strings["entity"][platform]) == {d.translation_key for d in descriptions}
