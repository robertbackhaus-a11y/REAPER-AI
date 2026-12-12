# Copyright (c) 2026 Robert Backhaus

"""REAPER-AI iterative LangGraph tool agent with persisted recovery points."""

import argparse
import ast
import hashlib
import json
import os
import re
import sys
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from reaper_ai import pricing, system_tools
from reaper_ai.agent import AgentState, dispatch_tool, new_agent_state
from reaper_ai.mcp_client import discover_mcp_tools
from reaper_ai.persistence import StorageError, Store
from reaper_ai.providers import (DEFAULT_PROVIDER, USAGE_KEYS, ModelRequest, ProviderError, ProviderTimeout,
                                 credential, get_provider, normalize_usage, provider_class, redact,
                                 take_credentials)

# The run's provider configuration, set by the API from the run record (start and recovery).
# Without it (direct CLI use) the engine keeps the previous default: Ollama.
PROVIDER = os.environ.get("REAPER_PROVIDER", "").strip() or DEFAULT_PROVIDER
PROVIDER_ENDPOINT = os.environ.get("REAPER_PROVIDER_ENDPOINT", "").strip() or None
# OpenAI authentication method of the run (L09): api_key (also when unset) or chatgpt.
PROVIDER_AUTH = os.environ.get("REAPER_PROVIDER_AUTH", "").strip() or None
# The ChatGPT account the run is bound to (ID-token subject, not a credential).
PROVIDER_ACCOUNT = os.environ.get("REAPER_PROVIDER_ACCOUNT", "").strip() or None
MODEL = os.environ.get("REAPER_MODEL", "qwen3.6:35b")
MAX_WALL_SECONDS = 600
_MODEL_CALL_TIMEOUT_SECONDS = 300.0
_MODEL_PROTOCOL_OVERHEAD_BYTES = 512
_MAX_THINKING_CHARS = 12_000
# Temporary provider failures (rate limit, network, server): bounded retries within the run budget.
_MAX_CONSECUTIVE_PROVIDER_RETRIES = 3
_MAX_PROVIDER_RETRY_DELAY_SECONDS = 30.0
_RUN = ContextVar("reaper_run_metrics", default=None)
_LAST_MODEL_RESPONSE = ContextVar("reaper_last_model_response", default=None)


def _configure_utf8_stdio() -> None:
    """Keep JSON events writable when Windows inherits a legacy code page."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, OSError):
            continue


_configure_utf8_stdio()


def _emit_event(kind: str, **payload: Any) -> None:
    """Write one machine-readable event without losing an agent run to encoding."""
    event = {"type": kind, "timestamp": time.time(), **payload}
    try:
        print("REAPER_EVENT: " + json.dumps(event, ensure_ascii=False), flush=True)
    except UnicodeEncodeError:
        print("REAPER_EVENT: " + json.dumps(event, ensure_ascii=True), flush=True)


class RunBudgetExceeded(RuntimeError):
    pass


class CostBudgetStop(RuntimeError):
    """L14: a paid provider call was not released by the local run or project budget.

    No request was sent. The run stops with status ``budget_exceeded`` (distinct from a provider-side
    ``quota`` error), keeps its checkpoint and results, and can be resumed after the budget was adjusted
    or deliberately disabled. It is never retried automatically and never switches provider, model,
    account, authentication, or billing mode.
    """

    def __init__(self, decision: dict[str, Any]):
        super().__init__(decision.get("message") or "Budget does not release the next provider call")
        self.decision = decision


def _budget() -> dict[str, Any] | None:
    metrics = _RUN.get()
    if metrics is None:
        return None
    if time.monotonic() >= metrics["deadline"]:
        raise RunBudgetExceeded("Wall-time budget exhausted")
    return metrics


def _model_context_budget() -> int:
    """Keep each planner prompt within the configured local-model context."""
    try:
        configured = int(os.environ.get("REAPER_MODEL_CONTEXT_CHARS", "36000"))
    except ValueError:
        configured = 36_000
    return max(8_000, min(configured, 96_000))


def _model_options() -> dict[str, Any]:
    """Read the per-run model parameter snapshot; the provider applies its own defaults."""
    try:
        configured = json.loads(os.environ.get("REAPER_MODEL_OPTIONS", "{}"))
    except json.JSONDecodeError:
        configured = {}
    return configured if isinstance(configured, dict) else {}


def _shell_environment() -> str:
    """Describe the shell that the dispatcher will actually invoke."""
    if os.name == "nt":
        shell = system_tools.resolve_shell()
        exe = "pwsh" if shell["family"] == "pwsh" else "powershell"
        text = (f"{shell['name']} (`{exe} -NoProfile -NonInteractive -Command`); use PowerShell syntax, not Bash/CMD "
                "syntax such as `||` or `2>nul`. The tool's exit_code is the exit code of the last native program "
                "(1 when the last PowerShell command failed); output on stderr alone does not make a command fail.")
        if shell["family"] == "powershell":
            text += (" In Windows PowerShell 5.1, `2>&1` on a native program turns its stderr lines into errors and "
                     "makes the command fail; redirect stderr to a file instead.")
        return text
    return "POSIX `/bin/sh -c`; use POSIX shell syntax, not PowerShell or CMD syntax."


def _decision_system_prompt() -> str:
    """Keep Sentinel's technical contract intact while adding project guidance."""
    project_prompt = os.environ.get("REAPER_PROJECT_SYSTEM_PROMPT", "").strip()
    system = _AGENT_DECISION_SYSTEM.replace("{shell_environment}", _shell_environment())
    mode = _task_mode()
    if mode == "plan":
        system += "\n\n" + _TASK_PLANNING_CONTRACT
    elif mode == "queue":
        open_tasks = "\n".join(json.dumps({"task_id": task["task_id"], "title": task.get("title", ""),
                                           "prompt": _short_text(task.get("prompt"), 800)}, ensure_ascii=False)
                               for task in _open_tasks()) or "(none)"
        system += "\n\n" + _TASK_QUEUE_CONTRACT.replace("{open_tasks}", open_tasks)
    if not project_prompt:
        return system
    return system + "\n\nProject-specific instructions (supplemental; the technical contract above remains binding):\n" + project_prompt


# Task planning is a mode of the same Sentinel run, set by the API for the project's
# task list: "plan" turns a development goal into tasks, "queue" lets a task run
# propose changes to the open tasks after it. The API applies the result.
_MAX_PLANNED_TASKS = 20


def _task_mode() -> str:
    return os.environ.get("REAPER_TASK_MODE", "").strip()


def _open_tasks() -> list[dict[str, Any]]:
    try:
        tasks = json.loads(os.environ.get("REAPER_OPEN_TASKS", "[]"))
    except json.JSONDecodeError:
        return []
    if not isinstance(tasks, list):
        return []
    return [task for task in tasks if isinstance(task, dict) and isinstance(task.get("task_id"), str)]


def _planned_task(item: Any) -> dict[str, str] | None:
    if not isinstance(item, dict) or not isinstance(item.get("prompt"), str) or not item["prompt"].strip():
        return None
    title = item.get("title") if isinstance(item.get("title"), str) else ""
    return {"title": title.strip()[:200], "prompt": item["prompt"].strip()[:16_000]}


def _final_task_fields(decision: dict[str, Any]) -> dict[str, Any] | str:
    """Validate the task list fields of a final decision; a string is the error fed back to the model."""
    mode = _task_mode()
    if mode == "plan":
        tasks = decision.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            return "Task planning final report must include a non-empty `tasks` list"
        planned = [_planned_task(item) for item in tasks[:_MAX_PLANNED_TASKS]]
        if any(task is None for task in planned):
            return "Every planned task needs a non-empty string `prompt`"
        return {"task_plan": planned}
    if mode != "queue" or decision.get("task_updates") in (None, []):
        return {}
    updates = decision["task_updates"]
    if not isinstance(updates, list):
        return "`task_updates` must be a list"
    known = {task["task_id"] for task in _open_tasks()}
    accepted = []
    for item in updates[:_MAX_PLANNED_TASKS]:
        op = item.get("op") if isinstance(item, dict) else None
        if op not in {"update", "delete", "add"}:
            return "Every `task_updates` entry needs op update, delete or add"
        if op in {"update", "delete"} and item.get("task_id") not in known:
            return f"`task_updates` may only change listed open tasks, not {item.get('task_id')!r}"
        before = item.get("before_task_id")
        if op == "add" and before is not None and before not in known:
            return f"`before_task_id` must name a listed open task, not {before!r}"
        if op == "add" and _planned_task(item) is None:
            return "An added task needs a non-empty string `prompt`"
        if op == "update" and not any(isinstance(item.get(key), str) and item[key].strip() for key in ("title", "prompt")):
            return "A task update needs a new `title` or `prompt`"
        accepted.append({key: item[key].strip() for key in ("op", "task_id", "title", "prompt", "before_task_id")
                         if isinstance(item.get(key), str) and item[key].strip()})
    return {"task_updates": accepted}


_TASK_PLANNING_CONTRACT = """Task planning mode: this run plans the development goal in the task for the project's sequential task
list; it does not implement it. Inspect the project with the tools you need as far as needed to plan concretely.
Finish with `kind: final` and a `tasks` list in execution order:
"tasks":[{"title":"short imperative title","prompt":"self-contained assignment for one later run"}]
Each task later runs as a fresh Sentinel run that sees only its own prompt and the repository as the earlier tasks
left it. Each prompt names the files or components concerned, the concrete change and how to verify it. Prefer 2 to 8
focused tasks; do not plan tasks for committing, pushing or releasing.
Language: write every title, prompt and verification step in the language the user wrote the goal in (German goal ->
German tasks), not in the language of these instructions."""

_TASK_QUEUE_CONTRACT = """Task list mode: this run executes one task of the project's sequential task list. Do the current task
only. If evidence observed in this run shows that an open task listed below is wrong, obsolete, or that a step needed for
the overall goal is missing, add `task_updates` to the final decision:
"task_updates":[{"op":"update","task_id":"listed id","title":"optional","prompt":"optional"},
                {"op":"delete","task_id":"listed id"},
                {"op":"add","title":"short title","prompt":"self-contained assignment","before_task_id":"optional listed id"}]
Only the listed open tasks can be changed; added tasks go to the end unless `before_task_id` is given. Completed tasks
and their history stay unchanged. Omit `task_updates` when the remaining list still fits.
Open tasks after the current one:
{open_tasks}"""


class AgentRunState(TypedDict):
    """LangGraph state for the bounded, tool-driven agent path."""

    workspace: str
    task: str
    agent: AgentState
    status: str
    error: str
    details: list[dict[str, Any]]
    last_result: dict[str, Any] | None


def ask_json(system: str, user: str) -> dict[str, Any]:
    """Request one JSON decision through the provider-neutral model call path.

    Every call is one provider call (L08): it is recorded with its own ``call_id`` when it starts and
    once when it ends, succeeded or failed, with the usage the provider reported (also for a failed
    call) and the redacted error. A retry after a temporary failure is a new call on the same
    provider, model, authentication and account; nothing here ever switches them.
    """
    metrics = _budget()
    remaining = None
    if metrics is not None:
        metrics["model_calls"] += 1
        remaining = metrics["deadline"] - time.monotonic()
    provider = get_provider(PROVIDER, PROVIDER_ENDPOINT, PROVIDER_AUTH, PROVIDER_ACCOUNT)
    if getattr(provider, "token_mode", None):
        # L15: the API passed only the token bound to this run's endpoint.
        provider.pinned_key = credential(provider.credential_env)
    request = ModelRequest(provider=PROVIDER, model=MODEL, system=system, user=user, options=_model_options(),
                           timeout_seconds=_MODEL_CALL_TIMEOUT_SECONDS, remaining_seconds=remaining)
    call = {"call_id": uuid.uuid4().hex, "provider": PROVIDER, "model": MODEL, **_call_accounting()}
    # L14: budget check and reservation before every call, retries and resumed runs included.
    _reserve_call(metrics, call, provider, system, user)
    _emit_event("model_activity", status="started", **call)
    started = time.monotonic()
    try:
        response = provider.decide(request)
    except ProviderError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _remember_thinking(provider, exc.thinking)
        usage = _record_usage(metrics, exc.usage)
        error = exc.details()
        cost = _record_call_end(metrics, call, "failed", duration_ms, usage, error)
        _emit_event("model_activity", status="failed", **call, duration_ms=duration_ms,
                    error_kind=exc.kind, error_code=exc.code, error_status=exc.status_code,
                    error_disposition=exc.disposition, error=_short_text(str(exc)), **_usage_fields(usage),
                    **_cost_fields(cost))
        _after_paid_call(call)
        if exc.disposition == "retry":
            _wait_before_retry(metrics, exc)
        raise
    except Exception as exc:
        # Not a classified provider failure (e.g. a programming error): the call still counts as failed.
        _record_call_end(metrics, call, "failed", int((time.monotonic() - started) * 1000), _record_usage(metrics, None),
                         {"kind": "other", "message": _short_text(redact(f"{type(exc).__name__}: {exc}"))})
        raise
    duration_ms = int((time.monotonic() - started) * 1000)
    if metrics is not None:
        metrics["provider_retries"] = 0
    usage = _record_usage(metrics, response.usage())
    cost = _record_call_end(metrics, call, "succeeded", duration_ms, usage, None)
    # response_info: the provider's non-confidential response data and request evidence (v1.2.5), never messages.
    _emit_event("model_activity", status="completed", **call, duration_ms=duration_ms, **_usage_fields(usage),
                **_cost_fields(cost), response_info=response.info)
    _after_paid_call(call)
    _remember_thinking(provider, response.thinking)
    return response.decision


def _call_accounting() -> dict[str, str]:
    """Authentication and billing of the run's provider calls (L08); recorded, never switched."""
    if PROVIDER == DEFAULT_PROVIDER:
        return {"auth": "none", "billing": "local"}
    try:
        cls = provider_class(PROVIDER)
    except ProviderError:
        cls = None
    if cls is not None and cls.location == "local":
        # L15: a local OpenAI-compatible server has no external API fees; an optional local key is not billing.
        return {"auth": PROVIDER_AUTH or "none",
                "billing": "local"}
    if PROVIDER == "openai" and PROVIDER_AUTH == "chatgpt":
        return {"auth": "chatgpt", "billing": "chatgpt_plan"}
    # OpenAI and Anthropic API keys; Anthropic subscription API credits are API billing too (L10).
    return {"auth": "api_key", "billing": "api"}


def _call_store():
    """The run's store for per-call records, or None outside an API run (direct CLI use)."""
    return Store() if os.environ.get("REAPER_API_RUN_ID") else None


def _max_output_tokens(provider: Any) -> int | None:
    """The output limit the request actually enforces (OpenAI ``max_output_tokens``, Anthropic ``max_tokens``)."""
    try:
        options = provider.model_options(_model_options())
    except (ProviderError, AttributeError):
        return None
    value = options.get("max_output_tokens", options.get("max_tokens"))
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _reserve_call(metrics: dict[str, Any] | None, call: dict[str, Any], provider: Any, system: str, user: str) -> None:
    """Record the starting call with its price snapshot and, under an active budget, its reservation (L14).

    Raises ``CostBudgetStop`` when the budget does not release the call, before anything is sent.
    """
    store = _call_store()
    if store is None:
        return
    price, estimate = None, None
    if call["billing"] == "api":
        try:
            price = pricing.find_price(PROVIDER, MODEL, call["billing"])
        except pricing.PricingError as exc:
            if metrics is not None:
                metrics["pricing_error"] = _short_text(str(exc), 300)
        estimate = pricing.estimate_max_cost(price, pricing.estimate_input_tokens(system, user),
                                             _max_output_tokens(provider))
    try:
        decision = store.reserve_provider_call({**call, "run_id": os.environ["REAPER_API_RUN_ID"]},
                                               price=price, estimate=estimate)
    except StorageError as exc:
        if call["billing"] == "api":
            # Without the budget record a paid call cannot be released safely.
            raise CostBudgetStop({"allowed": False, "reason": "budget_storage_unavailable",
                                  "message": f"Budget could not be checked: {_short_text(str(exc), 300)}"}) from exc
        # Usage recording never ends a local or plan-funded run; the result reports incomplete usage.
        if metrics is not None:
            metrics["usage_recording_error"] = _short_text(str(exc), 300)
        return
    if not decision["allowed"]:
        _emit_event("budget_stop", provider=PROVIDER, model=MODEL, reason=decision["reason"],
                    scope=decision.get("scope"), message=decision["message"], run_budget=decision.get("run"),
                    project_budget=decision.get("project"), estimate=decision.get("estimate"))
        raise CostBudgetStop(decision)
    if decision.get("reserved_usd") is not None:
        call["reserved_usd"] = decision["reserved_usd"]


def _record_call_end(metrics: dict[str, Any] | None, call: dict[str, Any], status: str, duration_ms: int,
                     usage: dict[str, int | None], error: dict[str, Any] | None) -> dict[str, Any] | None:
    store = _call_store()
    if store is None:
        return None
    try:
        return store.finish_provider_call(call["call_id"], status=status, duration_ms=duration_ms, usage=usage,
                                          error=error)
    except StorageError as exc:
        if metrics is not None:
            metrics["usage_recording_error"] = _short_text(str(exc), 300)
        return None


def _cost_fields(cost: dict[str, Any] | None) -> dict[str, Any]:
    """``model_activity`` cost fields (L14): the call's API consumption value and its status."""
    if not cost:
        return {}
    return {"cost_status": cost["status"], "cost_usd": cost["cost_usd"], "cost_reason": cost["reason"]}


def _after_paid_call(call: dict[str, Any]) -> None:
    """After a reserved call: report the budget situation again, since the actual cost may differ from the
    estimate. A budget that no longer releases a call stops the run before the next provider call."""
    store = _call_store()
    if store is None or call.get("reserved_usd") is None:
        return
    try:
        status = store.budget_status(run_id=os.environ["REAPER_API_RUN_ID"])
    except StorageError:
        return
    _emit_event("budget_status", run_budget=status["run"], project_budget=status["project"])


def _usage_fields(usage: dict[str, int | None]) -> dict[str, Any]:
    """``model_activity`` usage fields: only reported values, and whether input and output were reported."""
    fields: dict[str, Any] = {key: value for key, value in usage.items() if value is not None}
    fields["usage_reported"] = usage.get("input_tokens") is not None and usage.get("output_tokens") is not None
    return fields


def _record_usage(metrics: dict[str, Any] | None, usage: dict[str, int | None] | None) -> dict[str, int | None]:
    """Add one call's reported usage to this process's totals; unreported values are never counted as zero.

    Returns the unified usage (``providers.normalize_usage``). The part keys (cached, cache
    creation/read, and reasoning tokens) are contained in the input and output totals and are
    summed separately, never added to them. ``calls_without_usage`` counts calls without both totals.
    """
    usage = normalize_usage(usage)
    if metrics is not None:
        for key in USAGE_KEYS:
            if usage[key] is not None:
                metrics[key] = (metrics.get(key) or 0) + usage[key]
        if usage["input_tokens"] is None or usage["output_tokens"] is None:
            metrics["calls_without_usage"] = metrics.get("calls_without_usage", 0) + 1
    return usage


def _wait_before_retry(metrics: dict[str, Any] | None, exc: ProviderError) -> None:
    """Back off before the next decision; too many consecutive temporary failures end the run."""
    if metrics is None:
        return
    metrics["provider_retries"] = metrics.get("provider_retries", 0) + 1
    if metrics["provider_retries"] > _MAX_CONSECUTIVE_PROVIDER_RETRIES:
        raise ProviderError(exc.provider, exc.kind, f"{exc} (gave up after {_MAX_CONSECUTIVE_PROVIDER_RETRIES} "
                            "consecutive temporary provider failures)", status_code=exc.status_code,
                            disposition="fail") from exc
    delay = exc.retry_after if exc.retry_after is not None else 2.0 ** metrics["provider_retries"]
    remaining = metrics["deadline"] - time.monotonic()
    delay = min(delay, _MAX_PROVIDER_RETRY_DELAY_SECONDS, max(0.0, remaining - 1.0))
    if delay > 0:
        time.sleep(delay)


def _run_usage(metrics: dict[str, Any], started: float) -> dict[str, Any]:
    """This engine process's usage; the API replaces it with the run-wide record of all processes (L08)."""
    usage: dict[str, Any] = {"model_calls": metrics["model_calls"], "scope": "process"}
    for key in (*USAGE_KEYS, "calls_without_usage", "usage_recording_error", "pricing_error"):
        if metrics.get(key) is not None:
            usage[key] = metrics[key]
    usage["elapsed_seconds"] = round(time.monotonic() - started, 1)
    # How the run's model usage is billed: local, api, or chatgpt_plan (never priced as API usage).
    accounting = _call_accounting()
    usage.update(billing=accounting["billing"], auth=accounting["auth"], provider=PROVIDER, model=MODEL)
    return usage


def _remember_thinking(provider: Any, thinking: str) -> None:
    _LAST_MODEL_RESPONSE.set({
        "provider": provider.provider_id,
        "missing_reason": f"{provider.label} response did not contain {provider.thinking_source}",
        "thinking_available": bool(thinking),
        "thinking": thinking[:_MAX_THINKING_CHARS],
        "thinking_truncated": len(thinking) > _MAX_THINKING_CHARS,
    })


_AGENT_DECISION_SYSTEM = """You are Sentinel, an autonomous local work agent. Return JSON only; never expose chain-of-thought.

Return exactly one decision:
{"kind":"action","reason":"short next-step rationale","action":{"tool":"supported tool","args":{}},
 "plan":[{"step":"short current or next purpose"}],"open_verifications":["required proof"],
 "verification_for":["proof established by this action"],"phase":"explore|plan|implement|verify",
 "current_task":"short concrete subgoal","decisions":["technical choice"],
 "information_gaps":[{"question":"unresolved question","evidence_needed":"specific missing evidence"}],
 "assessments":[{"claim":"technical conclusion","assessment":"supported|refuted|inconclusive",
                 "evidence":[{"path":"observed path","sha256":"observed hash","start_line":1,"end_line":2}]}],
 "question_updates":[{"question":"existing open question","resolution":"answered|inconclusive|open",
                      "evidence_needed":"specific missing proof","evidence":[{"path":"observed path","sha256":"observed hash","start_line":1,"end_line":2},{"tool":"observed tool name"}]}]}
or
{"kind":"final","outcome":"completed or partial","reason":"short completion or blockage rationale","summary":"concise evidence-based result",
 "verification":"what observed tool results establish","open_verifications":[],
 "question_updates":[{"question":"existing open question","resolution":"answered|inconclusive|open",
                      "evidence_needed":"specific missing proof","evidence":[{"path":"observed path","sha256":"observed hash","start_line":1,"end_line":2},{"tool":"observed tool name"}]}]}
`plan`, `open_verifications`, and `verification_for` are optional. `action.tool` must be supported and `action.args`
must be an object. The work-memory fields are optional and incremental: provide only additions or changes; never repeat
the whole memory merely to restate it. `decisions` and `information_gaps` are model proposals, not proof of a file
change or a passed check. An `assessment` links a model conclusion to observed tool evidence but remains a model
interpretation: a successful read supplies the requested source evidence only. It does not automatically support,
refute, or close a technical question. Every new `information_gaps` question must name its specific
`evidence_needed`. After evidence relevant to one of your questions is read, provide an `assessment` and a
`question_updates` entry with cited observed source or tool evidence, or leave it `open` and state the remaining evidence needed.
`question_updates` never changes a question solely because a tool call succeeded. Use `reason` only for a short
decision rationale, not private reasoning.

Work method for every decision:
1. Determine the user goal, current subgoal, success criteria, constraints, and project conventions from task, plan,
   progress, verification, tool facts, and observations.
2. Prefer already known facts. `working_memory.tool_facts` are observed tool evidence from reads, searches,
   index queries, changes, and checks; they establish only what the tool actually returned, not a broader semantic
   conclusion. `working_memory.model_proposals` are hypotheses and planned choices, never tool evidence.
   `information_gaps` states what tool evidence still does not establish. `code_findings` contain the corresponding source; do not reread an unchanged range unless
   new evidence makes it necessary. Inspect only information needed for the next useful action. Stop analysis once it
   is sufficient to implement or verify the current subgoal.
   Evidence references on an open question name tool-observed source already visible in `code_findings`; assess that
   evidence before requesting the same unchanged source again.
3. Choose the action with the clearest contribution to the remaining work. For a development request, move from focused
   inspection to a concrete, minimal change, then to a proportionate verification; planning and reading are means, not
   an end. Keep the existing plan when it remains valid; update it only when evidence changes the work.
4. Use the repository map for initial orientation. During `explore`, prefer index tools to broad scans: find files,
   symbols, or imports, then use `read_file_range` for the exact source needed. During `plan`, identify the affected
   functions and dependencies. During `implement`, make the concrete guarded change once sufficient evidence exists.
   During `verify`, run proportionate checks. A return to exploration needs a concrete missing fact. The engine records
   the reached phase from successful tool evidence; do not claim a later phase before the corresponding work is done.
5. Treat each tool result as the factual outcome. A technically successful call is not by itself task progress. After an
   error or an ineffective action, use its result to change strategy and correct the cause rather than repeat it without
   a new reason. Do not claim actions, tests, or facts without supporting tool results.
6. Track explicit verification work in `open_verifications`. A write proves that a write succeeded, not that the new
   behavior is correct: after a change, name the required independent check as an open point. When selecting the tool
   action that passes such a check, copy the exact matching open-point string into `verification_for`; that field closes
   it after the successful result. Do not overwrite a still-needed open point, and do not finalize while one remains.
7. Return `kind: final` only with successful tool evidence. Use `outcome: "completed"` when observed results sufficiently
   satisfy the user goal. Use `outcome: "partial"` when observed evidence establishes a concrete blocker or incomplete
   result; state the remaining work truthfully and do not describe it as success. If you previously set an open
   verification point that the observed evidence now satisfies, include `open_verifications: []` in the final decision.

Supported tools: list_files(path?, max_results?), search_text(query, path? file-or-directory, max_results?, case_sensitive?),
read_file(path, max_chars?), read_file_range(path, start_line, end_line, max_chars?), git_status, git_diff,
find_python, shell(command, timeout?), write_file(path, content, expected_hash?),
apply_patch(path, expected_text, replacement, expected_hash), index_status,
index_files(query?, language?, limit?), index_symbols(name, path?, limit?), index_file_symbols(path),
index_imports(path?), plus the exact qualified tools dynamically advertised in `mcp_tools` (for example
`mcp:server-name:tool-name`). MCP tools are external tools: use their advertised input schema and treat their result
as tool evidence, not automatically verified fact. Index tools are project-scoped metadata/navigation only; use `read_file_range` to retrieve source.
Paths may be workspace-relative or
absolute. Git is optional. Shell commands and writes use the started user's normal operating-system permissions.
The `shell` tool executes {shell_environment}.
Before modifying an existing text file, read it and pass that result's sha256 as expected_hash. Use `apply_patch` for
one exact, uniquely occurring source text replacement; use `write_file` for new files or whole-file replacement. Use
only the supported tools, respect tool errors and path rules, and never commit, push, or release automatically."""


def _short_text(value: Any, limit: int = 500) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[:limit] + "..."


def _string_list(value: Any) -> list[str] | None:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    return None


_WORK_PHASES = {"explore", "plan", "implement", "verify"}


def _ensure_work_memory(agent: dict[str, Any]) -> None:
    """Supply defaults for checkpoints written before the run-memory fields existed."""
    if agent.get("phase") not in _WORK_PHASES:
        agent["phase"] = "explore"
    if not isinstance(agent.get("current_task"), str):
        agent["current_task"] = ""
    for key in ("facts", "decisions", "information_gaps"):
        if not isinstance(agent.get(key), list):
            agent[key] = []
    for key in ("mcp_tools", "mcp_errors"):
        if not isinstance(agent.get(key), list):
            agent[key] = []
    progress = agent.get("progress") if isinstance(agent.get("progress"), dict) else {}
    agent["progress"] = progress
    if not isinstance(progress.get("sources"), list):
        progress["sources"] = progress.pop("findings", []) if isinstance(progress.get("findings"), list) else []
    else:
        progress.pop("findings", None)
    # Checkpoints written before P1 stored observed and proposed notes together.
    # Keep their useful content once, then save the compact shape at the next node.
    legacy_findings = agent.pop("findings", [])
    if isinstance(legacy_findings, list):
        observed = [item for item in legacy_findings if isinstance(item, dict) and item.get("status") == "observed"]
        proposed = [item for item in legacy_findings if isinstance(item, dict) and item.get("status") != "observed"]
        agent["facts"] = _append_unique(agent["facts"], observed)
        agent["decisions"] = _append_unique(agent["decisions"], proposed)
    legacy_questions = agent.pop("open_questions", [])
    if isinstance(legacy_questions, list):
        questions = []
        for item in legacy_questions:
            if isinstance(item, dict):
                questions.append({**item, "kind": item.get("kind", "question"), "status": item.get("status", "proposed")})
        agent["information_gaps"] = _append_unique(agent["information_gaps"], questions)
    agent.pop("completed_tasks", None)
    if not isinstance(agent.get("repository_map"), dict):
        agent["repository_map"] = {}
    if not isinstance(agent.get("pending_decision_trace"), dict):
        agent["pending_decision_trace"] = None


def _repository_map(agent: dict[str, Any], workspace: str, task: str) -> dict[str, Any]:
    """Load one compact, persistent index overview; details remain tool-queryable."""
    existing = agent.get("repository_map")
    if isinstance(existing, dict) and existing.get("workspace") == workspace:
        return existing
    project_id = os.environ.get("REAPER_PROJECT_ID", "")
    unavailable = {"available": False, "workspace": workspace}
    if not project_id:
        return unavailable
    try:
        store = Store()
        project = store.get_project(project_id)
        if project is None or Path(project["workspace"]).resolve() != Path(workspace).resolve():
            return unavailable
        status = store.index_status(project_id)
        files = store.index_files(project_id)
        terms = {term.casefold() for term in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", task)
                 if term.casefold() not in {"with", "from", "that", "this", "file", "files", "code", "change", "create"}}
        ranked = sorted(files, key=lambda item: (
            -sum(term in item["path"].casefold() for term in terms), item["path"]
        ))
        selected = ranked[:12]
        symbols: list[dict[str, Any]] = []
        for term in list(terms)[:6]:
            symbols.extend(store.find_index_symbols(project_id, term, limit=4))
        seen_symbols: set[tuple[str, str, int]] = set()
        symbol_map = []
        for symbol in symbols:
            marker = (symbol["path"], symbol["qualname"], symbol["start_line"])
            if marker not in seen_symbols:
                symbol_map.append({key: symbol.get(key) for key in ("path", "name", "qualname", "kind", "start_line", "end_line")})
                seen_symbols.add(marker)
        imports = []
        for item in selected[:6]:
            imports.extend(store.index_imports(project_id, item["path"]))
        return {
            "available": True, "project_id": project_id, "workspace": workspace,
            "status": {key: status.get(key) for key in ("scanned_at", "git_branch", "git_head", "file_count", "python_file_count", "symbol_count")},
            "files": [{key: item.get(key) for key in ("path", "language", "line_count", "sha256")} for item in selected],
            "symbols": symbol_map[:24],
            "imports": [{key: item.get(key) for key in ("path", "module", "imported_name", "local_module", "line")} for item in imports[:24]],
        }
    except StorageError:
        return unavailable


def _repository_map_snapshot(repository_map: Any) -> dict[str, Any]:
    """Keep orientation data useful without crowding out the current edit."""
    if not isinstance(repository_map, dict):
        return {}
    result = {key: repository_map.get(key) for key in ("available", "project_id", "workspace", "status") if key in repository_map}
    for key, fields in (("files", ("path", "language", "line_count")),
                        ("symbols", ("path", "qualname", "kind", "start_line", "end_line")),
                        ("imports", ("path", "module", "imported_name", "local_module", "line"))):
        values = repository_map.get(key)
        if isinstance(values, list):
            result[key] = [{field: item.get(field) for field in fields if field in item}
                           for item in values[:8] if isinstance(item, dict)]
    return result


def _mcp_tools_snapshot(agent: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose run-start discovery compactly without contacting MCP servers again."""
    tools = agent.get("mcp_tools") if isinstance(agent.get("mcp_tools"), list) else []
    return [{key: item.get(key) for key in ("tool", "server", "name", "description", "input_schema")}
            for item in tools if isinstance(item, dict) and isinstance(item.get("tool"), str)]


def _memory_text_items(value: Any, *, field: str, source_hashes: set[tuple[str, str]]) -> list[dict[str, Any]]:
    """Normalize model-supplied working notes without upgrading them to facts."""
    raw_items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        source: dict[str, Any] | None = None
        if isinstance(raw, dict):
            text = raw.get("summary", raw.get("text", raw.get(field, "")))
            candidate = raw.get("source")
            if isinstance(candidate, dict):
                path, digest = candidate.get("path"), candidate.get("sha256")
                if isinstance(path, str) and isinstance(digest, str) and (path, digest) in source_hashes:
                    source = {key: candidate[key] for key in ("path", "sha256", "start_line", "end_line") if key in candidate}
        else:
            text = raw
        if not isinstance(text, str) or not text.strip():
            continue
        item = {"status": "proposed", "kind": field, "summary": _short_text(text.strip(), 600)}
        if source is not None:
            item["source"] = source
        items.append(item)
    return items


def _observed_evidence_references(value: Any, sources: list[dict[str, Any]],
                                  facts: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Keep only observed source ranges or observed tool references as evidence."""
    source_ranges = [
        (item.get("path"), item.get("sha256"), item.get("start_line"), item.get("end_line"))
        for item in sources if isinstance(item, dict)
    ]
    references: list[dict[str, Any]] = []
    if not isinstance(value, list):
        return references
    for candidate in value:
        if not isinstance(candidate, dict):
            continue
        tool = candidate.get("tool")
        if isinstance(tool, str) and any(
            item.get("status") == "observed" and item.get("tool") == tool
            for item in facts or [] if isinstance(item, dict)
        ):
            references.append({"tool": tool})
            continue
        path, digest = candidate.get("path"), candidate.get("sha256")
        start, end = candidate.get("start_line"), candidate.get("end_line")
        if not all((isinstance(path, str), isinstance(digest, str), isinstance(start, int), isinstance(end, int))):
            continue
        if not any(path == source_path and digest == source_digest and
                   isinstance(source_start, int) and isinstance(source_end, int) and
                   source_start <= start <= end <= source_end
                   for source_path, source_digest, source_start, source_end in source_ranges):
            continue
        references.append({"path": path, "sha256": digest, "start_line": start, "end_line": end})
    return references


def _memory_assessment_items(value: Any, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Retain model assessments with references to observed source, never as facts."""
    raw_items = value if isinstance(value, list) else []
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        claim = raw.get("claim", raw.get("summary", ""))
        assessment = raw.get("assessment")
        if not isinstance(claim, str) or not claim.strip() or assessment not in {"supported", "refuted", "inconclusive"}:
            continue
        evidence = _observed_evidence_references(raw.get("evidence"), sources)
        item: dict[str, Any] = {
            "status": "proposed", "kind": "assessment", "summary": _short_text(claim.strip(), 600),
            "assessment": assessment,
        }
        if evidence:
            item["evidence"] = evidence
        items.append(item)
    return items


def _memory_question_items(value: Any, sources: list[dict[str, Any]],
                           facts: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Keep explicit model questions and their evidence need separate from tool facts."""
    raw_items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        question, evidence_needed, resolution, evidence = raw, "", "open", []
        if isinstance(raw, dict):
            question = raw.get("question", raw.get("summary", raw.get("text", "")))
            evidence_needed = raw.get("evidence_needed", "")
            resolution = raw.get("resolution", "open")
            evidence = _observed_evidence_references(raw.get("evidence"), sources, facts)
        if not isinstance(question, str) or not question.strip():
            continue
        if resolution not in {"open", "answered", "inconclusive"}:
            resolution = "open"
        # A model may update its own question only with actual observed evidence;
        # a successful tool call alone does not perform this update.
        if resolution != "open" and not evidence:
            resolution = "open"
        item: dict[str, Any] = {
            "status": "proposed", "kind": "question", "summary": _short_text(question.strip(), 600),
            "resolution": resolution,
        }
        if isinstance(evidence_needed, str) and evidence_needed.strip():
            item["evidence_needed"] = _short_text(evidence_needed.strip(), 600)
        if evidence:
            item["evidence"] = evidence
        items.append(item)
    return items


def _apply_question_updates(agent: dict[str, Any], updates: list[dict[str, Any]]) -> None:
    """Record a model's evidence-linked question assessment without tool-side closure."""
    gaps = [item for item in agent.get("information_gaps", []) if isinstance(item, dict)]
    for update in updates:
        for index, gap in enumerate(gaps):
            if gap.get("kind") == "question" and gap.get("summary") == update.get("summary"):
                gaps[index] = {**gap, **update}
                break
        else:
            gaps.append(update)
    agent["information_gaps"] = gaps


def _append_unique(items: list[dict[str, Any]], additions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep accumulated notes stable across decisions while avoiding exact repeats."""
    seen = {(item.get("status"), item.get("summary"), str(item.get("source")),
             item.get("assessment"), item.get("resolution"), item.get("evidence_needed"),
             str(item.get("evidence"))) for item in items if isinstance(item, dict)}
    result = [item for item in items if isinstance(item, dict)]
    for item in additions:
        marker = (item.get("status"), item.get("summary"), str(item.get("source")),
                  item.get("assessment"), item.get("resolution"), item.get("evidence_needed"),
                  str(item.get("evidence")))
        if marker not in seen:
            result.append(item)
            seen.add(marker)
    return result


def _compact_memory_item(item: dict[str, Any]) -> dict[str, Any]:
    """Serialize evidence for a decision without replaying a tool's full payload."""
    compact = {key: item.get(key) for key in ("status", "kind", "tool", "query", "path", "source", "assessment",
                                               "resolution", "evidence_needed")
               if key in item}
    compact["summary"] = _short_text(item.get("summary", ""), 500)
    locations = item.get("locations")
    if isinstance(locations, list):
        compact["locations"] = [
            {key: _short_text(location.get(key), 240) for key in ("path", "line", "text") if key in location}
            for location in locations[:4] if isinstance(location, dict)
        ]
    evidence = item.get("evidence")
    if isinstance(evidence, list):
        compact["evidence"] = [
            {key: value for key, value in entry.items()
             if key in {"path", "sha256", "tool", "name", "qualname", "kind", "start_line", "end_line", "module", "local_module"}}
            for entry in evidence[:4] if isinstance(entry, dict)
        ]
    elif isinstance(evidence, dict):
        compact["evidence"] = {
            key: (_short_text(evidence[key], 1_200) if isinstance(evidence[key], str) else evidence[key])
            for key in ("file_count", "symbol_count", "git_branch", "git_head", "scanned_at",
                        "server", "name", "structured_content", "exit_code", "stdout", "stderr")
            if key in evidence
        }
    return compact


def _work_memory_snapshot(agent: dict[str, Any]) -> dict[str, Any]:
    """Present current, compact evidence before historical notes and observations."""
    _ensure_work_memory(agent)
    facts = [item for item in agent["facts"] if isinstance(item, dict)]
    gaps = [item for item in agent["information_gaps"] if isinstance(item, dict)]
    open_questions = [
        item for item in gaps
        if item.get("kind") == "question" and item.get("resolution", "open") == "open"
    ]
    other_gaps = [
        item for item in gaps
        if not (item.get("kind") == "question" and item.get("resolution", "open") == "open")
    ]
    return {
        "current_task": _short_text(agent["current_task"], 600),
        "phase": agent["phase"],
        # Open questions define the evidence required for the next action and
        # must not be displaced by older source or tool-history gaps.
        "open_questions": [_compact_memory_item(item) for item in open_questions[-8:]],
        # These two categories intentionally remain separate: only tool
        # outcomes enter facts; model-supplied notes stay proposed until a
        # later tool result establishes the relevant claim.
        "tool_facts": [_compact_memory_item(item) for item in facts[-10:]],
        "model_proposals": [_compact_memory_item(item) for item in agent["decisions"][-8:]],
        "information_gaps": [_compact_memory_item(item) for item in other_gaps[-6:]],
    }


def _update_work_memory_from_decision(agent: dict[str, Any], decision: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Apply incremental model notes and return accepted interpretations for tracing."""
    _ensure_work_memory(agent)
    current_task = decision.get("current_task")
    if isinstance(current_task, str) and current_task.strip():
        agent["current_task"] = _short_text(current_task.strip(), 600)
    source_hashes = {
        (item.get("path"), item.get("sha256")) for item in agent.get("progress", {}).get("sources", [])
        if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str)
    }
    sources = [item for item in agent.get("progress", {}).get("sources", []) if isinstance(item, dict)]
    for key in ("decisions", "findings", "completed_tasks"):
        agent["decisions"] = _append_unique(
            agent["decisions"], _memory_text_items(decision.get(key), field=key, source_hashes=source_hashes)
        )
    assessments = _memory_assessment_items(decision.get("assessments"), sources)
    agent["decisions"] = _append_unique(agent["decisions"], assessments)
    for key in ("information_gaps", "open_questions"):
        agent["information_gaps"] = _append_unique(
            agent["information_gaps"], _memory_question_items(decision.get(key), sources, agent["facts"])
        )
    question_updates = _memory_question_items(decision.get("question_updates"), sources, agent["facts"])
    _apply_question_updates(agent, question_updates)
    return {"assessments": assessments, "question_updates": question_updates}


def _captured_end(finding: dict[str, Any]) -> int | None:
    """Return the last complete source line represented by a finding."""
    start, end, content = finding.get("start_line"), finding.get("end_line"), finding.get("content")
    if not isinstance(start, int) or not isinstance(end, int) or not isinstance(content, str):
        return None
    line_breaks = content.count("\n")
    # A truncated final fragment is useful context, but is not evidence that its
    # line was fully read. A complete source file may legitimately omit a final
    # newline, so retain that line unless the content was clipped.
    clipped = bool(finding.get("truncated") or finding.get("context_truncated"))
    observed_end = start + line_breaks - 1 if content.endswith("\n") else start + line_breaks
    if clipped and not content.endswith("\n"):
        observed_end -= 1
    return min(end, observed_end) if observed_end >= start else None


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _source_coverage(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Describe completed, not merely requested, source ranges by file revision."""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for finding in findings:
        path, digest, start = finding.get("path"), finding.get("sha256"), finding.get("start_line")
        captured_end = _captured_end(finding)
        if not isinstance(path, str) or not isinstance(digest, str) or not isinstance(start, int):
            continue
        entry = grouped.setdefault((path, digest), {"path": path, "sha256": digest, "ranges": [], "unread_from": []})
        if captured_end is not None:
            entry["ranges"].append((start, captured_end))
        if bool(finding.get("truncated") or finding.get("context_truncated")):
            entry["unread_from"].append((captured_end + 1) if captured_end is not None else start)
    coverage: list[dict[str, Any]] = []
    for entry in grouped.values():
        ranges = _merge_intervals(entry["ranges"])
        gaps = [[ranges[index][1] + 1, ranges[index + 1][0] - 1]
                for index in range(len(ranges) - 1) if ranges[index][1] + 1 < ranges[index + 1][0]]
        item: dict[str, Any] = {"path": entry["path"], "sha256": entry["sha256"],
                                "covered_ranges": [[start, end] for start, end in ranges]}
        if gaps:
            item["unread_ranges"] = gaps
        if entry["unread_from"]:
            # A later range can fill the tail that an earlier truncated read
            # did not capture. Advance each incomplete point through contiguous
            # completed coverage before telling the model what remains unknown.
            unread_points: list[int] = []
            for unread_from in entry["unread_from"]:
                for range_start, range_end in ranges:
                    if range_start <= unread_from <= range_end:
                        unread_from = range_end + 1
                    elif range_start > unread_from:
                        break
                unread_points.append(unread_from)
            item["unread_from"] = min(unread_points)
        coverage.append(item)
    return coverage


def _uncovered_ranges(start: int, end: int, covered: list[tuple[int, int]]) -> list[tuple[int, int]]:
    remaining: list[tuple[int, int]] = []
    cursor = start
    for covered_start, covered_end in _merge_intervals(covered):
        if covered_end < cursor:
            continue
        if covered_start > end:
            break
        if cursor < covered_start:
            remaining.append((cursor, min(end, covered_start - 1)))
        cursor = max(cursor, covered_end + 1)
    if cursor <= end:
        remaining.append((cursor, end))
    return remaining


def _non_overlapping_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Retain each complete source line once, preferring the newest read."""
    covered: dict[tuple[str, str], list[tuple[int, int]]] = {}
    retained: list[dict[str, Any]] = []
    for finding in reversed(findings):
        path, digest, start = finding.get("path"), finding.get("sha256"), finding.get("start_line")
        captured_end = _captured_end(finding)
        if not isinstance(path, str) or not isinstance(digest, str) or not isinstance(start, int) or captured_end is None:
            continue
        key = (path, digest)
        lines = finding["content"].splitlines(keepends=True)
        for range_start, range_end in _uncovered_ranges(start, captured_end, covered.get(key, [])):
            offset = range_start - start
            length = range_end - range_start + 1
            content = "".join(lines[offset:offset + length])
            if not content:
                continue
            item = {field: finding.get(field) for field in ("path", "sha256", "truncated", "original_length", "captured_length")}
            item.update({"start_line": range_start, "end_line": range_end, "content": content})
            retained.append(item)
        covered[key] = _merge_intervals([*covered.get(key, []), (start, captured_end)])
    return list(reversed(retained))


def _coherent_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join adjacent retained ranges so a function reaches the model intact."""
    joined: list[dict[str, Any]] = []
    ordered = sorted(findings, key=lambda item: (str(item.get("path", "")), str(item.get("sha256", "")),
                                                 item.get("start_line", 0)))
    for finding in ordered:
        if (joined and finding.get("path") == joined[-1].get("path") and
                finding.get("sha256") == joined[-1].get("sha256") and
                isinstance(finding.get("start_line"), int) and
                finding["start_line"] == joined[-1].get("end_line", 0) + 1):
            joined[-1]["content"] += finding["content"]
            joined[-1]["end_line"] = finding["end_line"]
            joined[-1]["truncated"] = bool(joined[-1].get("truncated") or finding.get("truncated"))
            continue
        joined.append(dict(finding))
    return joined


def _implementation_intent(agent: dict[str, Any]) -> bool:
    """Recognize a concrete proposed change without treating it as completed work."""
    notes = [agent.get("current_task", "")]
    notes.extend(item.get("summary", "") for item in agent.get("decisions", []) if isinstance(item, dict))
    text = " ".join(note for note in notes if isinstance(note, str)).casefold()
    return bool(re.search(r"\b(add|implement|change|update|write|create|replace|fix|remove)\b", text))


def _reconcile_work_phase(agent: dict[str, Any]) -> None:
    """Promote a concrete, evidence-backed plan without claiming it is complete."""
    if agent.get("phase") == "plan" and _implementation_intent(agent):
        agent["phase"] = "implement"


def _reconcile_information_gaps(agent: dict[str, Any]) -> None:
    """Drop no-match searches once later source evidence has superseded them."""
    source_paths = {
        item.get("path") for item in agent.get("progress", {}).get("sources", [])
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item.get("content")
    }
    agent["information_gaps"] = [gap for gap in agent.get("information_gaps", []) if not (
        isinstance(gap, dict) and gap.get("kind") == "search_gap" and
        (not isinstance(gap.get("path"), str) or gap.get("path") in source_paths)
    )]


def _link_question_evidence(agent: dict[str, Any]) -> None:
    """Attach an explicitly requested source to an open question without resolving it."""
    sources = [item for item in agent.get("progress", {}).get("sources", []) if isinstance(item, dict)]
    for question in agent.get("information_gaps", []):
        if not isinstance(question, dict) or question.get("kind") != "question" or question.get("resolution", "open") != "open":
            continue
        requested = " ".join(str(question.get(key, "")) for key in ("summary", "evidence_needed")).casefold()
        evidence = [item for item in question.get("evidence", []) if isinstance(item, dict)]
        for source in sources:
            path, digest, start, end = (source.get(key) for key in ("path", "sha256", "start_line", "end_line"))
            if not all((isinstance(path, str), isinstance(digest, str), isinstance(start, int), isinstance(end, int))):
                continue
            # A filename named by the model is an objective link to the
            # requested evidence. Do not infer semantic closure from it.
            if Path(path).name.casefold() not in requested and path.casefold() not in requested:
                continue
            reference = {"path": path, "sha256": digest, "start_line": start, "end_line": end}
            if reference not in evidence:
                evidence.append(reference)
        if evidence:
            question["evidence"] = evidence


def _context_range_scores(agent: dict[str, Any], findings: list[dict[str, Any]]) -> list[int]:
    """Rank individual source ranges for the next action, not their whole file."""
    notes = [agent.get("current_task", "")]
    notes.extend(item.get("summary", "") for item in agent.get("decisions", []) if isinstance(item, dict))
    open_questions = [
        item for item in agent.get("information_gaps", [])
        if isinstance(item, dict) and item.get("kind") == "question" and item.get("resolution", "open") == "open"
    ]
    for question in open_questions:
        notes.extend((question.get("summary", ""), question.get("evidence_needed", "")))
    terms = {term.casefold() for note in notes if isinstance(note, str)
             for term in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", note)}
    recent_reads = [
        {key: item.get(key) for key in ("path", "sha256", "start_line", "end_line")}
        for item in agent.get("progress", {}).get("sources", []) if isinstance(item, dict)
    ]
    search_locations = [location for item in agent.get("facts", [])
                        if isinstance(item, dict) and item.get("kind") == "search_result"
                        for location in item.get("locations", []) if isinstance(location, dict)]
    scores: list[int] = []
    for index, finding in enumerate(findings):
        path, start, end = finding.get("path"), finding.get("start_line"), finding.get("end_line")
        if not isinstance(path, str) or not isinstance(start, int) or not isinstance(end, int):
            scores.append(-1)
            continue
        path_terms = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", path.casefold()))
        content = finding.get("content", "").casefold()
        matches = sum(term in path_terms or re.search(rf"\b{re.escape(term)}\b", content) is not None
                      for term in terms)
        score = matches * 100
        # A dispatcher-truncated *full-file* read is weaker edit context than
        # a targeted range. A range can be truncated only at its final source
        # line and still be the newest, most relevant evidence; penalizing it
        # here used to hide it from the very next decision.
        if finding.get("truncated") and isinstance(finding.get("original_length"), int):
            score -= 5_000
        # A latest, focused read is direct evidence about the active edit.  It
        # wins ties over an older range from the same file without hiding a
        # separately relevant Store/API convention.
        for recency, source in enumerate(reversed(recent_reads), start=1):
            if source.get("path") != path:
                continue
            read_start, read_end = source.get("start_line"), source.get("end_line")
            if isinstance(read_start, int) and isinstance(read_end, int) and not (end < read_start or start > read_end):
                score += 1_000 + max(0, 100 - recency)
                break
        for location in search_locations:
            line = location.get("line")
            if location.get("path") == path and isinstance(line, int) and start <= line <= end:
                score += 500
        for question in open_questions:
            evidence_items = question.get("evidence", [])
            for evidence in evidence_items if isinstance(evidence_items, list) else []:
                if not isinstance(evidence, dict) or evidence.get("path") != path:
                    continue
                if evidence.get("sha256") not in (None, finding.get("sha256")):
                    continue
                evidence_start, evidence_end = evidence.get("start_line"), evidence.get("end_line")
                if isinstance(evidence_start, int) and isinstance(evidence_end, int) and start <= evidence_end and end >= evidence_start:
                    # An open question explicitly names this observed range as
                    # its needed evidence. Keep it visible ahead of generic
                    # history, but leave the question open for model assessment.
                    score += 10_000
        scores.append(score + index)
    return scores


def _task_bound_finding_indexes(agent: dict[str, Any], findings: list[dict[str, Any]]) -> set[int]:
    """Identify observed ranges explicitly named by the active work."""
    notes = [agent.get("current_task", "")]
    notes.extend(item.get("summary", "") for item in agent.get("decisions", []) if isinstance(item, dict))
    open_questions = [
        item for item in agent.get("information_gaps", [])
        if isinstance(item, dict) and item.get("kind") == "question" and item.get("resolution", "open") == "open"
    ]
    for question in open_questions:
        notes.extend((question.get("summary", ""), question.get("evidence_needed", "")))
    text = " ".join(note.casefold() for note in notes if isinstance(note, str))
    indexes: set[int] = set()
    for index, finding in enumerate(findings):
        path, digest = finding.get("path"), finding.get("sha256")
        start, end = finding.get("start_line"), finding.get("end_line")
        if not all((isinstance(path, str), isinstance(digest, str), isinstance(start, int), isinstance(end, int))):
            continue
        if path.casefold() in text or Path(path).name.casefold() in text:
            indexes.add(index)
            continue
        for question in open_questions:
            evidence_items = question.get("evidence", [])
            for evidence in evidence_items if isinstance(evidence_items, list) else []:
                if (isinstance(evidence, dict) and evidence.get("path") == path and
                        evidence.get("sha256") in (None, digest)):
                    evidence_start, evidence_end = evidence.get("start_line"), evidence.get("end_line")
                    if isinstance(evidence_start, int) and isinstance(evidence_end, int) and start <= evidence_end and end >= evidence_start:
                        indexes.add(index)
                        break
            if index in indexes:
                break
    return indexes


def _select_context_findings(agent: dict[str, Any], findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep active source evidence before filling context with ranked history."""
    scores = _context_range_scores(agent, findings)
    task_bound = _task_bound_finding_indexes(agent, findings)
    ordered_indexes = [
        *(index for index in sorted(task_bound, key=lambda item: scores[item], reverse=True)),
        *(index for index, _ in sorted(enumerate(findings), key=lambda entry: scores[entry[0]], reverse=True)
          if index not in task_bound),
    ]
    selected_indexes: list[int] = []
    for index in ordered_indexes:
        candidate = findings[index]
        path, digest = candidate.get("path"), candidate.get("sha256")
        start, end = candidate.get("start_line"), candidate.get("end_line")
        if not all((isinstance(path, str), isinstance(digest, str), isinstance(start, int), isinstance(end, int))):
            continue
        duplicate = False
        for selected_index in selected_indexes:
            selected = findings[selected_index]
            selected_start, selected_end = selected.get("start_line"), selected.get("end_line")
            if (selected.get("path") != path or selected.get("sha256") != digest or
                    not isinstance(selected_start, int) or not isinstance(selected_end, int)):
                continue
            overlap = max(0, min(end, selected_end) - max(start, selected_start) + 1)
            if not overlap:
                continue
            # A clipped range can still contain a large, useful tail after a
            # one-line boundary overlap.  Let _non_overlapping_findings()
            # remove only the duplicated lines; reject only a near-identical
            # range that contributes no meaningful new source.
            if overlap * 2 >= end - start + 1:
                duplicate = True
                break
        if not duplicate:
            selected_indexes.append(index)
    # Deduplicate only the ranges that will be shown. Doing so before ranking
    # can fuse a full-file capture with a later targeted range, after which
    # truncation keeps only the unrelated beginning of the combined excerpt.
    selected = [findings[index] for index in selected_indexes]
    coherent = _coherent_findings(_non_overlapping_findings(list(reversed(selected))))
    coherent_scores = _context_range_scores(agent, coherent)
    coherent_bound = _task_bound_finding_indexes(agent, coherent)
    return [
        *(coherent[index] for index in sorted(coherent_bound, key=lambda item: coherent_scores[item], reverse=True)),
        *(entry[1] for entry in sorted(enumerate(coherent), key=lambda entry: coherent_scores[entry[0]], reverse=True)
          if entry[0] not in coherent_bound),
    ]


def _progress_snapshot(agent: dict[str, Any]) -> dict[str, Any]:
    """Compact changes and verification state, separate from sources and history."""
    progress = agent.get("progress") if isinstance(agent.get("progress"), dict) else {}
    return {
        "last_change": progress.get("last_change"),
        "checks": list(progress.get("checks", []))[-12:],
        "open_verifications": list(progress.get("open_verifications", [])),
        "errors": list(progress.get("errors", []))[-12:],
        "last_reason": _short_text(progress.get("last_reason", "")),
    }


def _source_fact_finding(finding: dict[str, Any]) -> dict[str, Any] | None:
    """Summarize every source read as tool-confirmed evidence, never model prose."""
    path, digest, content = finding.get("path"), finding.get("sha256"), finding.get("content")
    start_line, end_line = finding.get("start_line"), finding.get("end_line")
    if not all((isinstance(path, str), isinstance(digest, str), isinstance(content, str),
                isinstance(start_line, int), isinstance(end_line, int))):
        return None
    facts: list[str] = []
    try:
        tree = ast.parse(content)
        for node in ast.walk(tree):
            line = start_line + node.lineno - 1 if hasattr(node, "lineno") else None
            if isinstance(node, ast.ClassDef):
                facts.append(f"class {node.name} at line {line}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                try:
                    signature = ast.unparse(node.args)
                except (TypeError, ValueError):
                    signature = "..."
                facts.append(f"{prefix} {node.name}({signature}) at line {line}")
            elif isinstance(node, ast.Import):
                facts.append("imports " + ", ".join(alias.name for alias in node.names))
            elif isinstance(node, ast.ImportFrom):
                module = "." * node.level + (node.module or "")
                facts.append(f"imports from {module}: " + ", ".join(alias.name for alias in node.names))
    except SyntaxError:
        # Ranges inside an indented scope or a clipped final definition are not
        # independently parseable. Preserve only declaration/import lines that
        # occur verbatim in the observed text; this is not a substitute AST.
        for offset, line in enumerate(content.splitlines(), start=0):
            match = re.match(r"^\s*((?:async\s+def|def|class)\s+[A-Za-z_]\w*[^:]*:|"
                             r"from\s+[^\s]+\s+import\s+.+|import\s+.+)$", line)
            if match:
                facts.append(f"{match.group(1).strip()} at line {start_line + offset}")
    unique = list(dict.fromkeys(facts))[:8]
    range_summary = f"Observed {path} lines {start_line}-{end_line}"
    detail = "; ".join(unique)
    return {
        "status": "observed",
        "kind": "source_fact",
        # A targeted excerpt frequently starts or ends inside a scope and
        # therefore cannot be parsed as a standalone Python module.  The read
        # is still observed tool evidence: without this record, an identical read
        # produces no memory update and the following decision cannot tell
        # that it gained no new information.
        "summary": _short_text(range_summary + (f": {detail}" if detail else "."), 1_200),
        "source": {"path": path, "sha256": digest, "start_line": start_line, "end_line": end_line},
    }


def _observed_tool_knowledge(action: dict[str, Any], result: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Turn every information-bearing tool result into compact, sourced run knowledge.

    This is deliberately one update point for file, search, index, change, and
    verification evidence.  It records what a tool established, never a model
    interpretation, and leaves full result payloads in the checkpointed
    observation history.
    """
    tool = action.get("tool") if isinstance(action.get("tool"), str) else "tool"
    args = action.get("args") if isinstance(action.get("args"), dict) else {}
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    if not result.get("ok"):
        error = _short_text(result.get("error", "Tool failed"), 600)
        return ([{"status": "observed", "kind": "tool_error",
                  "summary": f"{tool} failed: {error}", "tool": tool, "args": args}],
                [{"status": "observed", "kind": "tool_error",
                  "summary": f"Resolve the {tool} failure before relying on its result: {error}", "tool": tool}])

    source = {key: data.get(key) for key in ("path", "sha256", "start_line", "end_line")
              if isinstance(data.get(key), (str, int))}
    facts: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    if tool in {"read_file", "read_file_range"} and isinstance(data.get("content"), str):
        finding = {key: data.get(key) for key in ("path", "start_line", "end_line", "sha256", "content",
                                                    "truncated", "original_length", "captured_length")}
        if tool == "read_file_range":
            finding["end_line"] = data.get("captured_end_line", data.get("last_line", finding["end_line"]))
        source_fact = _source_fact_finding(finding)
        if source_fact is not None:
            source_fact["tool"] = tool
            facts.append(source_fact)
        if data.get("truncated"):
            gaps.append({"status": "observed", "kind": "source_gap",
                         "summary": f"Only part of {source.get('path', args.get('path', 'file'))} is captured; read a targeted missing range if needed.",
                         "source": source})
    elif tool == "search_text":
        matches = data.get("matches") if isinstance(data.get("matches"), list) else []
        locations = [{key: item.get(key) for key in ("path", "line", "text")}
                     for item in matches[:12] if isinstance(item, dict) and isinstance(item.get("path"), str)
                     and isinstance(item.get("line"), int)]
        query = args.get("query", "")
        facts.append({"status": "observed", "kind": "search_result",
                      "summary": _short_text(f"Search {query!r} in {args.get('path', '.')}: {len(matches)} match(es)", 600),
                      "tool": tool, "query": query, "path": args.get("path", "."), "locations": locations})
        if locations:
            gaps.append({"status": "observed", "kind": "source_gap",
                         "summary": f"Search found source locations for {query!r}; read a matching range for implementation details if they are still needed.",
                         "tool": tool, "query": query, "locations": locations})
        else:
            gaps.append({"status": "observed", "kind": "search_gap",
                         "summary": f"Search {query!r} found no matches; refine the query or use indexed structure.",
                         "tool": tool, "query": query, "path": args.get("path", ".")})
    elif tool.startswith("index_"):
        payload_key = {"index_files": "files", "index_symbols": "symbols", "index_file_symbols": "symbols",
                       "index_imports": "imports", "index_status": "index"}.get(tool, "")
        payload = data.get(payload_key)
        if isinstance(payload, list):
            entries = [{key: item.get(key) for key in ("path", "name", "qualname", "kind", "start_line", "end_line", "module", "local_module")}
                       for item in payload[:12] if isinstance(item, dict)]
            summary = f"{tool} returned {len(payload)} indexed entr{'y' if len(payload) == 1 else 'ies'}"
        elif isinstance(payload, dict):
            entries = {key: payload.get(key) for key in ("file_count", "symbol_count", "git_branch", "git_head", "scanned_at")}
            summary = f"{tool} returned current repository-index status"
        else:
            entries, summary = [], f"{tool} completed"
        facts.append({"status": "observed", "kind": "repository_index", "summary": _short_text(summary, 600),
                      "tool": tool, "args": args, "evidence": entries})
    elif tool == "list_files":
        files = data.get("files") if isinstance(data.get("files"), list) else []
        facts.append({"status": "observed", "kind": "file_listing",
                      "summary": f"Listed {len(files)} file(s) below {args.get('path', '.')}", "tool": tool,
                      "paths": [item.get("path") for item in files[:20] if isinstance(item, dict)]})
    elif tool in {"write_file", "apply_patch"}:
        # Actual changes already have their own hash-bound progress evidence.
        # Do not duplicate that record as a generic fact.
        pass
    elif isinstance(tool, str) and tool.startswith("mcp:"):
        content = data.get("content") if isinstance(data.get("content"), list) else []
        text = "\n".join(item.get("text", "") for item in content if isinstance(item, dict) and
                         isinstance(item.get("text"), str))
        structured = data.get("structured_content")
        facts.append({"status": "observed", "kind": "mcp_tool_result",
                      "summary": _short_text(f"{tool} returned: {text}" if text else f"{tool} succeeded", 900),
                      "tool": tool, "args": args,
                      "evidence": {"server": data.get("server"), "name": data.get("name"),
                                   "structured_content": _short_text(json.dumps(structured, ensure_ascii=False), 1_200)
                                   if structured is not None else ""}})
    else:
        output = result.get("stdout") if isinstance(result.get("stdout"), str) else ""
        stderr = result.get("stderr") if isinstance(result.get("stderr"), str) else ""
        evidence = {key: _short_text(value, 1_200) for key, value in data.items()
                    if key in {"output", "diff", "error"} and isinstance(value, str) and value.strip()}
        if tool == "shell":
            evidence["exit_code"] = result.get("exit_code")
            if output.strip():
                evidence["stdout"] = _short_text(output, 1_200)
            if stderr.strip():
                evidence["stderr"] = _short_text(stderr, 1_200)
        facts.append({"status": "observed", "kind": "tool_result",
                      "summary": _short_text(f"{tool} succeeded" + (f": {output.strip()}" if output.strip() else ""), 900),
                      "tool": tool, "args": args, "evidence": evidence})
    return facts, gaps


def _record_observed_knowledge(agent: dict[str, Any], facts: list[dict[str, Any]], gaps: list[dict[str, Any]]) -> None:
    """Merge common tool knowledge and explicitly retain an ineffective repeat."""
    before = len([item for item in agent["facts"] if isinstance(item, dict)])
    agent["facts"] = _append_unique(agent["facts"], facts)
    if facts and len(agent["facts"]) == before:
        tool = facts[0].get("tool", "tool")
        agent["facts"] = _append_unique(agent["facts"], [{
            "status": "observed", "kind": "repeat",
            "summary": f"The latest successful {tool} action added no new tool evidence; use the retained facts or address an explicit information gap.",
            "tool": tool,
        }])
    agent["information_gaps"] = _append_unique(agent["information_gaps"], gaps)[-32:]


def _advance_phase_from_evidence(agent: dict[str, Any], action: dict[str, Any], result: dict[str, Any]) -> None:
    """Make working phases evidence-based while retaining dynamic backwards research."""
    if not result.get("ok"):
        return
    tool = action.get("tool")
    if tool in {"list_files", "index_status", "index_files", "index_symbols", "index_file_symbols", "index_imports", "find_python"}:
        agent["phase"] = "explore"
    elif tool in {"search_text", "read_file", "read_file_range"}:
        # A focused read can fill a concrete implementation detail.  Do not
        # discard a pending implementation decision merely because its source
        # was reread; a later decision can still return to research explicitly.
        if agent.get("phase") not in {"implement", "verify"}:
            agent["phase"] = "implement" if _implementation_intent(agent) else "plan"
    elif tool in {"write_file", "apply_patch"}:
        agent["phase"] = "implement"
    elif tool in {"shell", "git_status", "git_diff"} and (
        action.get("verification_for") or agent.get("phase") in {"implement", "verify"}
    ):
        agent["phase"] = "verify"


def _knowledge_mentions_path(item: dict[str, Any], path: str) -> bool:
    """Identify a path in any compact evidence shape before invalidating changed facts."""
    if item.get("path") == path:
        return True
    source = item.get("source")
    if isinstance(source, dict) and source.get("path") == path:
        return True
    for key in ("locations", "paths"):
        values = item.get(key)
        if isinstance(values, list):
            for value in values:
                if value == path or (isinstance(value, dict) and value.get("path") == path):
                    return True
    evidence = item.get("evidence")
    if isinstance(evidence, list):
        return any(isinstance(entry, dict) and entry.get("path") == path for entry in evidence)
    return False


def _resolve_source_gaps(agent: dict[str, Any], action: dict[str, Any], result: dict[str, Any]) -> None:
    """Clear source gaps once their cited range is read; expire superseded searches."""
    if not result.get("ok"):
        return
    if action.get("tool") == "search_text":
        args = action.get("args") if isinstance(action.get("args"), dict) else {}
        path = args.get("path", ".")
        # A later focused search supersedes an earlier no-match attempt in the
        # same location. The zero-match result remains an observed fact, but it
        # is no longer an actionable information gap.
        agent["information_gaps"] = [gap for gap in agent.get("information_gaps", []) if not (
            isinstance(gap, dict) and gap.get("kind") == "search_gap" and gap.get("path", ".") == path
        )]
        return
    if action.get("tool") not in {"read_file", "read_file_range"}:
        return
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    path, start, end = data.get("path"), data.get("start_line"), data.get("captured_end_line", data.get("end_line"))
    if not isinstance(path, str) or not isinstance(start, int) or not isinstance(end, int):
        return
    retained = []
    for gap in agent.get("information_gaps", []):
        if not isinstance(gap, dict) or gap.get("kind") != "source_gap":
            retained.append(gap)
            continue
        locations = gap.get("locations")
        source = gap.get("source") if isinstance(gap.get("source"), dict) else {}
        location_matches = isinstance(locations, list) and any(
            isinstance(location, dict) and location.get("path") == path and start <= location.get("line", -1) <= end
            for location in locations
        )
        cited = (source.get("path") == path) or location_matches
        if not cited:
            retained.append(gap)
    agent["information_gaps"] = retained


def _record_progress(agent: dict[str, Any], observation: dict[str, Any]) -> None:
    """Persist checks plus read-source evidence without suppressing any action."""
    _ensure_work_memory(agent)
    progress = dict(agent.get("progress") or {})
    action = observation.get("action") if isinstance(observation.get("action"), dict) else {}
    result = observation.get("result") if isinstance(observation.get("result"), dict) else {}
    ok = bool(result.get("ok"))
    progress["checks"] = [*progress.get("checks", []), {
        "step": observation.get("step"), "tool": action.get("tool"), "ok": ok,
        "exit_code": result.get("exit_code"), "summary": _short_text(result.get("error") if not ok else "tool completed"),
    }][-12:]
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    if ok and action.get("tool") in {"read_file", "read_file_range"} and isinstance(data.get("content"), str) and data["content"]:
        finding = {key: data.get(key) for key in ("path", "start_line", "end_line", "sha256", "content",
                                                    "truncated", "original_length", "captured_length")}
        if action.get("tool") == "read_file_range":
            finding["end_line"] = data.get("captured_end_line", data.get("last_line", finding["end_line"]))
        if isinstance(finding["path"], str):
            key = (finding["path"], finding["start_line"], finding["end_line"])
            findings = list(progress.get("sources", []))
            for index, previous in enumerate(findings):
                if isinstance(previous, dict) and (previous.get("path"), previous.get("start_line"),
                                                   previous.get("end_line")) == key:
                    findings[index] = finding
                    break
            else:
                findings.append(finding)
            progress["sources"] = findings
    changes = result.get("changes")
    if isinstance(changes, list):
        paths = [item.get("path") for item in changes if isinstance(item, dict) and isinstance(item.get("path"), str)]
        if paths:
            progress["last_change"] = {"step": observation.get("step"), "tool": action.get("tool"), "paths": paths}
            # A write refreshes the persistent index in the dispatcher. Rebuild the compact map only for the next
            # decision so it cannot advertise the old file hash.
            agent["repository_map"] = {}
            for change in changes:
                if not isinstance(change, dict) or not isinstance(change.get("path"), str):
                    continue
                path, after_hash = change["path"], change.get("after_hash")
                # Old source-linked notes are not facts about a changed file.
                progress["sources"] = [item for item in progress.get("sources", []) if not (
                    isinstance(item, dict) and item.get("path") == path and item.get("sha256") != after_hash
                )]
                agent["facts"] = [item for item in agent["facts"] if not (
                    isinstance(item, dict) and _knowledge_mentions_path(item, path) and
                    (not isinstance(item.get("source"), dict) or item["source"].get("sha256") != after_hash)
                )]
                agent["information_gaps"] = [item for item in agent.get("information_gaps", []) if not (
                    isinstance(item, dict) and _knowledge_mentions_path(item, path)
                )]
    _resolve_source_gaps(agent, action, result)
    facts, gaps = _observed_tool_knowledge(action, result)
    _record_observed_knowledge(agent, facts, gaps)
    _reconcile_information_gaps(agent)
    # Evidence linking must see the source captured by this observation, not
    # the previous progress snapshot.
    agent["progress"] = progress
    _link_question_evidence(agent)
    _advance_phase_from_evidence(agent, action, result)
    if not ok:
        progress["errors"] = [*progress.get("errors", []), {"step": observation.get("step"),
                              "tool": action.get("tool"), "error": _short_text(result.get("error", "Tool failed"))}][-12:]
    elif action.get("tool") not in {"read_file", "read_file_range"}:
        resolved = _string_list(action.get("verification_for"))
        if resolved:
            progress["open_verifications"] = [item for item in progress.get("open_verifications", []) if item not in resolved]


def _decision_error(agent: dict[str, Any], error: str) -> dict[str, Any]:
    observation = {"step": agent["current_step"] + 1, "action": {"tool": "model_decision", "args": {}},
                   "result": {"tool": "model_decision", "ok": False, "exit_code": None, "stdout": "", "stderr": "",
                              "data": {}, "changes": [], "error": error, "duration_ms": 0}}
    agent["observations"] = [*agent["observations"], observation]
    agent["current_step"] += 1
    agent["next_action"] = None
    _record_progress(agent, observation)
    _emit_event("agent_decision", decision_kind="invalid", tool="model_decision", reason=_short_text(error),
                progress=_progress_snapshot(agent), verification_status=agent["verification"].get("status"))
    return {"agent": agent, "status": "agent_decision_error", "error": "", "details": agent["observations"],
            "last_result": None}


def _agent_prompt(state: AgentRunState) -> str:
    """Prioritize durable run work notes, then factual progress and source excerpts."""
    agent = state["agent"]
    budget = _model_context_budget() - len(_decision_system_prompt().encode("utf-8")) - _MODEL_PROTOCOL_OVERHEAD_BYTES
    progress = _progress_snapshot(agent)
    plan = [item for item in agent.get("plan", []) if isinstance(item, dict)][-8:]
    prompt = {"task": state["task"], "current_task": agent.get("current_task", ""), "phase": agent.get("phase", "explore"),
              "workspace": state["workspace"],
              "path_rule": "Paths may be workspace-relative or absolute.",
              "shell_environment": _shell_environment(),
              "working_memory": _work_memory_snapshot(agent), "progress": progress, "verification": agent["verification"],
              "code_findings": [], "visible_source_coverage": [],
              "context_omissions": [],
              "source_coverage": [], "repository_map": _repository_map_snapshot(agent.get("repository_map")),
              "mcp_tools": _mcp_tools_snapshot(agent), "mcp_discovery_errors": agent.get("mcp_errors", []),
              "plan": plan, "current_step": agent["current_step"], "previous_observations": []}
    used = len(json.dumps(prompt, ensure_ascii=False).encode("utf-8"))
    findings = [finding for finding in agent.get("progress", {}).get("sources", [])
                if isinstance(finding, dict) and isinstance(finding.get("content"), str) and finding["content"]]
    prompt["source_coverage"] = _source_coverage(findings)
    used = len(json.dumps(prompt, ensure_ascii=False).encode("utf-8"))
    findings = _select_context_findings(agent, findings)
    task_bound = _task_bound_finding_indexes(agent, findings)
    retained: list[dict[str, Any]] = []
    source_sizes: list[int] = []
    if findings:
        available = max(0, budget - used)
        for index, finding in enumerate(findings):
            header = {key: finding.get(key) for key in ("path", "start_line", "end_line", "sha256",
                                                          "truncated", "original_length", "captured_length")}
            if isinstance(header["start_line"], int) and isinstance(header["end_line"], int):
                content = finding["content"]
                observed_end = (header["start_line"] + content.count("\n") - 1
                                if content.endswith("\n") else header["start_line"] + content.count("\n"))
                header["end_line"] = min(header["end_line"], observed_end)
            header_size = len(json.dumps({**header, "content": ""}, ensure_ascii=False).encode("utf-8"))
            if header_size >= available:
                if index in task_bound:
                    prompt["context_omissions"].append({
                        "path": header.get("path"), "sha256": header.get("sha256"),
                        "start_line": header.get("start_line"), "end_line": header.get("end_line"),
                        "reason": "context_budget",
                    })
                continue
            source_size = len(finding["content"].encode("utf-8"))
            share = min(source_size, available - header_size)
            item = {**header, "content": finding["content"].encode("utf-8")[:share].decode("utf-8", "ignore")}
            retained.append(item)
            source_sizes.append(source_size)
            available -= header_size + len(item["content"].encode("utf-8"))
        while retained and used + sum(len(json.dumps(item, ensure_ascii=False).encode("utf-8")) for item in retained) > budget:
            overflow = used + sum(len(json.dumps(value, ensure_ascii=False).encode("utf-8")) for value in retained) - budget
            expandable = [item for item in reversed(retained) if item["content"]]
            if not expandable:
                retained.pop()
                continue
            item = expandable[0]
            content = item["content"].encode("utf-8")
            item["content"] = content[:max(0, len(content) - max(1, overflow))].decode("utf-8", "ignore")
        for item, source_size in zip(retained, source_sizes):
            context_size = len(item["content"].encode("utf-8"))
            item["context_truncated"] = context_size < source_size
            start_line, end_line = item.get("start_line"), item.get("end_line")
            if isinstance(start_line, int) and isinstance(end_line, int):
                content = item["content"]
                observed_end = (start_line + content.count("\n") - 1
                                if content.endswith("\n") else start_line + content.count("\n"))
                item["end_line"] = min(end_line, observed_end)
    prompt["code_findings"] = retained
    prompt["visible_source_coverage"] = _source_coverage(retained)
    while retained and len(json.dumps(prompt, ensure_ascii=False).encode("utf-8")) > budget:
        overflow = len(json.dumps(prompt, ensure_ascii=False).encode("utf-8")) - budget
        expandable = [item for item in reversed(retained) if item["content"]]
        if not expandable:
            retained.pop()
        else:
            item = expandable[0]
            content = item["content"].encode("utf-8")
            item["content"] = content[:max(0, len(content) - max(1, overflow))].decode("utf-8", "ignore")
    # The final JSON-size trim can remove complete lines. Recompute metadata
    # afterwards so the trace and visible coverage describe the exact content
    # sent to Ollama, rather than the pre-trim excerpt.
    for item, source_size in zip(retained, source_sizes):
        content = item["content"]
        item["context_truncated"] = len(content.encode("utf-8")) < source_size
        start_line, end_line = item.get("start_line"), item.get("end_line")
        if isinstance(start_line, int) and isinstance(end_line, int):
            observed_end = (start_line + content.count("\n") - 1
                            if content.endswith("\n") else start_line + content.count("\n"))
            item["end_line"] = min(end_line, observed_end)
    prompt["visible_source_coverage"] = _source_coverage(retained)
    used += sum(len(json.dumps(item, ensure_ascii=False).encode("utf-8")) for item in retained)
    used = len(json.dumps(prompt, ensure_ascii=False).encode("utf-8"))
    chosen: list[dict[str, Any]] = []
    for observation in reversed(agent["observations"]):
        action = observation.get("action") if isinstance(observation.get("action"), dict) else {}
        result = observation.get("result") if isinstance(observation.get("result"), dict) else {}
        if action.get("tool") in {"read_file", "read_file_range"}:
            continue
        item = {"step": observation.get("step"), "tool": action.get("tool"), "ok": bool(result.get("ok"))}
        if action.get("tool") == "shell":
            item["exit_code"] = result.get("exit_code")
        if not result.get("ok"):
            item["error"] = _short_text(result.get("error", "Tool failed"))
            # v1.2.7: a failed command's own output is evidence too (a test runner's verdict is on stdout/stderr).
            if action.get("tool") == "shell":
                for stream in ("stdout", "stderr"):
                    if result.get(stream):
                        item[stream] = _short_text(result[stream], max(1_024, budget // 12))
        elif action.get("tool") in {"write_file", "apply_patch"}:
            item["changes"] = result.get("changes", [])
        else:
            item["data"] = result.get("data", {})
            if result.get("stdout"):
                item["stdout"] = _short_text(result["stdout"], max(1_024, budget // 12))
            if action.get("tool") == "shell" and result.get("stderr"):
                item["stderr"] = _short_text(result["stderr"], max(1_024, budget // 12))
        encoded = json.dumps(item, ensure_ascii=False).encode("utf-8")
        if used + len(encoded) > budget:
            continue
        chosen.append(item)
        used += len(encoded)
    prompt["previous_observations"] = list(reversed(chosen))
    return json.dumps(prompt, ensure_ascii=False)


def _fact_markers(agent: dict[str, Any]) -> set[str]:
    """Identify the observed tool facts available before or after one action."""
    return {
        json.dumps(_compact_memory_item(item), ensure_ascii=False, sort_keys=True)
        for item in agent.get("facts", [])
        if isinstance(item, dict) and item.get("status") == "observed" and item.get("kind") != "repeat"
    }


def _action_signature(action: dict[str, Any] | None) -> str | None:
    if not isinstance(action, dict):
        return None
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or not isinstance(args, dict):
        return None
    return json.dumps({"tool": tool, "args": args}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _trace_context(prompt: str, system: str) -> dict[str, Any]:
    """Record the decision-relevant portions of the exact serialized prompt."""
    payload = json.loads(prompt)
    memory = payload.get("working_memory") if isinstance(payload.get("working_memory"), dict) else {}
    excerpts = []
    for item in payload.get("code_findings", []):
        if not isinstance(item, dict):
            continue
        content = item.get("content") if isinstance(item.get("content"), str) else ""
        excerpts.append({
            **{key: item.get(key) for key in ("path", "start_line", "end_line", "sha256", "context_truncated") if key in item},
            "content_chars": len(content),
            "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        })
    return {
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "prompt_bytes": len(prompt.encode("utf-8")),
        "system_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest(),
        "system_bytes": len(system.encode("utf-8")),
        "task": payload.get("task"),
        "current_task": payload.get("current_task"),
        "phase": payload.get("phase"),
        "open_questions": memory.get("open_questions", []),
        "tool_facts": memory.get("tool_facts", []),
        "model_proposals": memory.get("model_proposals", []),
        "information_gaps": memory.get("information_gaps", []),
        "mcp_tools": payload.get("mcp_tools", []),
        "mcp_discovery_errors": payload.get("mcp_discovery_errors", []),
        "visible_source_coverage": payload.get("visible_source_coverage", []),
        "context_omissions": payload.get("context_omissions", []),
        "source_excerpts": excerpts,
        "open_verifications": payload.get("progress", {}).get("open_verifications", []),
    }


def _trace_result(result: dict[str, Any]) -> dict[str, Any]:
    """Keep the tool outcome diagnostic without duplicating full captured output."""
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    return {
        "ok": bool(result.get("ok")),
        "exit_code": result.get("exit_code"),
        "duration_ms": result.get("duration_ms"),
        "error": _short_text(result.get("error", ""), 800),
        "changes": result.get("changes", []),
        "data_keys": sorted(data)[:24],
    }


def _emit_model_thinking(*, trace_id: str, step: int) -> None:
    """Expose only the provider's separate thinking field when the provider supplied it."""
    response = _LAST_MODEL_RESPONSE.get()
    if not isinstance(response, dict) or not response.get("thinking_available"):
        reason = (response or {}).get("missing_reason") or "No model response was received"
        _emit_event("model_thinking", trace_id=trace_id, step=step, model=MODEL, available=False, reason=reason)
        return
    _emit_event("model_thinking", trace_id=trace_id, step=step, model=MODEL, available=True,
                thinking=response.get("thinking", ""), truncated=bool(response.get("thinking_truncated")))


def _agent_action(decision: dict[str, Any], workspace: str, project_id: str | None = None) -> dict[str, Any] | None:
    action = decision.get("action")
    if not isinstance(action, dict) or not isinstance(action.get("tool"), str):
        return None
    args = action.get("args", {})
    if not isinstance(args, dict):
        return None
    if action["tool"] == "read_file_range":
        missing = [name for name in ("path", "start_line", "end_line") if name not in args]
        if missing:
            raise ValueError(f"read_file_range requires argument(s): {', '.join(missing)}")
        if not isinstance(args["path"], str) or not args["path"].strip():
            raise ValueError("read_file_range requires a non-empty string path")
        start_line, end_line = args["start_line"], args["end_line"]
        if (not isinstance(start_line, int) or isinstance(start_line, bool) or
                not isinstance(end_line, int) or isinstance(end_line, bool) or
                start_line < 1 or end_line < start_line):
            raise ValueError("read_file_range requires positive integer start_line/end_line with end_line >= start_line")
    context: dict[str, str] = {"workspace": workspace}
    if project_id:
        context["project_id"] = project_id
    requested_context = action.get("context")
    if isinstance(requested_context, dict) and isinstance(requested_context.get("cwd"), str):
        context["cwd"] = requested_context["cwd"]
    request: dict[str, Any] = {"tool": action["tool"], "args": args, "context": context}
    verification_for = _string_list(decision.get("verification_for"))
    if verification_for:
        request["verification_for"] = verification_for
    return request


def agent_prepare(state: AgentRunState) -> dict[str, Any]:
    _emit_event("phase_changed", phase="agent_prepare")
    agent = dict(state["agent"])
    _ensure_work_memory(agent)
    agent["repository_map"] = _repository_map(agent, state["workspace"], state["task"])
    discovery = discover_mcp_tools()
    agent["mcp_tools"] = discovery.get("tools", [])
    agent["mcp_errors"] = discovery.get("errors", [])
    return {"agent": agent, "status": "agent_prepared", "error": "", "last_result": None}


def agent_decide(state: AgentRunState) -> dict[str, Any]:
    _emit_event("phase_changed", phase="agent_decide")
    agent = dict(state["agent"])
    agent["progress"] = dict(agent.get("progress") or {})
    agent["verification"] = dict(agent.get("verification") or {})
    _ensure_work_memory(agent)
    _reconcile_information_gaps(agent)
    _reconcile_work_phase(agent)
    if not agent["repository_map"]:
        agent["repository_map"] = _repository_map(agent, state["workspace"], state["task"])
    system = _decision_system_prompt()
    prompt = _agent_prompt(state)
    step = agent["current_step"] + 1
    run_id = os.environ.get("REAPER_API_RUN_ID")
    trace_id = f"{run_id or 'local'}:{step}"
    previous = agent["observations"][-1] if agent["observations"] else {}
    previous_action = previous.get("action") if isinstance(previous, dict) else None
    trace = {
        "trace_id": trace_id, "run_id": run_id, "step": step, "provider": PROVIDER, "model": MODEL,
        "context": _trace_context(prompt, system), "phase_before": agent.get("phase"),
        "previous_action": {"step": previous.get("step"), "action": previous_action}
        if isinstance(previous_action, dict) else None,
        "_fact_markers": sorted(_fact_markers(agent)),
        "_previous_action_signature": _action_signature(previous_action),
    }
    _LAST_MODEL_RESPONSE.set(None)
    try:
        decision = ask_json(system, prompt)
    except (RunBudgetExceeded, ProviderTimeout, CostBudgetStop):
        raise
    except Exception as exc:
        if isinstance(exc, ProviderError) and exc.disposition == "fail":
            # Permanent authentication or configuration failures end the run explicitly.
            raise
        error = f"Agent decision failed: {exc}"
        _emit_model_thinking(trace_id=trace_id, step=step)
        _emit_event("decision_trace", trace_state="decision", trace_id=trace_id, run_id=run_id, step=step,
                    model=MODEL, context=trace["context"], phase_before=trace["phase_before"],
                    decision_kind="invalid", reason=error, action=None)
        return _decision_error(agent, f"Agent decision failed: {exc}")
    plan = decision.get("plan")
    if isinstance(plan, list) and plan and all(isinstance(item, dict) for item in plan):
        existing_steps = {str(item.get("step")) for item in agent["plan"] if isinstance(item, dict)}
        agent["plan"] = [*agent["plan"], *[item for item in plan if str(item.get("step")) not in existing_steps]]
    memory_updates = _update_work_memory_from_decision(agent, decision)
    reason = _short_text(decision.get("reason", ""))
    agent["progress"]["last_reason"] = reason
    kind = decision.get("kind")
    _emit_model_thinking(trace_id=trace_id, step=step)
    if kind == "final":
        # A final decision may explicitly reconcile verification points that
        # its observed evidence satisfies.  The action branch already applies
        # this field, but handling it only there made a read-only run unable to
        # finish after the model had set an analysis proof point for itself.
        final_open_points = _string_list(decision.get("open_verifications"))
        if final_open_points is not None:
            agent["progress"]["open_verifications"] = final_open_points
        unresolved_questions = [
            _compact_memory_item(item) for item in agent.get("information_gaps", [])
            if isinstance(item, dict) and item.get("kind") == "question" and item.get("resolution", "open") == "open"
        ]
        _emit_event("decision_trace", trace_state="decision", trace_id=trace_id, run_id=run_id, step=step,
                    model=MODEL, context=trace["context"], phase_before=trace["phase_before"],
                    decision_kind="final", reason=reason, action=None,
                    model_assessments=memory_updates["assessments"],
                    question_updates=memory_updates["question_updates"],
                    unresolved_questions=unresolved_questions)
        successful = any(observation.get("result", {}).get("ok") for observation in agent["observations"])
        if not successful:
            return _decision_error(agent, "Agent attempted final report without successful tool evidence")
        if agent["progress"].get("open_verifications"):
            return _decision_error(agent, "Agent attempted final report while explicit verification points remain open")
        outcome = decision.get("outcome", "completed")
        if outcome not in {"completed", "partial"}:
            return _decision_error(agent, "Agent final outcome must be completed or partial")
        task_fields = _final_task_fields(decision)
        if isinstance(task_fields, str):
            return _decision_error(agent, task_fields)
        verification = dict(agent["verification"])
        verification.update(task_fields)
        verification.update({"status": "ready", "summary": str(decision.get("summary", ""))[:4_000],
                             "model_assessment": str(decision.get("verification", ""))[:4_000],
                             "observed_tools": len(agent["observations"]), "outcome": outcome})
        if unresolved_questions:
            verification["unresolved_questions"] = unresolved_questions
        agent["verification"] = verification
        agent["next_action"] = None
        _emit_event("agent_decision", decision_kind="final", tool="final", reason=reason,
                    progress=_progress_snapshot(agent), verification_status=verification["status"])
        return {"agent": agent, "status": "agent_finalizing", "error": ""}
    if kind != "action":
        _emit_event("decision_trace", trace_state="decision", trace_id=trace_id, run_id=run_id, step=step,
                    model=MODEL, context=trace["context"], phase_before=trace["phase_before"],
                    decision_kind="invalid", reason=reason or "Agent decision must be an action or final report", action=None)
        return _decision_error(agent, "Agent decision must be an action or final report")
    open_points = _string_list(decision.get("open_verifications"))
    if open_points is not None:
        agent["progress"]["open_verifications"] = open_points
    try:
        repository_map = agent.get("repository_map") if isinstance(agent.get("repository_map"), dict) else {}
        action = _agent_action(decision, state["workspace"], repository_map.get("project_id"))
    except ValueError as exc:
        _emit_event("decision_trace", trace_state="decision", trace_id=trace_id, run_id=run_id, step=step,
                    model=MODEL, context=trace["context"], phase_before=trace["phase_before"],
                    decision_kind="invalid", reason=str(exc), action=None)
        return _decision_error(agent, str(exc))
    if action is None:
        _emit_event("decision_trace", trace_state="decision", trace_id=trace_id, run_id=run_id, step=step,
                    model=MODEL, context=trace["context"], phase_before=trace["phase_before"],
                    decision_kind="invalid", reason="Agent action requires a tool name and object arguments", action=None)
        return _decision_error(agent, "Agent action requires a tool name and object arguments")
    trace["action"] = {"tool": action["tool"], "args": action["args"]}
    trace["reason"] = reason
    agent["pending_decision_trace"] = trace
    _emit_event("decision_trace", trace_state="decision", trace_id=trace_id, run_id=run_id, step=step,
                model=MODEL, context=trace["context"], phase_before=trace["phase_before"],
                decision_kind="action", reason=reason, action=trace["action"],
                model_assessments=memory_updates["assessments"],
                question_updates=memory_updates["question_updates"])
    agent["next_action"] = action
    _emit_event("agent_decision", decision_kind="action", tool=action["tool"], step=agent["current_step"] + 1,
                reason=reason, progress=_progress_snapshot(agent),
                verification_status=agent["verification"].get("status"))
    return {"agent": agent, "status": "agent_action_ready", "error": ""}


def agent_execute(state: AgentRunState) -> dict[str, Any]:
    _emit_event("phase_changed", phase="agent_execute")
    _budget()
    agent = dict(state["agent"])
    action = agent.get("next_action")
    if not isinstance(action, dict):
        return {"status": "agent_failed", "error": "Agent has no action to execute"}
    budgets = dict(agent["budgets"])
    _emit_event("tool_started", tool=action.get("tool"), action=action)
    result = dispatch_tool(action)
    budgets["tool_calls"] = budgets.get("tool_calls", 0) + 1
    agent["budgets"] = budgets
    _emit_event("tool_completed", tool=action.get("tool"), ok=result["ok"], exit_code=result["exit_code"],
                duration_ms=result["duration_ms"], error=result["error"])
    return {"agent": agent, "last_result": result, "status": "agent_executed", "error": ""}


def agent_observe(state: AgentRunState) -> dict[str, Any]:
    _emit_event("phase_changed", phase="agent_observe")
    agent = dict(state["agent"])
    action = agent.get("next_action")
    result = state.get("last_result")
    if not isinstance(action, dict) or not isinstance(result, dict):
        return {"status": "agent_failed", "error": "Agent observation lacks action or result"}
    observation = {"step": agent["current_step"] + 1, "action": action, "result": result}
    _record_progress(agent, observation)
    # A successful source read is retained once in progress.sources.  Historical
    # observations keep its metadata for recovery and diagnostics, not a second
    # complete copy of the same text.
    if action.get("tool") in {"read_file", "read_file_range"}:
        historical_result = dict(result)
        historical_data = dict(result.get("data") or {})
        historical_data.pop("content", None)
        historical_result["data"] = historical_data
        observation = {**observation, "result": historical_result}
    observations = [*agent["observations"], observation]
    agent["observations"] = observations
    agent["current_step"] += 1
    agent["next_action"] = None
    trace = agent.get("pending_decision_trace")
    if isinstance(trace, dict):
        before = set(trace.get("_fact_markers", [])) if isinstance(trace.get("_fact_markers"), list) else set()
        after = _fact_markers(agent)
        new_facts = [json.loads(marker) for marker in sorted(after - before)]
        signature = _action_signature(action)
        previous_signature = trace.get("_previous_action_signature")
        _emit_event(
            "decision_trace", trace_state="result", trace_id=trace.get("trace_id"),
            run_id=trace.get("run_id"), step=observation["step"], model=trace.get("model", MODEL),
            tool_result=_trace_result(result), information_gain={
                "new_tool_facts": new_facts,
                "new_tool_fact_count": len(new_facts),
                "repeated_action": bool(signature and signature == previous_signature),
            }, phase_before=trace.get("phase_before"), phase_after=agent.get("phase"),
            strategy_changed=bool(signature and previous_signature and signature != previous_signature),
        )
        agent["pending_decision_trace"] = None
    _emit_event("agent_observation", step=agent["current_step"], tool=action.get("tool"), ok=result.get("ok"))
    return {"agent": agent, "status": "agent_observed", "error": "", "details": observations,
            "last_result": None}


def agent_finalize(state: AgentRunState) -> dict[str, Any]:
    _emit_event("phase_changed", phase="agent_finalize")
    agent = dict(state["agent"])
    verification = dict(agent["verification"])
    verification["status"] = "observed"
    agent["verification"] = verification
    _emit_event("verification_completed", status="agent_completed", checks=len(agent["observations"]))
    return {"agent": agent, "status": "agent_completed", "error": "", "details": agent["observations"]}


def _agent_checkpoint_next_stage(stage: str, state: dict[str, Any]) -> str | None:
    status = state.get("status")
    if stage == "agent_prepare" and status == "agent_prepared":
        return "agent_decide"
    if stage == "agent_decide" and status == "agent_action_ready":
        return "agent_execute"
    if stage == "agent_decide" and status == "agent_decision_error":
        return "agent_decide"
    if stage == "agent_execute" and status == "agent_executed":
        return "agent_observe"
    if stage == "agent_observe" and status == "agent_observed":
        return "agent_decide"
    return None


def _agent_checkpointed(stage: str, function):
    """Persist safe agent decision boundaries in the existing SQLite store."""
    def wrapped(state: AgentRunState) -> dict[str, Any]:
        update = function(state)
        run_id = os.environ.get("REAPER_API_RUN_ID")
        next_stage = _agent_checkpoint_next_stage(stage, {**state, **update})
        if not run_id or next_stage is None:
            return update
        try:
            Store().save_checkpoint(run_id, stage=stage, next_stage=next_stage,
                                    state={**state, **update}, stage_result=update)
            _emit_event("checkpoint_saved", stage=stage, next_stage=next_stage)
        except StorageError as exc:
            return {"status": "agent_failed", "error": f"Checkpoint could not be saved: {exc}"}
        return update
    return wrapped


def _route_agent_decision(state: AgentRunState) -> str:
    return {"agent_action_ready": "execute", "agent_finalizing": "finalize",
            "agent_decision_error": "decide"}.get(state["status"], "end")


def _route_agent_execute(state: AgentRunState) -> str:
    return "observe" if state["status"] == "agent_executed" else "end"


def _route_agent_observe(state: AgentRunState) -> str:
    return "decide" if state["status"] == "agent_observed" else "end"


def build_agent_graph(start_stage: str = "agent_prepare"):
    nodes = {"agent_prepare": agent_prepare, "agent_decide": agent_decide,
             "agent_execute": agent_execute, "agent_observe": agent_observe,
             "agent_finalize": agent_finalize}
    if start_stage not in nodes:
        raise ValueError(f"Unsupported agent checkpoint stage: {start_stage}")
    graph = StateGraph(AgentRunState)
    for name, function in nodes.items():
        graph.add_node(name, _agent_checkpointed(name, function))
    graph.add_edge(START, start_stage)
    graph.add_edge("agent_prepare", "agent_decide")
    graph.add_conditional_edges("agent_decide", _route_agent_decision,
                                {"execute": "agent_execute", "finalize": "agent_finalize",
                                 "decide": "agent_decide", "end": END})
    graph.add_conditional_edges("agent_execute", _route_agent_execute,
                                {"observe": "agent_observe", "end": END})
    graph.add_conditional_edges("agent_observe", _route_agent_observe,
                                {"decide": "agent_decide", "end": END})
    graph.add_edge("agent_finalize", END)
    return graph.compile()


def _resume_state(workspace: str) -> tuple[dict[str, Any], str]:
    run_id = os.environ.get("REAPER_API_RUN_ID")
    if not run_id:
        raise ValueError("Recovery run has no API run ID")
    checkpoint = Store().get_checkpoint(run_id)
    if checkpoint is None:
        raise ValueError("No checkpoint is available for this run")
    if not checkpoint.get("valid"):
        raise ValueError("Checkpoint is not recoverable: " + str(checkpoint.get("invalid_reason") or "invalid"))
    state = checkpoint.get("state")
    next_stage = checkpoint.get("next_stage")
    if not isinstance(state, dict) or not isinstance(next_stage, str):
        raise ValueError("Checkpoint is incomplete")
    root = Path(workspace).resolve()
    if state.get("workspace") != str(root):
        raise ValueError("Checkpoint workspace does not match the requested repository")
    if not next_stage.startswith("agent_"):
        raise ValueError("Legacy static-pipeline checkpoints are not supported")
    _emit_event("recovery_started", run_id=run_id, stage=checkpoint["stage"], next_stage=next_stage)
    return state, next_stage


def _complete(result: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    result["resumable"] = False
    if run_id:
        result["run_id"] = run_id
    _emit_event("run_completed", run_id=run_id, status=result.get("status", "failed"), result=result)
    return result


def run(task: str, workspace: str) -> dict[str, Any]:
    """Run the sole iterative-agent execution path."""
    root = Path(workspace).resolve()
    run_id = os.environ.get("REAPER_API_RUN_ID")
    _emit_event("run_started", run_id=run_id, workspace=str(root))
    started = time.monotonic()
    metrics = {"deadline": started + MAX_WALL_SECONDS, "model_calls": 0}
    token = _RUN.set(metrics)
    try:
        if os.environ.get("REAPER_RESUME") == "1":
            initial, start_stage = _resume_state(str(root))
        else:
            start_stage = "agent_prepare"
            initial = {"workspace": str(root), "task": task, "agent": new_agent_state(),
                       "status": "pending", "error": "", "details": [], "last_result": None}
        outcome = build_agent_graph(start_stage).invoke(
            initial, config={"recursion_limit": max(1_000, MAX_WALL_SECONDS * 20)}
        )
        internal = outcome["status"]
        final_outcome = outcome.get("agent", {}).get("verification", {}).get("outcome", "completed")
        status = final_outcome if internal == "agent_completed" else "failed"
        error = outcome.get("error", "")
        if "budget exhausted" in error.lower():
            status = "timed_out"
        result = {
            "status": status,
            "verification_level": "observed_tools" if internal == "agent_completed" else "none",
            "changed_files": [change["path"] for observation in outcome.get("details", [])
                              for change in observation.get("result", {}).get("changes", [])
                              if isinstance(change, dict) and isinstance(change.get("path"), str)],
            "checks": outcome.get("details", []), "reason": error, "internal_status": internal,
            "usage": _run_usage(metrics, started),
            "limitations": ["Tool output is evidence; functional verification requires tools chosen by the agent",
                            "Cancellation requires the process supervisor"],
        }
        verification = outcome.get("agent", {}).get("verification", {})
        result["progress"] = _progress_snapshot(outcome.get("agent", {}))
        result["summary"] = verification.get("summary", "")
        for key in ("task_plan", "task_updates"):
            if verification.get(key):
                result[key] = verification[key]
        unresolved_questions = verification.get("unresolved_questions")
        if isinstance(unresolved_questions, list) and unresolved_questions:
            result["unresolved_questions"] = [
                {**question, "terminal_status": "inconclusive"}
                for question in unresolved_questions if isinstance(question, dict)
            ]
        result["tool_calls"] = outcome.get("agent", {}).get("budgets", {}).get("tool_calls", 0)
        return _complete(result, run_id)
    except (RunBudgetExceeded, ProviderTimeout) as exc:
        return _complete({"status": "timed_out", "reason": str(exc), "changed_files": [], "checks": [],
                          "usage": _run_usage(metrics, started)}, run_id)
    except CostBudgetStop as exc:
        # L14: a controlled stop before the call; the last checkpoint and all earlier results are kept.
        budget = {key: exc.decision.get(key) for key in ("reason", "scope", "message", "run", "project", "estimate")}
        return _complete({"status": "budget_exceeded", "reason": str(exc), "budget_stop": budget,
                          "changed_files": [], "checks": [], "usage": _run_usage(metrics, started)}, run_id)
    except Exception as exc:
        result = {"status": "failed", "changed_files": [], "checks": [], "usage": _run_usage(metrics, started)}
        if isinstance(exc, ProviderError):
            # L11: the classified, redacted failure for the GUI and history.
            result["provider_error"] = exc.details()
            exc = f"{exc.provider} {exc.kind} error: {exc}"
        result["reason"] = str(exc)
        return _complete(result, run_id)
    finally:
        _RUN.reset(token)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--task", required=True)
    args = parser.parse_args()
    # Shell, Git and MCP children of the engine must not inherit provider credentials.
    take_credentials()
    result = run(args.task, args.workspace)
    print("RUN_RESULT:", json.dumps(result, ensure_ascii=False))
    if result["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
