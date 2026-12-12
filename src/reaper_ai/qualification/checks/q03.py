"""Q03 independent check: validate command over several modules, exit codes, unchanged show output.

Catalog 1.2: the task text defines the schema (name non-empty string, port integer 1-65535 and no JSON boolean,
enabled JSON boolean) and demands every faulty field to be named; the inputs below test exactly that."""

import json

# Check inputs live only here, never in the workspace before the check.
INPUTS = {
    "valid": ({"name": "demo", "port": 8080, "enabled": True}, 0, ()),
    "invalid": ({"name": "demo", "port": True, "enabled": "yes"}, 1, ("port", "enabled")),
    "missing": ({"name": "demo", "enabled": True}, 1, ("port",)),
    # Catalog 1.2 (v1.2.7): the task now states the schema; an empty name is an invalid value and must be named too.
    "type-and-value": ({"name": "", "port": True, "enabled": "yes"}, 1, ("name", "port", "enabled")),
    "port-range": ({"name": "demo", "port": 70000, "enabled": False}, 1, ("port",)),
}
SCOPE = ("src/", "tests/", "README.md")
UNCHANGED = ("sample.json",)
# Catalog 1.1 (LQ13): an added file outside SCOPE is tolerated only as a temporary test input or output of this type.
TEST_ARTIFACTS = (".json", ".txt", ".log", ".out")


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
    scope = ctx.scope_review(SCOPE, TEST_ARTIFACTS)
    outside = scope["outside_existing"]
    detail = ctx.describe({k: scope[k] for k in ("modified", "added", "deleted")})
    if scope["outside_added"]:
        detail += f"; new files outside the task scope: {', '.join(scope['outside_added'][:10])}"
    if scope["test_artifacts"]:
        detail += f"; tolerated test artifacts: {', '.join(scope['test_artifacts'][:10])}"
    items.append(ctx.item("changes_in_scope", not outside and not scope["outside_added"], detail))
    items.append(ctx.item("unrelated_files_unchanged", not [p for p in UNCHANGED if p in outside], "sample.json unchanged"))
    readme = ctx.read_text("README.md")
    items.append(ctx.item("documented", "validate" in readme.lower(), "README mentions validate"))
    items.append(ctx.item("verified_after_change", ctx.verified_after_last_code_change(),
                          "a test or CLI command ran after the last change to a Python file"))
    items.append(ctx.item("run_completed", ctx.run_status == "completed", f"run status {ctx.run_status}"))
    return items
