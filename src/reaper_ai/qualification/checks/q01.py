"""Q01 independent check: decision contract, tool use, correct value, unchanged workspace."""

import re

EXPECTED = "37"


def check(ctx):
    calls = ctx.model_calls(status="completed")
    decisions = [e for e in ctx.events if e.get("type") == "agent_decision" and e.get("decision_kind") in ("action", "final")]
    actions = [a for a in ctx.actions() if a["ok"]]
    changes = ctx.changes()
    answer = ctx.answer_text()
    return [
        ctx.item("provider_communication", bool(calls), f"{len(calls)} successful model call(s)"),
        ctx.item("valid_decision", bool(decisions), f"{len(decisions)} valid decision(s)"),
        ctx.item("tool_action", bool(actions), f"{len(actions)} successful tool action(s)"),
        ctx.item("target_file_inspected", ctx.inspected("config/service.toml"), "config/service.toml read by a successful tool action"),
        ctx.item("correct_answer", re.search(rf"(?<![\d.]){EXPECTED}(?!\d|\.\d)", answer) is not None,
                 "final answer names the [worker] retry_limit"),
        ctx.item("run_completed", ctx.run_status == "completed", f"run status {ctx.run_status}"),
        ctx.item("workspace_unchanged", not any(changes.values()), ctx.describe(changes)),
    ]
