"""Existing configuration presentation logic."""

from __future__ import annotations


def describe_config(config: dict) -> str:
    """Return the stable summary used by the existing CLI."""
    return f"keys: {len(config)}"
