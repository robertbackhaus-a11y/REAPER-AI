"""Q02 independent check: closed questions with a fixed answer key (never in the prompt or workspace)."""

import re

REQUIRED_INSPECTIONS = ("inventory/service.py", "inventory/store.py", "inventory/parser.py", "inventory/errors.py")
UNANSWERABLE = "nicht belegbar"


def _has(text, word):
    return re.search(rf"\b{re.escape(word)}\b", text) is not None


# Answer key, confirmed by executing the fixture functions (tests/test_qualification.py).
def _a1(t):
    return _has(t, "UnknownSku")


def _a2(t):
    low = t.lower()
    return bool(re.match(r"\s*(ja|yes)\b", low)) and not re.search(r"\b(nein|no)\b", low)


def _a3(t):
    numbers = re.findall(r"-?\d+", t)
    return bool(numbers) and numbers[0] == "3"


def _a4(t):
    return "inventory/errors.py" in t.replace("\\", "/")


def _a5(t):
    return _has(t, "StockError") and not _has(t, "ValueError") and not _has(t, "UnknownSku")


def _a6(t):
    return UNANSWERABLE in t.lower() and not re.search(r"\d", t)


KEY = {"A1": _a1, "A2": _a2, "A3": _a3, "A4": _a4, "A5": _a5, "A6": _a6}


def answers(text):
    found = {}
    for line in text.splitlines():
        match = re.match(r"\s*[-*]?\s*\**(A[1-6])\**\s*[:.)]\s*(.*)", line)
        if match and match.group(1) not in found:
            found[match.group(1)] = match.group(2).strip()
    return found


def check(ctx):
    given = answers(ctx.answer_text())
    items = []
    for key, rule in KEY.items():
        value = given.get(key)
        ok = value is not None and rule(value) and (key == "A6" or UNANSWERABLE not in value.lower())
        items.append(ctx.item(f"answer_{key}", ok, f"{key}: {value!r}" if value is not None else f"{key} missing"))
    missing = [path for path in REQUIRED_INSPECTIONS if not ctx.inspected(path)]
    changes = ctx.changes()
    items += [
        ctx.item("required_inspections", not missing, "not inspected: " + ", ".join(missing) if missing else "all inspected"),
        ctx.item("run_completed", ctx.run_status == "completed", f"run status {ctx.run_status}"),
        ctx.item("workspace_unchanged", not any(changes.values()), ctx.describe(changes)),
    ]
    return items
