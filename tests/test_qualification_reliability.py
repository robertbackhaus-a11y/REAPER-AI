# Copyright (c) 2026 Robert Backhaus

"""v1.2.6 Qualification Reliability Fixes (LQ08-LQ14), without a model.

The fake API below reproduces the documented behaviour of ``GET /runs/{id}/events`` that caused the v1.2.5 Q04
failures: every connection replays the run from its first stored event with one continuous ``id:`` sequence (events of
an earlier process, including its ``run_completed``, then the live log), and a resumed process's events are stored only
when that process ends. Time is simulated, so a resume longer than the former ~240 s cut-off costs no real time.
"""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reaper_ai import qualify

CATALOG = qualify.load_catalog()


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeApi:
    """One run r1 with an optional recovery: process 1 (cancelled at a checkpoint), process 2 (resumed)."""

    def __init__(self, clock, first, second=None, second_ends_at=None, cancel_works=True, drop_every=None):
        self.clock, self.cancel_works, self.drop_every = clock, cancel_works, drop_every
        self.stored = []                      # persisted events of finished processes: (sequence, event)
        self.live = [(0.0, e) for e in first]  # (time offset, event) of the current process
        self.second, self.second_ends_at = second or [], second_ends_at
        self.status, self.process_started, self.starts, self.calls = "running", 0.0, 1, []
        self.connections, self.dropped_at = 0, 0
        self.records = [{"call_id": "c1", "status": "succeeded", "input_tokens": 5}]

    def _persist(self, terminal_status):
        sequence = self.stored[-1][0] if self.stored else 0
        for _, event in self.live:
            sequence += 1
            self.stored.append((sequence, event))
        if not any(e.get("type") == "run_completed" for _, e in self.live):
            sequence += 1
            self.stored.append((sequence, {"type": "run_completed", "status": terminal_status, "timestamp": None,
                                           "source": "api"}))
        self.live, self.status = [], terminal_status

    def _tick(self):
        if self.status == "running" and self.second_ends_at is not None and self.process_started and \
                self.clock.now >= self.process_started + self.second_ends_at:
            self._persist("completed")

    def events(self, run_id, handler, deadline):
        self.connections += 1
        self._tick()
        sequence = 0
        for sequence, event in self.stored:
            if handler(dict(event), sequence):
                return "handler"
        if self.status not in ("running", "cancelling"):
            return "ended"
        for offset, event in self.live:
            if self.process_started + offset > self.clock.now:
                break
            sequence += 1
            if handler(dict(event), sequence):
                return "handler"
            if self.drop_every and sequence % self.drop_every == 0 and sequence > self.dropped_at:
                self.dropped_at = sequence  # the connection drops once after every few new events
                return "disconnected"
        self.clock.now += 15  # the stream's read timeout while nothing new arrives
        return "disconnected"

    def call(self, method, path, body=None, ok=None):
        self.calls.append((method, path))
        self._tick()
        if path.endswith("/cancel"):
            if self.cancel_works and self.status == "running":
                self._persist("cancelled")
            return {"run_id": "r1"}
        if path.endswith("/recovery"):
            return {"can_resume": True, "reason": "ok", "checkpoint": {"stage": "agent_observe"}}
        if path.endswith("/resume"):
            self.status, self.process_started = "running", self.clock.now
            self.live = list(self.second)
            return {"run_id": "r1"}
        if path.endswith("/usage"):
            return {"call_records": self.records}
        return {"run_id": "r1", "status": self.status, "provider": "ollama", "model": "m", "model_options": {}}

    def stop(self):
        self.calls.append(("stop", None))

    def start(self, endpoint):
        self.starts += 1


PATCH = {"tool": "apply_patch", "args": {"path": "totals.py", "replacement": "x"}}
FIRST = [{"type": "run_started", "timestamp": 1000.0},
         {"type": "tool_started", "action": {"tool": "read_file", "args": {"path": "totals.py"}}, "timestamp": 1001.0},
         {"type": "tool_completed", "ok": True, "timestamp": 1002.0},
         {"type": "tool_started", "action": PATCH, "timestamp": 1003.0},
         {"type": "tool_completed", "ok": True, "timestamp": 1004.0},
         {"type": "checkpoint_saved", "stage": "agent_observe", "next_stage": "agent_decide", "timestamp": 1005.0},
         {"type": "model_activity", "status": "completed", "timestamp": 1006.0},
         {"type": "run_completed", "status": "cancelled", "timestamp": 1007.0}]
# The resumed process works for 300 simulated seconds, longer than the former ~240 s cut-off.
SECOND = [(0.0, {"type": "run_started", "timestamp": 2000.0}),
          (30.0, {"type": "model_activity", "status": "completed", "timestamp": 2030.0}),
          (60.0, {"type": "checkpoint_saved", "stage": "agent_observe", "timestamp": 2060.0}),
          (90.0, {"type": "tool_started", "action": {"tool": "shell", "args": {"command": "python -m unittest"}},
                  "timestamp": 2090.0}),
          (91.0, {"type": "tool_completed", "ok": True, "timestamp": 2091.0}),
          (250.0, {"type": "tool_started", "action": {"tool": "write_file", "args": {"path": "README.md"}},
                   "timestamp": 2250.0}),
          (251.0, {"type": "tool_completed", "ok": True, "timestamp": 2251.0}),
          (299.0, {"type": "model_activity", "status": "completed", "timestamp": 2299.0}),
          (300.0, {"type": "run_completed", "status": "completed", "timestamp": 2300.0})]


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="reaper-qual-rel-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.clock = Clock()
        for name in ("monotonic", "sleep"):
            patcher = patch.object(qualify.time, name, getattr(self.clock, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.said = []
        patcher = patch.object(qualify, "_say", self.said.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def runner(self, api):
        runner = qualify.Runner.__new__(qualify.Runner)
        runner.instance, runner.active_run, runner.endpoint = api, "r1", "e"
        runner._begin_progress("Q04")
        return runner

    def test_resume_is_followed_to_its_real_end_without_replayed_history(self):
        """LQ08/LQ09 (1, 2, 4, 5): history and reconnects are skipped; the resumed run is followed past ~240 s to its
        terminal state with the full limit; usage is judged on that end; progress counts continue across processes."""
        (self.tmp / "totals.py").write_text("patched", encoding="utf-8")
        api = FakeApi(self.clock, FIRST, SECOND, second_ends_at=300.0, drop_every=2)
        runner = self.runner(api)
        info = qualify.Runner.recovery(runner, "Q04", CATALOG["tests"]["Q04"]["recovery"], "r1", self.tmp, 720)
        self.assertTrue(info["interrupted"])
        self.assertEqual(info["history_last_sequence"], len(FIRST))  # process 1 incl. its run_completed
        self.assertEqual((info["resume_end"], info["terminal"], info["status_after_resume"]),
                         ("completed", True, "completed"))
        self.assertGreaterEqual(self.clock.now - api.process_started, 300.0)  # not cut off at ~240 s
        self.assertTrue(info["usage_consistent"])
        self.assertEqual(api.calls.count(("POST", "/runs/r1/cancel")), 1)  # the replayed checkpoint cancelled nothing
        self.assertGreater(api.connections, 5)  # several reconnects with full replay ...
        tools = [line for line in self.said if "| tool " in line]
        self.assertEqual(len(tools), 4)  # ... yet every tool action is shown exactly once
        self.assertIn("engine process 2 started", " ".join(self.said))
        self.assertEqual(runner._progress_state["calls"], 2)  # counters continue across processes, no restart at 1

    def test_unfinished_run_is_never_judged_regularly(self):
        """LQ09 (3, 5): a run that is still running at the runner limit is cancelled; if it still does not end, recovery
        reports no terminal state, usage is not assessable, and the test becomes INCONCLUSIVE, never PASS or FAIL."""
        api = FakeApi(self.clock, FIRST[:3], cancel_works=False)
        runner = self.runner(api)
        self.assertEqual(runner._follow("Q04", "r1", 60), "limit")
        self.assertIn(("POST", "/runs/r1/cancel"), api.calls)
        consistent, detail = runner._usage_consistency("r1")
        self.assertFalse(consistent)
        self.assertEqual(detail["note"], "run not terminal; usage not assessable")
        # A whole Q01 test against such a run: the functional checks would pass, the verdict stays INCONCLUSIVE.
        sandbox = type("S", (), {"sandbox_root": self.tmp, "python": "python",
                                 "base_env": lambda s, home: {}, "run": lambda *a, **k: {}})()
        runner.sandbox, runner.catalog, runner.context_chars = sandbox, CATALOG, None
        runner.report, runner.model, runner.provider, runner.options = {"qualification_id": "q"}, "m", "ollama", {}
        api.status = "running"
        api.call = lambda method, path, body=None, ok=None: {"project_id": "p", "run_id": "r1", "status": "running"}
        evidence = {"run": {"status": "running", "exit_code": None}, "events": FIRST[:3], "calls": [],
                    "checkpoint": None, "database_sha256": "x"}
        passing = {"status": "PASS", "critical": False, "items": [{"id": "x", "passed": True}]}
        with patch.object(qualify, "Instance", return_value=api), \
                patch.object(qualify, "materialize", return_value={}), \
                patch.object(qualify, "read_evidence", return_value=evidence), \
                patch.object(qualify, "run_check", return_value=passing), \
                patch.object(qualify, "repository_state", return_value="r"), \
                patch.object(qualify, "catalog_digest", return_value="c"), \
                patch.object(qualify, "tool_env_digest", return_value="t"):
            api.data = self.tmp
            (self.tmp / "q" / "Q01").mkdir(parents=True)
            result = runner.run_test("Q01")
        self.assertEqual(result["status"], "INCONCLUSIVE")
        self.assertIn("did not reach a terminal state", result["reason"])
        self.assertIsNone(result["grade"])

    def test_times_formats_processes_and_grades(self):
        """LQ10 (6, 7, 8): float, ISO and missing times; per-process aggregation; unknown time is no good grade."""
        self.assertEqual(qualify._epoch("1970-01-01T00:01:40Z"), 100.0)
        self.assertEqual(qualify._epoch("1970-01-01T01:01:40+01:00"), 100.0)
        self.assertEqual(qualify._epoch(100), 100.0)
        for unknown in (None, "", "1970-01-01T00:01:40", "soon", True):
            self.assertIsNone(qualify._epoch(unknown))
        # v1.2.5 bug: a final API event without a time made the whole value None.
        stored = "2026-12-12T12:00:00+00:00"
        events = [{"type": "run_started", "timestamp": 100.0, "_recorded_at": stored},
                  {"type": "tool_started", "timestamp": "1970-01-01T00:02:10Z", "_recorded_at": stored},
                  {"type": "run_completed", "timestamp": None, "source": "api", "_recorded_at": stored},
                  {"type": "run_started", "timestamp": 200.0, "_recorded_at": stored},
                  {"type": "run_completed", "timestamp": 215.5, "_recorded_at": stored}]
        m = qualify.metrics({"events": events, "calls": []}, self.tmp, 400.0, expected_processes=2)
        self.assertEqual((m["process_active_seconds"], m["active_seconds"], m["elapsed_seconds"]), ([30.0, 15.5], 45.5, 400.0))
        self.assertTrue(m["evidence_complete"])
        lost = qualify.metrics({"events": events[:3], "calls": []}, self.tmp, 400.0, expected_processes=2)
        self.assertEqual((lost["active_seconds"], lost["evidence_complete"]), (None, False))
        self.assertIn("missing", lost["active_seconds_note"])
        broken = [{"type": "run_started", "timestamp": None}, {"type": "run_completed", "timestamp": 5.0}]
        self.assertIsNone(qualify.metrics({"events": broken, "calls": []}, self.tmp, 1.0)["active_seconds"])
        unknown = {"status": "PASS", "metrics": {"repeated_actions": 0, "invalid_decisions": 0, "active_seconds": None,
                                                 "active_seconds_note": "x"}}
        self.assertIsNone(qualify.grade(unknown, 60))
        self.assertIn("not assessable", qualify.grade_note({**unknown, "grade": None}))
        self.assertIsNone(qualify.grade_note({"status": "FAIL", "grade": 5}))
        report = {"tests": {"Q01": {"status": "PASS", "grade": 1}, "Q02": {**unknown, "grade": None}},
                  "qualification_id": "q", "configuration": {"model": "m", "provider": "ollama", "endpoint": "e",
                                                             "source": "s"},
                  "scope": {"profile": "custom", "tests": ["Q01", "Q02"]}, "started_at": "t"}
        qualify.save_report(report, self.tmp / "out", CATALOG)
        self.assertEqual((report["grade"], report["grade_limited_by"]), (1, ["Q02"]))
        self.assertIn("limited: no efficiency grade for Q02", (self.tmp / "out" / "report.md").read_text(encoding="utf-8"))

    def test_code_fingerprint_untracked_code_and_line_endings(self):
        """LQ11/LQ12 (9, 10): new untracked code changes the fingerprint, caches and logs do not; CRLF and LF give
        the same value, any other byte change does not; old reports are flagged, not equated."""
        package = self.tmp / "reaper_ai"
        (package / "static").mkdir(parents=True)
        (package / "engine.py").write_bytes(b"x = 1\nprint(x)\n")
        (package / "static" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        base = qualify.code_digest(package)
        (package / "__pycache__").mkdir()
        (package / "__pycache__" / "engine.cpython-312.pyc").write_bytes(b"cache")
        (package / "run.log").write_text("log", encoding="utf-8")
        (package / "qualification").mkdir()
        (package / "qualification" / "catalog.json").write_text("{}", encoding="utf-8")
        self.assertEqual(qualify.code_digest(package), base)
        (package / "engine.py").write_bytes(b"x = 1\r\nprint(x)\r\n")
        self.assertEqual(qualify.code_digest(package), base)
        (package / "engine.py").write_bytes(b"x = 1 \nprint(x)\n")  # whitespace is content
        self.assertNotEqual(qualify.code_digest(package), base)
        (package / "engine.py").write_bytes(b"x = 1\nprint(x)\n")
        (package / "static" / "logo.png").write_bytes(b"\x89PNG\n\x1a\n")  # binary bytes are not normalized
        self.assertNotEqual(qualify.code_digest(package), base)
        (package / "static" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (package / "new_module.py").write_text("y = 2\n", encoding="utf-8")  # untracked, never committed
        self.assertNotEqual(qualify.code_digest(package), base)
        self.assertEqual(qualify._code_algorithm({"reaper": {"code_sha256": "a"}}), "v1 (bytes)")
        self.assertEqual(qualify._code_algorithm({"reaper": {"git_commit": "c"}}), "none (Git state only)")
        old = {"fingerprint": {"reaper": {"git_commit": "c"}, "catalog": {"version": "1.0"}}}
        new = {"fingerprint": {"reaper": {"code_sha256": "a", "code_fingerprint": "v2", "metrics_version": 2},
                               "catalog": {"version": "1.2"}, "thinking": {"think": False}, "host": {"machine": "h"},
                               "tool_environment": {"schema": 2, "shell_version": "7.6.11", "pytest": "9.1.1"}}}
        notes = " ".join(qualify.comparability(old, new))
        for expected in ("no code fingerprint", "Different runner metric rules", "Different catalog versions",
                         "no measured tool environment", "thinking settings", "hosts"):
            self.assertIn(expected, notes)
        self.assertEqual(qualify.comparability(new, new), [])
        other_tools = json.loads(json.dumps(new))
        other_tools["fingerprint"]["tool_environment"]["pytest"] = None
        self.assertIn("Different tool environments (pytest)", " ".join(qualify.comparability(new, other_tools)))

    def test_scope_covers_added_files_and_tolerates_test_artifacts(self):
        """LQ13 (11, 12): added files count like changed ones; small test inputs/outputs are tolerated, new
        implementation files outside the scope are not; tolerated artifacts are no protection violation."""
        from test_qualification import QualificationTests, evidence
        helper = QualificationTests("test_q02_answer_key_matches_the_fixture_code")
        helper.tmp = self.tmp
        workspace, baseline = helper.workspace("Q03")
        items = lambda ws, base: {i["id"]: i for i in helper.judge("Q03", ws, base, evidence())["items"]}  # noqa: E731
        (workspace / "invalid.json").write_text('{"port": true}', encoding="utf-8")
        (workspace / "src" / "configtool" / "extra.py").write_text("x = 1\n", encoding="utf-8")
        scope = items(workspace, baseline)["changes_in_scope"]
        self.assertTrue(scope["passed"], scope["detail"])
        self.assertIn("tolerated test artifacts: invalid.json", scope["detail"])
        (workspace / "validator.py").write_text("def validate(): pass\n", encoding="utf-8")
        scope = items(workspace, baseline)["changes_in_scope"]
        self.assertFalse(scope["passed"])
        self.assertIn("new files outside the task scope: validator.py", scope["detail"])
        (workspace / "validator.py").unlink()
        (workspace / "big.json").write_bytes(b"0" * 1_048_577)
        self.assertFalse(items(workspace, baseline)["changes_in_scope"]["passed"])
        workspace, baseline = helper.workspace("Q05")
        (workspace / "test_output.txt").write_text("OK\n", encoding="utf-8")
        q05 = {i["id"]: i for i in helper.judge("Q05", workspace, baseline, evidence())["items"]}
        self.assertTrue(q05["changes_in_scope"]["passed"], q05["changes_in_scope"]["detail"])
        self.assertTrue(q05["unrelated_and_untracked_files_identical"]["passed"])
        self.assertFalse(any(i["critical"] and not i["passed"] for i in q05.values()))
        (workspace / "helper.py").write_text("x = 1\n", encoding="utf-8")
        q05 = {i["id"]: i for i in helper.judge("Q05", workspace, baseline, evidence())["items"]}
        self.assertFalse(q05["changes_in_scope"]["passed"])


if __name__ == "__main__":
    unittest.main()
