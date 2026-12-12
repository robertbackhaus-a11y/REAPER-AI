"""Exception types of the inventory package."""


class StockError(Exception):
    """Base class for stock problems."""


class UnknownSku(StockError):
    """Raised when an SKU is not in the store."""
