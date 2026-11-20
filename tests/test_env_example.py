#!/usr/bin/env python3
"""Encoding test for .env.example — no BOM, ASCII only."""
from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestEnvExampleEncoding(unittest.TestCase):
    def test_no_bom_and_ascii_only(self):
        data = (REPO_ROOT / ".env.example").read_bytes()
        self.assertNotEqual(data[:3], b"\xef\xbb\xbf", "file must not start with a UTF-8 BOM")
        data.decode("ascii")  # raises if any non-ASCII byte is present


if __name__ == "__main__":
    unittest.main()
