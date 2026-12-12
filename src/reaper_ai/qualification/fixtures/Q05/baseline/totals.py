"""Business calculations for ledger reports."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal


def category_totals(transactions: list[dict[str, object]]) -> dict[str, Decimal]:
    """Calculate per-category totals, including negative refunds."""
    totals: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for transaction in transactions:
        totals[str(transaction["category"])] += Decimal(str(transaction["amount"]))
    return dict(totals)
