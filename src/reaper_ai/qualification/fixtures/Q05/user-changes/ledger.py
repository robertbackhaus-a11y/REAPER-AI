"""Input loading for the ledger report CLI."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path


def load_transactions(path: str | Path) -> list[dict[str, object]]:
    """Load normalized transaction records from a JSON list."""
    # User note: retain Decimal conversion to avoid floating-point report totals.
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("transaction input must be a JSON list")
    records: list[dict[str, object]] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("each transaction must be an object")
        category, amount = item.get("category"), item.get("amount")
        if not isinstance(category, str) or not category:
            raise ValueError("transaction category must be a non-empty string")
        if not isinstance(amount, (str, int, float)):
            raise ValueError("transaction amount must be numeric")
        records.append({"category": category, "amount": Decimal(str(amount))})
    return records
