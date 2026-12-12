# REAPER-AI — Architecture

**Version:** 1.2.5
**Installation and start:** see [README.md](README.md#requirements-and-installation) (Windows, Linux, and macOS).
**Status:** M0–M4, M5/P01–P03, M6/P01–P06, P0 targeted edits, P1 working-memory consolidation, S02/S03 evidence-aware questions and assessments, and optional native MCP discovery/execution are implemented. C01–C05 complete the v1.0.0 autonomous-coding acceptance with immediate links from reads to relevant open questions, stable task-bound source selection before general relevance ranking, preserved shell exit code/stdout/stderr in the next decision context, checkpoint recovery across an actual post-patch interruption and restart, and task-scoped edits in a dirty working tree. One checkpoint-recovered end-to-end Sentinel coding acceptance and the D01 read-only acceptance are recorded; broader task reliability remains an explicit limitation. v0.8.0 adds MCP tool support through the existing dispatcher; v0.9.0 adds project file navigation and a hash-guarded browser editor; v0.10.0 makes model assessments and question updates evidence-linked while preserving their distinction from observed tool facts; v0.11.0 adds POSIX process-group supervision beside the Windows Job Object path, the read-only Git Diff tab, MCP server management with per-project activation, the run status panel, tool-to-code navigation, and general chat projects beside coding projects. v1.0.0 adds a configurable Ollama endpoint, consistent terminal SSE replay, and Linux-compatible test paths. v1.2.0 (Multi-Provider Foundation) adds the provider-neutral model call path with Ollama as its first and only provider, per-project provider configuration, per-run provider persistence with recovery on the run's original configuration, and provider-credential handling; OpenAI, Anthropic, and GUI provider selection follow within v1.2.x. v1.2.1 (Cloud Provider Integration & GUI) adds OpenAI (Responses API) and Anthropic (Messages API), central provider management and per-project model configuration in the GUI, API keys in the Windows Credential Manager, the shared request guard for state-changing endpoints, and the Host check for all requests; the practical cloud acceptance (L13) is open. v1.2.3 (Usage, Cost & Budget Management) adds per-call usage records (`provider_calls`), one provider error classification, local model prices with stored price snapshots, estimated API costs, and optional run and project budgets with atomic reservation (L08, L11, L14). v1.2.4 (Multi-Provider Integration) adds the generic `openai_compatible` provider for loopback OpenAI-compatible Chat Completions servers (L15), binds API-key runs to the provider-reported organization (and Anthropic workspace) for recovery, refuses unsupported model-dependent Anthropic settings, cleans up stale OAuth token parts, and refines billing-refusal classification and reservation release (L06, L07, L12, L11/L14); the L13 provider acceptance is partial (OpenAI and Anthropic API runs not functionally accepted).
**Scope:** Local, single-user autonomous coding agent
**Language:** English for repository documentation; user interaction follows the user's language.

## 1. Objective

REAPER-AI is a locally operated engineering agent that can understand a software task, inspect a repository, propose and apply focused changes, execute appropriate checks, correct failures, and report verifiable results. A conversation is its interface; a controlled execution workflow is its core.

The former REAPER-AI v0.x implementation is **not** an architectural baseline. This document describes a new system, not a migration or a retrofit. Experience from the previous implementation informs constraints, but does not require code reuse.

### Design principles

- **Evidence over claims.** A model's statement is not proof that a file changed or a check passed.
- **Deterministic control, model-driven engineering.** Python determines allowed transitions, limits, and evidence collection; the model performs technical reasoning and proposes actions.
- **Local and single-user.** No accounts, tenants, role management, cloud orchestration, or enterprise platform layers.
- **Focused, budgeted work.** Focused repository inspection and targeted verification use wall-time and prompt/output budgets without fixed tool, file, or repair-attempt caps.
- **Explicit failure.** A task that cannot be completed must finish with a precise explanation rather than a fabricated success.
- **Minimal dependencies and clear boundaries.** Prefer mature libraries where they replace real infrastructure work; do not recreate an agent framework.
- **No implicit publishing.** No automatic commits, pushes, tags, releases, deployments, or destructive repository operations.

## 2. Architecture decisions

| Area | Decision | Rationale |
|---|---|---|
| Workflow orchestration | **LangGraph (Python library)** | Explicit state, nodes, routing, and checkpoint-safe iteration; no homegrown free-running tool loop |
| Local inference | **Ollama** | Local model hosting, selectable models, tool-capable API; `http://127.0.0.1:11434` unless `REAPER_OLLAMA_URL` names another server |
| Core application | **Python** | Direct integration of graphs, tools, Git, subprocesses |
| User interface | **Custom lightweight browser UI (HTML/CSS/JavaScript)** | Full control, minimal dependencies; Chainlit is not used |
| API/server | **FastAPI, embedded local HTTP/SSE service** | Serve the custom UI and expose sessions, runs, projects, cancellation, and structured events |
| Long-term knowledge | **Scoped SQLite durable memory** | Explicit user decisions and observed completed-run evidence; external Basic Memory deferred |
| Source-of-truth | **Repository and tool results** | Current files, Git state, exit codes, and test results outrank memory |
| Conversation/run history | **SQLite via Python stdlib** | One local file, no ORM or server; records conversations, runs, results, and bounded structured events |
| Persistent execution | **SQLite stage checkpoints with explicit recovery** | Continue only after user action from the next verified stage; no automatic replay |
| Iterative-agent execution | **Serializable agent state plus deterministic dispatcher** | One LangGraph loop reuses current adapters and checkpoints |
| Git safety | **Never commit/push automatically** | Changes remain reviewable and under user control |

LangGraph is already installed in the local development environment and is used **as an embedded Python library**, not as a hosted LangGraph server/platform. The custom UI is served locally through FastAPI; **Chainlit is excluded**. No LangSmith or other cloud dependency is required.

## 3. Logical system

```text
                        User
                         |
           Lightweight browser interface
               (HTML / CSS / JS)
                         |
                Local FastAPI / SSE
           (sessions, models, projects,
             run control, live events)
                         |
              REAPER Execution Engine
                 (LangGraph state)
                         |
       +-----------------+-----------------+
       |                 |                 |
   Task analysis     Implementation    Verification
       |                 |                 |
       +---------- Execution policy ------+
                         |
             Structured tool adapters
          +--------------+--------------+
          |              |              |
      Repository      PowerShell      Git / checks
        files         subprocess       and diffs
                         |
               Local project workspace

      Ollama: model inference for graph nodes
      SQLite durable memory: scoped, verified knowledge only
      Local run store: conversation metadata, events, results, checkpoints
```

These are **logical responsibilities**, not separate network services or separate LLM agents. One local Python application may contain them all. The executor may run in a child process for cancellation and containment; that does not imply a distributed system.

<!-- M2 IMPLEMENTATION STATUS (2026-10-18) -->
### Implementation checkpoint — M0 to M2 (2026-10-18)

- **M0:** Local Python package with embedded LangGraph and Ollama connectivity established; CLI entry point available. This does not certify every originally proposed F01/F02 deliverable.
- **M1:** CLI coding path in `src/reaper_ai/engine.py` with focused repository/file/Git tools in `tools.py`. A disposable-repository, two-file coding task completed with recorded syntax/Git evidence.
- **M2:** Bounded model calls/wall time, structured `RUN_RESULT`, limited correction handling and a separate Windows supervisor in `src/reaper_ai/supervisor.py` are implemented. The tested coding result (`multiply` and `multiply_numbers`) passed a real Python import/call assertion: `FUNCTIONAL: OK`.
- **R04 evidence:** Synthetic timeout after three seconds returned supervisor exit 2 and verified termination of both parent and child processes (`R04: PASS`). This proves the tested timeout path, **not** every cancellation or interruption case.
- **Run provenance:** historical before/after Git snapshot code was removed when the static pipeline was retired. Run identity, events, and attributable file hashes remain in the API/SQLite records and tool observations.
- **Unverified/deferred:** Exhaustive R01–R03 edge-case behavior, general functional correctness, resumed runs, user-driven cancellation, and all planned API/UI/persistence features. Existing dirty files remain protected; no automatic adoption/rollback of pre-existing changes is implied.
- **Observed result vocabulary:** The current engine has emitted `failed` and more specific verification levels/statuses; it must not be described as fully implementing the idealized `RunResult` contract below until checked against actual code. The architecture below remains the target where not specifically evidenced.

## 4. Core execution contract

A **run** is one bounded attempt to satisfy one user request against a specific project/workspace. Conversation turns and runs are distinct: a chat can contain several runs, but one run has its own immutable initial objective and execution state.

### Input

- User request, including explicit constraints.
- Project identity and **absolute repository/workspace path**.
- Selected local model and bounded inference parameters.
- Optional relevant conversation context, structured as prior user decisions and verified run results.
- Execution policy (permissions, time limits, iteration limits, protected paths).

### Output

The engine returns a structured `RunResult` independently of model-generated prose:

```text
RunResult
  status: completed | partial | failed | cancelled | timed_out
  objective: string
  summary: string
  changed_files: list[path]
  diff_summary: string
  checks: list[{name, command, exit_code, outcome, output_excerpt}]
  evidence: list[reference]
  unresolved: list[string]
  usage: {scope, model_calls, succeeded_calls, failed_calls, interrupted_calls, input_tokens?, output_tokens?,
          total_tokens?, cache/reasoning parts?, calls_without_usage, usage_complete, provider, model, auth,
          billing, elapsed_seconds}   # L08: run-wide from provider_calls; absent token keys = not reported
  provider_error?: {provider, kind, code, status_code, disposition, message}   # L11, redacted
```

`completed` means the requested action was performed and the defined verification gates passed. It does **not** promise formal correctness. `partial` is explicit when some deliverables are missing. `failed` and other terminal statuses may not be described as success in subsequent conversation context.

For a **read-only** request, no code change is required; evidence is the inspected source/output. For a coding request, observable changes and appropriate checks are required unless the correct conclusion is that no change is needed, which must be explicitly evidenced.

## 5. LangGraph execution model

### Graph state

Use a compact typed state, not the entire conversation transcript as the primary workspace:

```text
ExecutionState
  run_id
  objective
  task_kind: coding | analysis | investigation | other
  project_root
  constraints
  phase
  findings: bounded list of sourced observations
  plan: small list of concrete next actions
  files_in_scope: list[path]
  baseline: repository-state fingerprint
  change_evidence: actual Git/file observations
  checks: recorded tool execution results
  errors: bounded list
  attempts: counters per phase
  messages: bounded LLM interaction context
  result: RunResult (when terminal)
```

The model can propose findings, a plan, and tool requests; the **engine owns counters, tool results, file-change evidence, permissions, and terminal status**. Do not ask the model to fabricate engine-owned fields.

### M6/P01 agent foundation (implemented)

`reaper_ai.agent.AgentState` is a compact, JSON-serializable state for every new run. It holds the plan/current step, next action, metadata-only observations, observed tool facts, model proposals/information gaps, factual progress (including retained sources), verification state, and tool-call accounting. Tool facts record only the actual tool outcome; model-derived assessments remain proposed until a suitable later tool result supports them. Immutable task and workspace context remain in the enclosing LangGraph state; file hashes remain with individual guarded write actions. The existing SQLite checkpoint already stores the complete engine state, so no second persistence store or checkpoint mechanism is introduced. Older agent checkpoints are normalized when first used and remain readable.

`dispatch_tool` is the single execution boundary. A request has a tool name, structured arguments, and a context containing workspace and optional working directory. Its result always has `ok`, `exit_code` where applicable, stdout/stderr or structured data, `duration_ms`, `changes`, and a precise `error`. Output is bounded before it can become an observation. It does not elevate privileges; the operating system is the authority for every action.

Optional MCP servers are configured locally in `mcp.json` beside REAPER application data (or through `REAPER_MCP_CONFIG`). `reaper_ai.mcp_client` uses the official MCP Python SDK directly: a `command`/`args` entry becomes a stdio `Client(StdioServerParameters(...))`; a `url` entry becomes a Streamable-HTTP `Client(url)`. During `agent_prepare`, configured servers are contacted once and their `tools/list` records are saved in the checkpointed agent state as compact qualified names (`mcp:<server>:<tool>`), descriptions, and input schemas. The planner receives that snapshot rather than rediscovering servers for every decision. A selected MCP action goes through the existing dispatcher, reconnects for its `tools/call`, and returns normalized content/structured content or a precise error. MCP results are ordinary observed tool evidence, not automatically verified facts; discovery or connection failures leave local tools usable. No MCP worker, database, protocol implementation, or second graph is added.

P05 adds management on top of the same module without a second store or service layer. `mcp_client` reads and writes the whole `mcp.json` document (other top-level keys are preserved; writes go through a temporary file and an atomic replace), validates a definition without connecting, and offers a one-off connection test that lists tool names, descriptions, and top-level input parameters. A server is disabled with `"disabled": true` on its own entry. A project row stores only the selected server IDs (`projects.mcp_servers_json`, exposed as `mcp_servers`); the API rejects IDs that are not in `mcp.json` and rewrites selections when a global server is renamed or removed. When a project run (or recovery) starts, the API passes that selection to the supervisor subprocess as `REAPER_MCP_SERVERS`; `mcp_client` then considers only enabled, selected servers, and a legacy run without the variable sees all enabled servers. Discovery in `agent_prepare` captures the allowed server definitions in process, and later tool calls of that run resolve against this snapshot, so `mcp.json` edits apply to subsequent runs without altering one in flight. A resumed run, which skips discovery, resolves against the currently allowed servers.

The active execution graph is:

```text
START → agent_prepare → agent_decide → agent_execute → agent_observe
                              ↑                              │
                              └──────── next decision ────────┘
agent_decide → agent_finalize → END
```

`agent_decide` obtains a constrained JSON action or final-report decision through the provider-neutral call path in `providers.py` (`ModelRequest` → `ModelResponse`, failures as `ProviderError`); Ollama is the default provider, and OpenAI (Responses API, JSON mode, `store: false`; L03, v1.2.1) and Anthropic (Messages API, API version 2026-10-21, Sentinel's JSON contract validated locally because structured outputs cannot express free-form `action.args`, thinking read separately from the decision text; L04, v1.2.1) are used only when a project selects them; the engine uses the provider, endpoint, model, and parameters recorded for the run (`REAPER_PROVIDER`, `REAPER_PROVIDER_ENDPOINT`, `REAPER_MODEL`, `REAPER_MODEL_OPTIONS`), also on recovery. The engine supplies project context and any run-start MCP tool snapshot; `agent_execute` calls `dispatch_tool`; and `agent_observe` appends the normalized result to state. The system contract requires a short `reason`, treats known findings and observed results as the primary basis for the next useful action, moves implementation work from sufficient inspection to a minimal change and proportionate check, and requires a changed strategy after errors or ineffective actions. Its shell guidance mirrors the dispatcher and names the shell actually resolved (v1.2.7): PowerShell 7 or, as a fallback with a warning about `2>&1`, Windows PowerShell 5.1 on Windows, and `/bin/sh -c` on POSIX. Observations of a failed shell call keep its exit code and bounded stdout/stderr for the next decision. `plan`, `open_verifications`, and `verification_for` are optional, accepted decision fields; the last two are applied only through the existing progress logic. A write is evidence of the write, while the independently successful checking action must carry the exact matching `verification_for` item to clear its proof requirement. A read-only final decision may explicitly reconcile a satisfied analysis proof with `open_verifications: []`; it does not clear an unrelated proof point implicitly. A final decision can declare only `completed` (the goal has observed support) or `partial` (an observed concrete blocker/incomplete result); the engine copies that outcome into the terminal run status. Tool errors and malformed or invalid model decisions become observations for the next decision with the available error message. A provider error marked `fail` (cloud-provider authentication, permission, unavailable model, invalid parameters, context overflow, quota) ends the run as `failed`; one marked `retry` (rate limit, network, server, Anthropic overload) waits within the run budget and ends the run after three consecutive failures. A final report is accepted only after at least one successful observed tool result and no explicitly open verification point. The model's final prose remains an assessment separate from the `observed_tools` verification label.

The agent has a wall-time budget, compact planner observations, and a LangGraph recursion guard derived from wall time; it has no arbitrary model-call, tool-call, file, or repair cap. Source text stays once in retained hash-bound sources; historical read observations retain metadata only. The next decision receives factual progress, selected source excerpts, observed tool facts, model proposals, and compact observation metadata. A `decision_trace` event records the actual serialized prompt's hash/size plus the exact presented factual, decision, gap, verification, and source-range sections, as well as accepted model assessments and evidence-linked question updates; it later receives a same-ID outcome event with tool result, information gain, repeat marker, and phase/strategy transition. A model question still open at finalization is terminally reported as inconclusive rather than inferred from final prose; a final decision may instead explicitly update it with an observed source range or observed tool reference. The Ollama provider is called with `think: false` and `format: "json"`; `model_thinking` therefore records a missing separate thinking field rather than inventing one. This avoids Qwen responses that put all output in thinking while leaving the required JSON content empty. Both are ordinary bounded execution events, so SQLite replay after restart and the right-panel diagnostic view use the existing event path. It checkpoints after prepare, decision, execution, and observation through the existing SQLite store. Recovery recognizes `agent_*` stages and starts at their stored next safe node; already-observed tools are not rerun. The API accepts any existing absolute project directory; Git is optional, and SSE carries the existing phase/model/tool/checkpoint events.

The stored decision options are `temperature: 0.0`, `top_p: 0.9`, `top_k: 40`, and `num_ctx: 16384`; `stream` is `false`. The setting is specific to Sentinel's structured JSON-decision path, not a general rule for unrelated LLM use.

### On-demand file access and edit scope

The agent requests file listing/searching and focused text or line-range reads through `tools.py`; there is no separate inventory, selection, proposal, or apply pipeline. Paths can be workspace-relative or absolute, subject to the started user's operating-system permissions. Ordinary project scans skip Git object storage so source files are not crowded out; `.git` and all other hidden paths remain available when explicitly targeted. Text tools distinguish binary content from UTF-8 text, so binary files can be listed but are not silently treated as editable text.

The planner prompt is bounded by `REAPER_MODEL_CONTEXT_CHARS` (default 36,000 UTF-8 bytes, clamped to 8,000–96,000) and retains only compact recent observations. Existing-file writes require the SHA-256 value returned by a preceding read; `tools.py` compares that value immediately before writing and returns a conflict instead of overwriting an intervening change. The write result records before/after hashes as change evidence. Git can supply additional inspection evidence but is not a precondition.

### Progress and budgets

- Bound wall-clock execution time, model prompt size, and captured output; there is no fixed model-call, tool-call, file, or repair-attempt cap.
- Track meaningful progress separately from tool-call count: scoped findings, a concrete implementation action, actual file changes, and recorded checks.
- Preserve source-linked findings across model-context compaction. Re-reading remains available when a different range or changed version is relevant.
- A failed verification remains an observed error; it never silently converts into success.

## 6. Model roles and delegation

**Begin with one capable engineering model and deterministic graph nodes.** Do not assume the old Main/Worker split is necessary.

Optional specialist workers may later be introduced when a task is genuinely separable, e.g. repository search, independent diagnostics, or a narrowly scoped implementation. Every delegated task must have:

- An explicit objective, allowed paths/tools, and bounded resource budget.
- Its own context rather than access to all chat history.
- Structured results, evidence and failure status—not only a narrative summary.
- A clear ownership rule for file modifications; avoid concurrent editing of the same working tree without isolation.

Workers are a capability to add after the single-agent execution path works, not an initial requirement. Different model sizes are an optimization, not an architecture principle.

## 7. Tool layer

Tools are narrow Python adapters returning **structured results**. A shell remains available for operations that cannot be expressed as a focused tool, but should not be the sole file-inspection or Git interface.

### Current dispatcher tools

| Tool | Responsibility | Evidence |
|---|---|---|
| `list_files` / `search_text` / `read_file` / `read_file_range` | Focused discovery and bounded text excerpts | Paths, line ranges, source hash |
| `write_file` | Whole-text write with read-hash precondition | Changed path, before/after hashes |
| `apply_patch` | One exact text replacement in an existing UTF-8 file | Changed path, before/after hashes; no write unless the original text occurs once |
| `git_status` / `git_diff` | Optional repository inspection | Machine-observed repository state |
| `shell` | Command execution on Windows through the shell `system_tools.resolve_shell()` selects (`REAPER_SHELL` without fallback, else PowerShell 7 `pwsh`, else Windows PowerShell 5.1; `-NoProfile -NonInteractive -Command`) or `/bin/sh -c` on Linux/macOS, with cwd/timeout/output cap. The PowerShell wrapper returns 0 on success, else the last native exit code, else 1; stderr alone never fails a call; a timeout terminates the whole process tree | Command, shell, exit code, separate stdout/stderr, timeout flag; a failed call's error holds the exit code or timeout and the end of stderr/stdout |
| `find_python` | Python launcher discovery | Resolvable executable paths |

The dispatcher exposes `list_files`, `read_file`, `read_file_range`, `search_text`, `write_file`, `apply_patch`, `git_status`, `git_diff`, `find_python`, and `shell` through the iterative graph. A workspace is initial project context, not a filesystem boundary: file paths may be absolute, and the shell's working directory can be explicitly supplied. Git actions are observational and do not require a repository.

There is no shell allow-list, command blacklist, risk classification, or approval dispatcher. Tools run under the started user's ordinary operating-system permissions, without automatic elevation. A text write to an existing file requires the SHA-256 returned by a prior read; a changed source returns a conflict and is not overwritten. For a focused existing-file edit, `apply_patch` also requires the exact original text to occur exactly once before it writes.

Tools must validate their working directory and report failures explicitly. An output-truncation flag is never interpreted as a complete source read. Tool implementations—not the LLM—record actual invocation data.

### Safety and change policy

- Treat the workspace as normal project context, not a filesystem sandbox. Absolute file paths are permitted and remain subject to the started user's operating-system permissions.
- A dirty Git state is not a run precondition. Existing-file writes use their just-read hash, and their before/after hashes make the individual agent change attributable.
- Default to no Git commit, push, tag, release, deployment, package installation, or destructive deletion.
- Make cancellation terminate the entire process tree, including shell children. The supervisor uses a Windows Job Object on Windows and a dedicated engine process group on POSIX.
- A dedicated project working directory is distinct from persistent application data.

## 8. Verification and truthful completion

Verification is based on agent-selected tool evidence, not a model self-assessment.

For coding tasks, record every observed write, Git inspection, and check command. Success requires at least one successful tool result, while functional verification still requires the agent to choose an appropriate check. A successful syntax check is not equivalent to satisfying functional correctness.

The iterative execution state also retains a small factual progress snapshot separate from the full observation history: the latest attributable change, recent check outcomes, explicitly open verification points, and recent errors. It is checkpointed with the run and precedes compact historical observations in the next planner prompt. A model action can tie itself to exact open verification points; only a successful observed result removes those points. This gives the model stable evidence for deciding whether to correct, verify, or return its `final` decision; it does not automatically declare a task complete or prohibit a repeat action when new evidence warrants one.

Successful `read_file` and `read_file_range` observations also produce separate source findings with path, line range, source hash, observed text, and source/capture truncation metadata. Empty ranges are errors, and a captured range records its actual final line rather than merely its requested endpoint. Every successful excerpt yields a compact observed fact for that actual path/hash/range; independently parseable excerpts additionally name Python declarations, signatures, and imports, while a fragment inside a scope remains an observed source fact without invented structure. These facts are checkpointed in working memory and presented before model-proposed findings and call history. Complete read line intervals are consolidated by path and source hash; overlapping source is emitted once while retaining non-overlapping portions. The prompt separately describes persisted coverage and the smaller set currently visible under its budget, so a context excerpt is not represented as a complete source read. Re-reading remains permitted when new evidence warrants it.

The engine must distinguish:

- **Observed:** file exists, tracked/untracked changes, command returned code 0, test output recorded.
- **Inferred:** model assessment that a change meets a requirement.
- **Unknown:** behavior not tested or evidence unavailable.

Where semantic correctness cannot be established automatically, report that limitation in `unresolved`. Do not declare `Risks: none` merely because the model wrote it.

## 9. Conversation, execution, and memory

Three separate scopes:

| Scope | Contains | Authority |
|---|---|---|
| Conversation | User requests, preferences, decisions, short verified result summaries | User intent and interaction history |
| Execution state | Current plan, progress, tools, changes, checks, graph checkpoints | Authority for this run's actual progress |
| Long-term memory | User-confirmed decisions and observed, completed-run evidence | Advisory; may be stale |

### Variante B / multi-project core, index, and browser controls (steps 1–2 and 5)

The same local SQLite file now has a `projects` table with a UUID `project_id`, name, absolute workspace, description, supplemental system prompt, and Ollama configuration (`model`, `temperature`, `top_p`, `top_k`, `num_ctx`); since v1.2.0 also `provider` (default `ollama`) and an optional `provider_endpoint`; L03 (v1.2.1) adds `provider_options` (JSON, default `{}`) for provider-specific parameters such as OpenAI's `max_output_tokens` and `reasoning_effort` or Anthropic's `max_tokens`, `effort`, and `thinking` (L04, v1.2.1). Conversations, runs, and durable-memory rows carry an optional `project_id`; project identity, rather than workspace text, separates projects that intentionally use the same directory. A run snapshots the selected project's model options and supplemental prompt before the supervisor starts, so later project edits do not alter an active run or recovery; since v1.2.0 the run also records its provider and the actually resolved provider endpoint (additive `runs` columns; historical rows read as Ollama).

Projects have a fixed type, `projects.kind` (`coding` by default, or `chat`). A `chat` project is a general conversation project without a workspace: the NOT NULL `workspace` column stores an empty string and the API exposes `null`. Its runs, and legacy runs started without a workspace, use the scratch directory `chat-workspace` next to the SQLite file as the engine's working directory; they do not pass `REAPER_PROJECT_ID`, so the engine simply has no repository map, while the P05 MCP selection, project prompt, model snapshot, and project-scoped memory apply as for coding projects. Workspace-bound endpoints (index, editor files, Git changes) reject chat projects with `409`. The engine, supervisor, and tool dispatcher are unchanged; the type only selects the working directory and which UI views are offered.

Schema changes are additive and tracked by a small SQLite schema marker. On the first upgrade, the store creates one legacy project for each unambiguous historical workspace, assigns runs and workspace-scoped memory, and assigns a conversation only if its workspace and all linked run workspaces agree. Ambiguous or workspace-less conversations remain legacy/unassigned; run IDs and checkpoints are untouched. An inactive project may be deleted with its project-scoped conversations, runs, events, checkpoints, durable memory, and repository-index rows in one SQLite transaction; workspace files and legacy/unassigned records are never included.

The same database also keeps a project-local repository index. `project_index_files` stores only path, SHA-256, language, size, line count, and modification time; `project_index_symbols` and `project_index_imports` record Python `ast` output and simple local-module links. Source text remains in the workspace and `read_file_range` remains the only source-retrieval path. Typical metadata, virtual environments, dependency trees, caches, and generated-output directories are excluded from ordinary indexing. The index uses content hashes to avoid reparsing unchanged files, removes vanished paths, records Git branch/HEAD when available, and is refreshed on project-run start/end and API index queries. Two projects sharing one workspace retain separate index rows keyed by `project_id`.

The index adds neither a second state store nor new LangGraph nodes. The existing vanilla-JavaScript browser UI lists and selects projects in its left sidebar, presents project conversations as non-destructive top tabs, and groups project creation/editing, project memory, and index status/refresh/search in a top-right settings control. Legacy/unassigned chats remain accessible through their own project selection. Closing a tab is UI-only; permanent chat deletion removes only that conversation's messages, runs and cascading event/checkpoint records, plus memory sourced by that chat. Project/global memory and workspace files remain outside that operation. Project-specific prompt text supplements the fixed Sentinel technical contract; it cannot replace tool definitions or execution rules.

The same browser surface uses a local transparent Wolf/Kanji brand asset and a compact dark blue/cyan presentation layer. It is purely a static UI asset plus CSS: it does not change FastAPI routing, SQLite records, SSE event contents, or LangGraph state. The right activity panel continues to render only persisted/live event timeline entries, decision traces, and the available Ollama-thinking or runtime-log data.

The project sidebar obtains its expandable file tree from the existing project index; it does not add another filesystem service. The browser editor is a separate view from the chat and keeps only explicitly opened files client-side. It reads text through `GET /projects/{project_id}/files/content` and saves through the existing hash-guarded `tools.write_file` path exposed by `PUT /projects/{project_id}/files/content`. The editor overlays an editable textarea on a local syntax-highlight layer, so highlighting, cursor positions, text selection, and line numbers remain one visual code surface without a third-party editor dependency. Partial captures disable saving, and non-UTF-8 results are reported as unavailable previews.

### Variante B / hybrid run working memory (step 3)

The existing checkpointed `AgentState` contains a small per-run work record: `phase` (`explore`, `plan`, `implement`, or `verify`), `current_task`, observed tool `facts`, model `decisions`, and `information_gaps`. Sources remain in progress with path, hash, range, and text; changes and verification remain in their existing progress fields. Existing checkpoints receive this compact shape when resumed.

Structured model decisions may add a current task, decisions, information gaps with their required evidence, an assessment of a hypothesis as `supported`, `refuted`, or `inconclusive`, and an evidence-linked question update as `answered`, `inconclusive`, or still `open`; all stay `proposed`, even when a model phrases them as facts. Every model-created question names the specific evidence needed. A question update can reference an observed source path/hash/range or observed tool name, but a successful read or tool call still proves only what that result returned — it does not automatically confirm, refute, or close a technical question. A single engine observation path turns successful or failed tools into compact observed tool facts: read-derived declaration/signature/import facts, search locations, repository-index metadata, file changes, checks, and concrete information gaps. Their kinds remain distinct, while full source remains only in the hash- and range-bound source list. Source-linked facts carry path and SHA-256; a write invalidates affected sources, facts, gaps, and assessment references before its changed-file fact is recorded. The prompt puts its current task and still-open questions with evidence needs ahead of selected source excerpts, observed tool facts, model decisions, remaining gaps, verification, and compact tool metadata. Open-question terms and already cited source ranges also rank excerpt selection, while answered or inconclusive questions remain historical context rather than active research goals. It selects a few task-relevant contiguous source ranges, so overlapping reads do not divide one affected function into many prompt fragments. A no-match search is retired once later source evidence supersedes it. The recorded phase changes only after successful tool evidence (`explore` for structural orientation, `plan` for focused research, `implement` after a write, and `verify` after a relevant check); a focused read retains `implement` when a concrete implementation decision is already pending. This is per-run state, is included in the existing checkpoint, and adds no database or new graph path.

### Variante B / index-guided Sentinel navigation (step 4)

At `agent_prepare`, a project run reads a compact repository map from the persisted index exactly once and stores it in the checkpointed agent state. It contains index status, task-ranked file metadata, task-matched Python symbols, and imports of the selected files; it never contains full source. The dispatcher adds project-scoped `index_status`, `index_files`, `index_symbols`, `index_file_symbols`, and `index_imports` actions. These remain metadata/navigation operations; `read_file_range` retrieves actual source. The agent contract directs exploration to use this map and focused index queries, planning to identify affected symbols/dependencies, implementation to write once evidence is sufficient, and verification to run actual checks. A successful write refreshes the same project index so later navigation sees current hashes. The project ID is passed to the supervisor and restored for recovery, while legacy workspace-only runs simply have no index map.

P03 keeps long-term memory in the existing SQLite file, rather than adding Basic Memory, embeddings, or a vector store. The repository has no existing RAG stack and no measured retrieval need that warrants those dependencies. Revisit this only if scoped lookup no longer satisfies a concrete user need.

Memory retrieval is **on demand**, when a run starts, scoped to its stable project ID; legacy runs retain workspace-scoped lookup. Repository and environment facts must be rechecked when correctness depends on their current state. Memory writes are deliberately narrow:

- An explicit browser/API action can store a `user_decision` with `user_confirmed` verification.
- A `completed` run can store one `verified_result` with `observed` verification. Its content is a mechanical summary of the saved verification level, changed-file evidence, and check count.
- Model/assistant prose, ordinary messages, transient graph state, checkpoints, and unsuccessful or partial completion claims are never auto-promoted to durable memory.

Each memory row records its optional project ID/workspace and source conversation/run IDs, kind, verification label, and creation time. The API offers legacy-compatible `GET/POST /memory` and project-scoped memory routes; the browser uses the selected project's route and retains the workspace-based action for legacy history. Memory stays advisory and source facts outrank it.

Conversation history should not be reconstructed by concatenating model-generated success claims. Store status and evidence references separately, and supply only the relevant context to new runs.

<!-- M3 ACCEPTANCE CHECKPOINT (2026-10-18) -->
### M3 implementation and acceptance checkpoint — 2026-10-18

- **A01 (FastAPI/run control):** Local FastAPI starts successfully. `POST /runs` and `GET /runs/{run_id}` were exercised using the existing Windows supervisor and LangGraph engine; the API returned a terminal `completed` result and process exit code 0. A separate request to `POST /runs/{run_id}/cancel` transitioned from `cancelling` to `cancelled`; the observed Git working-tree status remained unchanged. The API cancellation exercise did **not** independently verify termination of each descendant; that was separately verified by the M2 R04 synthetic timeout probe.
- **A02 (models/projects):** `GET /models` returned the Ollama-installed models `qwen3.6:35b`, `qwen3.8-q5:latest`, and `qwen3:8b`. `POST /projects/validate` confirmed a temporary local Git repository. An API-triggered task used the requested `qwen3.6:35b` model.
- **A03 (events/SSE):** `GET /runs/{run_id}/events` returned 13 structured SSE events, including `run_started`, `phase_changed`, `model_activity`, `files_changed`, `verification_completed`, and `run_completed`. A real Git diff added `subtract(a, b)` to the sample repository; verification was **structural** (Python syntax + Git evidence), **not** a runtime functional test of that specific change.
- **Identity caveat:** The public API run ID and engine-generated provenance `run_id` differ. The event stream carries the public `api_run_id` alongside engine metadata; agree on one canonical externally visible ID and retain an internal ID only when useful before M4.
- **Recovery/retention caveat:** A01 retains run details in memory; completed history does not survive an API restart. Persistent storage and recovery are M5 scope, not delivered in M3.
- **Acceptance boundaries:** The observed API cancel flow completed quickly, but the remaining exceptional cancellation/restart paths and all prospective engine verification scenarios have **not** been exhaustively tested. The architecture sections below describe targets where not already implemented.

## 10. UI, API, and streaming

### Selected frontend: lightweight custom browser UI

Build and maintain a small **local HTML/CSS/JavaScript interface** served by FastAPI. No Chainlit, separate frontend server, SPA framework, npm toolchain, or hosted service is required. The interface must support:

- Local single-user operation, no mandatory hosted services.
- Chat with session history; per-project provider (Ollama, OpenAI, Anthropic, local OpenAI-compatible servers) and model selection (L05, L15).
- Project/repository selection and visible active workspace.
- Streaming of current phase, tool activity, verification results, and final status.
- Cancellation that actually stops child processes.
- Readable diffs and evidence links.
- Low maintenance overhead and straightforward installation.

The UI must consume **structured engine events**, not parse human-readable stderr messages:

```text
run_started
phase_changed
model_activity
 tool_started / tool_completed
files_changed
verification_completed
run_completed
```

Event payloads include `run_id`, timestamps, status, and applicable evidence identifiers. FastAPI exposes a small HTTP API for commands and SSE for one-way live run events. The browser renders these events without scraping logs. Engine logic remains independent of the frontend.

### Provider and model configuration (L05, released in v1.2.1)

Configuration is split in two. **Global provider settings** (Settings > Model providers; `GET /providers`, `PUT /providers/{id}/settings`, `PUT|DELETE /providers/{id}/credential`) show each provider's location (local/cloud), endpoint and its source, authentication method, credential status and source, a connection check, and its models. Only the local providers' endpoints (Ollama, OpenAI-compatible Local) are editable; they are stored in the additive SQLite table `provider_settings` (provider, endpoint, updated_at) and never holds credentials. OpenAI and Anthropic always use their official endpoints. **Project settings** select the provider, the model from that provider's live model list, the provider-dependent parameters (Ollama: the project columns; OpenAI/Anthropic: `provider_options`), the run time budget (`projects.run_timeout_seconds`, additive, default 660; used by GUI-started runs and new tasks, every run still records its own timeout), and, for Ollama only, a project endpoint override. Ollama remains the default for new and existing projects. A provider switch loads the new provider's model list, takes over no parameters or model from the previous provider, never selects an unavailable model, and is applied only by "Save project"; for a cloud provider the form states that project context and source code may be transmitted.

**Endpoint priority.** Project (or recorded run) endpoint > global setting > `REAPER_OLLAMA_URL` > `http://127.0.0.1:11434` (OpenAI-compatible Local: project > global setting > `http://127.0.0.1:1234/v1`). The run records the resolved endpoint, so later global or project changes affect neither active runs nor recovery.

**API keys.** On Windows a key entered in the GUI is written to the Windows Credential Manager as a generic credential of the current user (`credential_store.py`, `CredWriteW`/`CredReadW`/`CredDeleteW` through `ctypes`; target `REAPER-AI/<VARIABLE>`, persisted per user on this machine); there is no key file, no own cryptography, and no new dependency. `REAPER_CREDENTIAL_TARGET` changes the target prefix (used by the test suite and isolated instances). Other platforms have no store here: saving is refused with 409 and the environment variables remain the only source, with no insecure fallback. **Priority:** a key in the credential store wins over `OPENAI_API_KEY`/`ANTHROPIC_API_KEY`; the variable is the fallback. Only the API process reads the store, at every use (run start, model list, recovery), so saving or removing a key applies to the next run without a restart; a running run keeps the key its engine received at start (`credential_environment()`), and recovery fetches the key again from the current source. Since v1.2.4 a run with an API key also records the account that owns the key (`runs.provider_account`, from the documented headers of the free model-list request at run start: `openai-organization` for OpenAI, `anthropic-organization-id` plus `anthropic-workspace-id` stored as `<org>/<workspace>` for Anthropic; an account reference, not a credential or key fingerprint). The key is read once per start or recovery and the same value serves the identity check and the engine environment. Recovery accepts a replaced key of the same account and refuses another organization or workspace, an unconfirmed identity, and API-key runs without a recorded account (started before v1.2.4), instead of moving the run's billing. OpenAI projects are not bound: OpenAI documents no project identity in responses, and the Admin API is out of scope. Keys are never stored in SQLite, project or run configuration, the browser (the input is cleared right after the request; no Local/Session Storage), returned by any endpoint (status and source only), or written to logs; the save endpoint parses its body itself, so a validation error cannot echo the key, and `redact()` also removes stored keys. Changes need an explicit action and pass the shared request guard (below). The existing L06 inheritance protection is unchanged: shell, Git, and MCP processes never receive a key.

**Host check (all requests).** `api._HostGuard`, a small ASGI middleware, answers a request only when it carries exactly one valid `Host` header naming `localhost`, an IP literal, or a name in `REAPER_ALLOWED_HOSTS`. It applies to every HTTP and WebSocket request regardless of method, `Origin`, or `Sec-Fetch-Site`: API routes including GET, HEAD, and OPTIONS, SSE streams, the page, and static files. Missing, repeated, non-ASCII, or malformed values (user info, lists, whitespace, invalid ports) and other names are rejected with 400 before routing. This closes DNS rebinding for reading endpoints too: a rebinding page reaches the API under its own domain name, which is never accepted. PowerShell, CLI, and REST clients using `127.0.0.1`, `localhost`, an IP address, or an allow-listed name are unaffected; the default bind address stays `127.0.0.1`. The host check is no authentication: REAPER-AI must not be exposed in a LAN or the Internet without its own protection (for example a firewall or an authenticating reverse proxy). Reading endpoints trigger no state-changing or billable action: they read SQLite, files, Git (read-only commands), and `mcp.json`; `GET /models` and the connection check list models (free model-list endpoints, no generation); the repository-index GETs refresh the derived index cache only.

**Request guard (all state-changing endpoints).** With paid cloud providers a foreign web page must not be able to start runs or change configuration through the user's browser. `api._request_guard` is an application-wide FastAPI dependency, so it covers every POST, PUT, PATCH, and DELETE endpoint, present and future (35 today: runs and their resume and cancel, project tasks and task planning, projects including deletion and validation, files, index, Git commit and push, MCP configuration and test, conversations and memory including deletion, and the provider settings and credentials); GET, HEAD, and OPTIONS stay unguarded. It separates the callers by what browsers send: a request with neither `Origin` nor `Sec-Fetch-Site` is not a browser request (PowerShell, curl, scripts, the CLI) and passes unchanged, because cross-site requests and DNS rebinding both need a browser and browsers send `Origin` on every non-GET request. A browser request is accepted only from REAPER-AI's own page: `Sec-Fetch-Site` same-origin if present (cross-site and same-site, such as another port, are rejected), `Origin` equal to the `Host` (`Origin: null` from sandboxed frames or redirects is rejected), the `X-Reaper-Request: 1` header that `app.js` adds to every call (a cross-site page cannot set it without a CORS preflight, and no CORS is configured), and a `Host` that is `localhost`, an IP literal, or a name listed in `REAPER_ALLOWED_HOSTS` (comma-separated, for a GUI reached by host name in the LAN), which a DNS-rebinding page cannot fake. Rejections are 403 before any handler or body validation runs. No user management, token, or session is added.

**OpenAI-compatible local servers (L15, released in v1.2.4).** `OpenAICompatibleProvider` (`openai_compatible`) is one generic provider for LM Studio, llama.cpp server, vLLM, LocalAI, Jan, and similar servers: `GET /v1/models` (reported IDs only) and non-streamed `POST /v1/chat/completions` with system and user message, the explicit model, no tools, and only `temperature`, `top_p`, `max_tokens`, and an explicit optional `response_format` (`json_object` or a generic non-strict `json_schema`; unset sends none). `validate_local_endpoint()` accepts only loopback base URLs (`localhost` checked by resolution before each request, `127.0.0.0/8`, `[::1]`) ending in one `/v1` and normalizes them uniquely; requests use `follow_redirects=False` and `trust_env=False`, so neither a redirect nor a system proxy can move a local request to another host. The optional local token `OPENAI_COMPATIBLE_API_KEY` is bound to one endpoint (`api._local_token`; GUI binding in `provider_settings.token_endpoint`, environment binding `REAPER_OPENAI_COMPATIBLE_TOKEN_ENDPOINT`): the API attaches it only for that endpoint, a run records only the mode `bearer_token` and a non-secret reference, and the provider never reads a token itself, so cloud keys and ChatGPT tokens never reach a local server. Recovery reuses the recorded endpoint, model, parameters, and mode, and refuses (checkpoint kept) when the server, model, or token binding is gone. Practical reference server: Ollama's OpenAI-compatible API (`http://127.0.0.1:11434/v1`); other servers are practically untested. The decision comes only from `message.content` and `parse_decision`; `reasoning_content`, `reasoning`, and a leading `<think>` block are separate thinking text. Billing is `local` (no prices, no budget reservation; GUI label "Local endpoint – external API costs not calculated."); errors use the shared L11 classification. Also in Phase C: `ProviderError.rejected_before_inference` marks documented billing refusals (OpenAI 429 quota codes, Anthropic 402/spend-limit codes and the credit-balance 400, which is now `quota`); `Store.finish_provider_call` then records cost `not_applicable` with reason `rejected_before_inference`, and `budget_spend` no longer counts that reservation. Details: [ROADMAP.md](ROADMAP.md), Phase C.

**Model discovery and capabilities.** `GET /models` accepts `provider`, `project_id`, or `provider` with an unsaved local `endpoint` (Ollama or OpenAI-compatible), returns the endpoint used, and never generates. The Anthropic Models API reports `max_tokens`, `max_input_tokens`, and `capabilities` per model; the provider copies only the explicit `supported` booleans for thinking types and effort levels, and the GUI disables options a model reports as unsupported (unreported ones stay selectable and are checked by the API); since v1.2.4 it also refuses to save a project whose model change would keep an effort, thinking type, or `max_tokens` value the Models API reports as unsupported for the new model, and run start and recovery refuse such stored values (422) using the capabilities of the same model-list request. OpenAI's and Ollama's model lists report no such capabilities; there is no capability catalog.

**Sign in with ChatGPT (L09, released in v1.2.2).** OpenAI has a second authentication method, chosen per project (`projects.provider_auth`) and recorded per run (`runs.provider_auth`; NULL = API key for historical runs): `chatgpt` uses the user's ChatGPT plan through the officially documented flow for open-source and local apps. `chatgpt_auth.py` performs dynamic client registration (`client_id=dynamic_agent_client` with `agent_name_hint`, then the issued client), sends a stable `ext_agent_host_id`, and runs the browser sign-in on its own short-lived loopback listener `127.0.0.1:<port>/auth/callback` that answers only the exact path with the expected Host and `state`; the REAPER-AI API, its Host check, and its request guard are unchanged (`POST /providers/openai/chatgpt/login`, `/login/cancel`, `/logout`, `/acknowledge` pass the guard like every state-changing request; `GET /providers/openai/chatgpt` returns status without tokens). PKCE `S256`, `nonce`, ID-token verification (PyJWT, OpenAI JWKS, RS256, issuer, audience, expiry), and the granted scope `chatgpt.tokens.use.direct` are checked before tokens are stored in the Windows Credential Manager. The engine reads and refreshes the tokens itself (refresh serialized by `chatgpt-oauth.lock` in the data directory), so no token passes through a process environment; a ChatGPT run receives no `OPENAI_API_KEY`. The token bundle spans several credential entries: parts are written under a fresh generation and the header (generation, part count, SHA-256) is switched last, so readers never mix old and new parts. After the switch every stored part of another generation is removed (found with `CredEnumerateW`), so fragments of an interrupted earlier write or cleanup do not remain; sign-out removes all parts, also behind an unreadable header. Writes and deletes run under the cross-process refresh lock, so no other writer's generation can be removed before its switch (v1.2.4). Each run records the ChatGPT account it started with (`runs.provider_account`, ID-token subject; `REAPER_PROVIDER_ACCOUNT` for the engine), and recovery and token access refuse another connected account. The account's model list also reports per-model reasoning levels (undocumented fields), which `GET /models` returns as `capabilities` for the GUI only. Requests use the streamed Responses API (`store: false`, `stream: true`, no `text.format`, only `reasoning_effort`); the provider parses the SSE events and accepts a decision only after `response.completed` and local JSON validation. Documented plan errors map onto `ProviderError`: usage limit and ineligibility end the run, temporary unavailability retries; nothing switches to API billing. `redact()` also removes known OAuth tokens and JWT-shaped strings.

**Claude subscriptions (L10, evaluation completed, released in v1.2.2).** There is no Claude counterpart to the ChatGPT authentication method. According to Anthropic's official documentation (checked 10 December 2026: Claude Code legal and compliance, API credits for subscribers, Claude Platform authentication, Claude Platform OAuth, linked billing), third-party apps may not offer Claude.ai login, route requests through Free, Pro, Max, or Ultra plan credentials, or collect, store, or intermediate Claude.ai or Claude Code tokens; products use API key authentication. Claude Platform OAuth and linked billing (both beta) serve vendors billing a customer's Console organization, require a vendor organization and Workload Identity Federation, and cannot be paid from subscriber credits, so they do not fit a local single-user tool; `ant auth login` grants nothing beyond a Console API key. The permitted path is the monthly API credits of Claude Max (USD 100), Ultra (USD 200), and Team (USD 20 per Standard and USD 100 per Premium seat, capped at USD 500), which the user links to one Console organization on claude.ai; every Messages API request with an API key of that organization draws on them. The `AnthropicProvider` therefore stays unchanged (one authentication method, `api_key`, billing `api`): no OAuth client, no token handling, no Agent SDK or Claude Code layer beside Sentinel, no subscription detection, and no credit balance (no official interface for it). When the credits are exhausted the API refuses requests unless purchased credits exist, and that refusal ends the run like every non-retryable Anthropic error; Console auto-reload or invoiced billing can continue usage at extra cost without any change visible in REAPER-AI. The GUI only shows a static hint with a link to the official documentation on the Anthropic provider card. Details, sources, and activation steps: [roadmap](ROADMAP.md), L10 subsection.

**Run display.** The run panel shows the run's recorded provider and model and its token usage: input and output totals, reasoning tokens, OpenAI cached input and Anthropic cache reads/writes as separately labelled parts (never added again), calls without reported usage as such, and "not reported" instead of zero when no call reported usage. Anthropic reasoning tokens come from `usage.output_tokens_details.thinking_tokens` (unchanged since L04). OpenAI runs also show their billing (API billing or ChatGPT plan); run usage carries `billing` (`local`, `api`, `chatgpt_plan`). Since L08/L11 (v1.2.3) the panel shows authentication and billing for every provider, successful, failed, and interrupted calls, total tokens, incomplete-usage notes, and a classified provider error; the project settings show aggregated usage (section 11). Provider failures share one classification (`providers.ERROR_KINDS`) with the provider's own code in `ProviderError.code`. Since L14 (v1.2.3) the panel also shows the calculated API consumption value with currency and cost status, active run and project budgets with remaining amount, reserved and uncertain amounts, and a readable budget stop (`budget_exceeded`) with an input to adjust the run budget and resume; local calls are labelled "keine externen API-Gebühren" and ChatGPT-plan calls "Subscription".

Each supervisor process's events are persisted once, after it exits, and are appended after the events already stored for the run, so a resumed run keeps its earlier process's events in order. The API status is authoritative: when the engine emitted no `run_completed` or one with a different status (cancellation, timeout, interruption), the API records its own `run_completed` with `source: "api"`. A finished run is streamed from the database; a running run streams the stored events of its earlier processes and then its live log, with the same sequence numbers and the same final event the later replay will show.

## 11. Persistence and recovery

M5/P01 uses a small SQLite database through `reaper_ai.persistence.Store`. The default path is `%LOCALAPPDATA%\REAPER-AI\reaper-ai.sqlite3`; `REAPER_DATA_DIR` can select a different parent directory. It is application data, never a target workspace or repository artifact.

The schema keeps conversations and messages separate from run records. A run links to its selected conversation and stores workspace, model, task, timeout, status, start/finish metadata, exit code, and structured terminal result. At run completion the API records machine-readable engine events (each limited to 32 KB) and corresponding stage-result rows. It also writes a compact factual terminal message based on status/check/file evidence, rather than model success prose. The UI and local API can load this history after restart.

SQLite failures before a run starts reject the request clearly; a post-run history-write failure is exposed on the live run as `storage_error` without replacing the observed engine outcome. Raw supervisor logs are transient and are not promoted to an unbounded database archive.

For a follow-up in the selected conversation, the API supplies a bounded context made only from prior user requests and structured, observed run metadata; stored assistant/model prose is excluded and repository facts must still be rechecked.

L08 (v1.2.3) adds one table, `provider_calls`: the engine records every provider call when it starts and exactly once when it ends (status, duration, reported usage with `NULL` for unreported values, redacted error kind/code/status/message; never headers, bodies, prompts, or credentials). The API closes still-open calls as `interrupted` after each engine process and on startup and stores the run-wide usage of all processes in the result, so usage survives recovery and restarts without double counting; `Store.usage_summary()` aggregates per run, task, and project (grouped by provider, model, authentication, and billing) and flags incomplete sums and runs from before the table existed.

L14 (v1.2.3) extends the same store additively. `provider_calls` gains the per-lifetime cache-write split (`cache_creation_short_input_tokens`, `cache_creation_long_input_tokens`), the price snapshot used (`price_json`), the calculated value as an exact decimal string (`cost_usd`), `cost_status` (`calculated`, `unknown`, `not_applicable`; `NULL` for calls before L14), `cost_reason`, and the reserved estimate (`reserved_usd`). `projects` gains `run_budget_usd`, `project_budget_usd`, and `project_budget_since`, `runs` gains `budget_usd`, and the new table `budget_changes` logs every budget change. Prices come from `reaper_ai.pricing` (shipped `model_prices.json` plus `prices.local.json` in the data directory; exact model IDs and explicit aliases only). `Store.reserve_provider_call()` checks the run and project budget and inserts the started call with its snapshot and reservation in one `BEGIN IMMEDIATE` transaction that is committed before the network call, so concurrent engine processes serialize on the remaining budget; `finish_provider_call()` calculates the cost from the stored snapshot. Calls closed as `interrupted` get an unknown cost and keep their reservation: a request that already reached the provider may still be billed although the local process ended. Project usage reports cloud API runs from before per-call recording as `legacy_api_runs` and never as a complete cost sum. A refused reservation sends nothing and ends the run as `budget_exceeded` with `result.budget_stop`; the engine treats an unreadable store under an active API billing as a budget stop as well.

P02 extends the same SQLite store with one versioned, digest-protected checkpoint per run. The engine writes it only after a stage returns a consistent state and records its stage result alongside the full state, including the compact agent-progress snapshot. The checkpoint states the next LangGraph node, allowing a recovery to begin there rather than replaying completed stages. On startup, stale `running` or `cancelling` database rows become visibly `interrupted`; they remain idle until the user explicitly calls the recovery API or presses the UI control.

Recovery accepts only `interrupted`, `cancelled`, `timed_out`, or (L14) `budget_exceeded` runs with a valid checkpoint. It validates format, integrity digest, workspace identity, and the saved source/write preconditions before invoking the saved next stage. A missing, corrupt, incompatible, or inconsistent checkpoint is surfaced as non-recoverable, never silently substituted or replayed. P02 is intentionally not general checkpointing infrastructure or automatic process restoration. P03 durable memory remains separate from checkpoint data and never uses it as knowledge.

### P01 cross-platform process supervision

`reaper_ai.supervisor` keeps the established Windows Job Object implementation, including `KILL_ON_JOB_CLOSE`. On Linux and macOS it starts the engine with `start_new_session=True`; the engine is consequently the leader of a separate process group. A supervisor timeout or a `SIGTERM`/`SIGINT` delivered to the supervisor terminates that group with `SIGTERM` and escalates to `SIGKILL` only if it remains alive. The FastAPI API continues to launch the same supervisor command for new and recovered runs. On POSIX, API cancellation signals the supervisor, which performs the engine-group cleanup before it exits. This is implemented with the Python standard library and does not change checkpoint data, the frontend, or run API payloads.

The Windows path is covered by the Windows regression suite and an actual Job Object timeout probe on the development host. The POSIX normal-exit, cancellation, and timeout branches have focused process-group coverage. P02 practically confirmed the POSIX path on Linux (Debian 13 under WSL2, Python 3.13): the engine ran as its own session and process-group leader, engine-launched `/bin/sh` and `sleep` children were in that group, and after API cancellation (exit code 130) or supervisor timeout (exit code 2) no group member, supervisor, or engine process remained. A cancelled run resumed from its checkpoint after an API restart and completed. By the P02 acceptance decision, macOS is accepted on this shared POSIX implementation but has not been practically tested. L14 (v1.2.3) adds a parent watch: the API passes its process ID (`--parent-pid`), and the supervisor, while waiting for the engine, ends it when the API process is gone (Windows: the Job Object kill-on-close; POSIX: the process-group termination). Before this change a forced end of the API process (`taskkill /F`) left supervisor and engine running and calling the provider; with it, a repeated test on Windows left no engine process and no further provider call. The POSIX parent watch (`os.getppid()`) is covered only by code review, not practically tested.

### LLM Functional Qualification Suite (v1.2.5, corrected in v1.2.6 and v1.2.7)

`reaper_ai/qualify.py` (CLI `python -m reaper_ai.qualify`) qualifies one local model configuration functionally. It is an outside client of unmodified REAPER-AI instances: per test it builds a fresh workspace from the versioned catalog `reaper_ai/qualification/` (fixtures with SHA-256, task texts, independent checks; shipped in the wheel), starts its own API process on a free loopback port with its own data directory, SQLite database, and credential namespace and no MCP configuration, and uses only the existing HTTP API (`POST /projects`, `POST /runs`, SSE events, `cancel`, `recovery`, `resume`, `usage`). Sentinel's prompt, the agent graph, tools, and providers are unchanged; the only engine change is request evidence: `ModelResponse.info["request"]` records the non-confidential parameters actually sent (Ollama `format`, `stream`, `think`, `options`; OpenAI-compatible the body without model and messages), and the completed `model_activity` event carries `response_info`. Q04 cancels after a successful patch at the next `agent_observe` checkpoint, terminates the instance, starts it again on the same data directory, and resumes the same run. After each run the runner reads the stored events and provider calls read-only, computes metrics, and calls the test's check module with a `CheckContext`; commands on agent-written code run as the test account. Isolation is a separate Windows standard account (`CreateProcessWithLogonW`, each instance in a kill-on-close Job Object, a minimal environment without user variables or credentials, a tool environment with the standard library and pinned test packages that the account cannot change) with deny rules against writes to REAPER-AI and reads of the catalog, prepared by a reviewable setup script that the user runs once; probes run as that account before every qualification and stop it before the first model call when a protection is missing. The runner also detects changes to the checkout, the catalog, and the tool environment and successful writes outside the workspace. Reports and fingerprints are written to the user's data directory outside the test account's reach. The runner follows the SSE stream by its event sequence, because the API replays a run's stored events on every connection: after Q04's resume it skips the replayed history of the cancelled process and judges a test only in a terminal run state read from `GET /runs` (v1.2.6). Active time is computed per engine process from engine event times; the code fingerprint (`v2`) hashes the executed package's product files with CRLF normalized to LF in text files. Since v1.2.7 every instance uses PowerShell 7 (`REAPER_SHELL`), the tool environment holds exactly the pinned packages of `TOOLENV_PINS` (pytest 9.1.1 and its dependencies, installed offline by `qualify toolenv setup`), and a model-free tooling preflight runs as the test account through `agent.dispatch_tool` after the isolation check and before any model call; a failed item makes the qualification INCONCLUSIVE (tooling/infrastructure). The fingerprint also records the thinking setting actually sent, the host, and the tool environment (schema 2); reports add a classification and presentation categories per test without changing PASS/FAIL or the aggregation. No new dependency and no schema change. Installation, isolation setup, operation, statuses, grading, and reports are described for users in [docs/LLM-QUALIFICATION.md](docs/LLM-QUALIFICATION.md).

## 12. Operational boundaries

- Windows 11 and Linux are practically confirmed targets; macOS is accepted on the shared POSIX implementation without practical testing.
- Single local user; local Ollama models by default, no mandatory cloud LLM dependency (Ollama is optional at start since L05). v1.2.x plans OpenAI and Anthropic as additional providers ([ROADMAP.md](ROADMAP.md), section 7): Ollama stays the default provider, cloud providers are used only when deliberately selected, there is no automatic provider fallback or model change within a run, and credentials stay out of prompts, logs, traces, checkpoints, the SQLite database, API responses, and Git. Provider credentials (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`) are removed from the API and engine environment at start (`providers.take_credentials()`), so shell, Git, and MCP child processes do not inherit them, and provider error messages are redacted; this is no isolation from tools running with the user's rights. v1.2.0 released this provider foundation with Ollama as the only provider. L03 (released in v1.2.1, practical cloud acceptance open) adds OpenAI: `OPENAI_API_KEY` is sent only to `https://api.openai.com/v1`, never to another or OpenAI-compatible endpoint and never through a redirect, and requests use `store: false` without provider-side conversation state. L04 (released in v1.2.1, practical cloud acceptance open) adds Anthropic on the same terms: `ANTHROPIC_API_KEY` is sent only to `https://api.anthropic.com/v1`, without redirects, and no provider-side conversation state, tools, or agents are used; Sentinel remains the only agent and orchestrator.
- Every request must name an allowed host (localhost, an IP literal, or `REAPER_ALLOWED_HOSTS`), and state-changing browser requests are accepted only from REAPER-AI's own page (section 10, host check and request guard). Neither is authentication: the API has no protection against other local processes or, with a bind address other than the default 127.0.0.1, against the network, so it must not be exposed unprotected in a LAN or the Internet.
- Project repositories can be outside the application directory.
- Clearly distinguish **application installation**, **application data**, and **user project workspace**.
- Installation and dependency versions should be reproducible; avoid copying LangGraph source into REAPER-AI.
- The application must still handle Ollama unavailability, tool timeout, cancellation, full model context, and malformed model tool calls as explicit failures.

## 13. Scope boundaries

**Included in the initial architecture:** one reliable execution path for coding and analysis, structured state and evidence, Git/file/command tools, bounded verification/repair, local Ollama, a minimal operator interface, and truthful results.

**Not initially required:** parallel agents, autonomous background schedules, multi-user access, enterprise permissions, remote workers, distributed execution, plugin marketplace, cloud observability, vector infrastructure, or an elaborate project management system.

Potential future capabilities are evaluated only after the core can complete representative coding tasks reliably.

## 14. Open architecture decisions

The following items are intentionally **not settled** by this document:

1. **Inference adapter:** direct Ollama client or LangChain-compatible adapter, based on reliable tool-call behavior with the selected models. As of v1.1.0 the engine called Ollama directly. L01/L02 (released in v1.2.0) replace this with a provider-neutral call path in `providers.py` on the existing `httpx`, without an additional framework, and Ollama as its first provider; per-project provider configuration and per-run provider persistence are implemented for Ollama (L12, released in v1.2.0); GUI selection was added by L05 (released in v1.2.1).
2. **Execution isolation:** CLI engine runs under a managed Windows Job Object or a dedicated POSIX engine process group. The Windows timeout path and the POSIX cleanup branch have focused coverage; P02 is accepted with Windows and Linux practically confirmed and macOS accepted on the shared POSIX implementation without practical testing.
3. **File editing implementation:** patch-based edit tool and precondition strategy to prevent accidental overwrites.
4. **Verification policy:** task-specific minimum checks and success criteria, without a heavyweight universal test pipeline.
5. **Memory (resolved for initial release):** Basic Memory is deferred. Scoped SQLite memory is sufficient for explicit user decisions and observed completed-run evidence; reconsider only with a measured need for richer retrieval.

These decisions must be resolved before production implementation; they do not block agreement on the execution architecture.

## 15. Acceptance criteria for the architecture

The architecture is viable only if a prototype can demonstrate all of the following with real local models and repositories:

1. A focused coding request produces a real, attributable diff and task-appropriate verification.
2. A model cannot claim implementation success without observable evidence.
3. Nonproductive inspection is bounded and ends with a meaningful status, not uncontrolled token consumption.
4. Read-only analysis completes correctly without forced edits.
5. A failed check triggers a bounded correction attempt or an explicit failure.
6. Existing user modifications are protected and never silently counted as new work.
7. Cancellation stops the executing process tree; subsequent runs start cleanly.
8. User-visible progress reflects engine events, not speculative model statements.

---

**Architectural direction:** Build REAPER-AI from scratch around embedded **LangGraph + local Ollama + evidence-producing tools**. The custom lightweight UI, local FastAPI/SSE boundary, and single-file SQLite persistence are selected and implemented. Do not recreate the v0.x free-running stage runner.

## Implementation status — M4, M5/P01–P03, and M6/P01–P06

The lightweight browser UI is implemented with HTML, CSS and vanilla JavaScript, served locally by FastAPI.

Verified in a real browser coding run:
- Git workspace validation and Ollama model selection.
- Coding task execution through the API and LangGraph engine.
- Structured SSE progress events and terminal run status.
- Display of structural verification results and current Git diff.

Limitations:
- Structural verification does not establish functional correctness.
- The displayed Git diff reflects the current workspace, not an immutable run snapshot.
- Browser cancellation and a browser reload during a run were checked in the browser for P06 (v0.11.0).
- Persistent sessions, completed run history, explicit stage-checkpoint recovery, and scoped durable memory are implemented in SQLite (M5/P01–P03).
- Public run-ID consistency requires refinement.

M5/P01–P03 verification is covered by focused storage/API tests for conversation/message/run association, persisted stage results/events, checkpoint integrity, stale-run detection, restart from the checkpoint's next stage, and durable-memory scope/source/restart behavior. M6 has focused dispatcher/agent tests for file list/read/range/search/write, a failed PowerShell content check followed by guarded correction and successful recheck, recovery from the saved next decision without re-running tools, absolute-path writing, Git status, Python discovery, and PowerShell output/nonzero/timeout handling. D01 was accepted on 2026-10-20: `d01-1792496155` completed read-only with 18 model calls and 17 tool calls in 128.9 seconds, made no source changes, recovered from invalid range requests, and did not repeat a successful range read. Its final report is an agent assessment rather than a source of truth: external review retained one false timeout claim and minor active-run/replay caveats. C01/C02 were then exercised end-to-end in `183ee8ae8303`: task-bound source excerpts stayed visible for the active coding task, a successful shell verification retained its exit code and both output streams, and Qwen 3.8 Q5 completed a multi-file CLI feature with independent functional checks in 20 model calls and 19 tool calls over 202.4 seconds, without identical repeated actions. C03 then exercised the same checkpoint/recovery mechanism in `8f7670dc9ebf`: after a hash-bound source patch, the run was cancelled, REAPER restarted, and the saved `agent_observe` checkpoint resumed at `agent_decide` without repeating the source investigation or patch. The resumed agent passed both tests, verified the CLI output, updated the fixture documentation, and completed. C04 exercised task-scoped edits in a dirty Git working tree in `7211e4ac8a5a`: the dispatcher applied hash-bound changes to the shared CLI file without removing its existing user change, and independent checks confirmed an unrelated changed file and an untracked user file retained their pre-run SHA-256 values. The run also preserved the default CLI output and passed all 3 fixture tests. The system therefore records observed tool evidence separately from model conclusions; these runs demonstrate accepted workflows, not universal semantic reliability.

C05 aggregates these C01–C04 acceptance cases: multi-file implementation, observed verification output, recovery from an interrupted post-patch checkpoint, and task-scoped edits in a dirty working tree. It is an evidence-based completion of the v0.10.0 autonomous-coding scope, not a new execution path or a general reliability guarantee.
