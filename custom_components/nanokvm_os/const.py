"""Constants for the NanoKVM OS integration."""

from datetime import timedelta
import logging

DOMAIN = "nanokvm_os"
LOGGER = logging.getLogger(__package__)

SCAN_INTERVAL = timedelta(seconds=30)

ROLE_ADMIN = "admin"
ROLE_USER = "user"
ROLE_VIEWER = "viewer"

PRESS_MS = 800
FORCE_OFF_MS = 5000
