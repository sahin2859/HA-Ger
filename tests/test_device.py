"""Tests for the Hager EGN400 device/auth logic using a fake BLE client."""
from __future__ import annotations

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
import logging
import pathlib
import sys
import types
import unittest
from unittest.mock import patch

import cbor2

PKG_DIR = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "hager_egn400"
_PACKAGE = "hager_egn400_testpkg"


def _load_module(name: str):
    pkg = sys.modules.get(_PACKAGE)
    if pkg is None:
        pkg = types.ModuleType(_PACKAGE)
        pkg.__path__ = [str(PKG_DIR)]  # type: ignore[attr-defined]
        pkg.__package__ = _PACKAGE
        sys.modules[_PACKAGE] = pkg
    full_name = f"{_PACKAGE}.{name}"
    if full_name in sys.modules:
        return sys.modules[full_name]
    spec = spec_from_file_location(full_name, PKG_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    return module


protocol = _load_module("protocol")
device_module = _load_module("device")


def parse_request(frame: bytes) -> dict:
    if frame[0] != 0x42:
        raise ValueError("not a request frame")
    code = frame[1]
    msgid = int.from_bytes(frame[2:4], "big")
    index = 4
    number = 0
    options: dict[int, bytes] = {}
    payload = None
    while index < len(frame):
        first = frame[index]
        index += 1
        if first == 0xFF:
            payload = bytes(frame[index:])
            break
        delta = first >> 4
        length = first & 0x0F
        number += delta
        options[number] = bytes(frame[index:index + length])
        index += length
    return {
        "code": code,
        "msgid": msgid,
        "resource": int.from_bytes(options[11], "big"),
        "query": options.get(15),
        "payload": payload,
    }


def make_response(
    code: int,
    msgid: int,
    payload: bytes | None = None,
    content_format: int | None = None,
) -> bytes:
    out = bytearray([0x62, code, (msgid >> 8) & 0xFF, msgid & 0xFF])
    if content_format is not None:
        out.append(0xC1)  # option 12, length 1
        out.append(content_format)
    if payload is not None:
        out.append(0xFF)
        out.extend(payload)
    return bytes(out)


class FakeCharacteristic:
    properties = ("write",)


class FakeServices:
    def get_characteristic(self, uuid):
        return FakeCharacteristic()


class FakeClient:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.is_connected = False
        self.services = FakeServices()
        self.notify_callback = None
        self.writes: list[tuple[str, bytes, bool]] = []
        self.requests: list[dict] = []

    async def start_notify(self, uuid, callback) -> None:
        self.notify_callback = callback
        self.is_connected = True

    async def write_gatt_char(self, uuid, data, response=True) -> None:
        frame = bytes(data)
        self.writes.append((uuid, frame, response))
        request = parse_request(frame)
        self.requests.append(request)
        response_frame = self.handler(self, request)
        if response_frame is not None:
            asyncio.get_running_loop().call_soon(self._deliver, response_frame)

    def _deliver(self, frame: bytes) -> None:
        if self.notify_callback is not None:
            self.notify_callback(None, bytearray(frame))

    async def disconnect(self) -> None:
        self.is_connected = False


class DeviceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.handler = None
        self.client: FakeClient | None = None

        async def fake_establish(ble_device, disconnected_callback, name):
            self.client = FakeClient(self.handler)
            return self.client

        patcher = patch.object(
            device_module, "establish_connection_with_pairing", new=fake_establish
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_device(self, on_auth_wait=None):
        return device_module.HagerEgn400(
            ble_device=types.SimpleNamespace(address="02:00:00:00:00:01"),
            auth_key="abc123",
            channels=4,
            physical_action_timeout=30,
            on_auth_wait=on_auth_wait,
            log=logging.getLogger("test"),
        )

    async def test_read_write_and_auth_key(self) -> None:
        state = [0, 1, 0, 3]

        def handler(client, request):
            if request["resource"] == protocol.RES_AUTH_KEY:
                return make_response(0x43, request["msgid"])
            if request["resource"] == protocol.RES_OUTPUT_STATE:
                if request["code"] == protocol.METHOD_GET:
                    channel = request["query"][1]
                    return make_response(
                        0x45,
                        request["msgid"],
                        cbor2.dumps([state[channel]]),
                        60,
                    )
                channel = request["query"][1]
                state[channel] = request["payload"][0]
                return make_response(0x44, request["msgid"])
            raise AssertionError(request)

        self.handler = handler
        device = self.make_device()
        await device.connect()
        self.assertTrue(device.is_connected)
        assert self.client is not None

        auth_requests = [
            r for r in self.client.requests if r["resource"] == protocol.RES_AUTH_KEY
        ]
        self.assertEqual(len(auth_requests), 1)
        self.assertEqual(
            auth_requests[0]["payload"], protocol.encode_auth_key("abc123")
        )

        self.assertEqual(
            await device.read_all_channels(), [False, True, False, True]
        )
        self.assertEqual(await device.set_channel(1, False), False)
        self.assertEqual(state, [0, 0, 0, 3])

        last = self.client.requests[-1]
        self.assertEqual(last["resource"], protocol.RES_OUTPUT_STATE)
        self.assertEqual(last["query"], bytes([0x00, 0x01]))
        self.assertEqual(last["payload"], b"\x00")

        await device.disconnect()
        self.assertFalse(device.is_connected)

    async def test_physical_button_authentication(self) -> None:
        waiting: list[bool] = []
        phase = {"confirmed": False, "localize": []}

        def handler(client, request):
            if request["resource"] == protocol.RES_AUTH_KEY:
                return make_response(
                    0x43 if phase["confirmed"] else 0x81, request["msgid"]
                )
            if request["resource"] == protocol.RES_LOCALIZE:
                phase["localize"].append(request["payload"])
                return make_response(0x44, request["msgid"])
            if request["resource"] == protocol.RES_PHYSICAL_ACTION:
                self.assertEqual(
                    request["query"], protocol.physical_action_query(30)
                )
                phase["confirmed"] = True
                return make_response(
                    0x44, request["msgid"], b"\x01", protocol.CONTENT_FORMAT_OCTET_STREAM
                )
            if request["resource"] == protocol.RES_OUTPUT_STATE:
                return make_response(
                    0x45, request["msgid"], cbor2.dumps([1]), 60
                )
            raise AssertionError(request)

        self.handler = handler
        device = self.make_device(on_auth_wait=lambda w, t: waiting.append(w))
        await device.connect()
        assert self.client is not None

        self.assertEqual(waiting, [True, False])
        self.assertEqual(phase["localize"], [b"\x01", b"\x00"])
        self.assertEqual(
            [r["resource"] for r in self.client.requests[:4]],
            [
                protocol.RES_AUTH_KEY,
                protocol.RES_LOCALIZE,
                protocol.RES_PHYSICAL_ACTION,
                protocol.RES_LOCALIZE,
            ],
        )
        self.assertTrue(await device.read_channel(0))

    async def test_physical_button_timeout_leaves_localize_on(self) -> None:
        waiting: list[bool] = []
        localize: list[bytes | None] = []

        def handler(client, request):
            if request["resource"] == protocol.RES_AUTH_KEY:
                return make_response(0x81, request["msgid"])
            if request["resource"] == protocol.RES_LOCALIZE:
                localize.append(request["payload"])
                return make_response(0x44, request["msgid"])
            if request["resource"] == protocol.RES_PHYSICAL_ACTION:
                return make_response(
                    0x44, request["msgid"], b"\x00", protocol.CONTENT_FORMAT_OCTET_STREAM
                )
            raise AssertionError(request)

        self.handler = handler
        device = self.make_device(on_auth_wait=lambda w, t: waiting.append(w))
        with self.assertRaises(device_module.AuthenticationFailed):
            await device.connect()
        self.assertEqual(waiting, [True, False])
        self.assertEqual(localize, [b"\x01"])

    async def test_reauthentication_on_get(self) -> None:
        auth_count = 0
        get_count = 0

        def handler(client, request):
            nonlocal auth_count, get_count
            if request["resource"] == protocol.RES_AUTH_KEY:
                auth_count += 1
                return make_response(0x43, request["msgid"])
            if request["resource"] == protocol.RES_OUTPUT_STATE:
                get_count += 1
                if get_count == 1:
                    return make_response(0x81, request["msgid"])
                return make_response(
                    0x45, request["msgid"], cbor2.dumps([1]), 60
                )
            raise AssertionError(request)

        self.handler = handler
        device = self.make_device()
        await device.connect()
        self.assertTrue(await device.read_channel(0))
        self.assertEqual(auth_count, 2)
        self.assertEqual(get_count, 2)


if __name__ == "__main__":
    unittest.main()
