import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ReportCliTests(unittest.TestCase):
    def test_text_report_is_stable(self):
        result = subprocess.run(
            [sys.executable, "report_cli.py", "sample_transactions.json"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "books: 15.00\ngames: 12.00\n")

    def test_amount_formatting_is_stable(self):
        from report_cli import format_amount
        from decimal import Decimal

        self.assertEqual(format_amount(Decimal("2")), "2.00")


if __name__ == "__main__":
    unittest.main()
