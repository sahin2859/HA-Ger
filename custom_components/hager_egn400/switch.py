"""Switch entities for the Hager EGN400 relay channels."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_ADDRESS, DOMAIN, MANUFACTURER, MODEL
from .coordinator import HagerCoordinator
from .helpers import slugify_address


class HagerEgn400Switch(CoordinatorEntity[HagerCoordinator], SwitchEntity):
    """One channel of the Hager EGN400 relay."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HagerCoordinator,
        entry: ConfigEntry,
        channel: int,
    ) -> None:
        super().__init__(coordinator)
        self._channel = channel
        address = str(entry.data[CONF_ADDRESS]).upper()
        self._attr_name = f"Channel {channel + 1}"
        self._attr_unique_id = (
            f"hager_egn400_{slugify_address(address)}_ch{channel + 1}"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, address)},
            name=entry.title,
            manufacturer=MANUFACTURER,
            model=MODEL,
            connections={(CONNECTION_BLUETOOTH, address)},
        )

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.data is not None
            and self._channel < len(self.coordinator.data)
        )

    @property
    def is_on(self) -> bool:
        data = self.coordinator.data
        if data is None or self._channel >= len(data):
            return False
        return bool(data[self._channel])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_channel(self._channel, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_channel(self._channel, False)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up switch entities for the relay channels."""
    coordinator: HagerCoordinator = entry.runtime_data
    async_add_entities(
        HagerEgn400Switch(coordinator, entry, channel)
        for channel in range(coordinator.channels)
    )
