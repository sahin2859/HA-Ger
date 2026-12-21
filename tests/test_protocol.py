"""Protocol tests against frames captured from the Hager Mood app."""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

import cbor2

PKG_DIR = (
    pathlib.Path(__file__).resolve().parents[1]
    / "custom_components"
    / "hager_egn400"
)
_spec = importlib.util.spec_from_file_location(
    "hager_protocol_test", PKG_DIR / "protocol.py"
)
assert _spec is not None and _spec.loader is not None
protocol = importlib.util.module_from_spec(_spec)
sys.modules["hager_protocol_test"] = protocol
_spec.loader.exec_module(protocol)


class RequestEncodingTests(unittest.TestCase):
    def test_get_channel_1_capture(self) -> None:
        frame = protocol.make_get(
            protocol.RES_OUTPUT_STATE, 0x719B, query=protocol.output_query(1)
        )
        self.assertEqual(frame.hex(), "4201719bb21080420001")

    def test_put_channel_1_on_capture(self) -> None:
        frame = protocol.make_put(
            protocol.RES_OUTPUT_STATE,
            0x5591,
            query=protocol.output_query(0),
            payload=protocol.encode_output_state(True),
        )
        self.assertEqual(frame.hex(), "42035591b21080420000ff01")

    def test_put_channel_1_off(self) -> None:
        frame = protocol.make_put(
            protocol.RES_OUTPUT_STATE,
            0x5591,
            query=protocol.output_query(0),
            payload=protocol.encode_output_state(False),
        )
        self.assertEqual(frame.hex(), "42035591b21080420000ff00")

    def test_put_channels_2_to_4(self) -> None:
        expected = {
            1: "42035591b21080420001ff01",
            2: "42035591b21080420002ff01",
            3: "42035591b21080420003ff01",
        }
        for channel, hex_frame in expected.items():
            with self.subTest(channel=channel):
                frame = protocol.make_put(
                    protocol.RES_OUTPUT_STATE,
                    0x5591,
                    query=protocol.output_query(channel),
                    payload=protocol.encode_output_state(True),
                )
                self.assertEqual(frame.hex(), hex_frame)

    def test_auth_key_frame(self) -> None:
        frame = protocol.make_put(
            protocol.RES_AUTH_KEY,
            0xDA40,
            payload=protocol.encode_auth_key("abc123"),
        )
        self.assertEqual(frame.hex(), "4203da40b20024ff66616263313233")

    def test_localize_on_capture(self) -> None:
        frame = protocol.make_put(
            protocol.RES_LOCALIZE, 0xE55D, payload=b"\x01"
        )
        self.assertEqual(frame.hex(), "4203e55db2000fff01")

    def test_localize_off(self) -> None:
        frame = protocol.make_put(
            protocol.RES_LOCALIZE, 0xE55D, payload=b"\x00"
        )
        self.assertEqual(frame.hex(), "4203e55db2000fff00")

    def test_physical_action_capture(self) -> None:
        frame = protocol.make_put(
            protocol.RES_PHYSICAL_ACTION,
            0xADCF,
            query=protocol.physical_action_query(30),
        )
        self.assertEqual(frame.hex(), "4203adcfb200224300001e")

    def test_auth_key_length_is_validated(self) -> None:
        with self.assertRaises(protocol.ProtocolError):
            protocol.encode_auth_key("12345")
        with self.assertRaises(protocol.ProtocolError):
            protocol.encode_auth_key("1234567")


class ResponseParsingTests(unittest.TestCase):
    def test_parse_get_response(self) -> None:
        response = protocol.parse_frame(
            bytes.fromhex("6245719bc13cff8100")
        )
        self.assertEqual(response.code, protocol.CODE_2_05_CONTENT)
        self.assertEqual(response.msg_id, 0x719B)
        self.assertTrue(response.success)
        self.assertFalse(response.is_auth_required)
        self.assertEqual(response.content_format, 60)
        self.assertEqual(response.payload, bytes.fromhex("8100"))
        self.assertEqual(
            protocol.parse_output_states(response.payload), [False]
        )

    def test_parse_put_response_without_payload(self) -> None:
        response = protocol.parse_frame(bytes.fromhex("62445591"))
        self.assertEqual(response.code, protocol.CODE_2_04_CHANGED)
        self.assertEqual(response.msg_id, 0x5591)
        self.assertTrue(response.success)
        self.assertIsNone(response.payload)

    def test_parse_all_channels_response(self) -> None:
        response = protocol.parse_frame(
            bytes.fromhex("62454dc7c13cff8400000000")
        )
        self.assertEqual(
            protocol.parse_output_states(response.payload), [False] * 4
        )

    def test_state_mapping(self) -> None:
        on_states = {1, 3, 5}
        for state in range(6):
            with self.subTest(state=state):
                payload = cbor2.dumps([state])
                self.assertEqual(
                    protocol.parse_output_states(payload),
                    [state in on_states],
                )

    def test_parse_physical_action_true_capture(self) -> None:
        response = protocol.parse_frame(
            bytes.fromhex("6244adcfc12aff01")
        )
        self.assertEqual(response.code, protocol.CODE_2_04_CHANGED)
        self.assertEqual(response.content_format, 42)
        self.assertTrue(protocol.parse_bool_payload(response.payload))

    def test_parse_physical_action_false(self) -> None:
        response = protocol.parse_frame(bytes.fromhex("6244adcfc12aff00"))
        self.assertFalse(protocol.parse_bool_payload(response.payload))

    def test_auth_required_codes(self) -> None:
        for code in (0x81, 0x8C):
            response = protocol.CoapResponse(code=code, msg_id=1)
            self.assertFalse(response.success)
            self.assertTrue(response.is_auth_required)
        for code in (0x43, 0x44, 0x45):
            response = protocol.CoapResponse(code=code, msg_id=1)
            self.assertTrue(response.success)
            self.assertFalse(response.is_auth_required)

    def test_parse_unknown_structure(self) -> None:
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_frame(b"")
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_frame(bytes.fromhex("4201"))  # request header
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_output_states(cbor2.dumps([6]))
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_bool_payload(b"")

    def test_auth_response_capture(self) -> None:
        response = protocol.parse_frame(bytes.fromhex("6281da40"))
        self.assertTrue(response.is_auth_required)


if __name__ == "__main__":
    unittest.main()
