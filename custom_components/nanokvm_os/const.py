"""Constants for the NanoKVM OS integration."""

from datetime import timedelta
import logging

DOMAIN = "nanokvm_os"
LOGGER = logging.getLogger(__package__)

SCAN_INTERVAL = timedelta(seconds=30)
# The device looks for updates once a day. This only reads what it found.
UPDATES_INTERVAL = timedelta(minutes=5)

ROLE_ADMIN = "admin"
ROLE_USER = "user"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_VIEWER, ROLE_USER, ROLE_ADMIN)

PRESS_MS = 800
FORCE_OFF_MS = 5000
