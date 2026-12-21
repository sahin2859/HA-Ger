"""Constants for the Hager EGN400 integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "hager_egn400"
NAME: Final = "Hager EGN400"
MANUFACTURER: Final = "Hager"
MODEL: Final = "EGN400"

DEFAULT_ADDRESS: Final = ""
DEFAULT_AUTH_KEY: Final = ""
DEFAULT_NAME: Final = "Hager EGN400"
DEFAULT_CHANNELS: Final = 4
DEFAULT_POLL_INTERVAL: Final = 15
DEFAULT_PHYSICAL_ACTION_TIMEOUT: Final = 30

CONF_ADDRESS: Final = "address"
CONF_AUTH_KEY: Final = "auth_key"
CONF_NAME: Final = "name"
CONF_CHANNELS: Final = "channels"
CONF_POLL_INTERVAL: Final = "poll_interval"
CONF_PHYSICAL_ACTION_TIMEOUT: Final = "physical_action_timeout"

HAGER_MANUFACTURER_ID: Final = 0x0506

MIN_CHANNELS: Final = 1
MAX_CHANNELS: Final = 4
MIN_POLL_INTERVAL: Final = 5
MAX_POLL_INTERVAL: Final = 3600
MIN_PHYSICAL_ACTION_TIMEOUT: Final = 5
MAX_PHYSICAL_ACTION_TIMEOUT: Final = 120
