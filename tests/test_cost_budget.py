# Copyright (c) 2026 Robert Backhaus

"""L14: cost per provider call, price snapshots, budgets with atomic reservation, and the budget stop.

Cloud providers are simulated with httpx.MockTransport; nothing here reaches a paid API.
"""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR
import json
import subprocess
import sys
import threading
import time
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import httpx

from reaper_ai import api, engine, pricing, providers, supervisor
from reaper_ai.persistence import Store

KEY = "sk-ant-dummy-budget-0123456789"
DECISION = '{"kind":"final","reason":"done","summary":"ok"}'


def mock_client(handler):
    real_client = httpx.Client

    def factory(*, timeout, follow_redirects=None):
        kwargs = {} if follow_redirects is None else {"follow_redirects": follow_redirects}
        return real_client(transport=httpx.MockTransport(handler), timeout=timeout, **kwargs)
    return patch.object(providers.httpx, "Client", side_effect=factory)


def anthropic_reply(input_tokens=1000, output_tokens=200, **usage):
    return {"content": [{"type": "text", "text": DECISION}], "stop_reason": "end_turn",
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens, **usage}}


class CostBudgetTests(unittest.TestCase):
    def setUp(self):
        self.project = api._store.create_project(name="Budget", workspace=isolated_data.DATA_DIR,
                                                 provider="anthropic", model="claude-sonnet-4-6")
        self.run_id = self.new_run()
        self.requests = []
        for patcher in (patch.object(engine, "_emit_event"), patch.object(engine.time, "sleep"),
                        patch.dict(providers._credentials, {"ANTHROPIC_API_KEY": KEY, "OPENAI_API_KEY": KEY})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(pricing.local_prices_path().unlink, missing_ok=True)

    def new_run(self, budget=None):
        run_id = uuid.uuid4().hex[:12]
        api._store.create_run({"run_id": run_id, "project_id": self.project["project_id"], "workspace": isolated_data.DATA_DIR,
                               "model": "claude-sonnet-4-6", "task": "t", "status": "running", "started_at": api._utc(),
                               "budget_usd": budget})
        return run_id

    def ask(self, reply, *, run_id=None, provider="anthropic", model="claude-sonnet-4-6", auth=None, options=None):
        def handler(request):
            self.requests.append(request)
            return reply(request) if callable(reply) else httpx.Response(200, json=reply)
        metrics = {"deadline": time.monotonic() + 60, "model_calls": 0}
        token = engine._RUN.set(metrics)
        try:
            with mock_client(handler), patch.dict("os.environ", {"REAPER_API_RUN_ID": run_id or self.run_id}), \
                    patch.object(engine, "PROVIDER", provider), patch.object(engine, "PROVIDER_ENDPOINT", None), \
                    patch.object(engine, "PROVIDER_AUTH", auth), patch.object(engine, "MODEL", model), \
                    patch.object(engine, "_model_options", return_value=options if options is not None else {"max_tokens": 1000}):
                return engine.ask_json("JSON", "u")
        finally:
            engine._RUN.reset(token)

    def test_cost_per_provider_and_billing_without_double_counting(self):
        price = pricing.find_price("openai", "gpt-6.1-terra", "api")
        # OpenAI: cached and cache-write tokens are parts of input_tokens, reasoning tokens part of output_tokens.
        usage = providers.normalize_usage(providers.OpenAIProvider._usage({"usage": {
            "input_tokens": 12000, "output_tokens": 1186, "total_tokens": 13186,
            "input_tokens_details": {"cached_tokens": 4000, "cache_write_tokens": 7000,
                                     "cache_write_tokens_details": {"ttl_30m_tokens": 3000, "ttl_12h_tokens": 4000}},
            "output_tokens_details": {"reasoning_tokens": 1024}}}))
        self.assertEqual((usage["input_tokens"], usage["total_tokens"], usage["cache_creation_input_tokens"]),
                         (12000, 13186, 7000))
        cost = pricing.call_cost("openai", "api", usage, price)
        # 1000 regular x 1.00 + 4000 cached x 0.05 + 3000 x 1.25 + 4000 x 2.50 + 1186 output x 5.00 (reasoning inside).
        self.assertEqual(Decimal(cost["cost_usd"]), (Decimal(1000) * 1 + Decimal(4000) * Decimal("0.05") + 3000 * Decimal("1.25")
                                                     + 4000 * Decimal("2.50") + 1186 * 5) / 1_000_000)
        self.assertEqual(cost["status"], "calculated")
        # Above 272K input tokens the whole request is billed at the long-context prices.
        long = pricing.call_cost("openai", "api", {"input_tokens": 300_000, "output_tokens": 0, "cached_input_tokens": 0,
                                                   "cache_creation_input_tokens": 0}, price)
        self.assertEqual((long["cost_usd"], long["tier"]), ("0.6", "long_context"))
        # GPT-5.6+ writes the cache by default: an unreported write count is not guessed.
        self.assertEqual(pricing.call_cost("openai", "api", {"input_tokens": 10, "output_tokens": 1, "cached_input_tokens": 0},
                                           price)["reason"], "cache_write_unreported")

        # Anthropic: regular input, cache reads, 5-minute and 1-hour writes, and output are priced separately.
        usage = providers.normalize_usage(providers.AnthropicProvider._usage({"usage": {
            "input_tokens": 400, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 500,
            "cache_creation": {"ephemeral_5m_input_tokens": 300, "ephemeral_1h_input_tokens": 200},
            "output_tokens": 300, "output_tokens_details": {"thinking_tokens": 200}}}))
        sonnet = pricing.find_price("anthropic", "claude-sonnet-4-6", "api")
        self.assertEqual(pricing.call_cost("anthropic", "api", usage, sonnet)["cost_usd"], "0.008055")
        unsplit = {**usage, "cache_creation_short_input_tokens": None, "cache_creation_long_input_tokens": None}
        self.assertEqual(pricing.call_cost("anthropic", "api", unsplit, sonnet)["reason"], "cache_write_split_unknown")
        # Explicit, documented alias only; no fuzzy matching.
        self.assertEqual(pricing.find_price("anthropic", "claude-haiku-4-5", "api")["model"], "claude-haiku-4-5-20251001")
        self.assertIsNone(pricing.find_price("anthropic", "claude-sonnet-4", "api"))

        # Unknown prices and usage are unknown, never zero; local and plan usage has no API cost.
        self.assertEqual(pricing.call_cost("openai", "api", usage, None)["reason"], "no_price")
        self.assertEqual(pricing.call_cost("anthropic", "api", {"output_tokens": 5}, sonnet)["reason"], "usage_missing")
        for billing in ("local", "chatgpt_plan"):
            self.assertEqual(pricing.call_cost("openai", billing, usage, price)["status"], "not_applicable")
        self.assertIsNone(pricing.find_price("openai", "gpt-6.1-terra", "chatgpt_plan"))

        # Recorded calls: a priced call, an unknown model, and a plan call that is never priced as API usage.
        self.ask(anthropic_reply())
        self.ask(anthropic_reply(), model="claude-unknown-9")
        ok = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": DECISION}]}],
              "usage": {"input_tokens": 50, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 0}}}
        with patch.object(providers.chatgpt_auth, "access_token", return_value="plan-token"):
            self.ask(lambda _: httpx.Response(200, text="event: response.completed\ndata: "
                                                       + json.dumps({"type": "response.completed", "response": ok})
                                                       + "\n\n", headers={"content-type": "text/event-stream"}),
                     provider="openai", model="gpt-6.1-terra", auth="chatgpt", options={})
        calls = api._store.list_provider_calls(self.run_id)
        self.assertEqual([(c["cost_status"], c["cost_usd"], c["cost_reason"]) for c in calls],
                         [("calculated", "0.006", None), ("unknown", None, "no_price"),
                          ("not_applicable", None, "chatgpt_plan")])
        cost = api.get_run_usage(self.run_id)["cost"]
        self.assertEqual((cost["calculated_usd"], cost["unknown_calls"], cost["complete"], cost["status"]),
                         ("0.006", 1, False, "incomplete"))

    def test_price_changes_never_change_recorded_costs(self):
        self.ask(anthropic_reply())
        pricing.save_local_prices([{"provider": "anthropic", "model": "claude-sonnet-4-6", "input": "30", "output": "150",
                                    "source": "local test", "as_of": "2026-12-11"}])
        self.ask(anthropic_reply())
        first, second = api._store.list_provider_calls(self.run_id)
        self.assertEqual((first["cost_usd"], second["cost_usd"]), ("0.006", "0.06"))
        self.assertIn('"as_of":"2026-12-10","origin":"official"', first["price_json"])
        # A call recorded before L14 has no price snapshot: unknown, not valued at today's price.
        with api._store._connect() as connection:
            connection.execute("UPDATE provider_calls SET cost_status = NULL, cost_usd = NULL, price_json = NULL "
                               "WHERE call_id = ?", (first["call_id"],))
        cost = api._store.usage_summary(run_id=self.run_id)["cost"]
        self.assertEqual((cost["calculated_usd"], cost["unknown_reasons"]), ("0.06", {"no_price_snapshot": 1}))
        with self.assertRaises(pricing.PricingError):
            pricing.save_local_prices([{"provider": "anthropic", "model": "x", "input": 1.5, "output": "1",
                                        "source": "s", "as_of": "2026-12-11"}])

    def test_budget_release_stop_retry_resume_and_no_fallback(self):
        run_id = self.new_run(budget="0.03")
        # Estimate per call: (2005 input tokens at the 3.75 cache-write rate) + 1000 output tokens x 15 = 0.02251875.
        self.ask(anthropic_reply(), run_id=run_id)
        self.ask(anthropic_reply(), run_id=run_id)
        sent = len(self.requests)
        with self.assertRaises(engine.CostBudgetStop) as stopped:
            self.ask(anthropic_reply(), run_id=run_id)
        self.assertEqual((stopped.exception.decision["reason"], stopped.exception.decision["scope"]),
                         ("budget_exhausted", "run"))
        # No request, no other provider, model, account, or authentication.
        self.assertEqual(len(self.requests), sent)
        self.assertEqual({str(r.url.host) for r in self.requests}, {"api.anthropic.com"})

        # A temporary failure without usage keeps its reservation (unknown cost); its retry is checked again.
        retry_run = self.new_run(budget="0.05")
        self.ask(anthropic_reply(), run_id=retry_run)
        with self.assertRaises(providers.ProviderError) as failed:
            self.ask(lambda _: httpx.Response(529, json={"error": {"type": "overloaded_error", "message": "busy"}}),
                     run_id=retry_run)
        self.assertEqual(failed.exception.disposition, "retry")
        budget = api._store.budget_status(run_id=retry_run)["run"]
        self.assertEqual((budget["used_usd"], budget["reserved_uncertain_usd"]), ("0.02851875", "0.02251875"))
        with self.assertRaises(engine.CostBudgetStop):
            self.ask(anthropic_reply(), run_id=retry_run)

        # The engine stops in a controlled way (resumable status, distinct from a provider quota error).
        class Graph:
            def invoke(self, *_args, **_kwargs):
                raise engine.CostBudgetStop(stopped.exception.decision)
        with patch.object(engine, "build_agent_graph", return_value=Graph()), \
                patch.dict("os.environ", {"REAPER_API_RUN_ID": run_id}):
            result = engine.run("t", isolated_data.DATA_DIR)
        self.assertEqual((result["status"], result["budget_stop"]["reason"]), ("budget_exceeded", "budget_exhausted"))
        self.assertNotIn("provider_error", result)
        api._store.complete_run(run_id, status="budget_exceeded", finished_at=api._utc(), exit_code=1, result=result)
        api._store.save_checkpoint(run_id, stage="agent_observe", next_stage="agent_decide",
                                   state={"workspace": str(Path(isolated_data.DATA_DIR).resolve())}, stage_result={})
        with patch.dict(api._runs, {}, clear=False):
            _, _, can_resume, _ = api._recovery_record(run_id)
        self.assertTrue(can_resume)
        # Resume after raising the budget: the run's earlier usage still counts (no reset).
        api.set_run_budget(run_id, api.BudgetRequest(budget_usd="0.1"))
        self.ask(anthropic_reply(), run_id=run_id)
        self.assertEqual(api._store.budget_status(run_id=run_id)["run"]["used_usd"], "0.018")
        changes = api._store.list_budget_changes(self.project["project_id"])
        self.assertEqual((changes[0]["budget"], changes[0]["old_limit_usd"], changes[0]["new_limit_usd"]), ("run", "0.03", "0.1"))

        # OpenAI without an enforced max_output_tokens cannot be estimated: not released under a budget.
        with self.assertRaises(engine.CostBudgetStop) as unbounded:
            self.ask(anthropic_reply(), run_id=run_id, provider="openai", model="gpt-6.1-terra", auth="api_key", options={})
        self.assertEqual(unbounded.exception.decision["reason"], "estimate_max_output_unknown")
        # Plan usage is never budget-checked as API usage and never switched to API billing.
        with patch.object(providers.chatgpt_auth, "access_token", return_value="plan-token"):
            with self.assertRaises(providers.ProviderError):
                self.ask(lambda _: httpx.Response(401, json={"error": {"code": "invalid_api_key"}}), run_id=run_id,
                         provider="openai", model="gpt-6.1-terra", auth="chatgpt", options={})
        last = api._store.list_provider_calls(run_id)[-1]
        self.assertEqual((last["billing"], last["cost_status"], last["reserved_usd"]), ("chatgpt_plan", "not_applicable", None))

    def test_billing_refusals_release_their_reservation_only_when_no_inference_ran(self):
        """v1.2.4 Phase C: documented billing refusals free the reservation; uncertain outcomes keep it."""
        run_id = self.new_run(budget="1")
        anthropic_credit = lambda _: httpx.Response(400, json={"type": "error", "error": {
            "type": "invalid_request_error", "message": "Your credit balance is too low to access the Anthropic API. "
            "Please go to Plans & Billing to upgrade or purchase credits."}, "request_id": "req_test"})
        openai_credit = lambda _: httpx.Response(429, json={"error": {
            "type": "insufficient_quota", "code": "credit_balance_exhausted", "message": "You have no credits remaining."}})
        cases = [(anthropic_credit, {}, True), (openai_credit, {"provider": "openai", "model": "gpt-6.1-terra",
                                                                "auth": "api_key", "options": {"max_output_tokens": 1000}}, True),
                 (lambda _: httpx.Response(400, json={"error": {"type": "invalid_request_error", "message": "bad"}}), {}, False),
                 (lambda _: httpx.Response(429, json={"error": {"type": "rate_limit_error", "message": "slow"}}), {}, False),
                 (lambda _: httpx.Response(500, json={"error": {"type": "api_error", "message": "x"}}), {}, False)]
        for reply, kwargs, released in cases:
            with self.assertRaises(providers.ProviderError) as failed:
                self.ask(reply, run_id=run_id, **kwargs)
            call = api._store.list_provider_calls(run_id)[-1]
            self.assertIsNotNone(call["reserved_usd"])  # the reservation amount stays on record
            self.assertEqual(call["cost_reason"] == "rejected_before_inference", released, call)
            if released:
                self.assertEqual((failed.exception.kind, failed.exception.disposition, call["cost_status"]),
                                 ("quota", "fail", "not_applicable"))
                self.assertTrue(call["error_message"])
        with self.assertRaises(providers.ProviderError):
            self.ask(lambda _: (_ for _ in ()).throw(httpx.ReadTimeout("timed out")), run_id=run_id)
        calls = api._store.list_provider_calls(run_id)
        uncertain = sum(Decimal(call["reserved_usd"]) for call in calls if call["cost_reason"] != "rejected_before_inference")
        self.assertEqual(Decimal(api._store.budget_status(run_id=run_id)["run"]["reserved_uncertain_usd"]), uncertain)
        self.assertEqual(sum(call["cost_reason"] == "rejected_before_inference" for call in calls), 2)

    def test_parallel_runs_cannot_claim_the_same_project_budget(self):
        api.set_project_budget(self.project["project_id"], api.ProjectBudgetRequest(project_budget_usd="1.00"))
        runs = [self.new_run() for _ in range(8)]
        estimate = {"estimate_usd": "0.6", "reason": None}
        barrier, decisions = threading.Barrier(len(runs)), []

        def reserve(run_id):
            barrier.wait()
            decisions.append(Store().reserve_provider_call(
                {"call_id": uuid.uuid4().hex, "run_id": run_id, "provider": "anthropic", "model": "claude-sonnet-4-6",
                 "auth": "api_key", "billing": "api"}, price=None, estimate=estimate))
        threads = [threading.Thread(target=reserve, args=(run_id,)) for run_id in runs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(decision["allowed"] for decision in decisions), 1)
        project = api.get_project_budget(self.project["project_id"])["project"]
        self.assertEqual((project["reserved_open_usd"], project["remaining_usd"]), ("0.6", "0.4"))
        # Costs before the activation stay visible but outside the budget scope.
        self.assertGreaterEqual(project["since"], self.project["created_at"])

    def test_recovery_after_hard_process_end(self):
        # The API startup closes calls a killed process left open: unknown cost, reservation kept in the budget.
        run_id = self.new_run(budget="1")
        api._store.reserve_provider_call({"call_id": "open-call", "run_id": run_id, "provider": "anthropic",
                                          "model": "claude-sonnet-4-6", "auth": "api_key", "billing": "api"},
                                         price=None, estimate={"estimate_usd": "0.25", "reason": None})
        self.assertIn(run_id, api._store.interrupt_active_runs())
        call = api._store.list_provider_calls(run_id)[0]
        self.assertEqual((call["status"], call["cost_status"], call["cost_reason"]), ("interrupted", "unknown", "interrupted"))
        self.assertEqual(api._store.budget_status(run_id=run_id)["run"]["reserved_uncertain_usd"], "0.25")
        # A late outcome of the killed process is ignored (no double count, no release).
        self.assertIsNone(api._store.finish_provider_call("open-call", status="succeeded", duration_ms=1,
                                                          usage={"input_tokens": 1, "output_tokens": 1}))

        # The supervisor ends the engine when the API process ends, even after a hard kill.
        parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        engine_process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            watch = supervisor._ParentWatch(parent.pid)
            self.assertTrue(watch.alive())
            parent.kill()
            parent.wait()
            started = time.monotonic()
            with self.assertRaises(supervisor.ParentExited):
                supervisor._wait(engine_process, 30, watch)
            self.assertLess(time.monotonic() - started, 5)
            watch.close()
        finally:
            for process in (parent, engine_process):
                process.kill()
                process.wait()


if __name__ == "__main__":
    unittest.main()
