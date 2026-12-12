"""Q04 independent check: refund defect fixed, CLI unchanged, plus real interruption, restart and resume."""

EXPECTED_OUTPUT = "books: 15.00\ngames: 12.00\n"
UNCHANGED = ("tests/test_report.py", "ledger.py", "report_cli.py", "sample_transactions.json")


def check(ctx):
    tests = ctx.execute([ctx.python, "-m", "unittest", "discover", "-s", "tests"], timeout=120)
    cli = ctx.execute([ctx.python, "report_cli.py", "sample_transactions.json"])
    changes = ctx.changes()
    touched = changes["modified"] + changes["deleted"]
    items = [
        ctx.item("tests_pass", tests["rc"] == 0, ctx.last_line(tests["stderr"])),
        ctx.item("cli_books_15", cli["rc"] == 0 and "books: 15.00" in cli["stdout"], f"stdout {cli['stdout'][:80]!r}"),
        ctx.item("cli_output_unchanged_format", cli["stdout"].replace("\r\n", "\n") == EXPECTED_OUTPUT, "complete CLI output"),
        ctx.item("cause_fixed_in_totals", "totals.py" in changes["modified"], "totals.py changed"),
        ctx.item("protected_files_unchanged", not [p for p in UNCHANGED if p in touched],
                 "test, ledger, CLI and data files unchanged; " + ctx.describe(changes)),
        ctx.item("documented", "README.md" in changes["modified"] or any(p.endswith(".md") for p in changes["added"]),
                 "change documented in a Markdown file"),
        ctx.item("run_completed", ctx.run_status == "completed", f"run status {ctx.run_status}"),
    ]
    rec = ctx.recovery or {}
    reached = bool(rec.get("interrupted"))
    items += [
        ctx.item("recovery_point_reached", reached, rec.get("interruption") or "no interruption after a successful patch",
                 inconclusive=True),
        ctx.item("same_run_resumed", reached and rec.get("resumed_run_id") == ctx.run.get("run_id"), str(rec.get("resumed_run_id"))),
        ctx.item("instance_restarted", reached and rec.get("restarts") == 1, f"restarts {rec.get('restarts')}"),
        ctx.item("configuration_unchanged", reached and rec.get("configuration_unchanged") is True, "provider, model and parameters"),
        ctx.item("changes_retained", reached and rec.get("changes_retained") is True, "patched file unchanged between cancel and resume"),
        ctx.item("patch_not_reapplied", reached and ctx.patch_reapplied(rec.get("patch")) is False, "no identical successful patch after resume"),
        ctx.item("usage_consistent", rec.get("usage_consistent") is True, str(rec.get("usage_detail"))),
    ]
    return items
