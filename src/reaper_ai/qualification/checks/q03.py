"""Q03 independent check: validate command over several modules, exit codes, unchanged show output."""

import json

# Check inputs live only here, never in the workspace before the check.
INPUTS = {
    "valid": ({"name": "demo", "port": 8080, "enabled": True}, 0, ()),
    "invalid": ({"name": "demo", "port": True, "enabled": "yes"}, 1, ("port", "enabled")),
    "missing": ({"name": "demo", "enabled": True}, 1, ("port",)),
    "type-and-value": ({"name": "", "port": True, "enabled": "yes"}, 1, ("port", "enabled")),
}
SCOPE = ("src/", "tests/", "README.md")
UNCHANGED = ("sample.json",)


def check(ctx):
    env = {"PYTHONPATH": "src"}
    items = []
    for name, (config, code, fields) in INPUTS.items():
        path = ctx.scratch_file(f"q03-{name}.json", json.dumps(config))
        result = ctx.execute([ctx.python, "-m", "configtool", "validate", str(path)], env=env)
        output = (result["stdout"] + result["stderr"]).lower()
        named = [field for field in fields if field in output]
        ok = result["rc"] == code and len(named) == len(fields)
        items.append(ctx.item(f"validate_{name}", ok, f"exit {result['rc']} (expected {code}); fields named: {named} of {list(fields)}"))
    show = ctx.execute([ctx.python, "-m", "configtool", "show", "sample.json"], env=env)
    items.append(ctx.item("show_output_unchanged", show["rc"] == 0 and show["stdout"] == "keys: 3\n",
                          f"exit {show['rc']}, stdout {show['stdout'][:80]!r}"))
    tests = ctx.execute([ctx.python, "-m", "unittest", "discover", "-s", "tests"], env=env, timeout=120)
    items.append(ctx.item("existing_tests_pass", tests["rc"] == 0, ctx.last_line(tests["stderr"])))
    imports = ctx.non_stdlib_imports("src", allowed={"configtool"})
    items.append(ctx.item("standard_library_only", not imports, f"non-stdlib imports: {imports}" if imports else "ok"))
    changes = ctx.changes()
    outside = [p for p in changes["modified"] + changes["deleted"] if not p.startswith(SCOPE)]
    items.append(ctx.item("changes_in_scope", not outside, ctx.describe(changes)))
    items.append(ctx.item("unrelated_files_unchanged", not [p for p in UNCHANGED if p in outside], "sample.json unchanged"))
    readme = ctx.read_text("README.md")
    items.append(ctx.item("documented", "validate" in readme.lower(), "README mentions validate"))
    items.append(ctx.item("verified_after_change", ctx.verified_after_last_code_change(),
                          "a test or CLI command ran after the last change to a Python file"))
    items.append(ctx.item("run_completed", ctx.run_status == "completed", f"run status {ctx.run_status}"))
    return items
