import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ReportCliTests(unittest.TestCase):
    def test_cli_reports_refunds_as_reductions(self):
        result = subprocess.run(
            [sys.executable, "report_cli.py", "sample_transactions.json"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("books: 15.00", result.stdout)
        self.assertIn("games: 12.00", result.stdout)

    def test_existing_amount_formatting_is_stable(self):
        from report_cli import format_amount

        self.assertEqual(format_amount(__import__("decimal").Decimal("2")), "2.00")


if __name__ == "__main__":
    unittest.main()
