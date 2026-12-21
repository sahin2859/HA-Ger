"""Hager CoAP-like BLE protocol for the EGN400 relay.

Frames are carried on the GATT characteristic ...2672 (write) and answered on
...2673 (indicate).  A frame has the form:

    request:  0x42 <code> <msgid:2> <options> [0xff <payload>]
    response: 0x62 <code> <msgid:2> <options> [0xff <payload>]

Options are CoAP-style delta/length encoded.  Resource id is option 11,
content format is option 12 and query parameters are option 15.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import secrets
import struct
from typing import Iterable

import cbor2

SERVICE_UUID = "aa6310aa-2fdd-11e7-93ae-92361f002671"
RX_CHAR_UUID = "aa6310aa-2fdd-11e7-93ae-92361f002672"
TX_CHAR_UUID = "aa6310aa-2fdd-11e7-93ae-92361f002673"

HEADER_REQUEST = 0x42
HEADER_RESPONSE = 0x62

METHOD_GET = 0x01
METHOD_PUT = 0x03

CODE_2_03_VALID = 0x43
CODE_2_04_CHANGED = 0x44
CODE_2_05_CONTENT = 0x45
CODE_4_01_UNAUTHORIZED = 0x81
CODE_4_12_PRECONDITION_FAILED = 0x8C

# Resource ids (big-endian uint16, encoded as option 11)
RES_AUTH_KEY = 0x0024
RES_LOCALIZE = 0x000F
RES_PHYSICAL_ACTION = 0x0022
RES_OUTPUT_STATE = 0x1080

OPTION_RESOURCE_ID = 11
OPTION_CONTENT_FORMAT = 12
OPTION_QUERY = 15

CONTENT_FORMAT_CBOR = 60
CONTENT_FORMAT_OCTET_STREAM = 42

PAYLOAD_MARKER = 0xFF


class ProtocolError(ValueError):
    """Raised when a frame or payload does not match the Hager protocol."""


@dataclass
class CoapResponse:
    code: int
    msg_id: int
    options: dict[int, bytes] = field(default_factory=dict)
    payload: bytes | None = None

    @property
    def success(self) -> bool:
        """True for 2.xx response codes."""
        return (self.code >> 5) == 2

    @property
    def is_auth_required(self) -> bool:
        """True when the relay asks for the DTS physical-button authentication."""
        return self.code in (CODE_4_01_UNAUTHORIZED, CODE_4_12_PRECONDITION_FAILED)

    @property
    def content_format(self) -> int | None:
        value = self.options.get(OPTION_CONTENT_FORMAT)
        if not value:
            return None
        if len(value) == 1:
            return value[0]
        if len(value) == 2:
            return int.from_bytes(value, "big")
        return int.from_bytes(value, "big")


def new_msg_id() -> int:
    """Return a random non-zero 16-bit message id."""
    return secrets.randbelow(0xFFFF) + 1


def build_frame(
    code: int,
    msg_id: int,
    options: Iterable[tuple[int, bytes]],
    payload: bytes | None = None,
) -> bytes:
    """Encode a request frame."""
    if not 0 <= code <= 0xFF:
        raise ProtocolError(f"invalid code 0x{code:x}")
    if not 0 <= msg_id <= 0xFFFF:
        raise ProtocolError(f"invalid message id 0x{msg_id:x}")

    frame = bytearray(
        [HEADER_REQUEST, code, (msg_id >> 8) & 0xFF, msg_id & 0xFF]
    )
    previous = 0
    for number, value in sorted(
        ((int(number), bytes(value)) for number, value in options),
        key=lambda item: item[0],
    ):
        if number < previous:
            raise ProtocolError("options must be sorted by option number")
        delta = number - previous
        length = len(value)
        if delta > 15:
            raise ProtocolError(f"option delta {delta} is too large")
        if length < 13:
            frame.append((delta << 4) | length)
        elif length < 269:
            frame.append((delta << 4) | 13)
            frame.append(length - 13)
        else:
            if length > 65804:
                raise ProtocolError(f"option value too long: {length}")
            frame.append((delta << 4) | 14)
            frame.extend(struct.pack(">H", length - 269))
        frame.extend(value)
        previous = number

    if payload is not None:
        frame.append(PAYLOAD_MARKER)
        frame.extend(payload)
    return bytes(frame)


def make_request(
    code: int,
    resource: int,
    msg_id: int,
    *,
    query: bytes | None = None,
    payload: bytes | None = None,
) -> bytes:
    """Build a request for a resource, with optional query option and payload."""
    if not 0 <= resource <= 0xFFFF:
        raise ProtocolError(f"invalid resource id 0x{resource:x}")
    options: list[tuple[int, bytes]] = [
        (OPTION_RESOURCE_ID, struct.pack(">H", resource))
    ]
    if query is not None:
        options.append((OPTION_QUERY, bytes(query)))
    return build_frame(code, msg_id, options, payload)


def make_get(
    resource: int, msg_id: int, *, query: bytes | None = None
) -> bytes:
    return make_request(METHOD_GET, resource, msg_id, query=query)


def make_put(
    resource: int,
    msg_id: int,
    *,
    query: bytes | None = None,
    payload: bytes | None = None,
) -> bytes:
    return make_request(
        METHOD_PUT, resource, msg_id, query=query, payload=payload
    )


def parse_frame(data: bytes | bytearray | memoryview) -> CoapResponse:
    """Parse a response frame received from the TX/indicate characteristic."""
    data = bytes(data)
    if len(data) < 4:
        raise ProtocolError(f"frame too short ({len(data)} bytes)")
    if data[0] != HEADER_RESPONSE:
        raise ProtocolError(
            f"unexpected frame header 0x{data[0]:02x} (expected 0x62)"
        )

    code = data[1]
    msg_id = int.from_bytes(data[2:4], "big")
    index = 4
    option_number = 0
    options: dict[int, bytes] = {}

    while index < len(data):
        first = data[index]
        index += 1
        if first == PAYLOAD_MARKER:
            return CoapResponse(
                code=code,
                msg_id=msg_id,
                options=options,
                payload=bytes(data[index:]),
            )

        delta = first >> 4
        length = first & 0x0F
        if delta == 13:
            if index >= len(data):
                raise ProtocolError("truncated option delta")
            delta = data[index] + 13
            index += 1
        elif delta == 14:
            if index + 2 > len(data):
                raise ProtocolError("truncated option delta")
            delta = int.from_bytes(data[index:index + 2], "big") + 269
            index += 2
        elif delta == 15:
            raise ProtocolError("invalid option delta 15")

        if length == 13:
            if index >= len(data):
                raise ProtocolError("truncated option length")
            length = data[index] + 13
            index += 1
        elif length == 14:
            if index + 2 > len(data):
                raise ProtocolError("truncated option length")
            length = int.from_bytes(data[index:index + 2], "big") + 269
            index += 2
        elif length == 15:
            raise ProtocolError("invalid option length 15")

        option_number += delta
        if index + length > len(data):
            raise ProtocolError("truncated option value")
        options[option_number] = bytes(data[index:index + length])
        index += length

    return CoapResponse(code=code, msg_id=msg_id, options=options, payload=None)


def output_query(channel: int) -> bytes:
    """Query option for GET/PUT /device/outputState: param 0, 0-based channel."""
    if not 0 <= channel <= 0xFF:
        raise ProtocolError(f"invalid channel index {channel}")
    return bytes([0x00, channel])


def physical_action_query(timeout_seconds: int) -> bytes:
    """Query option for the physical-action request: param 0, uint16 timeout."""
    if not 0 <= timeout_seconds <= 0xFFFF:
        raise ProtocolError(f"invalid timeout {timeout_seconds}")
    return bytes([0x00]) + struct.pack(">H", timeout_seconds)


def encode_auth_key(key: str) -> bytes:
    """CBOR text string of the 6-byte smartphone authentication key."""
    try:
        encoded = key.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ProtocolError("authentication key must be ASCII") from exc
    if len(encoded) != 6:
        raise ProtocolError(
            f"authentication key must be exactly 6 ASCII characters (got {len(encoded)} bytes)"
        )
    return cbor2.dumps(key)


def encode_output_state(on: bool) -> bytes:
    """CBOR integer payload for PUT /device/outputState (1 = ON, 0 = OFF)."""
    return b"\x01" if on else b"\x00"


def parse_output_states(payload: bytes | bytearray) -> list[bool]:
    """Decode the CBOR output-state payload into a list of ON/OFF booleans.

    The relay returns either one integer (with query) or an array of integers
    (without query).  States 1, 3 and 5 are ON; states 0, 2 and 4 are OFF.
    """
    if not payload:
        raise ProtocolError("empty output state payload")
    try:
        value = cbor2.loads(bytes(payload))
    except Exception as exc:
        raise ProtocolError(f"invalid CBOR output state: {exc}") from exc

    if isinstance(value, bool):
        raise ProtocolError("unexpected boolean in output state payload")
    if isinstance(value, int):
        values = [value]
    elif isinstance(value, (list, tuple)):
        values = list(value)
    else:
        raise ProtocolError(
            f"unexpected output state type {type(value).__name__}"
        )
    if not values:
        raise ProtocolError("empty output state array")

    states: list[bool] = []
    for item in values:
        if isinstance(item, bool) or not isinstance(item, int):
            raise ProtocolError(f"invalid output state value {item!r}")
        if not 0 <= item <= 5:
            raise ProtocolError(f"unknown output state {item}")
        states.append(bool(item & 1))
    return states


def parse_bool_payload(payload: bytes | bytearray | None) -> bool:
    """Decode a CBOR boolean/integer payload (used by physical action reply)."""
    if not payload:
        raise ProtocolError("empty boolean payload")
    try:
        value = cbor2.loads(bytes(payload))
    except Exception as exc:
        raise ProtocolError(f"invalid CBOR boolean: {exc}") from exc
    if isinstance(value, (list, tuple)):
        if len(value) != 1:
            raise ProtocolError("unexpected boolean array")
        value = value[0]
    return bool(value)
