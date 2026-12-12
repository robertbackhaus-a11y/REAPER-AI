"""Parsing of inventory lines in the form ``sku;quantity``."""

from __future__ import annotations


def parse_line(line: str) -> tuple[str, int]:
    """Split one line into SKU and quantity."""
    sku, _, raw = line.strip().partition(";")
    if not sku:
        raise ValueError("missing sku")
    try:
        quantity = int(raw)
    except ValueError:
        raise ValueError(f"bad quantity for {sku}") from None
    return sku, quantity
