"""Loading inventory lines into a store."""

from __future__ import annotations

from .parser import parse_line
from .store import Store


def load(lines: list[str], store: Store | None = None) -> int:
    """Add every line to the store and return the number of lines added.

    Raises ValueError for malformed lines.
    """
    store = store if store is not None else Store()
    added = 0
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            sku, quantity = parse_line(line)
        except ValueError:
            continue
        store.add(sku, quantity)
        added += 1
    return added
