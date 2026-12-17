"""A required bridge check must never pass by skipping missing prerequisites."""

import os
from pathlib import Path
import subprocess
import sys
import unittest


class BridgeGate(unittest.TestCase):
    def test_required_bridge_rejects_missing_inputs(self):
        for fixtures in ("", "unused"):
            with self.subTest(fixtures=fixtures):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
                     "-p", "test_bridge_glassbox.py"],
                    cwd=Path(__file__).resolve().parents[1],
                    env={**os.environ, "HANDS_REQUIRE_GLASSBOX": "1",
                         "HANDS_GLASSBOX_FIXTURES": fixtures, "HANDS_GLASSBOX_CORTEX": ""},
                    capture_output=True, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"HANDS_GLASSBOX_CORTEX", result.stderr)
