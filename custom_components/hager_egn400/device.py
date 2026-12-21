"""Bluetooth connection and Hager protocol authentication for the EGN400."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from .protocol import (
    METHOD_GET,
    METHOD_PUT,
    RES_AUTH_KEY,
    RES_LOCALIZE,
    RES_OUTPUT_STATE,
    RES_PHYSICAL_ACTION,
    RX_CHAR_UUID,
    TX_CHAR_UUID,
    CoapResponse,
    ProtocolError,
    encode_auth_key,
    encode_output_state,
    make_request,
    new_msg_id,
    output_query,
    parse_bool_payload,
    parse_frame,
    parse_output_states,
    physical_action_query,
)

CONNECT_ATTEMPTS = 2


class HagerError(Exception):
    """Base error for the relay connection."""


class ConnectionLost(HagerError):
    """The BLE link was lost while a request was in flight."""


class AuthenticationFailed(HagerError):
    """Physical-button authentication did not complete."""


async def establish_connection_with_pairing(
    ble_device: BLEDevice,
    disconnected_callback: Callable[[BleakClient], None],
    name: str = "Hager EGN400",
) -> BleakClient:
    """Connect through Home Assistant's Bluetooth stack and pair when needed.

    Imports are local so the protocol and device logic can be tested without
    the Home Assistant Bluetooth dependencies.
    """
    from bleak_retry_connector import (
        BleakClientWithServiceCache,
        establish_connection,
    )

    from .bluez import bluez_device_path, bluez_pairing_agent

    local_bluez = bluez_device_path(ble_device) is not None
    if local_bluez:
        # Hold a temporary Just Works agent while BlueZ pairs a new device.
        async with bluez_pairing_agent(ble_device):
            return await establish_connection(
                BleakClientWithServiceCache,
                ble_device,
                name,
                disconnected_callback=disconnected_callback,
                max_attempts=CONNECT_ATTEMPTS,
                pair=True,
                # On a local adapter let bleak wait for GATT services after
                # the bonding/encryption exchange settles.
                use_services_cache=False,
            )
    return await establish_connection(
        BleakClientWithServiceCache,
        ble_device,
        name,
        disconnected_callback=disconnected_callback,
        max_attempts=CONNECT_ATTEMPTS,
        pair=True,
        use_services_cache=True,
    )


class HagerEgn400:
    """One BLE connection to an EGN400 with queued CoAP requests."""

    def __init__(
        self,
        ble_device: BLEDevice,
        auth_key: str,
        channels: int = 4,
        physical_action_timeout: int = 30,
        on_auth_wait: Callable[[bool, int], None] | None = None,
        log: logging.Logger | None = None,
    ) -> None:
        self.ble_device = ble_device
        self.auth_key = auth_key
        self.channels = channels
        self.physical_action_timeout = physical_action_timeout
        self.on_auth_wait = on_auth_wait
        self.log = log or logging.getLogger(__name__)

        self.states = [False] * channels
        self._client: BleakClient | None = None
        self._pending: dict[int, asyncio.Future[CoapResponse]] = {}
        self._lock = asyncio.Lock()
        self._authenticated = False
        self._write_with_response: bool | None = None

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def connect(self) -> None:
        """Connect, enable indications and run Hager authentication."""
        self.log.debug("Connecting to Hager EGN400 at %s", self.ble_device.address)
        client = await establish_connection_with_pairing(
            self.ble_device,
            self._on_disconnect,
            self.log.name,
        )
        self._client = client
        self._write_with_response = None
        try:
            try:
                characteristic = client.services.get_characteristic(RX_CHAR_UUID)
                properties = (
                    set(characteristic.properties)
                    if characteristic is not None
                    else set()
                )
            except Exception:
                properties = set()
            if "write" in properties:
                self._write_with_response = True
            elif "write-without-response" in properties:
                self._write_with_response = False
            else:
                self._write_with_response = True
            await client.start_notify(TX_CHAR_UUID, self._on_indication)
            await self.authenticate()
        except BaseException:
            await self.disconnect()
            raise

    async def disconnect(self) -> None:
        client = self._client
        self._client = None
        self._authenticated = False
        self._fail_pending(ConnectionLost("Disconnected from relay"))
        if client is not None:
            try:
                if client.is_connected:
                    await client.disconnect()
            except Exception as exc:
                self.log.debug("Error while disconnecting BLE client: %s", exc)

    def _on_disconnect(self, _client=None) -> None:
        self.log.warning(
            "Bluetooth connection to %s was lost", self.ble_device.address
        )
        self._fail_pending(ConnectionLost("Bluetooth connection lost"))

    def _fail_pending(self, error: Exception) -> None:
        for msg_id in list(self._pending):
            future = self._pending.pop(msg_id, None)
            if future is not None and not future.done():
                future.set_exception(error)

    def _on_indication(self, _characteristic, data: bytearray) -> None:
        try:
            response = parse_frame(bytes(data))
        except Exception as exc:
            self.log.debug(
                "Ignoring malformed indication %s: %s",
                bytes(data).hex(),
                exc,
            )
            return
        future = self._pending.pop(response.msg_id, None)
        if future is not None and not future.done():
            future.set_result(response)
        else:
            self.log.debug(
                "Ignoring unmatched indication code=0x%02x msgid=0x%04x",
                response.code,
                response.msg_id,
            )

    async def _request_raw(
        self,
        code: int,
        resource: int,
        *,
        query: bytes | None = None,
        payload: bytes | None = None,
        timeout: float = 5.0,
    ) -> CoapResponse:
        client = self._client
        if client is None or not client.is_connected:
            raise ConnectionLost("Not connected to relay")

        async with self._lock:
            if not client.is_connected:
                raise ConnectionLost("Not connected to relay")
            loop = asyncio.get_running_loop()
            msg_id = new_msg_id()
            while msg_id in self._pending:
                msg_id = new_msg_id()
            frame = make_request(
                code, resource, msg_id, query=query, payload=payload
            )
            future: asyncio.Future[CoapResponse] = loop.create_future()
            self._pending[msg_id] = future
            started = loop.time()
            try:
                try:
                    await asyncio.wait_for(
                        client.write_gatt_char(
                            RX_CHAR_UUID,
                            frame,
                            response=(
                                True
                                if self._write_with_response is None
                                else self._write_with_response
                            ),
                        ),
                        timeout=timeout,
                    )
                except asyncio.TimeoutError:
                    raise HagerError(
                        f"timeout writing request for resource 0x{resource:04x}"
                    ) from None
                except BleakError as exc:
                    raise ConnectionLost(f"Bluetooth write failed: {exc}") from exc

                remaining = max(0.1, timeout - (loop.time() - started))
                try:
                    return await asyncio.wait_for(future, timeout=remaining)
                except asyncio.TimeoutError:
                    raise HagerError(
                        f"timeout waiting for response for resource 0x{resource:04x}"
                    ) from None
            finally:
                self._pending.pop(msg_id, None)

    def _notify_auth_wait(self, waiting: bool) -> None:
        callback = self.on_auth_wait
        if callback is None:
            return
        try:
            callback(waiting, self.physical_action_timeout)
        except Exception:
            self.log.exception("Authentication callback failed")

    async def authenticate(self) -> None:
        """Run the DTS authentication handshake used by Hager Mood.

        1. PUT /network/needAuthentication (0x0024) with the CBOR key.
        2. If the relay answers 4.01/4.12: PUT localize (0x000F) = 1 so the
           LED blinks, then PUT physical action (0x0022) with a timeout and
           wait for the delayed reply after the user presses a button.
        3. If the button was pressed, PUT localize = 0 and continue.
        """
        self.log.info("Authenticating with Hager EGN400")
        response = await self._request_raw(
            METHOD_PUT,
            RES_AUTH_KEY,
            payload=encode_auth_key(self.auth_key),
            timeout=10.0,
        )
        if response.success:
            self._authenticated = True
            self.log.info("Relay accepted the authentication key")
            return
        if not response.is_auth_required:
            raise HagerError(
                f"Relay rejected authentication (response code 0x{response.code:02x})"
            )

        self.log.warning(
            "Relay requests physical confirmation: press a button on the EGN400 "
            "within %d seconds while the LED blinks",
            self.physical_action_timeout,
        )
        response = await self._request_raw(
            METHOD_PUT, RES_LOCALIZE, payload=b"\x01", timeout=5.0
        )
        if not response.success:
            raise HagerError(
                f"Could not start relay localization (code 0x{response.code:02x})"
            )

        self._notify_auth_wait(True)
        try:
            try:
                response = await self._request_raw(
                    METHOD_PUT,
                    RES_PHYSICAL_ACTION,
                    query=physical_action_query(self.physical_action_timeout),
                    timeout=self.physical_action_timeout + 10.0,
                )
            except HagerError as exc:
                raise AuthenticationFailed(
                    f"No physical button confirmation: {exc}"
                ) from exc
            if not response.success:
                raise AuthenticationFailed(
                    f"Physical action request failed (code 0x{response.code:02x})"
                )
            if not parse_bool_payload(response.payload):
                raise AuthenticationFailed(
                    "Physical button was not pressed before the timeout"
                )
        finally:
            self._notify_auth_wait(False)

        # Matching the app: localization is only switched off after success.
        response = await self._request_raw(
            METHOD_PUT, RES_LOCALIZE, payload=b"\x00", timeout=5.0
        )
        if not response.success:
            self.log.warning(
                "Could not stop relay localization (code 0x%02x)",
                response.code,
            )
        self._authenticated = True
        self.log.info("Physical confirmation received; authenticated")

    async def _authed_request(
        self,
        code: int,
        resource: int,
        *,
        query: bytes | None = None,
        payload: bytes | None = None,
        timeout: float = 5.0,
    ) -> CoapResponse:
        response = await self._request_raw(
            code,
            resource,
            query=query,
            payload=payload,
            timeout=timeout,
        )
        if response.is_auth_required:
            self.log.info(
                "Relay requires re-authentication (code 0x%02x)",
                response.code,
            )
            await self.authenticate()
            response = await self._request_raw(
                code,
                resource,
                query=query,
                payload=payload,
                timeout=timeout,
            )
        return response

    async def read_channel(self, channel: int) -> bool:
        """GET /device/outputState for one channel; returns True if ON."""
        if not 0 <= channel < self.channels:
            raise ValueError(f"channel index out of range: {channel}")
        response = await self._authed_request(
            METHOD_GET,
            RES_OUTPUT_STATE,
            query=output_query(channel),
        )
        if not response.success:
            raise HagerError(
                f"GET outputState channel {channel + 1} failed "
                f"(code 0x{response.code:02x})"
            )
        if response.payload is None:
            raise ProtocolError("GET outputState reply has no payload")
        states = parse_output_states(response.payload)
        if len(states) == 1:
            on = states[0]
        elif len(states) >= self.channels:
            on = states[channel]
        else:
            raise ProtocolError(f"unexpected output state count {len(states)}")
        self.states[channel] = on
        return on

    async def read_all_channels(self) -> list[bool]:
        states: list[bool] = []
        for channel in range(self.channels):
            states.append(await self.read_channel(channel))
        return states

    async def set_channel(self, channel: int, on: bool) -> bool:
        """PUT /device/outputState for one channel; returns the new state."""
        if not 0 <= channel < self.channels:
            raise ValueError(f"channel index out of range: {channel}")
        response = await self._authed_request(
            METHOD_PUT,
            RES_OUTPUT_STATE,
            query=output_query(channel),
            payload=encode_output_state(on),
        )
        if not response.success:
            raise HagerError(
                f"PUT outputState channel {channel + 1} failed "
                f"(code 0x{response.code:02x})"
            )
        self.states[channel] = bool(on)
        return bool(on)
