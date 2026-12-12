"""In-memory stock levels."""

from __future__ import annotations

from .errors import StockError, UnknownSku


class Store:
    def __init__(self) -> None:
        self._levels: dict[str, int] = {}

    def add(self, sku: str, quantity: int) -> None:
        if quantity < 0:
            raise StockError(f"negative quantity for {sku}")
        self._levels[sku] = self._levels.get(sku, 0) + quantity

    def remove(self, sku: str, quantity: int) -> None:
        if sku not in self._levels:
            raise UnknownSku(sku)
        if quantity > self._levels[sku]:
            raise StockError(f"not enough {sku}")
        self._levels[sku] -= quantity

    def level(self, sku: str) -> int:
        return self._levels.get(sku, 0)

    def skus(self) -> list[str]:
        return sorted(self._levels)
