"""Validation and small helpers for the Hager EGN400 integration."""

from __future__ import annotations

import re
import secrets

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}([:\-][0-9A-Fa-f]{2}){5}$")
_HAGER_NAME_RE = re.compile(r"^HG\d{3}", re.IGNORECASE)


def normalize_address(value: str | None) -> str:
    """Validate and normalize a Bluetooth MAC address."""
    text = str(value or "").strip()
    if not _MAC_RE.match(text):
        raise ValueError(
            f"invalid Bluetooth address {value!r}; expected XX:XX:XX:XX:XX:XX"
        )
    return text.replace("-", ":").upper()


def slugify_address(address: str) -> str:
    """Return a lower-case identifier safe for unique ids and topics."""
    return re.sub(r"[^a-z0-9]", "", address.lower())


def normalize_auth_key(value: str | None) -> str:
    """Validate a 6-character ASCII authentication key."""
    key = str(value or "").strip()
    try:
        encoded = key.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("authentication key must be ASCII") from exc
    if len(encoded) != 6:
        raise ValueError(
            "authentication key must be exactly 6 ASCII characters (for example abc123)"
        )
    return key


def resolve_auth_key(value: str | None) -> str:
    """Return a valid key; an empty value generates a new random key."""
    key = str(value or "").strip()
    if not key:
        return secrets.token_hex(3)
    return normalize_auth_key(key)


def is_hager_name(name: str | None) -> bool:
    """Return True for names like HG001ABC."""
    return bool(name and _HAGER_NAME_RE.match(str(name).strip()))
