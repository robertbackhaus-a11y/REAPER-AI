"""Configuration-file loading."""

from __future__ import annotations

import json
from pathlib import Path


def load_config(path: str) -> dict:
    """Load one JSON object from *path*."""
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("configuration must be a JSON object")
    return value
