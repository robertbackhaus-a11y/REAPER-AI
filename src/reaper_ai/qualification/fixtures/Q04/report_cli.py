"""Command-line entry point for ledger reports."""

from __future__ import annotations

import argparse
from decimal import Decimal

from ledger import load_transactions
from totals import category_totals


def format_amount(amount: Decimal) -> str:
    return f"{amount:.2f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print category totals from transactions")
    parser.add_argument("input", help="JSON transaction file")
    args = parser.parse_args(argv)
    for category, amount in sorted(category_totals(load_transactions(args.input)).items()):
        print(f"{category}: {format_amount(amount)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
