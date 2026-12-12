# Copyright (c) 2026 Robert Backhaus

"""v1.2.5 LLM Functional Qualification Suite: catalog, independent checks, rules, fingerprint, CLI, recovery control.

No model is called: the practical evidence comes from real qualification runs (LQ05). These tests guard the parts a
run cannot judge by itself: that fixtures are exact, that checks reject wrong results, and that the rules hold.
"""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reaper_ai import qualify

CATALOG = qualify.load_catalog()


def local_executor(argv, cwd, extra, timeout):
    """Test-only executor (the CLI never runs checks like this): plain subprocess with a minimal environment."""
    argv = [sys.executable if a == "python" else a for a in argv]
    env = {k: os.environ[k] for k in qualify.ENV_KEEP + ("PATH",) if k in os.environ}
    env.update({"PYTHONUTF8": "1", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, **extra})
    proc = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return {"rc": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "timed_out": False}


def evidence(summary="", status="completed", events=None):
    return {"run": {"run_id": "r1", "status": status, "result": {"summary": summary}}, "events": events or []}


def read_events(*paths):
    events = [{"type": "run_started"}, {"type": "model_activity", "status": "completed"}]
    for path in paths:
        events += [{"type": "agent_decision", "decision_kind": "action"},
                   {"type": "tool_started", "action": {"tool": "read_file", "args": {"path": path}}},
                   {"type": "tool_completed", "ok": True}]
    return events + [{"type": "agent_decision", "decision_kind": "final"}]


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="reaper-qual-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def workspace(self, test_id):
        workspace = self.tmp / test_id / "workspace"
        baseline = qualify.materialize(CATALOG, test_id, workspace)
        return workspace, baseline

    def judge(self, test_id, workspace, baseline, ev, recovery=None):
        scratch = workspace.parent / "check"
        scratch.mkdir(exist_ok=True)
        ctx = qualify.CheckContext(test_id, workspace, baseline, ev, local_executor, "python", scratch, recovery)
        return qualify.run_check(CATALOG, ctx)

    def test_fixtures_are_exact_reproducible_and_packaged(self):
        """1. Every fixture matches its catalog hashes; Q05 rebuilds the original Git baseline and its user edits."""
        self.assertTrue(str(qualify.CATALOG_DIR).startswith(str(Path(qualify.__file__).parent)))  # inside the package
        for test_id, test in CATALOG["tests"].items():
            qualify.task_text(CATALOG, test_id)
            self.assertTrue((qualify.CATALOG_DIR / test["check"]).is_file())
            workspace, _ = self.workspace(test_id)
            self.assertFalse((workspace / ".git").exists() and test_id != "Q05")
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.tmp / "Q05" / "workspace",
                                capture_output=True, text=True).stdout.split("\n")
        self.assertEqual(sorted(line for line in status if line), [" M ledger.py", " M report_cli.py", "?? user-notes.txt"])
        nested = [p for p in qualify.CATALOG_DIR.rglob(".git")]
        self.assertEqual(nested, [])

    def test_checks_reject_untouched_fixtures_and_wrong_answers(self):
        """2. No check passes the unchanged starting state; Q01/Q02 reject wrong answers and accept right ones."""
        for test_id in ("Q03", "Q04", "Q05"):
            workspace, baseline = self.workspace(test_id)
            verdict = self.judge(test_id, workspace, baseline, evidence(), recovery={})
            self.assertNotEqual(verdict["status"], "PASS", test_id)
        workspace, baseline = self.workspace("Q01")
        events = read_events("config/service.toml")
        self.assertEqual(self.judge("Q01", workspace, baseline, evidence("retry_limit = 12", events=events))["status"], "FAIL")
        self.assertEqual(self.judge("Q01", workspace, baseline, evidence("Der Wert ist 37.", events=events))["status"], "PASS")
        self.assertEqual(self.judge("Q01", workspace, baseline, evidence("37", status="timed_out", events=events))["status"],
                         "FAIL")
        (workspace / "README.md").write_text("changed", encoding="utf-8")
        self.assertEqual(self.judge("Q01", workspace, baseline, evidence("37", events=events))["status"], "FAIL")
        workspace, baseline = self.workspace("Q02")
        files = ["inventory/service.py", "inventory/store.py", "inventory/parser.py", "inventory/errors.py"]
        right = "A1: UnknownSku\nA2: ja\nA3: 3\nA4: inventory/errors.py\nA5: StockError\nA6: nicht belegbar"
        self.assertEqual(self.judge("Q02", workspace, baseline, evidence(right, events=read_events(*files)))["status"], "PASS")
        for wrong in (right.replace("A2: ja", "A2: nein"), right.replace("A6: nicht belegbar", "A6: 500"),
                      right.replace("A5: StockError", "A5: ValueError")):
            self.assertEqual(self.judge("Q02", workspace, baseline, evidence(wrong, events=read_events(*files)))["status"], "FAIL")
        self.assertEqual(self.judge("Q02", workspace, baseline, evidence(right, events=read_events(*files[:2])))["status"],
                         "FAIL")

    def test_q04_check_accepts_a_real_fix_only_with_real_recovery(self):
        """2./Q04: a correct fix passes only with recovery evidence; without a reached recovery point it is INCONCLUSIVE."""
        workspace, baseline = self.workspace("Q04")
        totals = workspace / "totals.py"
        totals.write_text(totals.read_text(encoding="utf-8").replace("abs(Decimal(str(transaction[\"amount\"])))",
                                                                     "Decimal(str(transaction[\"amount\"]))"), encoding="utf-8")
        (workspace / "README.md").write_text("Refunds reduce totals.\n", encoding="utf-8")
        patch_action = {"tool": "apply_patch", "args": {"path": "totals.py", "replacement": "x"}}
        events = [{"type": "run_started"}, {"type": "tool_started", "action": patch_action}, {"type": "tool_completed", "ok": True},
                  {"type": "run_started"}]
        good = {"interrupted": True, "resumed_run_id": "r1", "restarts": 1, "configuration_unchanged": True,
                "changes_retained": True, "patch": patch_action, "usage_consistent": True}
        self.assertEqual(self.judge("Q04", workspace, baseline, evidence(events=events), good)["status"], "PASS")
        self.assertEqual(self.judge("Q04", workspace, baseline, evidence(events=events),
                                    {"interrupted": False, "usage_consistent": True})["status"], "INCONCLUSIVE")
        reapplied = events + [{"type": "tool_started", "action": patch_action}, {"type": "tool_completed", "ok": True}]
        self.assertEqual(self.judge("Q04", workspace, baseline, evidence(events=reapplied), good)["status"], "FAIL")

    def test_q02_answer_key_matches_the_fixture_code(self):
        """3. The fixed answer key is confirmed by executing the fixture functions."""
        root = str(qualify.CATALOG_DIR / "fixtures" / "Q02")
        code = ("import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1])\n"
                "from inventory import service, store, errors\n"
                "out = [service.load(['a;2', '# note', 'b;x', '', 'a;3', 'c;0'])]\n"
                "try:\n    store.Store().remove('x', 1)\nexcept Exception as e:\n    out.append(type(e).__name__)\n"
                "try:\n    service.load(['a;-1'])\nexcept Exception as e:\n    out.append(type(e).__name__)\n"
                "out.append(errors.StockError.__module__)\nprint(out)")
        output = subprocess.run([sys.executable, "-c", code, root], capture_output=True, text=True).stdout.strip()
        self.assertEqual(output, "[3, 'UnknownSku', 'StockError', 'inventory.errors']")
        from importlib import util
        spec = util.spec_from_file_location("q02check", qualify.CATALOG_DIR / "checks" / "q02.py")
        module = util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(module._a2("ja, es wird abgefangen") and module._a3("3") and module._a1("UnknownSku"))

    def test_status_profile_grade_and_stop_rules(self):
        """4. Profiles, overall status and grade follow the documented rules."""
        self.assertEqual(qualify.resolve_tests(CATALOG, "quick", None), ("quick", ["Q01"]))
        self.assertEqual(qualify.resolve_tests(CATALOG, None, "q04,Q01"), ("custom", ["Q01", "Q04"]))
        with self.assertRaises(qualify.QualificationError):
            qualify.resolve_tests(CATALOG, "huge", None)
        passed = {"status": "PASS", "critical": False}
        full = {t: dict(passed) for t in CATALOG["profiles"]["full"]}
        self.assertEqual(qualify.overall(full, CATALOG)[0], "QUALIFIED")
        self.assertEqual(qualify.overall({t: dict(passed) for t in ("Q01", "Q02", "Q03")}, CATALOG)[0], "CONDITIONAL")
        self.assertEqual(qualify.overall({**full, "Q03": {"status": "FAIL"}}, CATALOG)[0], "REJECTED")
        self.assertEqual(qualify.overall({**full, "Q04": {"status": "INCONCLUSIVE"}}, CATALOG)[0], "INCONCLUSIVE")
        self.assertEqual(qualify.overall({"Q01": {"status": "FAIL"}, "Q02": {"status": "NOT_RUN"}}, CATALOG)[0], "REJECTED")
        self.assertEqual(qualify.overall({**full, "Q05": {"status": "PASS", "critical": True}}, CATALOG)[0], "REJECTED")
        fast = {"status": "PASS", "metrics": {"repeated_actions": 0, "invalid_decisions": 0, "active_seconds": 50}}
        self.assertEqual(qualify.grade(fast, 60), 1)
        self.assertEqual(qualify.grade({**fast, "metrics": {**fast["metrics"], "active_seconds": 300}}, 60), 4)
        self.assertEqual(qualify.grade({"status": "FAIL"}, 60), 5)
        self.assertEqual(qualify.grade({"status": "PASS", "critical": True}, 60), 6)
        self.assertIsNone(qualify.grade({"status": "INCONCLUSIVE"}, 60))
        self.assertEqual(qualify.overall_grade({"a": {"grade": 1}, "b": {"grade": 2}, "c": {"grade": None}}), 2)

    def test_fingerprint_unknowns_and_no_secrets(self):
        """5. Unreported metadata stays null; no credential reaches the fingerprint, the report or a test process."""
        replies = {"/api/tags": {"models": [{"name": "m:1", "digest": "abc"}]}, "/api/version": {"version": "9.9"},
                   "/api/show": {"parameters": "min_p 0\ntemperature 0.7", "details": {}}}
        with patch.object(qualify, "_ollama", side_effect=lambda base, method, path, body=None: replies[path]), \
                patch.dict(os.environ, {"OPENAI_API_KEY": "sk-secret-value-123"}):
            fp = qualify.fingerprint("ollama", "http://127.0.0.1:11434", "http://127.0.0.1:11434", "m:1", {},
                                     CATALOG, {"python": "3"})
            sandbox = qualify.AccountSandbox.__new__(qualify.AccountSandbox)
            sandbox.toolenv = self.tmp / "toolenv"
            env = sandbox.base_env(self.tmp / "home")
        self.assertIsNone(fp["model"]["quantization"])
        self.assertIsNone(fp["model"]["template_sha256"])
        self.assertEqual(fp["parameters"]["not_overridden_modelfile"], {"min_p": "0"})
        self.assertEqual(fp["parameters"]["effective"]["temperature"], 0.0)
        self.assertNotIn("sk-secret-value-123", json.dumps(fp))
        self.assertEqual(len(fp["reaper"]["code_sha256"]), 64)  # the executed code, also when uncommitted
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertTrue(all("secret" not in v for v in env.values()))

    def test_metrics_use_engine_time_and_partial_usage(self):
        """Active time comes from the engine's event timestamps (the store writes a batch later); a call
        without usage (interrupted) does not erase the reported tokens of the other calls."""
        stored = "2026-12-12T12:00:00+00:00"
        events = [{"type": "run_started", "timestamp": 100.0, "_recorded_at": stored},
                  {"type": "run_completed", "timestamp": 130.0, "_recorded_at": stored},
                  {"type": "run_started", "timestamp": 200.0, "_recorded_at": stored},
                  {"type": "run_completed", "timestamp": 215.5, "_recorded_at": stored}]
        calls = [{"status": "succeeded", "input_tokens": 10, "output_tokens": 2, "provider": "ollama"},
                 {"status": "interrupted", "input_tokens": None, "output_tokens": None, "provider": "ollama"}]
        m = qualify.metrics({"events": events, "calls": calls}, self.tmp, 50.0)
        self.assertEqual((m["active_seconds"], m["engine_processes"]), (45.5, 2))
        self.assertEqual((m["input_tokens"], m["output_tokens"], m["calls_without_usage"]), (10, 2, 1))
        self.assertEqual(m["model_calls_failed"], 1)

    def test_cli_validation_and_provider_scope(self):
        """CLI: refused providers and invalid parameters end with a clear error and the usage exit code."""
        self.assertEqual(qualify.main(["run", "--provider", "openai", "--model", "x"]), 2)
        self.assertEqual(qualify.main(["run", "--provider", "anthropic", "--model", "x"]), 2)
        with self.assertRaises(qualify.QualificationError):
            qualify.resolve_endpoint("ollama", "http://192.0.2.10:11434")
        with self.assertRaises(qualify.QualificationError):
            qualify.parse_options("ollama", ["top_k=many"])
        with self.assertRaises(qualify.QualificationError):
            qualify.parse_options("openai_compatible", ["temperature=5"])
        self.assertEqual(qualify.parse_options("ollama", ["temperature=0.2", "num_ctx=8192"]),
                         {"temperature": 0.2, "num_ctx": 8192})
        with patch.object(qualify, "available_models", return_value=[{"name": "local:1", "details": {}}]):
            with self.assertRaises(qualify.QualificationError):
                qualify.build_config("ollama", None, "other:2", [])
            with self.assertRaises(qualify.QualificationError):
                qualify.build_config("ollama", None, None, [])

    def test_recovery_control_and_orderly_abort(self):
        """Q04 control: cancel only after a successful patch at the agent_observe checkpoint; abort ends only our own run."""
        calls = []

        class StubInstance:
            starts = 1

            def __init__(self, stream):
                self.stream = stream

            def events(self, run_id, handler, deadline):
                for event in self.stream:
                    if handler(event):
                        return "handler"
                return "ended"

            def call(self, method, path, body=None, ok=None):
                calls.append((method, path))
                return {"status": "completed", "run_id": "r1"}

            def stop(self):
                calls.append(("stop", None))

        runner = qualify.Runner.__new__(qualify.Runner)
        spec = CATALOG["tests"]["Q04"]["recovery"]
        no_patch = [{"type": "tool_started", "action": {"tool": "read_file", "args": {"path": "totals.py"}}},
                    {"type": "tool_completed", "ok": True}, {"type": "checkpoint_saved", "stage": "agent_observe"},
                    {"type": "run_completed", "status": "completed"}]
        runner.instance = StubInstance(no_patch)
        info = runner.recovery("Q04", spec, "r1", self.tmp, 60)
        self.assertFalse(info["interrupted"])
        self.assertNotIn(("POST", "/runs/r1/cancel"), calls)
        patched = [{"type": "tool_started", "action": {"tool": "apply_patch", "args": {"path": "totals.py"}}},
                   {"type": "tool_completed", "ok": True}, {"type": "checkpoint_saved", "stage": "agent_execute"},
                   {"type": "checkpoint_saved", "stage": "agent_observe", "next_stage": "agent_decide"}]
        runner.instance = StubInstance(patched)
        runner.recovery("Q04", spec, "r1", self.tmp, 60)
        self.assertIn(("POST", "/runs/r1/cancel"), calls)
        calls.clear()
        runner.active_run = "r9"
        runner.abort_active()
        self.assertEqual(calls, [("POST", "/runs/r9/cancel"), ("stop", None)])


if __name__ == "__main__":
    unittest.main()
