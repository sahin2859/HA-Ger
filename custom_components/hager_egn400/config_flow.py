"""Config flow and options flow for the Hager EGN400 integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    TextSelector,
)

from .const import (
    CONF_ADDRESS,
    CONF_AUTH_KEY,
    CONF_CHANNELS,
    CONF_NAME,
    CONF_PHYSICAL_ACTION_TIMEOUT,
    CONF_POLL_INTERVAL,
    DEFAULT_ADDRESS,
    DEFAULT_AUTH_KEY,
    DEFAULT_CHANNELS,
    DEFAULT_NAME,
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
from .helpers import normalize_address, normalize_auth_key, resolve_auth_key

try:  # Home Assistant 2026.9+ ships Probatio; older versions use Voluptuous.
    import probatio as vol
except ImportError:  # pragma: no cover - depends on the Home Assistant version
    import voluptuous as vol  # type: ignore[no-redef]


def _user_schema(
    address: str = DEFAULT_ADDRESS,
    name: str = DEFAULT_NAME,
    auth_key: str = DEFAULT_AUTH_KEY,
) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_ADDRESS, default=address): TextSelector(),
            vol.Optional(CONF_NAME, default=name): TextSelector(),
            vol.Optional(CONF_AUTH_KEY, default=auth_key): TextSelector(),
        }
    )


class HagerEgn400ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for a Hager EGN400 relay."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered_address: str | None = None
        self._discovered_name: str = DEFAULT_NAME

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a relay discovered through Home Assistant Bluetooth."""
        address = normalize_address(discovery_info.address)
        await self.async_set_unique_id(address, raise_on_progress=False)
        self._abort_if_unique_id_configured()

        name = getattr(discovery_info, "name", None) or ""
        name = str(name).strip() or DEFAULT_NAME
        self._discovered_address = address
        self._discovered_name = name
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered relay and ask for its authentication key."""
        errors: dict[str, str] = {}
        if self._discovered_address is None:
            return await self.async_step_user()

        if user_input is not None:
            try:
                auth_key = resolve_auth_key(user_input.get(CONF_AUTH_KEY))
            except ValueError:
                errors[CONF_AUTH_KEY] = "invalid_auth_key"
            else:
                return self.async_create_entry(
                    title=self._discovered_name,
                    data={
                        CONF_ADDRESS: self._discovered_address,
                        CONF_NAME: self._discovered_name,
                        CONF_AUTH_KEY: auth_key,
                    },
                )

        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_AUTH_KEY, default=DEFAULT_AUTH_KEY
                    ): TextSelector(),
                }
            ),
            description_placeholders={
                "name": self._discovered_name,
                "address": self._discovered_address,
            },
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle manual setup or Bluetooth discovery confirmation."""
        errors: dict[str, str] = {}

        if user_input is not None:
            address = ""
            try:
                address = normalize_address(user_input.get(CONF_ADDRESS))
            except ValueError:
                errors[CONF_ADDRESS] = "invalid_address"

            name = str(user_input.get(CONF_NAME) or "").strip() or DEFAULT_NAME

            auth_key = ""
            try:
                auth_key = resolve_auth_key(user_input.get(CONF_AUTH_KEY))
            except ValueError:
                errors[CONF_AUTH_KEY] = "invalid_auth_key"

            if not errors:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_ADDRESS: address,
                        CONF_NAME: name,
                        CONF_AUTH_KEY: auth_key,
                    },
                )

        if bluetooth.async_scanner_count(self.hass, connectable=True) == 0:
            return self.async_abort(reason="no_bluetooth_adapter")

        defaults = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(
                address=str(defaults.get(CONF_ADDRESS, DEFAULT_ADDRESS)),
                name=str(defaults.get(CONF_NAME, DEFAULT_NAME)),
                auth_key=str(defaults.get(CONF_AUTH_KEY, DEFAULT_AUTH_KEY)),
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        """Create the options flow."""
        return HagerOptionsFlow()


class HagerOptionsFlow(OptionsFlow):
    """Options for polling, physical confirmation and channel count."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self.config_entry
        current_auth_key = (
            str(entry.options.get(CONF_AUTH_KEY) or "").strip()
            or str(entry.data.get(CONF_AUTH_KEY) or "").strip()
            or DEFAULT_AUTH_KEY
        )
        current_channels = int(
            entry.options.get(
                CONF_CHANNELS, entry.data.get(CONF_CHANNELS, DEFAULT_CHANNELS)
            )
        )
        current_poll = int(
            entry.options.get(
                CONF_POLL_INTERVAL,
                entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
            )
        )
        current_timeout = int(
            entry.options.get(
                CONF_PHYSICAL_ACTION_TIMEOUT,
                entry.data.get(
                    CONF_PHYSICAL_ACTION_TIMEOUT, DEFAULT_PHYSICAL_ACTION_TIMEOUT
                ),
            )
        )

        if user_input is not None:
            raw_key = str(user_input.get(CONF_AUTH_KEY) or "").strip()
            try:
                auth_key = (
                    normalize_auth_key(raw_key) if raw_key else current_auth_key
                )
            except ValueError:
                errors[CONF_AUTH_KEY] = "invalid_auth_key"
                auth_key = current_auth_key

            try:
                channels = int(user_input.get(CONF_CHANNELS, current_channels))
                if not MIN_CHANNELS <= channels <= MAX_CHANNELS:
                    raise ValueError
            except (TypeError, ValueError):
                errors[CONF_CHANNELS] = "invalid_channels"
                channels = current_channels

            try:
                poll_interval = int(user_input.get(CONF_POLL_INTERVAL, current_poll))
                if not MIN_POLL_INTERVAL <= poll_interval <= MAX_POLL_INTERVAL:
                    raise ValueError
            except (TypeError, ValueError):
                errors[CONF_POLL_INTERVAL] = "invalid_poll_interval"
                poll_interval = current_poll

            try:
                timeout = int(
                    user_input.get(CONF_PHYSICAL_ACTION_TIMEOUT, current_timeout)
                )
                if not (
                    MIN_PHYSICAL_ACTION_TIMEOUT
                    <= timeout
                    <= MAX_PHYSICAL_ACTION_TIMEOUT
                ):
                    raise ValueError
            except (TypeError, ValueError):
                errors[CONF_PHYSICAL_ACTION_TIMEOUT] = "invalid_timeout"
                timeout = current_timeout

            if not errors:
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_AUTH_KEY: auth_key,
                        CONF_CHANNELS: channels,
                        CONF_POLL_INTERVAL: poll_interval,
                        CONF_PHYSICAL_ACTION_TIMEOUT: timeout,
                    },
                )

            current_auth_key = auth_key
            current_channels = channels
            current_poll = poll_interval
            current_timeout = timeout

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_AUTH_KEY, default=current_auth_key
                    ): TextSelector(),
                    vol.Required(
                        CONF_CHANNELS, default=current_channels
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_CHANNELS,
                            max=MAX_CHANNELS,
                            step=1,
                        )
                    ),
                    vol.Required(
                        CONF_POLL_INTERVAL, default=current_poll
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_POLL_INTERVAL,
                            max=MAX_POLL_INTERVAL,
                            step=1,
                            unit_of_measurement="s",
                        )
                    ),
                    vol.Required(
                        CONF_PHYSICAL_ACTION_TIMEOUT, default=current_timeout
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_PHYSICAL_ACTION_TIMEOUT,
                            max=MAX_PHYSICAL_ACTION_TIMEOUT,
                            step=1,
                            unit_of_measurement="s",
                        )
                    ),
                }
            ),
            errors=errors,
        )
