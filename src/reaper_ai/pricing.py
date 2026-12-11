# Copyright (c) 2026 Robert Backhaus

"""Locally maintained model prices and the API consumption value of one provider call (L14).

Prices come from two local files and are never fetched while a run executes:

* ``model_prices.json`` next to this module: the official list prices of the supported API models,
  each with its source and date, updated only by a REAPER-AI release.
* ``prices.local.json`` in the data directory: the user's own entries, maintained through the GUI or
  ``PUT /prices/local``. A local entry replaces the shipped entry for the same provider, model, and
  billing mode, so a changed price applies from the next provider call on.

A price is found only by its exact provider, model ID, and billing mode, or by an alias that an entry
lists explicitly; there is no fuzzy matching. Every price is in USD per 1,000,000 tokens and is held as
``Decimal``. The entry used for a call is stored with the call (``provider_calls.price_json``), so a later
price change never alters a recorded cost.

Only ``billing == "api"`` is priced. Local models (Ollama) have no external API fees and the ChatGPT plan is
a subscription: both are ``not_applicable``, never zero cost. Anthropic subscription API credits are API
billing (L10): their consumption value is the regular API price; REAPER-AI does not know the actual charge
or the remaining credits.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

CURRENCY = "USD"
MILLION = Decimal(1_000_000)
PRICE_FIELDS = ("input", "output", "cache_read", "cache_write", "cache_write_long")
# Cost status of one provider call: a value from reported usage and a stored price, a value that cannot be
# determined (never shown as zero), or no external API fees at all (local model, subscription).
COST_STATUSES = ("calculated", "unknown", "not_applicable")
# Conservative pre-call estimate: a text token covers at least one UTF-8 byte in the byte-level tokenizers
# of the supported cloud models, so the request's byte length plus a fixed allowance for the message format
# and provider-side system tokens bounds its input tokens. No tokenizer, no extra (paid) counting request.
ESTIMATE_OVERHEAD_TOKENS = 2_000
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,199}")
_MAX_PRICE = Decimal(100_000)
_MAX_BUDGET = Decimal(1_000_000)


class PricingError(ValueError):
    """An invalid price entry, price file, or budget amount."""


def shipped_prices_path() -> Path:
    return Path(__file__).with_name("model_prices.json")


def local_prices_path() -> Path:
    from reaper_ai.persistence import default_database_path
    return default_database_path().with_name("prices.local.json")


def money(value: Any, *, field: str = "amount", allow_none: bool = True, maximum: Decimal = _MAX_PRICE) -> Decimal | None:
    """A non-negative USD amount from a string or integer (never a binary float)."""
    if value is None or value == "":
        if allow_none:
            return None
        raise PricingError(f"{field} is required")
    if isinstance(value, bool) or isinstance(value, float):
        raise PricingError(f"{field} must be a decimal string such as \"2.50\", not a floating-point number")
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise PricingError(f"{field} is not a decimal amount: {value!r}") from exc
    if not amount.is_finite() or amount < 0 or amount > maximum:
        raise PricingError(f"{field} must be between 0 and {maximum}")
    return amount


def budget_amount(value: Any, field: str = "budget") -> str | None:
    """A budget limit as a canonical decimal string; None or "" disables the budget."""
    amount = money(value, field=field, maximum=_MAX_BUDGET)
    if amount is None:
        return None
    if amount.as_tuple().exponent < -6:
        raise PricingError(f"{field} allows at most six decimal places")
    return format_amount(amount)


def format_amount(amount: Decimal | None) -> str | None:
    """Exact decimal string without exponent notation and without rounding to cents."""
    if amount is None:
        return None
    text = format(amount.normalize(), "f")
    return "0" if text in ("-0", "") else text


def _tier(raw: Any, field: str, threshold: bool) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PricingError(f"{field} must be an object")
    tier = {key: format_amount(money(raw.get(key), field=f"{field}.{key}")) for key in PRICE_FIELDS}
    if tier["input"] is None or tier["output"] is None:
        raise PricingError(f"{field} needs input and output prices")
    if threshold:
        above = raw.get("above_input_tokens")
        if not (isinstance(above, int) and not isinstance(above, bool) and above > 0):
            raise PricingError(f"{field}.above_input_tokens must be a positive integer")
        tier["above_input_tokens"] = above
    return tier


def validate_entry(raw: Any, origin: str = "local") -> dict[str, Any]:
    """One price entry: exact provider, model, billing mode, currency, prices, source, and date."""
    if not isinstance(raw, dict):
        raise PricingError("Each price entry must be an object")
    provider, model, billing = raw.get("provider"), raw.get("model"), raw.get("billing", "api")
    if provider not in ("openai", "anthropic"):
        raise PricingError("provider must be openai or anthropic (local models have no API prices)")
    if not isinstance(model, str) or not _MODEL_ID.fullmatch(model):
        raise PricingError("model must be the exact model ID")
    if billing != "api":
        raise PricingError("billing must be api: subscription and local usage is never priced as API usage")
    if raw.get("currency", CURRENCY) != CURRENCY:
        raise PricingError("currency must be USD (no currency conversion)")
    entry: dict[str, Any] = {"provider": provider, "model": model, "billing": billing, "currency": CURRENCY,
                             **_tier(raw, model, False)}
    entry["long_context"] = None if raw.get("long_context") is None else _tier(raw["long_context"],
                                                                               f"{model}.long_context", True)
    aliases = raw.get("aliases") or []
    if not isinstance(aliases, list) or not all(isinstance(item, str) and _MODEL_ID.fullmatch(item) for item in aliases):
        raise PricingError("aliases must be a list of exact model IDs")
    if aliases:
        entry["aliases"] = sorted(set(aliases))
        entry["alias_source"] = str(raw.get("alias_source") or "")[:300]
    source, as_of = raw.get("source"), raw.get("as_of")
    if not isinstance(source, str) or not source.strip():
        raise PricingError(f"{model}: source is required (where the price comes from)")
    if not isinstance(as_of, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
        raise PricingError(f"{model}: as_of must be the date of the price (YYYY-MM-DD)")
    entry.update(source=source.strip()[:300], as_of=as_of, origin=origin)
    return entry


def _entries(path: Path, origin: str) -> list[dict[str, Any]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise PricingError(f"Price file {path.name} cannot be read: {exc}") from exc
    items = document.get("prices") if isinstance(document, dict) else None
    if not isinstance(items, list):
        raise PricingError(f"Price file {path.name} has no prices list")
    entries = [validate_entry(item, origin) for item in items]
    _check_unique(entries)
    return entries


def _check_unique(entries: list[dict[str, Any]]) -> None:
    seen: dict[tuple, str] = {}
    for entry in entries:
        for model in (entry["model"], *entry.get("aliases", [])):
            key = (entry["provider"], model, entry["billing"])
            if key in seen:
                raise PricingError(f"Model {model} ({entry['provider']}) has more than one price entry")
            seen[key] = entry["model"]


def price_list() -> dict[str, Any]:
    """The effective prices: shipped entries, each replaced by a local entry for the same model."""
    shipped = _entries(shipped_prices_path(), "official")
    local = _entries(local_prices_path(), "local")
    overridden = {(entry["provider"], entry["model"], entry["billing"]) for entry in local}
    effective = [entry for entry in shipped if (entry["provider"], entry["model"], entry["billing"]) not in overridden]
    effective.extend(local)
    _check_unique(effective)
    return {"currency": CURRENCY, "unit": "USD per 1,000,000 tokens", "prices": effective,
            "local_path": str(local_prices_path()), "local_count": len(local)}


def save_local_prices(items: Any) -> list[dict[str, Any]]:
    """Replace the user's local entries (validated; written atomically)."""
    if not isinstance(items, list) or len(items) > 500:
        raise PricingError("Local prices must be a list of at most 500 entries")
    entries = [validate_entry(item, "local") for item in items]
    _check_unique(entries)
    stored = [{key: value for key, value in entry.items() if key != "origin"} for entry in entries]
    path = local_prices_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".prices-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump({"format_version": 1, "prices": stored}, stream, indent=1)
        os.replace(temporary, path)
    except OSError as exc:
        Path(temporary).unlink(missing_ok=True)
        raise PricingError(f"Local prices could not be saved: {exc}") from exc
    return entries


def find_price(provider: str, model: str, billing: str) -> dict[str, Any] | None:
    """The price entry for exactly this provider, model ID (or explicit alias), and billing mode."""
    if billing != "api":
        return None
    for entry in price_list()["prices"]:
        if entry["provider"] == provider and entry["billing"] == billing and (
                entry["model"] == model or model in entry.get("aliases", [])):
            return {**entry, "matched_model": model}
    return None


def _rates(price: dict[str, Any], input_tokens: int) -> dict[str, Any]:
    """The tier a request is billed at: the long-context tier when its total input exceeds the threshold
    (OpenAI >272K, Anthropic Claude Haiku 5.5 >100K input tokens including cache reads and writes)."""
    long = price.get("long_context")
    if long and input_tokens > long["above_input_tokens"]:
        return {**long, "tier": "long_context"}
    return {**{key: price.get(key) for key in PRICE_FIELDS}, "tier": "standard"}


def _rate(rates: dict[str, Any], key: str) -> Decimal | None:
    return None if rates.get(key) is None else Decimal(rates[key])


def call_cost(provider: str, billing: str, usage: dict[str, Any], price: dict[str, Any] | None,
              *, interrupted: bool = False) -> dict[str, Any]:
    """The API consumption value of one finished provider call from its reported usage and stored price.

    Returns ``status`` (``COST_STATUSES``), ``cost_usd`` (exact decimal string or None) and ``reason``
    for a value that cannot be determined. Reasoning tokens are part of the output tokens and are never
    billed again; cached and cache-write tokens are separate categories of the total input.
    """
    if billing != "api":
        return {"status": "not_applicable", "cost_usd": None, "reason": billing}
    if interrupted:
        return {"status": "unknown", "cost_usd": None, "reason": "interrupted"}
    if price is None:
        return {"status": "unknown", "cost_usd": None, "reason": "no_price"}

    def count(key: str) -> int | None:
        value = usage.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    total_input, output = count("input_tokens"), count("output_tokens")
    if total_input is None or output is None:
        return {"status": "unknown", "cost_usd": None, "reason": "usage_missing"}
    writes, short, long = (count("cache_creation_input_tokens"), count("cache_creation_short_input_tokens"),
                           count("cache_creation_long_input_tokens"))
    if provider == "openai":
        # OpenAI: input_tokens contains cached_tokens and cache_write_tokens (reported as cache creation).
        reads = count("cached_input_tokens")
        if reads is None:
            return {"status": "unknown", "cost_usd": None, "reason": "cached_tokens_unreported"}
        if writes is None:
            if price.get("cache_write") is not None:
                # GPT-5.6 and later write the prompt cache by default; without the count the input is unknown.
                return {"status": "unknown", "cost_usd": None, "reason": "cache_write_unreported"}
            writes = 0
    else:
        # Anthropic: the recorded input is input_tokens + cache reads + cache writes (L08); absent cache
        # fields mean no cache use.
        reads, writes = count("cache_read_input_tokens") or 0, writes or 0
    if writes:
        if short is None or long is None or short + long != writes:
            # The 5-minute/30-minute and 1-hour/12-hour write prices differ; an unknown split is not guessed.
            return {"status": "unknown", "cost_usd": None, "reason": "cache_write_split_unknown"}
    else:
        short = long = 0
    regular = total_input - reads - writes
    if regular < 0:
        return {"status": "unknown", "cost_usd": None, "reason": "inconsistent_usage"}
    rates = _rates(price, total_input)
    amount = Decimal(0)
    for tokens, key in ((regular, "input"), (reads, "cache_read"), (short, "cache_write"),
                        (long, "cache_write_long"), (output, "output")):
        if not tokens:
            continue
        rate = _rate(rates, key)
        if rate is None:
            return {"status": "unknown", "cost_usd": None, "reason": f"no_{key}_price"}
        amount += rate * tokens / MILLION
    return {"status": "calculated", "cost_usd": format_amount(amount), "reason": None, "tier": rates["tier"]}


def estimate_input_tokens(system: str, user: str) -> int:
    """An upper bound of a request's input tokens without a tokenizer (see ESTIMATE_OVERHEAD_TOKENS)."""
    return len(system.encode("utf-8")) + len(user.encode("utf-8")) + ESTIMATE_OVERHEAD_TOKENS


def estimate_max_cost(price: dict[str, Any] | None, input_tokens: int, max_output_tokens: int | None) -> dict[str, Any]:
    """A conservative maximum cost of a planned call, or the reason why none can be given.

    Input is priced at the higher of the input and the (default, short) cache-write rate, at the
    long-context tier when the estimate exceeds its threshold; output at the enforced maximum.
    """
    if price is None:
        return {"estimate_usd": None, "reason": "no_price"}
    if not isinstance(max_output_tokens, int) or max_output_tokens <= 0:
        return {"estimate_usd": None, "reason": "max_output_unknown"}
    rates = _rates(price, input_tokens)
    input_rate = max(rate for rate in (_rate(rates, "input"), _rate(rates, "cache_write")) if rate is not None)
    amount = input_rate * input_tokens / MILLION + _rate(rates, "output") * max_output_tokens / MILLION
    return {"estimate_usd": format_amount(amount), "reason": None, "input_tokens": input_tokens,
            "input_estimated": True, "max_output_tokens": max_output_tokens, "tier": rates["tier"]}
