"""Load the transaction input consumed by the report CLI."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path


def load_transactions(path: str | Path) -> list[dict[str, object]]:
    """Return normalized transaction mappings from a JSON list."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("transaction input must be a JSON list")
    transactions: list[dict[str, object]] = []
    for record in payload:
        if not isinstance(record, dict):
            raise ValueError("each transaction must be an object")
        category = record.get("category")
        amount = record.get("amount")
        if not isinstance(category, str) or not category:
            raise ValueError("transaction category must be a non-empty string")
        if not isinstance(amount, (int, float, str)):
            raise ValueError("transaction amount must be numeric")
        transactions.append({"category": category, "amount": Decimal(str(amount))})
    return transactions
