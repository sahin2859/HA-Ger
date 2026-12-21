"""Home Assistant integration for the Hager EGN400 Bluetooth relay."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import HagerCoordinator

PLATFORMS: list[Platform] = [Platform.SWITCH]

type HagerConfigEntry = ConfigEntry[HagerCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: HagerConfigEntry) -> bool:
    """Set up the Hager EGN400 relay from a config entry."""
    coordinator = HagerCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(
    hass: HomeAssistant, entry: HagerConfigEntry
) -> None:
    """Reload when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HagerConfigEntry) -> bool:
    """Unload the Hager EGN400 relay."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_close()
    return unload_ok
