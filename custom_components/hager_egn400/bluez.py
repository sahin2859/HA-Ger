"""Temporary BlueZ Just Works pairing agent for a local Bluetooth adapter.

The EGN400 sends an LE SMP Security Request right after the connection starts
and expects Just Works bonding.  With no BlueZ agent registered, BlueZ cannot
answer the pairing confirmation and Pair() fails with AuthenticationFailed.
This module registers a NoInputNoOutput Agent1 as the default only while an
unpaired local BlueZ device is being connected, and accepts only that device.

The approach is adapted from the MIT-licensed ble-bond pairing agent (which
itself derives from alpha-hwr).  Do not add ``from __future__ import
annotations`` here: dbus-fast's @method decorator reads real type annotations.
"""

import asyncio
import contextlib
import logging
import weakref
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice
    from dbus_fast.aio import MessageBus

    if __import__("sys").platform == "linux":
        from bleak.backends.bluezdbus.manager import BlueZManager
    else:  # bleak's BlueZ backend cannot be imported outside Linux
        BlueZManager = Any

_LOGGER = logging.getLogger(__name__)

AGENT_PATH: Final = "/org/hager_egn400/agent"
BLUEZ_SERVICE: Final = "org.bluez"
AGENT_MANAGER_INTERFACE: Final = "org.bluez.AgentManager1"

_agent_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _agent_lock() -> asyncio.Lock:
    """Return the one-at-a-time lock for the current event loop."""
    loop = asyncio.get_running_loop()
    if (lock := _agent_locks.get(loop)) is None:
        lock = _agent_locks[loop] = asyncio.Lock()
    return lock


def bluez_device_path(device: "BLEDevice") -> str | None:
    """Return the BlueZ object path for a device on a local adapter, else None."""
    details = getattr(device, "details", None)
    if isinstance(details, dict) and isinstance(path := details.get("path"), str):
        if path.startswith("/org/bluez/"):
            return path
    return None


async def _bluez_bus() -> "tuple[BlueZManager, MessageBus] | None":
    """Return bleak's BlueZ manager and system bus when BlueZ is available."""
    try:
        from bleak.backends.bluezdbus.manager import (
            get_global_bluez_manager,  # type: ignore[attr-defined]
        )

        manager = await get_global_bluez_manager()
    except Exception as exc:
        _LOGGER.debug("BlueZ manager unavailable: %s", exc)
        return None
    bus = getattr(manager, "_bus", None)
    if bus is None:
        _LOGGER.debug("BlueZ manager has no D-Bus connection; cannot register agent")
        return None
    return manager, bus


async def _call(
    bus: "MessageBus",
    path: str,
    interface: str,
    member: str,
    signature: str,
    body: list[object],
) -> None:
    from dbus_fast import Message, MessageType
    from dbus_fast.errors import DBusError

    reply = await bus.call(
        Message(
            destination=BLUEZ_SERVICE,
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=body,
        )
    )
    if reply.message_type == MessageType.ERROR:
        raise DBusError(reply.error_name or "unknown", str(reply.body))


def _agent_path(device_path: str) -> str:
    return f"{AGENT_PATH}/{device_path.rsplit('/', 1)[-1]}"


@contextlib.asynccontextmanager
async def bluez_pairing_agent(device: "BLEDevice") -> AsyncGenerator[None]:
    """Register a Just Works agent while pairing a local BlueZ device.

    Does nothing for devices seen through a Bluetooth proxy, when BlueZ is not
    available, or when BlueZ already holds a bond for the device.
    """
    path = bluez_device_path(device)
    if path is None:
        yield
        return
    bluez = await _bluez_bus()
    if bluez is None or bluez[0].is_paired(path):
        yield
        return
    async with _agent_lock(), _registered_agent(bluez[1], path):
        yield


@contextlib.asynccontextmanager
async def _registered_agent(bus: "MessageBus", path: str) -> AsyncGenerator[None]:
    agent_path = _agent_path(path)
    from dbus_fast.annotations import DBusObjectPath, DBusStr, DBusUInt32
    from dbus_fast.errors import DBusError
    from dbus_fast.service import ServiceInterface, method

    def check(requested: str) -> None:
        if requested != path:
            raise DBusError(
                "org.bluez.Error.Rejected", "not the device being paired"
            )

    class Agent(ServiceInterface):
        """Accept Just Works pairing for one device only."""

        def __init__(self) -> None:
            super().__init__("org.bluez.Agent1")

        @method()
        def Release(self) -> None:  # noqa: N802
            """Called when BlueZ drops the agent."""

        @method()
        def Cancel(self) -> None:  # noqa: N802
            """Called when a pairing request is canceled."""

        @method()
        def RequestConfirmation(  # noqa: N802
            self, device: DBusObjectPath, passkey: DBusUInt32
        ) -> None:
            """Confirm Just Works pairing."""
            check(device)

        @method()
        def RequestAuthorization(self, device: DBusObjectPath) -> None:  # noqa: N802
            """Authorize a pairing started by the device."""
            check(device)

        @method()
        def AuthorizeService(  # noqa: N802
            self, device: DBusObjectPath, uuid: DBusStr
        ) -> None:
            """Authorize a GATT service on the device."""
            check(device)

    async def call(member: str, signature: str, body: list[object]) -> None:
        await _call(bus, "/org/bluez", AGENT_MANAGER_INTERFACE, member, signature, body)

    exported = registered = False
    try:
        bus.export(agent_path, Agent())
        exported = True
        await call("RegisterAgent", "os", [agent_path, "NoInputNoOutput"])
        registered = True
        await call("RequestDefaultAgent", "o", [agent_path])
    except Exception as exc:
        # Let the connection attempt continue; it will report pairing errors.
        _LOGGER.debug("Could not register BlueZ pairing agent: %s", exc)
    else:
        _LOGGER.debug("Temporary BlueZ pairing agent registered for %s", path)
    try:
        yield
    finally:
        if registered:
            with contextlib.suppress(Exception):
                await call("UnregisterAgent", "o", [agent_path])
        if exported:
            bus.unexport(agent_path)
