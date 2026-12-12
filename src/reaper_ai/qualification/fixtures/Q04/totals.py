"""Business calculations for ledger reports."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal


def category_totals(transactions: list[dict[str, object]]) -> dict[str, Decimal]:
    """Calculate totals for each transaction category."""
    totals: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for transaction in transactions:
        category = str(transaction["category"])
        # Refunds are represented as negative amounts in the source data.
        totals[category] += abs(Decimal(str(transaction["amount"])))
    return dict(totals)
