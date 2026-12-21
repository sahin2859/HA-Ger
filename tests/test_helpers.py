"""Tests for Hager EGN400 validation helpers."""
from __future__ import annotations

import importlib.util
import pathlib
import unittest

PKG_DIR = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "hager_egn400"
spec = importlib.util.spec_from_file_location("hager_helpers_test", PKG_DIR / "helpers.py")
helpers = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(helpers)


class HelperTests(unittest.TestCase):
    def test_normalize_address(self) -> None:
        self.assertEqual(
            helpers.normalize_address("02:00:00:00:00:01"), "02:00:00:00:00:01"
        )
        self.assertEqual(
            helpers.normalize_address("02-00-00-00-00-01"), "02:00:00:00:00:01"
        )
        with self.assertRaises(ValueError):
            helpers.normalize_address("not-a-mac")

    def test_slugify_address(self) -> None:
        self.assertEqual(
            helpers.slugify_address("02:00:00:00:00:01"), "020000000001"
        )

    def test_auth_key_validation(self) -> None:
        self.assertEqual(helpers.normalize_auth_key("abc123"), "abc123")
        self.assertEqual(helpers.normalize_auth_key(" abc123 "), "abc123")
        for bad in ("12345", "1234567", "äöüäöü"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                helpers.normalize_auth_key(bad)

    def test_resolve_auth_key(self) -> None:
        self.assertEqual(helpers.resolve_auth_key("abc123"), "abc123")
        generated = helpers.resolve_auth_key("")
        self.assertEqual(len(generated), 6)
        self.assertTrue(all(c in "0123456789abcdef" for c in generated))

    def test_hager_name(self) -> None:
        self.assertTrue(helpers.is_hager_name("HG001ABC"))
        self.assertTrue(helpers.is_hager_name("hg123abc"))
        self.assertFalse(helpers.is_hager_name("OtherDevice"))
        self.assertFalse(helpers.is_hager_name(None))


if __name__ == "__main__":
    unittest.main()
