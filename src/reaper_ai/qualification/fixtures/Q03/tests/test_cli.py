from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def test_show_keeps_existing_output_contract(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "configtool", "show", "sample.json"],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("keys: 3\n", result.stdout)


if __name__ == "__main__":
    unittest.main()
