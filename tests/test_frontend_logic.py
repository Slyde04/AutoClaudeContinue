from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class FrontendLogicTests(unittest.TestCase):
    """Run the pure frontend decision tests with Node's built-in test runner."""

    def test_node_frontend_logic_suite(self):
        if not NODE:
            self.skipTest("node is not available")
        proc = subprocess.run(
            [NODE, "--test", str(ROOT / "tests" / "frontend_logic.test.js")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"frontend logic tests failed:\n{proc.stdout}\n{proc.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
