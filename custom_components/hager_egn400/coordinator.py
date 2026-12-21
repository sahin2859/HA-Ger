"""Coordinator for the Hager EGN400 relay."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ADDRESS,
    CONF_AUTH_KEY,
    CONF_CHANNELS,
    CONF_PHYSICAL_ACTION_TIMEOUT,
    CONF_POLL_INTERVAL,
    DEFAULT_AUTH_KEY,
    DEFAULT_CHANNELS,
    DEFAULT_PHYSICAL_ACTION_TIMEOUT,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    MAX_CHANNELS,
    MAX_PHYSICAL_ACTION_TIMEOUT,
    MAX_POLL_INTERVAL,
    MIN_CHANNELS,
    MIN_PHYSICAL_ACTION_TIMEOUT,
    MIN_POLL_INTERVAL,
)
from .device import HagerEgn400, HagerError
from .helpers import slugify_address

_LOGGER = logging.getLogger(__name__)


def _int_option(
    entry: ConfigEntry,
    key: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw = entry.options.get(key, entry.data.get(key, default))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


class HagerCoordinator(DataUpdateCoordinator[list[bool]]):
    """Keep one BLE connection and poll the EGN400 channel states."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.address = str(entry.data[CONF_ADDRESS]).upper()
        self.auth_key = (
            str(entry.options.get(CONF_AUTH_KEY) or "").strip()
            or str(entry.data.get(CONF_AUTH_KEY) or "").strip()
            or DEFAULT_AUTH_KEY
        )
        self.channels = _int_option(
            entry, CONF_CHANNELS, DEFAULT_CHANNELS, MIN_CHANNELS, MAX_CHANNELS
        )
        self.physical_action_timeout = _int_option(
            entry,
            CONF_PHYSICAL_ACTION_TIMEOUT,
            DEFAULT_PHYSICAL_ACTION_TIMEOUT,
            MIN_PHYSICAL_ACTION_TIMEOUT,
            MAX_PHYSICAL_ACTION_TIMEOUT,
        )
        poll_interval = _int_option(
            entry,
            CONF_POLL_INTERVAL,
            DEFAULT_POLL_INTERVAL,
            MIN_POLL_INTERVAL,
            MAX_POLL_INTERVAL,
        )
        self._device: HagerEgn400 | None = None
        self._lock = asyncio.Lock()

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{slugify_address(self.address)}",
            update_interval=timedelta(seconds=poll_interval),
        )

    async def _async_update_data(self) -> list[bool]:
        async with self._lock:
            try:
                await self._async_ensure_connected()
                assert self._device is not None
                return await self._device.read_all_channels()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _LOGGER.debug("Hager EGN400 update failed", exc_info=True)
                await self._async_disconnect()
                raise UpdateFailed(
                    f"Could not read Hager EGN400 at {self.address}: {exc}"
                ) from exc

    async def _async_ensure_connected(self) -> None:
        if self._device is not None and self._device.is_connected:
            return
        await self._async_disconnect()

        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise HagerError(
                f"Relay {self.address} is not available in the Bluetooth cache; "
                "make sure the Bluetooth integration and an adapter or proxy are running"
            )
        device = HagerEgn400(
            ble_device=ble_device,
            auth_key=self.auth_key,
            channels=self.channels,
            physical_action_timeout=self.physical_action_timeout,
            on_auth_wait=self._handle_auth_wait,
            log=_LOGGER,
        )
        await device.connect()
        self._device = device

    async def _async_disconnect(self) -> None:
        device, self._device = self._device, None
        if device is not None:
            await device.disconnect()

    async def async_set_channel(self, channel: int, on: bool) -> bool:
        """Set one relay channel and update the coordinator state."""
        async with self._lock:
            try:
                await self._async_ensure_connected()
                assert self._device is not None
                actual = await self._device.set_channel(channel, on)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._async_disconnect()
                raise HomeAssistantError(
                    f"Could not set channel {channel + 1} on {self.entry.title}: {exc}"
                ) from exc

            data = list(self.data or [False] * self.channels)
            if len(data) < self.channels:
                data.extend([False] * (self.channels - len(data)))
            data[channel] = actual
            self.async_set_updated_data(data[: self.channels])
            return actual

    def _handle_auth_wait(self, waiting: bool, timeout: int) -> None:
        name = self.entry.title or "Hager EGN400"
        notification_id = f"hager_egn400_{slugify_address(self.address)}_auth"

        async def notify() -> None:
            try:
                if waiting:
                    _LOGGER.warning(
                        "Press a button on %s within %d seconds while its LED blinks",
                        name,
                        timeout,
                    )
                    await self.hass.services.async_call(
                        "persistent_notification",
                        "create",
                        {
                            "title": f"{name} needs a button press",
                            "message": (
                                f"Authentication is required. Press a button on "
                                f"the {name} relay within {timeout} seconds while "
                                "its LED blinks. Home Assistant will reconnect "
                                "automatically."
                            ),
                            "notification_id": notification_id,
                        },
                        blocking=False,
                    )
                else:
                    _LOGGER.info("Stopped waiting for physical confirmation")
                    await self.hass.services.async_call(
                        "persistent_notification",
                        "dismiss",
                        {"notification_id": notification_id},
                        blocking=False,
                    )
            except Exception as exc:
                _LOGGER.debug("Could not update persistent notification: %s", exc)

        if not self.hass.is_stopping:
            self.hass.async_create_background_task(
                notify(), f"{DOMAIN} auth notification {self.address}"
            )

    async def async_close(self) -> None:
        """Disconnect when the config entry is unloaded."""
        async with self._lock:
            await self._async_disconnect()
