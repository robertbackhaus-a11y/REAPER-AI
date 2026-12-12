"""Text report of stock levels."""

from __future__ import annotations

from .store import Store


def summary(store: Store) -> str:
    lines = [f"{sku}: {store.level(sku)}" for sku in store.skus()]
    total = sum(store.level(sku) for sku in store.skus())
    lines.append(f"total: {total}")
    return "\n".join(lines)
