# REAPER-AI — Development Roadmap

**Baseline:** v1.2.3 — Usage, Cost & Budget Management · 11 December 2026 · previous releases v1.2.2 (`80e2d70`, 10 December 2026), v1.2.1 (`098fd96`, 10 December 2026), v1.2.0 (`13e809f`, 10 December 2026) and v1.1.0 (`a7c5543`, 2 December 2026) · Roadmap v1.2.0–v1.4.0 and its binding decisions adopted on 10 December 2026

REAPER-AI is a local single-user coding agent built on FastAPI, LangGraph, Ollama, SQLite, the existing tool dispatcher, and a vanilla HTML/CSS/JavaScript web interface. This roadmap distinguishes released, evidence-backed capability from planned work. Release targets are planning states, not delivery commitments. From v1.2.0 on, the roadmap adds further model providers beside Ollama. v1.2.0 releases the provider-neutral foundation with Ollama as the only provider; v1.2.1 adds OpenAI and Anthropic as optional cloud providers with GUI configuration, while Ollama stays the default; v1.2.2 adds the official Sign in with ChatGPT and documents the use of Claude subscription API credits; v1.2.3 adds unified usage accounting, provider error classification, and cost and budget management.

## 1. Release overview

| Version | Focus | Status |
| --- | --- | --- |
| v0.8.0 | Native MCP integration | Released |
| v0.9.0 | Web editor and file navigation | Released |
| v0.9.1 | Sentinel evidence and context | Released |
| v0.10.0 | Autonomous coding quality | Released |
| v0.11.0 | Cross-platform and workflow UI | Released |
| v1.0.0 | Stable autonomous coding release | Released |
| v1.1.0 | Task workflow, project knowledge, and Git actions | Released |
| v1.2.0 | Multi-Provider Foundation | Released (section 7): L01, L02, and the foundations of L06, L07, and L12 |
| v1.2.1 | Cloud Provider Integration & GUI | Released (section 7): L03, L04, L05; practical cloud acceptance (L13) open |
| v1.2.2 | Subscription Integration | Released (section 7): L09 (practically accepted), L10 (evaluation completed, no new authentication) |
| v1.2.3 | Usage, Cost & Budget Management | Released (current release, section 7): L08, L11, L14 (implemented and accepted; cloud billing reconciliation and Linux/macOS acceptance open) |
| v1.2.x | Multi-Provider Integration (remaining packages) | In progress (section 7): L13, L15, and the remaining parts of L06, L07, and L12 open |
| v1.3.0 | Context & Memory Quality | Planned (section 8) |
| v1.4.0 | Autonomous Reliability | Planned (section 9) |

Earlier releases are tagged in Git from v0.1.0 on; section 11 summarizes the milestones, releases v0.4.0–v0.9.0, and acceptances before the v0.9.1 consolidation.

## 2. Released state (v1.0.0)

The following work is implemented and released. Completion means that the described code path and its focused evidence were recorded; it does not imply universal reliability for every model or task.

- **S01 — Decision-trace analysis and failure classification:** decision traces distinguish observed context, model decisions, tool outcomes, phase/strategy changes, and available thinking data.
- **S02 — Relevance-based source selection:** source excerpts are individually relevance-ranked; historical source coverage remains distinct from the source ranges actually visible to the next model decision.
- **S03 — Evidence-aware working state:** observed tool facts, model proposals, open questions, evidence references, checkpoint persistence, and finalization diagnostics are kept distinct. A successful read is evidence of that read, not automatic proof of a semantic conclusion.
- **Native MCP integration:** v0.8.0 provides native MCP discovery and execution through the existing dispatcher for stdio and Streamable HTTP servers.
- **Project workflow:** project management, project-scoped chat history and durable memory, a repository index, and the integrated web editor are available.
- **Model comparison:** Qwen 3.8 Q5, Qwen 3.6 35B-A3B, and Devstral Small 2 were evaluated with recorded model-specific outcomes. Qwen 3.8 Q5 remains the reference model because it showed the strongest observed autonomous analysis and functional coding result in this agent configuration.
- **Autonomous coding quality (v0.10.0):** C01–C05 accepted with overall grade 2 (section 3).
- **Cross-platform supervisor (v0.11.0, P01/P02):** Windows Job Object and POSIX process-group supervision; Windows and Linux practically confirmed, macOS accepted on the shared POSIX implementation.
- **Workflow UI (v0.11.0, P04–P08):** read-only Git Diff tab, MCP server management with global configuration and per-project activation, agent status and run summary, tool-to-code navigation, and the distinction between general chats and coding projects (section 4).

### Known limitations

- The factual interpretation of observed source remains substantially dependent on the selected LLM.
- Structured S03 assessments and question updates are optional decision fields and were not emitted reliably by every tested model; they were diagnostics, not acceptance criteria for the model comparisons.
- `completed` alone does not demonstrate functional task fulfillment; observed changes and independent verification remain authoritative.
- Repeated tool calls and verification loops can still occur in untested model/task combinations. C02 removes one demonstrated cause by preserving shell exit code, stdout, and stderr in the next decision context.
- Terminal usage totals for a recovered run currently cover its resumed process; retained decision traces and event logs provide the complete cross-process measurement.
- P02 is accepted: Windows and Linux (Debian 13 under WSL2) are practically confirmed. macOS is accepted on the shared POSIX implementation but has not been practically tested.
- A hard crash of the API process during a running run has not been practically tested; P02 demonstrated recovery after cancellation and an API restart.
- v1.0.0 configures the Ollama endpoint through `REAPER_OLLAMA_URL`, keeps terminal SSE replay and live streaming on one authoritative sequence/status path, and uses Linux-compatible unit-test paths.

The status of these limitations after v1.1.0 and their assignment to v1.2.0–v1.4.0 or to optional extensions are recorded in section 10.

**D01** remains a diagnostic benchmark and model-comparison exercise, not the primary product target. Its accepted Qwen 3.8 run demonstrated a viable read-only workflow, while the externally reviewed report also showed that a completed technical analysis can contain factual errors.

## 3. v0.10.0 — Autonomous Coding Quality Acceptance

**Goal:** Achieve repeatably reliable autonomous coding tasks with Qwen 3.8 Q5 using the existing Sentinel architecture.

### C01 — Multi-file coding

- Change existing projects across multiple related files.
- Respect interfaces and dependencies.
- Preserve existing behavior unless the task explicitly changes it.

**Completed.** In `183ee8ae8303`, Qwen 3.8 Q5 autonomously implemented `validate` across related configuration, validation, and CLI modules; it preserved the existing `show` output, updated the fixture README, corrected a BOM-related negative-test probe, and passed independent functional checks. The run completed with 20 model calls, 19 tool calls, 202.4 seconds, and no identical repeated action. **C01: passed, grade 2.** This is a successful acceptance case, not a general repeatability claim.

### C02 — Verification and completion

- Base success reports on observed file changes and actual test or functional results.
- Recognize successfully completed work and finish without unnecessary further verification.
- Analyze the known refund benchmark's 18 unnecessary verification repetitions.
- Do not add blanket tool limits or approval mechanisms.

**Completed.** The refund benchmark showed that a successful `unittest -v` result written to stderr was reduced to `shell succeeded` in the next prompt. C02 preserves the shell exit code and bounded stdout/stderr in the existing observation path. In `183ee8ae8303`, this information was practically carried through the end-to-end workflow and the run completed without identical verification repetitions. This confirms the corrected information flow for one run; it does not establish universal completion behavior.

### C03 — Error correction and recovery

- Diagnose and correct implementation errors autonomously.
- Re-run failed checks after a correction.
- Continue interrupted coding runs through the existing checkpoint mechanism.
- Avoid repeating already completed actions without a concrete reason.

**Completed.** In `8f7670dc9ebf`, Sentinel diagnosed and patched a refund-calculation defect, then was deliberately cancelled before completion. The valid `agent_observe → agent_decide` checkpoint retained the changed file and outstanding checks across a REAPER restart. Recovery continued the same run without rereading the implementation or reapplying the patch. Sentinel recovered from an unavailable `pytest` module by using `unittest`, passed both fixture tests, verified `books: 15.00` through the CLI, updated the fixture README, and finished `completed`. Combined trace data records 17 model calls, 16 tool calls, and 147.7 seconds including the interruption/restart. One failed pre-patch `pytest` command was repeated once; no sustained tool loop occurred. **C03: passed, grade 2.** One successful controlled recovery does not establish universal recovery reliability.

### C04 — Existing changes

- Work with a dirty working tree.
- Preserve unrelated user changes.
- Make changes traceable and task-scoped.

**Completed.** In `7211e4ac8a5a`, Qwen 3.8 Q5 added a JSON-output option to a small CLI while working in a deliberately dirty Git fixture. It retained a user edit in the jointly modified CLI file, left an unrelated user edit and an untracked user note SHA-256-identical, preserved the existing text output, added a JSON test, and updated the fixture README. Independent checks passed all 3 tests and both output modes. The run completed with 16 model calls, 15 tool calls, 102,787 input tokens, 6,031 output tokens, and 148.6 seconds, with no identical unproductive tool repetition. **C04: passed, grade 2.** Some already evidenced questions remained terminally `inconclusive` in the diagnostic output; this did not affect the observed task outcome. One successful dirty-tree run does not establish universal preservation reliability.

### C05 — Coding acceptance

Evaluate three representative coding tasks:

1. Diagnose and correct a functional defect.
2. Implement a feature across two or three existing modules.
3. Demonstrate correction and recovery after an interrupted run.

Each task requires an independent functional check. Assess autonomy, code quality, correctness, error handling, and efficiency separately. The target is grade 2 or better. Do not add REAPER-specific rules constructed solely to pass these tasks.

**Completed.** C05 consolidates the independently checked C01–C04 evidence rather than adding a new benchmark. `183ee8ae8303` demonstrated multi-file feature work and clean completion; C02 retained successful shell exit code, stdout, and stderr in the following decision context; `8f7670dc9ebf` demonstrated post-patch checkpoint recovery; and `7211e4ac8a5a` demonstrated task-scoped changes while preserving dirty working-tree content. Every recorded acceptance run completed with exit code 0 and each C01, C03, and C04 functional acceptance received grade 2; C02 was practically confirmed in C01.2. **C05: passed, overall grade 2.** The v0.10.0 autonomous-coding scope is therefore complete. These are finite, independently checked examples, not a claim of universal model or task reliability.

## 4. v0.11.0 — Cross-platform and workflow UI (released)

**Goal:** Operate REAPER on Windows, Linux, and macOS, and complete the existing web interface for day-to-day coding use.

### P01 — Cross-platform supervisor

- Retain the existing Windows Job Object supervisor.
- Use native POSIX process groups and signal handling on Linux and macOS.
- Support run start, timeout, cancellation, and process-tree termination.
- Preserve checkpoint and recovery behavior.
- Do not add a separate supervisor platform or elaborate abstraction layer.

**Implemented; accepted through P02.** Windows retains its Job Object implementation. On POSIX, the existing supervisor starts the engine in a dedicated session and terminates that process group on timeout or API cancellation. The existing start and recovery API contracts are shared across both paths. A Windows regression suite and an actual Job Object timeout probe cover the retained path; the POSIX normal-exit, cancellation, and timeout branches have focused tests. P02 has practically exercised the POSIX path on Linux; macOS uses the same path but remains practically unexercised.

### P02 — Cross-platform acceptance

Practically verify on Windows, Linux, and macOS:

- Installation.
- API start.
- Autonomous coding run.
- Cancellation of a running run.
- Timeout and process termination.
- Recovery after interruption.

Document only platforms that have actually been tested as supported.

**PASS (adjusted acceptance decision): Windows and Linux practically confirmed; macOS accepted on the shared POSIX implementation, not practically tested.** Windows is accepted through the retained Job Object regression and the prior Windows acceptance runs. Linux was tested on Debian GNU/Linux 13 (trixie) under WSL2 (kernel 6.18.33.2-microsoft-standard-WSL2, x86_64) with Python 3.13.5, using a fresh source tree of `998d1c6`, a fresh virtual environment, `python -m pip install .`, and the documented `uvicorn` start. The existing Windows Ollama 0.40.4 server was reached over the WSL2 mirrored network at `127.0.0.1:11434`; no Linux Ollama was installed. With `qwen3.8-q5:latest` and small Git fixtures:

- A normal run (`a4353ec566d8`) fixed a one-line defect, ran the test, and finished `completed` with exit code 0 in 4 model calls and 19.2 seconds; an independent `unittest` run passed.
- API cancellation (`c022987b9109`) during an engine-launched `/bin/sh -c "sleep 90 …"` produced `cancelled`, supervisor exit code 130, and `ENGINE_CANCELLED`; the engine group (engine, `sh`, `sleep`) was empty afterwards.
- A 20-second timeout (`99be4b5e0db6`) during the same shell sleep produced `timed_out`, exit code 2, and `ENGINE_TIMEOUT`; the engine group was again empty.
- A run (`b487e3951342`) was cancelled after its patch, during its slow verification command. After an API restart, the persisted `cancelled` status and valid `agent_decide → agent_execute` checkpoint were reported, and explicit resume continued the same run: it re-executed only the interrupted verification, did not reread or repatch the file, and finished `completed` with exit code 0 in 1 resumed model call.

After each case, no supervisor, engine, or engine-launched shell process remained. No product correction was required. Of the 27 repository unit tests, 23 pass on Linux; the 4 failures are Windows-specific test assumptions (PowerShell commands, and patching `os.name` to `nt`, which makes `pathlib` construct Windows paths), not observed product behavior. No macOS runtime was available. By adjusted acceptance decision, macOS is accepted on the basis of the shared POSIX process-group implementation practically confirmed on Linux; this is not a practical macOS test, and macOS-specific deviations remain possible. A hard crash of the API process during a running run was not practically tested. P02 is accepted (PASS) with these limitations.

**Follow-up in v1.0.0 (section 5):** the four Windows-specific test assumptions were corrected. Shell-tool tests choose PowerShell or `/bin/sh` commands by platform, and the two API tests patch the supervisor platform check instead of `os.name`. The suite now passes on Windows and on Debian 13 under WSL2 (Python 3.13); there, the Node.js-based web UI helper tests are skipped because Node.js is not installed.

### P03 — Workflow and efficiency

- Investigate and, if confirmed, correct the terminal SSE replay inconsistency.
- Optimize context and token efficiency only where measured runs show a benefit.
- Consider CLI/IDE integrations and skills only when a concrete workflow need is demonstrated.

**SSE replay: confirmed and corrected in v1.0.0 (section 5).** Three causes were reproduced with focused API tests. (1) Every supervisor process persisted its events starting at sequence 1 with `INSERT OR REPLACE`, so a resumed run overwrote the first events of the earlier process; after an API restart the replay showed the recovery events first, then stale events of the cancelled process after the recovery's `run_completed`. (2) The live stream ended with the engine's `run_completed` even when the authoritative API status differed (for example `cancelled` when cancellation raced the engine's own completion). (3) A run without an engine terminal event (timeout, cancellation, interruption) received a synthetic terminal event only in the live stream, never in the persisted replay. Now each process appends its events after the stored ones, the API records its own `run_completed` (source `api`) whenever the engine reported none or a different status, a finished run is always replayed from the database, and a running (resumed) run streams the events of its earlier processes before its live log. Live stream and replay therefore use the same sequence numbers and end with the same authoritative status. The browser's run status is reset to running on `run_started`/`recovery_started`, so a recovered run no longer keeps the earlier terminal state. The other P03 items remain open; their assignment after v1.1.0 is recorded in section 10.

### P04 — Visual diff and code review

**Goal:** Make Sentinel's observed code changes directly reviewable in the web interface.

- List changed files for each agent run.
- Show line-by-line before/after differences.
- Visually distinguish additions and removals.
- Switch between a diff and the integrated code editor.
- Reuse existing Git, hash, and change-evidence data.
- Support projects without Git where sufficient observed change data exists.
- Show only observed file changes, never model-claimed changes without evidence.

**Acceptance:** After a coding run, a user can identify changed files, compare changes, and open affected files in the editor. No manual approval workflow is required.

**Completed (released in v0.11.0).** The Diff tab beside Chat and Editor shows read-only Git comparisons in three modes: Working Tree against `HEAD` (tracked changes by default, untracked files on request), a selected local commit against its first parent, and a selected local release tag against `HEAD`, optionally including uncommitted tracked changes. The file list (file name emphasized, directory below, full path as tooltip, M/A/D/R/? markers) is resizable between 220 px and 70 % with the width kept in the browser; the selected file and historical comparison are preserved across refreshes, including the automatic refresh after agent events. Git is the only source of commits, tags, and changes (`GET /projects/{project_id}/changes/refs`, `.../changes`, `.../changes/diff`); there is no version database and no approval, review, commit, checkout, or reset function. The three modes were practically checked in the browser against a test repository with commits, a rename, a deletion, lightweight and annotated tags, and working-tree/untracked changes; the repository was unchanged afterwards and the repository unit tests pass. The `.active-run` display fix (an inactive run was shown as running) shipped with this package. Deliberately not part of this scope: per-run change lists and projects without Git. Opening a diff file in the editor was added later by P07.

### P05 — MCP server and tool-management UI

**Goal:** Manage the v0.8.0 MCP integration through the existing web interface.

- Add, edit, and remove MCP servers.
- Support stdio and Streamable HTTP.
- Show connection status and concrete errors.
- List discovered tools with names, descriptions, and input parameters.
- Manually run connection checks and tool discovery.
- Continue using `mcp.json` as the configuration source.
- Integrate controls into the existing project settings or settings UI.

**Acceptance:** A user can configure, test, and inspect an MCP server and its discovered tools without manually editing JSON. No additional database, second MCP orchestrator, or separate permission system is planned.

**Completed (released in v0.11.0).** The settings dialog has a global *MCP-Server* section (add, edit/rename, enable/disable, remove, connection test showing tool names, descriptions, and input parameters or the concrete error) that reads and writes `mcp.json` directly, and the project section selects which global servers a project uses. Projects store only server IDs; coding and general chat project runs receive tools only from selected, globally enabled servers, while legacy chats without a project keep access to all enabled servers. Changes apply from the next run; a running run keeps its start snapshot, and renaming or removing a server updates project selections. Functionally checked with two stdio and one Streamable-HTTP test server on a copy of the application database: real Sentinel runs in coding projects with two and with one selected server, in a general chat project, and in a legacy chat each saw and called only the expected `mcp:<server>:<tool>` tools; disabling a server during a run did not affect that run; the browser flows (add, test including a failing server, parameter display, rename, remove, project selection) were exercised. All 34 unit tests pass. **P05: completed.** Remaining by design: connection status is the result of a manual test rather than continuous monitoring, and existing projects start with no MCP server selected.

### P06 — Agent status and run summary

**Goal:** Make autonomous work understandable without reviewing complete decision traces continuously.

- Show the current phase and subtask.
- Show the current or most recently completed tool action.
- Summarize observed changes, checks, and errors.
- After a run, show actual changed files, successful/failed checks, and open points.
- Reuse existing events, tool facts, and run data.
- Keep decision traces available as a technical detail view.

**Acceptance:** During and after a run, users can see actual progress and observed outcome at a glance. No additional model-assessment or status system is planned.

**Completed (released in v0.11.0).** The existing right panel (*Agentenaktivität*) shows a compact status block for the displayed run: status (läuft, abgeschlossen, teilweise abgeschlossen, abgebrochen, Timeout, Fehler, unterbrochen), current activity derived from the received events (for example *Datei lesen*, *Code ändern*, *Tests ausführen*, *Änderungen prüfen*, *Modell denkt nach*), the last completed tool action with its result, exit code and duration, the runtime since run start, and the model and tool calls counted so far. After a run, a copyable *Run-Zusammenfassung* lists the status, the Sentinel result text, recorded changed files, test commands found among the recorded shell checks with their results, failed tool calls and the reason for failed or timed-out runs, open points (unresolved questions, a cancel without a stored result), runtime, and model/tool calls. Everything comes from the existing SSE events, `GET /runs/{id}`, and the stored result; missing data is shown as *nicht erfasst*. No backend, telemetry, polling, or status-machine change was made; the helpers live in `static/run_status.js` and are unit-tested through Node. *Live-Ereignisse*, *Decision Trace*, and *Ollama Thinking / Laufzeitlog* remain unchanged. Checked in the browser on a copy of the application database with real Sentinel runs: running display, browser reload during a run (state rebuilt from the replayed event stream), switching projects and chats during a run, cancel, and completed runs with changed files and a passing test. All 41 unit tests pass (7 new). **P06: completed.** Limitations: tests are recognized by command pattern (`pytest`, `unittest`, `npm test`, …) only; counts for a run without a stored result come from the persisted events. The former limitation that a run finishing while another chat was open replaced that chat's panel is fixed in P07.

### P07 — Tool-to-code navigation

**Goal:** Connect chat, agent activity, diff, and editor views.

- Make file paths and line references in tool results clickable.
- Open the relevant file in the integrated editor.
- Navigate to the referenced line where possible.
- Open the associated diff from activity-panel change references.
- Reuse the existing file tree and editor.

**Acceptance:** Selecting a relevant file reference in agent activity reaches the corresponding code position or change. No new editor library or frontend framework is planned.

**Completed (released in v0.11.0).** File references in *Live-Ereignisse* (tool actions with their `path`, including `read_file_range` line ranges), *Decision Trace*, and *Run-Zusammenfassung* (changed files, result text, test commands, errors such as `path:line` or Python tracebacks) are links. Selecting one switches to the *Editor* tab, opens the file through the existing `GET /projects/{id}/files/content`, jumps to the referenced line, and highlights the affected lines (the referenced range, or the `apply_patch` replacement text located in the current file). The *Diff* tab has an *Im Editor öffnen* button and clickable diff lines that open the file at the new-side line with the added lines highlighted; for commit or release-against-`HEAD` comparisons the file opens without line jump because those line numbers need not match the working tree, and deleted files are not offered. Links are created only in coding projects and only for paths inside the selected project's workspace (relative, `./`, `..` within the workspace, or absolute with case-insensitive Windows prefix matching); paths outside it, URLs, and general chats stay plain text. Files missing from the repository index are marked, and a deleted or moved file produces *Datei nicht mehr vorhanden …* instead of an error. Navigation never changes or saves a file: a file with unsaved edits is only switched to, not reloaded (this also applies to the file tree). Path mapping lives in `static/code_links.js` (pure helpers, unit-tested through Node); no backend, framework, or new API was added.

GUI fix from P06: the right panel now always shows the selected chat — its live run while that run is active, otherwise its last recorded run. Events, decision traces, and timelines are cached per run, so a run that ends while another chat is open no longer appears in the visible chat or panel (the activity line only notes that a run in another conversation finished), and switching back to the running chat restores its live timeline without duplicates. Checked in the browser on a copy of the application database with a scratch Git workspace and a fake supervisor emitting real event shapes: links in all three panel sections, line jump and highlight, deleted file message, outside path left as text, Diff button and line clicks (deleted file disabled), run finishing while another chat is open, switching back to a running chat, browser reload during a run in another chat, and no links in general chats. All 54 unit tests pass (13 new). **P07: completed.** Limitations: line numbers from older runs refer to the file state at that time; links in the decision trace carry no line numbers; bare file names without a directory are linked only when they are in the repository index; the activity panel opens files in the editor rather than in the Diff tab.

### P08 — General chats and coding projects

**Goal:** Distinguish general conversations from workspace-bound coding projects in the existing project management, for organization and a fitting interface, without restricting autonomous capabilities.

- Keep existing legacy chats unchanged and usable without a workspace or Git repository; never convert them into coding projects automatically.
- Coding projects keep their workspace, editor, Git diff, project memory, checkpoints, Sentinel, and P05 MCP selection.
- Distinguish both kinds in the navigation, fix the type when a project is created, keep uniform chat tabs including hide and permanent delete, and offer editor and diff only where the context supports them.
- Reuse the existing SQLite store and API; no second project management, database, service layer, roles, or tool restrictions; no rebuild of the coding engine.

**Implemented (released in v0.11.0); not formally accepted.** Projects carry a fixed `kind` (`coding` or `chat`, additive column defaulting to `coding`, so every existing project stays a coding project and no data is converted). General chat projects have no workspace; they, and legacy chats without a workspace, run through the unchanged engine with the scratch directory `chat-workspace` in the application data directory. The sidebar groups *Allgemeine Chats* (Legacy-Chats plus chat projects) and *Coding-Projekte*; the Legacy-Chats view now lists only conversations without a project (`GET /conversations?legacy=true`). Editor, Diff, file tree, and repository index are offered only in coding projects, and their endpoints reject chat projects. Checked on a copy of the real database (one coding project, nine project chats, integrity OK before and after): the existing project appears as a coding project with its chats, files, editor, and diff; a new chat project was created without a workspace and a real general-chat run was started from the browser. All 34 unit tests pass (five new). Open: a project's type cannot be changed later, conversations cannot be moved between projects, and general chats share one scratch working directory. Formal acceptance is still open as of v1.1.0; see section 10.

Two interface fixes ship with this package: after a run completes, is cancelled, or times out, *Senden*/*Run starten* is enabled again and *Abbrechen* disabled; and a still-pending project-list refresh no longer overwrites an open *Neues Projekt* form or its MCP selection. Both were checked in the browser against a copy of the database with a simulated timed-out run and a delayed project list.

## 5. v1.0.0 — Stable Autonomous Coding Agent

v1.0.0 is released only on demonstrated reliability, not on feature count.

### Released changes in v1.0.0

- **Linux-compatible unit tests (P02 follow-up):** shell-tool tests choose PowerShell or `/bin/sh` by platform, and API tests patch the supervisor platform check instead of `os.name`. The suite passes on Windows and on Debian 13 under WSL2; the Node.js-based web UI helper tests are skipped where Node.js is not installed.
- **Configurable Ollama endpoint:** `REAPER_OLLAMA_URL` selects another Ollama server for both the API's model list and the engine's model calls; without it, the endpoint remains `http://127.0.0.1:11434`.
- **Corrected terminal SSE replay (P03):** live stream and database replay use the same sequence numbers and end with the same authoritative status (details in P03).
- **Consistent version metadata:** `reaper_ai.__version__`, `pyproject.toml`, and the FastAPI app version all report 1.0.0.

The autonomous coding logic was not changed. Practical macOS acceptance and a platform-neutral description of the `shell` tool in the engine's decision prompt remain post-release work.

*Status after v1.1.0:* the platform-specific `shell` description was implemented after v1.0.0 and released in v1.1.0 (section 6); practical macOS acceptance remains open (section 10).

### Acceptance targets

| Area | Acceptance target |
| --- | --- |
| Autonomous planning and coding execution | Grade 2 or better |
| Multi-file implementation | Reliably demonstrated |
| Functional verification | Independently observed |
| Error diagnosis and correction | Reliably demonstrated |
| Checkpoint recovery | Successfully demonstrated |
| Tool loops | No systematic unproductive loops in acceptance runs |
| Existing user changes | Preserved |
| Cross-platform operation | Windows and Linux practically accepted; macOS uses the shared POSIX implementation pending practical acceptance |
| Existing functions | MCP, projects, persistence, memory, and editor retained |
| Workflow UI | MCP management, change review, and understandable run outcomes available |
| Installation | Reproducible |
| Documentation | Matches the implemented system |

Technical repository reviews remain a supporting capability. D01 remains a diagnostic and model-comparison benchmark rather than an independent v1.0 blocking criterion.

## 6. v1.1.0 — Task workflow, project knowledge, and Git actions (released)

v1.1.0 releases the work implemented after v1.0.0. The autonomous coding acceptance baseline of v1.0.0 is unchanged.

### Start scripts for Windows

**Released in v1.1.0.** `start-reaper.bat` (double-click) and `start-reaper.ps1` start the API from the repository folder: they check the `.venv` installation, Ollama reachability and the selected model, and whether the port is free, set `REAPER_MODEL` and `REAPER_OLLAMA_URL`, open the browser once the server answers, and accept `-Model`, `-ListenHost`, `-Port`, `-OllamaUrl`, and `-NoBrowser`.

### Sequential task list

**Released in v1.1.0.** Coding projects get a compact task list in the sidebar (add, edit, delete, reorder; *Starten*, *Anhalten*, *Fortsetzen*). Sentinel processes open tasks one at a time; each task is a normal run in its own linked conversation. The end of a task's run starts the next open task, a non-completed outcome marks the task failed and halts the list, and *Fortsetzen* reuses checkpoint recovery where possible. Completed tasks are never rerun. Tasks persist in the existing SQLite store; no new agent, scheduler, framework, or state system was added, and nothing is committed automatically. Practical check on a scratch Git workspace with `qwen3.8-q5:latest`: two short tasks (add a function, then document it in a new README) ran back to back; the second started automatically about two seconds after the first completed, both ended `completed` in their own conversations, and no commit was created. The existing 45 unit tests pass; no new tests were added.

### Project knowledge in the frontend

**Released in v1.1.0.** A *Wissen* tab lists, adds, edits, deletes, and copies the stored project knowledge (Legacy-Chats: global entries). It reuses the existing `durable_memory` table and project scoping; no new memory engine, database, or retrieval pipeline was added, and checkpoints and run traces stay separate. Sentinel uses the edited knowledge from the next run on, still limited to the six most recent entries per scope. Browser check against an isolated data directory: show, add, edit, delete, reload, and project/legacy separation behaved as expected. The existing 45 unit tests pass; no new tests were added.

### Git commit and push in the Diff tab

**Released in v1.1.0.** The Working Tree mode of the Diff tab shows branch, upstream, and pending commits, lets the user select changed files per checkbox (or all), enter a commit message, and *Commit* and/or *Push* on an explicit click, with Git's output and errors shown directly and the diff refreshed afterwards. The backend reuses the existing Git helpers: `git commit --only` with exactly the selected paths keeps changes staged for other files out of the commit (they stay staged), selected untracked files are added and removed again if the commit fails, and push uses the configured upstream or sets it for the only remote. New endpoints: `GET /projects/{id}/git`, `POST /projects/{id}/git/commit`, `POST /projects/{id}/git/push`; only coding projects. No Git library, database, permission layer, or approval mechanism was added, and Sentinel's autonomous Git tools are unchanged. Checked against a throwaway repository with a bare remote (initial commit without `HEAD`, foreign staged file kept staged, untracked and spaced/bracketed paths, rename, rejecting pre-commit hook with rollback, push with and without upstream, rejected push) and in the browser (commit with push, commit only, rejected push shown as error, checkboxes hidden outside Working Tree). The existing 45 unit tests pass; no new tests were added. Limitations: whole files only, no pull/fetch/merge, push without upstream only with one remote.

### Task changes in the Diff tab

**Released in v1.1.0.** Each started task in the *Aufgaben* list has *Änderungen ansehen* (±), which opens the Diff tab in Working Tree mode and highlights the files Sentinel wrote for that task. Investigation result: per run, only `write_file`/`apply_patch` observations reliably record changed files, with path and content hash before/after; they are kept in the run result (`checks`) and, for running or aborted runs, in the checkpoint. The new read-only endpoint `GET /projects/{id}/tasks/{task_id}/changes` reuses exactly these records and compares the last written hash with the current file: green when the file is still exactly as the task left it and no other task wrote it, yellow with the reason when it was changed later or also written by another task; task files without an open change are listed as committed or reverted. Shell and MCP calls record no file changes, so the UI states when a run used them. *Für Commit auswählen* preselects only unambiguous files; commit and push remain the existing explicit Diff-tab actions. No change history, database, framework, or new test infrastructure was added. Practical check with two real Qwen3.8 tasks in a throwaway repository with an unrelated user edit: the running task was attributed from its checkpoint, the user's file was never highlighted, a file written by both tasks was flagged as ambiguous, and committing the preselected new file through the existing commit action worked. The existing 45 unit tests pass. Follow-up: the attribution now covers all attempts of a task. Retries and edited prompts run in the task's conversation, so the endpoint merges the write records of every run there (`attempts` in the response lists each run's status and files), keeps the first hash before and the last hash after, and flags a file as ambiguous when its hash changed between two attempts (`changed_between_attempts`). The task list shows each task's attempts (current run vs. earlier attempts) and opens any attempt's run in the run panel; `GET /projects/{id}/tasks` returns `attempts` per task. Attempts are derived from the existing runs table (runs of the task's conversation), so no schema change. Resume behaviour is unchanged: an unedited failed task resumes its checkpoint, an edited prompt starts a new run. Practical check with qwen3.8 in a throwaway repository: a task timed out on its first attempt (20 s limit), was corrected and restarted, and completed; both attempts stayed listed and openable, and the already completed task in the same list was not run again. Limitations: the failed attempt wrote no files before its timeout, so merging writes across attempts was only exercised by code review, not by that run; any manual chat run in a task's conversation counts as an attempt; the chat still offers checkpoint recovery for an older attempt. The existing 45 unit tests pass.

### Task planning with Sentinel

**Released in v1.1.0.** *Mit Sentinel planen* in the task list turns a development goal into ordered open tasks. Planning is a mode of the existing Sentinel run, not a separate engine: the API starts a normal run (own conversation, same model, project context, checkpoints) with `REAPER_TASK_MODE=plan`; Sentinel keeps its full tool access (including MCP), the planning prompt asks for tasks in the language of the goal, the engine accepts the final report only with a `tasks` list, and the API stores the tasks in `project_tasks`. During the sequential list, task runs get `REAPER_TASK_MODE=queue` with the open tasks that never ran and may return `task_updates`; the API applies them only to those tasks. No new storage, agent, scheduler, or DAG. Practical check with `qwen3.8-q5:latest` on a throwaway calculator repository (goal: add multiply/divide subcommands, friendly division-by-zero error, README): planning took 69 s, read both files, changed nothing, and produced two concrete tasks with verification steps; both ran unchanged and reached the goal (`divide 1 0` prints an error and exits 1). Limitations: a deliberately duplicated open task was not removed by the model — it ran and found nothing to do — so `task_updates` was verified only by applying a crafted result against the store (update, delete, insert before, completed task untouched); planning is bounded by the engine's 600 s run limit and at most 20 tasks. The existing 45 unit tests pass. Follow-up: the planning-only tool blocks were removed, and the language instruction now also stands in the planning task text, because an instruction only in the system prompt was ignored; a German goal then produced German task titles, prompts, and verification steps (three tasks, 26 s, qwen3.8). The API-added `Overall goal:` label stays English.

### MCP editing from the project and connection errors

**Released in v1.1.0.** *MCP-Server für dieses Projekt* keeps its per-project checkboxes and adds a gear (⚙) per server that opens the existing global MCP editor for that server; `mcp.json` stays the only source of server definitions, and saving keeps the project's current selection (following a rename). Investigation of a SearXNG server shown as *Verbindung fehlgeschlagen* with only `unhandled errors in a TaskGroup (1 sub-exception)`: the inner exception was `MCPError: Connection closed`, because the server process exited at once. Its `mcp.json` entry stored `"args": ["-m reaper_ai.searxng_mcp"]` as one argument, so Python looked for the module `' reaper_ai.searxng_mcp'` and failed with `ModuleNotFoundError`. The connection test, run discovery, and MCP tool calls now unwrap exception groups to their inner errors and append the tail of a stdio server's stderr; the SearXNG adapter was not changed. After the entry was corrected to two argument lines through the gear, the test connected and listed `web_search` (`mcp:searxng:web_search`). The existing 45 unit tests pass; no new tests were added.

### Platform-specific shell guidance in the decision prompt

**Released in v1.1.0 (`a17d4ff`).** The decision prompt no longer assumes PowerShell: `engine._shell_environment()` describes the shell that the dispatcher actually invokes, Windows PowerShell (`powershell -Command`) on Windows and POSIX `/bin/sh -c` elsewhere, together with the matching syntax hint. This closes the post-release item from section 5. Evidence for this roadmap update: source inspection of `engine.py` and `system_tools.py` only; no dedicated practical run of this change is recorded.

## 7. v1.2.0 — Multi-Provider Foundation (released), v1.2.1 — Cloud Provider Integration & GUI (released), v1.2.2 — Subscription Integration (released), v1.2.3 — Usage, Cost & Budget Management (released), and v1.2.x — Multi-Provider Integration (in progress)

**Goal:** Run Sentinel with local and cloud model providers through one provider-neutral model communication path, without changing the agent architecture.

### Release scope of v1.2.0 (10 December 2026)

**Release decision.** After the functional acceptance of the development state on 10 December 2026, v1.2.0 is released explicitly as the **Multi-Provider Foundation**. The remaining work packages of the Multi-Provider Integration are implemented within v1.2.x. The release conditions recorded below for "the v1.2.0 release" (L13 acceptance of the regular provider connections; L09, L10, and L15 not blocking) were adopted before this decision and are kept unchanged as history; from this release on they apply to the completion of the Multi-Provider Integration within v1.2.x. The roadmap for v1.3.0 and v1.4.0 is unchanged.

**Released in v1.2.0:**

- Provider-neutral model communication (L01): `ModelRequest` → `ModelResponse`, failures as `ProviderError`, no provider fallback.
- Migration of the existing Ollama integration behind that path (L02), with unchanged behavior, `REAPER_OLLAMA_URL`, and decision options.
- Provider configuration per project (`provider`, `provider_endpoint`; API only) and persistence of the actual provider configuration per run (L12 foundation).
- Additive SQLite migration: two columns each in `projects` and `runs`; historical projects and runs are read as Ollama, historical checkpoints stay valid.
- Recovery with the run's original provider, model, parameters, and actually resolved endpoint, independent of later project or `REAPER_OLLAMA_URL` changes.
- Provider-specific model parameters through the provider (L07 foundation; Ollama: the existing decision options).
- Credential handling (L06 foundation): `OPENAI_API_KEY`/`ANTHROPIC_API_KEY` are taken out of the API and engine environment, unintended inheritance by supervisor, shell, Git, and MCP child processes is prevented, only a run's own provider receives its credential, and provider error messages are redacted.
- Test isolation: the suite uses a temporary `REAPER_DATA_DIR` and never touches the real application data.

**Not yet implemented or accepted (v1.2.x):** OpenAI (L03) and Anthropic (L04) providers and provider and model selection in the GUI (L05) (all released later in v1.2.1, practical cloud acceptance open, see below), unified usage statistics (L08), subscription integrations (L09, L10), detailed provider error handling (L11), functional provider acceptance with cloud providers (L13), cost overview and budget (L14), and OpenAI-compatible endpoints (L15).

**Release verification:** 50 of 50 unit tests pass with isolated databases; the practical Ollama acceptance, including checkpoint recovery with the original provider configuration, passed; the production database was demonstrably unchanged by the test run. The evidence is recorded in the L01/L02 and L06/L07/L12 subsections below.

### Release scope of v1.2.1 (10 December 2026)

**Release decision.** After the functional acceptance of L05 including credential management, the shared request guard, and the DNS-rebinding protection on 10 December 2026, v1.2.1 is released explicitly as **Cloud Provider Integration & GUI**. It contains L03, L04, and L05 and the parts of L06, L07, and L12 they need. L13, the integrated practical provider acceptance with real cloud runs, stays open; no package without evidence is marked complete.

**Released in v1.2.1:**

- OpenAI Responses API provider (L03): JSON mode, `store: false`, official endpoint only, no redirects, bounded retries, separated cached-input and reasoning tokens.
- Anthropic Messages API provider (L04): API version `2026-10-21`, locally validated Sentinel JSON, separated thinking, cache-aware usage accounting.
- Ollama backward compatibility: Ollama stays the default provider; existing projects, runs, and checkpoints keep working unchanged.
- Central provider management in the GUI (L05): endpoint and source, authentication, credential status and source, connection check without model generation (model lists only), readable redacted errors; global Ollama endpoint in the additive table `provider_settings`.
- Per-project provider and model configuration: live model lists, provider-dependent parameters (Anthropic capabilities from the Models API), run time budget (`projects.run_timeout_seconds`), optional Ollama endpoint override.
- Windows Credential Manager for API keys (`credential_store.py`, targets `REAPER-AI/OPENAI_API_KEY` and `REAPER-AI/ANTHROPIC_API_KEY`); priority credential store > environment variable; keys never in SQLite, configuration, browser storage, responses, or logs; shell, Git, and MCP processes never receive a key.
- Provider, model, and token display in the run panel (cache and reasoning parts separate, missing usage shown as such).
- Start independent of Ollama: `start-reaper.ps1` only warns when Ollama is unreachable.
- Recovery with the run's original provider, endpoint, model, and parameters; credentials are fetched again from the current source.
- Shared request guard (`api._request_guard`) for all state-changing endpoints and central Host validation (`api._HostGuard`) for all requests against DNS rebinding; optional `REAPER_ALLOWED_HOSTS`.

**Release verification:** 64 of 64 unit tests pass with isolated databases and an isolated Credential Manager target; `%LOCALAPPDATA%\REAPER-AI` was unchanged by the suite, and no `REAPER-AI` entry existed in the Windows Credential Manager after it. The practical GUI and security checks are recorded in the L05 subsection below. No paid cloud request was made for the release.

**Known limitations of v1.2.1:**

- The practical OpenAI and Anthropic acceptance with real coding runs is open (L13); both providers are verified with simulated API responses and free model-list calls only.
- ChatGPT and Claude subscription integration (L09, L10) is not implemented.
- No complete cost overview or budget control (L14).
- Linux and macOS are not practically tested for the v1.2.1 features; credential storage there stays with environment variables.
- The Host check and the request guard do not replace user authentication; REAPER-AI must not be operated unprotected in a LAN or the Internet.

**Open after v1.2.1 (v1.2.x):** L08, L09, L10, L11, L13, L14, L15, and the remaining parts of L06, L07, and L12.

### Release scope of v1.2.2 (10 December 2026)

**Release decision.** After the practical acceptance of L09 and the completed L10 evaluation on 10 December 2026, v1.2.2 is released explicitly as **Subscription Integration**. It contains L09 (Sign in with ChatGPT) and the L10 result (Claude subscription API credits through the existing Anthropic provider). No other functional change is part of this release. L13, the practical acceptance of the regular OpenAI and Anthropic API-key connections, stays open.

**Released in v1.2.2:**

- Official Sign in with ChatGPT (L09) as the second authentication method of the existing OpenAI provider, through OpenAI's documented flow for open-source and local apps; no Codex CLI, no app-server, no `backend-api` endpoints, no browser cookies, no foreign client IDs.
- Dynamic OAuth client registration (`client_id=dynamic_agent_client` with `agent_name_hint`, then the issued client) with a stable `ext_agent_host_id`, browser sign-in on a dedicated loopback listener, PKCE `S256`, `state`, `nonce`, ID-token verification (PyJWT, OpenAI JWKS, RS256), and a granted-scope check for `chatgpt.tokens.use.direct`. New runtime dependency `PyJWT[crypto]>=2.10,<3`.
- Token storage only in the Windows Credential Manager (`REAPER-AI/OPENAI_CHATGPT_OAUTH`, multi-part bundle under a fresh generation; header with part count and SHA-256 written last), so a reader never combines parts of two token sets.
- Token renewal and rotation: rotating refresh tokens, refreshes serialized across the API and engine processes by `chatgpt-oauth.lock`, terminal refresh errors remove the local tokens and require a new sign-in; sign-out revokes the refresh token at OpenAI.
- Account-specific model lists (`GET /v1/models`, `visibility: list`) and model-dependent reasoning levels from the account's list (undocumented fields, used only as a selection aid; the API decides).
- Streaming over the public Responses API (`POST /v1/responses`, `store: false`, `stream: true`, only `reasoning_effort`); a decision counts only after `response.completed` and local JSON validation.
- Authentication method and account binding per run (`runs.provider_auth`, `runs.provider_account` = ID-token subject; additive columns, NULL = API key for historical runs); recovery uses the run's method and refuses another connected account.
- Recovery without automatic API-key fallback: a ChatGPT run receives no `OPENAI_API_KEY`, plan limits and ended sessions end the run, and no request is ever switched to API billing.
- Billing distinction everywhere: API key = API billing, Sign in with ChatGPT = ChatGPT plan; no API prices are shown for plan usage.
- Claude subscription integration (L10) through the monthly API credits officially included in Claude Max, Ultra, and Team, used with a Console API key of the linked organization and the unchanged Anthropic provider; a static GUI hint with a link to the official documentation. No Claude.ai or Claude Code login (not permitted for third-party apps).
- GUI: activation and configuration of the supported authentication methods in Settings > Model providers (OpenAI: API key or Sign in with ChatGPT with connected account, plan-usage status, first-use notice, Manage usage, sign-out; Anthropic: API key plus the credits hint) and per project (OpenAI authentication method, model from the account's list, reasoning level).

**Release verification:** 68 of 68 unit tests pass with isolated databases and an isolated Credential Manager namespace; `node --check` passes for the changed JavaScript files. The multi-part credential storage was reviewed against the code for interrupted token rotation: parts of a new generation are written before the header switch, so an interruption before the switch leaves the previous token set readable and an interruption after it leaves only unreferenced old parts; readers verify part count and SHA-256 and follow a header that changed meanwhile, and refreshes are serialized. No concrete security defect was found. The practical L09 acceptance (sign-in, model list, coding run with gpt-6-luna at reasoning effort low, revocation and sign-out) is recorded in the L09 subsection below. No additional cloud request, benchmark campaign, account change, or billing change was made for the release.

**Known limitations of v1.2.2:**

- The ChatGPT subscription integration works only on Windows (Windows Credential Manager) and with one connected ChatGPT account.
- The remaining ChatGPT quota cannot be retrieved (no documented interface).
- Without a server-side JSON mode a model occasionally returns invalid JSON (observed once: two concatenated JSON objects), which costs one extra decision.
- Model metadata that OpenAI does not document (reasoning levels, defaults) serves only as a selection aid.
- No direct Claude consumer OAuth integration (not permitted); no automatic detection of Claude subscriptions or API credits and no credit balance.
- No complete cost overview or budget control (L14).
- The practical overall acceptance of the regular cloud API providers (OpenAI and Anthropic with API keys) is still open (L13).

**Open after v1.2.2 (v1.2.x):** L08, L11, L13, L14, L15, and the remaining parts of L06, L07, and L12.

### Release scope of v1.2.3 (11 December 2026)

**Release decision.** After the technical and functional acceptance of L08, L11, and L14 on 11 December 2026 (release recommendation GO), v1.2.3 is released explicitly as **Usage, Cost & Budget Management**. It contains L08, L11, and L14 including the four corrections from the final acceptance. No other functional change is part of this release and no new dependency is added. L13 and L15 stay open.

**Released in v1.2.3:**

- Unified provider usage accounting across local, API, and subscription-backed providers (L08): every provider call is persisted in `provider_calls`, and run-wide totals are aggregated from these records across retries, recovery, and API restarts without double counting; unknown usage stays unknown.
- Unified provider error classification (L11) with the provider's own error code; bounded retries only for temporary failures; no automatic provider, model, account, authentication, or billing fallback.
- Provider-specific token normalization including cache reads and cache writes (OpenAI `cache_write_tokens`, Anthropic 5-minute and 1-hour cache writes).
- A local model price list shipped with the package (`model_prices.json`, 40 current prices) plus optional local entries (`prices.local.json` in the data directory), and an immutable price snapshot stored with every call (L14).
- Estimated API cost per call, run, task, provider/model, and project; local Ollama calls carry no external API fees, ChatGPT-plan calls are not priced with API token prices.
- Optional run and project budgets with atomic reservation before each call (`BEGIN IMMEDIATE`), a recoverable budget stop (`budget_exceeded`), and resume after a budget change.
- Supervisor parent-process watch (`--parent-pid`): supervisor and engine end when the API process is gone.
- Integration into the existing web interface: run panel, project usage, cost and budget settings, and local model prices.
- Additive SQLite migration; existing projects, runs, and local price entries are kept.

**Release verification:** 76 of 76 unit tests pass with isolated data; `node --check` passes for the changed JavaScript files. Real local Ollama acceptance, browser-based GUI acceptance of all seven display cases including budget change and resume, the Windows hard-kill test, concurrent budget reservations, wheel packaging with the price resource, and the additive migration of a v1.2.2 database passed (details in the L14 subsection below). Cloud responses are simulated; no paid cloud request was sent for this release.

**Known limitations of v1.2.3:**

- API cost values are estimates, not provider invoices.
- Local budgets are no guaranteed provider-side spending limits; a request already submitted may incur charges after local termination.
- Unknown costs can keep conservative budget reservations until the budget is adjusted.
- ChatGPT subscription calls are not evaluated with API token prices; Anthropic API credit consumption cannot be equated with actual monetary charges.
- Real cloud billing reconciliation is not done (L13); cloud usage and price semantics are verified with simulated responses only.
- Practical Linux and macOS acceptance is not done; the POSIX parent watch is covered only by code review.

**Open after v1.2.3 (v1.2.x):** L13, L15, and the remaining parts of L06, L07, and L12.

### L09 Sign in with ChatGPT (released in v1.2.2; practically accepted)

**Official feasibility (checked 10 December 2026 against developers.openai.com/siwc/token-sharing-open-source and its pages on preview limitations, models and inference, errors and recovery, the cookbook article, the UI/UX guidelines, and `https://auth.openai.com/.well-known/openid-configuration`).** OpenAI documents ChatGPT plan usage for open-source projects and personal projects that run locally. The documented direct flow needs no client secret, partner key, allowlist, or separate app registration: the first authorization request uses `client_id=dynamic_agent_client` with `agent_name_hint`, and the callback returns the issued client ID. REAPER-AI (MIT, run locally) falls into this group; the Platform "Request a client ID" process applies to commercial website clients. The user's account must have ChatGPT plan usage available (Plus or Pro per the cookbook; Plus shares a five-hour usage limit across apps). JSON mode (`text.format`) and a `usage` object in the stream are **not documented** for this route; numeric limits, reset times, and a usage API are not documented either.

**Implementation.** One `OpenAIProvider` with two authentication methods, `api_key` (default) and `chatgpt`; no second provider, no Codex CLI, no Codex app-server, no `backend-api` endpoints, no browser cookies or foreign client IDs. New module `chatgpt_auth.py`: dynamic client registration, stable `ext_agent_host_id` (`urn:uuid:`, generated once), browser sign-in with its own loopback listener `http://127.0.0.1:<1455 or free port>/auth/callback` (not the REAPER-AI API, so Host check and request guard are unchanged), fresh `state`/`nonce`/PKCE `S256` per attempt, ID-token verification with PyJWT against OpenAI's JWKS (RS256, issuer, audience = issued client, expiry, nonce; PyJWT is OpenAI's documented Python example and already installed as a dependency of `mcp`), granted-scope check for `chatgpt.tokens.use.direct`, rotating refresh serialized across API and engine by a lock file, revocation on sign-out. Tokens are stored only in the Windows Credential Manager (`REAPER-AI/OPENAI_CHATGPT_OAUTH`, split over numbered entries because one credential blob holds 2,560 bytes); host ID, issued client ID, account e-mail/name, and granted scopes are stored in `provider_settings.settings_json`. Plan-funded requests use `POST /v1/responses` with `store: false`, `stream: true`, the full context as `input`, no `text.format`, no `previous_response_id`, and of the parameters only `reasoning_effort`; the SSE stream is read inside the provider, and a decision counts only after `response.completed` and local JSON validation. Model discovery uses `GET /v1/models` (`models[].slug` with `visibility: "list"`). Projects and runs store `provider_auth` (additive columns; NULL = API key, so historical OpenAI runs keep API-key authentication); recovery uses the run's method. A run with ChatGPT receives no API key, and no request is ever switched to API billing.

**Verification (implementation state, before the practical acceptance below).** 68 of 68 unit tests pass isolated (64 existing, 4 new in `tests/test_chatgpt_auth.py`: callback/state/PKCE/ID-token/storage/redaction, refresh rotation and terminal failure, SSE decisions/parameters/models/usage limit/no key fallback, auth method per run with recovery). A local smoke test started the sign-in endpoint and the loopback listener and rejected a wrong `state` and path; the GUI was checked on an isolated instance. **No real ChatGPT sign-in and no model request were made** (both need the user's explicit action and approval to use the ChatGPT quota), so the practical acceptance belongs to L13.

**Final review before the practical acceptance (10 December 2026).** (1) Account change: a run now also records the ChatGPT account it started with (`runs.provider_account`, the ID-token subject, not a credential); recovery and the engine refuse to continue on another connected account's plan. (2) Token consistency: the token bundle is written under a fresh generation, and the header entry with a SHA-256 checksum is switched last in one write; readers follow the header and never combine old and new parts during refresh or rotation. (3) Sign-out without confirmed revocation was already correct (up to three attempts; local tokens are removed; the GUI says that the revocation was not confirmed). (4) Branding was already within the documented rules (approved label "Sign in with ChatGPT", `data-oai-siwc-button`, first-use notice, "Manage usage"); no logo requirement, colors, or sizes are documented. The account's model list reports each model's reasoning levels and default (`supported_reasoning_levels`, `default_reasoning_level`; not among the documented fields); the GUI now offers exactly these instead of the fixed API list, and the API still decides.

**Practical acceptance (10 December 2026; separate instance on port 8852 with its own database, Credential Manager namespace `REAPER-AI-l09-accept`, and a throwaway Git repository; production instance on port 8000 untouched).**

| Check | Result |
| --- | --- |
| Sign-in (performed by the user in the browser) | **Successful** (dynamic registration, callback on `127.0.0.1:1455`) |
| ChatGPT plan usage | **Granted** (scope `chatgpt.tokens.use.direct`; connected account with e-mail and name) |
| Model list | **Available**: 8 models with `visibility: list` (gpt-5.6-luna, gpt-6-astra, gpt-6-luna, gpt-6-sol, gpt-6.1-sol, gpt-6.1-terra, gpt-6.2-astra, gpt-6.2-sol); hidden models are not offered |
| Reasoning parameters | Reported per model: low, medium, high, xhigh, max (six models also ultra); default low or medium; the GUI shows only reasoning effort in this mode |
| Project authentication | OpenAI with `chatgpt` selectable and saved; billing shown as ChatGPT plan |
| Practical coding run | **PASS** (after the user's explicit approval to use the ChatGPT quota) |
| Revocation and sign-out | **Successful** (refresh token revoked at OpenAI, local tokens removed) |

Coding run `bfae874e0de9`: task "fix `median()` for even-length lists and run the tests", model gpt-6-luna, reasoning effort low, time budget 300 s. Status `completed` (exit code 0) after 37 s with verification level `observed_tools`; recorded `provider_auth` `chatgpt` and the bound account; usage reported by the stream: 7 model calls, 22,078 input and 1,404 output tokens (69 reasoning), billing `chatgpt_plan`. Six decisions were valid Sentinel JSON after complete streams; one answer contained two concatenated JSON objects and was rejected by the local validation as `invalid_response` (an observation for the next decision, not a run failure). Tools actually executed: two `read_file`, one `apply_patch` on `stats.py`, and `shell` (the first call used an invalid timeout and was rejected by the dispatcher; the second ran `python -m unittest -v` successfully). Independent verification after the run: `git diff` shows only the even-length branch in `stats.py`, `python -m unittest -v` passes 2 of 2 tests, and separate checks of `median()` (odd, even, single, duplicates, negative values) pass. No `OPENAI_API_KEY` was configured in the test instance and no API-key request was made; the OAuth tokens were found neither in the database (including WAL) nor in the run log.

**Known limitations.** Windows only (needs the Credential Manager). One connected ChatGPT account. One practical run with one model; without JSON mode a model can occasionally return malformed JSON, which costs one extra decision. The sign-in button uses the approved label without OpenAI's logo asset. Remaining quota is not shown (no documented interface); usage shows the token counts the stream reports, labelled as ChatGPT plan, never as API cost. OpenAI does not notify the app when a user disconnects it in ChatGPT settings; the next request or refresh reports it.

### L10 Claude subscription integration (evaluation completed, released in v1.2.2; no new authentication)

**Official sources (all checked on 10 December 2026; none of the pages shows a last-updated date):**

- Claude Code legal and compliance: https://code.claude.com/docs/en/legal-and-compliance
- API credits for Max, Ultra, and Team plans: https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers
- Claude Platform authentication: https://platform.claude.com/docs/en/manage-claude/authentication
- Claude Platform OAuth (beta): https://platform.claude.com/docs/en/manage-claude/oauth-apps/overview
- Linked billing (beta): https://platform.claude.com/docs/en/manage-claude/oauth-apps/linked-billing

**Distinction of the mechanisms.**

| Mechanism | What the official documentation says | Use in REAPER-AI |
| --- | --- | --- |
| Claude consumer subscription (Free, Pro, Max, Ultra) | Governed by the Consumer Terms (Team, Enterprise, and the API by the Commercial Terms). Third-party developers may not offer Claude.ai login in their own applications or route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users. | **Not permitted**; not implemented. |
| Claude Code OAuth | Intended exclusively for subscription purchasers using Claude Code and other native Anthropic applications. Developers may not collect, store, or intermediate Claude.ai credentials or session tokens; products, including those built on the Agent SDK, use API key authentication through the Claude Console or a supported cloud provider. | **Not permitted**; no Claude.ai or Claude Code tokens are read, reused, or passed on. |
| Claude Platform CLI authentication (`ant auth login`) | Official sign-in of the `ant` CLI to a Console organization and workspace; stores a short-lived workspace access token sent as `Authorization: Bearer`. Billing is that of the Console organization; the page does not mention subscriptions. | Officially supported but not needed: it does not unlock anything beyond a Console API key. Not implemented (unchanged from L04). |
| Claude Platform OAuth (beta) | Lets a vendor's product act for a customer's Claude organization after an Admin or Billing user approves it; the app is registered by an Admin in the vendor's own Console organization, uses PKCE and Workload Identity Federation instead of a client secret, and requires accepting the Linked Billing Beta Terms. An organization with only a Claude subscription cannot link. | **Not applicable** to a local single-user tool without a vendor organization; not implemented. |
| Linked billing (beta) | Feature of Claude Platform OAuth: the vendor's back end bills a customer's Console organization through `anthropic-user-profile-id` and `billing_policy`. The customer organization must pay Anthropic directly; the monthly API credits of Max, Ultra, and Team plans explicitly cannot pay for these requests. | **Not applicable**; not implemented. |
| Regular API key authentication | Developer API key of a Console organization, sent with each request; the documented authentication for products. | **Supported** through the existing `AnthropicProvider` (L04). |
| API credits included in Claude subscriptions | Max USD 100 per month, Ultra USD 200 per month, Team USD 20 per Standard seat and USD 100 per Premium seat per month (pooled, capped at USD 500); Free, Pro, and Enterprise are not eligible. Credited to one linked Console organization and usable for the Claude API (including the Messages API), Claude Managed Agents, the Agent SDK, and the Console Playground; not for Claude Code, extra usage in the Claude apps, or cloud platforms. | **Usable without functional change** through a Console API key of the linked organization. |

**Result.** There is no permitted way for REAPER-AI to sign in with a Claude subscription or to use the subscription's own usage limits; that is an officially documented restriction, not an open implementation task, and therefore not a release blocker. The permitted alternative is the monthly API credits of Claude Max, Ultra, and Team: they land in an ordinary Console organization, and every Messages API request made with an API key of that organization draws on them. The existing `AnthropicProvider` (`POST https://api.anthropic.com/v1/messages`, API key as `Authorization: Bearer`, `anthropic-version: 2026-10-21`, key from the Windows Credential Manager entry `REAPER-AI/ANTHROPIC_API_KEY` or `ANTHROPIC_API_KEY`) therefore needs no functional change. No additional authentication architecture, no OAuth client, no Agent SDK or Claude Code orchestration layer, no browser cookies, and no unofficial endpoints. Sentinel remains the only agent and orchestrator.

**Prerequisites and activation (performed by the user outside REAPER-AI).** (1) An eligible plan (Max or Ultra as subscriber; Team as Primary Owner or Owner); new subscribers can claim after seven days, and plans bought through iOS or Android are claimed on claude.ai in a browser. (2) In claude.ai Settings > Billing (Team: Organization settings > Billing), section "API credits", select a Console organization in which the user has the Admin or Billing role and accept the program terms. Each plan links to exactly one organization and each organization receives credits from one plan; changing the link requires Anthropic support. No payment method on the Claude Platform is required. (3) The credits appear in the Console under Billing > Promotional credits. (4) Create an API key in that organization and save it in REAPER-AI under Settings > Model providers > Anthropic (or set `ANTHROPIC_API_KEY`), then select Anthropic in the project. REAPER-AI performs none of these steps and changes no account or billing setting.

**Billing and exhausted credits.** Credits arrive with every billing cycle (monthly for annual plans), expire at the end of the cycle without rollover, and are spent before purchased credits; all covered usage of the linked organization shares one balance (including the Console Playground and other applications using the same organization). Credit-funded usage counts toward the organization's monthly spend cap. Usage is never charged to the Claude plan, and the credits do not change the usage limits in Claude or Claude Code. When the included credits are exhausted, requests continue on purchased credits if the organization has any; without credits, the API refuses requests ("credit balance is too low") until the next monthly credits arrive. In REAPER-AI such a refusal ends the run like every other non-retryable Anthropic error (HTTP 400 as `invalid_request`, HTTP 402 or a documented spend-limit code as `quota`; disposition `fail`, checkpoint kept, no fallback to another provider, model, or authentication).

**Risk of additional costs.** Auto-reload in the Console tops up the *purchased* balance, which is paid; once the included credits are spent, an enabled auto-reload or existing purchased credits keep paid requests running without any visible change in REAPER-AI. Organizations invoiced through Anthropic sales are billed as usual for usage beyond the credits. REAPER-AI cannot see the credit balance or tell included from purchased credits (no official interface for a local app) and still has no cost budget (L14). Users who want to stay within the included credits keep auto-reload disabled and hold no purchased balance in the linked organization.

**Distinction from the ChatGPT subscription integration (L09).** L09 uses an officially documented sign-in for open-source and local apps: the user signs in with the ChatGPT account and requests run on the ChatGPT plan's usage limits. Anthropic offers no such interface for third-party apps; Claude subscribers instead receive a fixed monthly API credit in a Console organization, which REAPER-AI uses like any other API billing through the API key. There is therefore no Claude counterpart to the `chatgpt` authentication method, no account binding per run, and no plan-usage billing label.

**GUI.** The Anthropic card in Settings > Model providers shows a static hint that eligible Claude subscriptions (Max, Ultra, Team) can use their included API credits through a linked Claude Console organization by saving an API key of that organization, with a link to the official documentation. REAPER-AI does not detect a subscription, shows no credit balance, and adds no billing type; the project billing note stays "API billing".

**Verification.** Documentation and a static GUI text only; no provider, engine, API, or database change, no request to the Anthropic API (paid or free), and no account or billing change. No additional test campaign (pure documentation change plus static text).

**Starting point (v1.1.0 source):** model decisions are requested directly from Ollama `/api/chat` in `engine.py` (`OLLAMA_URL`, `_ollama_options()`), the API's model list queries the same Ollama server (`REAPER_OLLAMA_URL`), and input/output tokens are taken from Ollama's `prompt_eval_count`/`eval_count`. Projects already store a model and decision options, and runs store their model options (`model_options_json`). The API starts the supervisor, and `run_shell_command()` starts shell commands, each with a copy of the full process environment; stdio MCP servers receive the `env` configured in `mcp.json`. `httpx` is already a runtime dependency.

### Binding decisions (10 December 2026)

**Provider architecture**

- Ollama remains the default provider for existing installations; existing projects and runs keep working unchanged (backward compatibility).
- Cloud providers are used only when deliberately selected. There is no automatic provider fallback and no automatic provider or model change within a run.
- Provider and model are configured per project. Every run stores its actual provider and model configuration, and recovery uses that original configuration.
- Sentinel remains the only agent control; provider-side agent or tool orchestration that would compete with it is not used.
- Provider calls preferably reuse the existing `httpx`; no unnecessary additional dependencies.
- Provider adapters and necessary provider-dependent parameters are not model-specific special mechanisms in the sense of section 12.

**Credentials (L06)**

- API-key providers first use the official environment variables `OPENAI_API_KEY` and `ANTHROPIC_API_KEY`.
- If persistent credential storage becomes necessary, in particular for OAuth, suitable operating-system mechanisms are used. No custom encryption and no credentials in the existing SQLite database.
- Credentials must not reach prompts, logs, events, decision traces, checkpoints, API responses, run summaries, or Git.
- Unintended inheritance of credentials by child processes is prevented within L06; supervisor, engine, shell processes, and stdio MCP servers are considered. No early implementation before L06 and no additional sandbox or permission architecture.

**Subscription integrations (L09, L10)**

- L09 and L10 remain separate work packages, and their evaluation is mandatory. Implementation uses only officially supported interfaces that are permitted for REAPER-AI.
- A subscription integration that is not possible because of officially documented restrictions does not block the v1.2.0 release, provided the regular provider connections have been accepted in L13.

**Optional endpoints (L15)**

- L15 is optional and does not block the v1.2.0 release.

**Costs and budget (L14)**

- Model prices are kept in local configuration. Each price entry is traceable and contains at least model, billing type, currency, input and output prices, cache prices where applicable, and source and date.
- No external price database and no automatic price lookup per run.
- The cost budget is optional. When it is enabled, the remaining budget is checked before every further paid model call, using the available usage data and a traceable estimate of the next call.
- If the remaining budget is insufficient, or the cost cannot be estimated sufficiently while the budget is enabled, REAPER makes no further paid model call, keeps the existing checkpoint, shows the concrete reason, and allows resumption after the budget has been adjusted. There is no automatic provider change.
- The budget is documented as an estimated cost limit, not as a guaranteed provider-side billing limit.

**Reference models**

- Qwen 3.8 Q5 remains the local reference model.
- OpenAI and Anthropic become additional reference providers for comparative acceptance (L13, R01).
- No binding cloud reference model is set yet; that decision follows from the models actually available and the observed acceptance results.

### Work packages

| ID | Work package | Boundaries and known facts |
| --- | --- | --- |
| L01 | Provider-neutral model communication | One small internal call path used by the existing engine; no new framework, agent, or orchestration layer. Precedes all other v1.2.0 packages. **Released in v1.2.0** (see below). |
| L02 | Migration of the existing Ollama integration | Ollama becomes the first provider behind L01. Existing behavior, `REAPER_OLLAMA_URL`, and the decision options stay unchanged. **Released in v1.2.0** (see below). |
| L03 | OpenAI Responses API | Provider behind L01. **Released in v1.2.1** (see below); verified with simulated API responses only, practical cloud acceptance open. |
| L04 | Anthropic Messages API | Provider behind L01. **Released in v1.2.1** (see below); verified with simulated API responses only, practical cloud acceptance open. |
| L05 | Provider and model selection in the GUI | Per project, extending the existing project model settings. Selection is deliberate and manual; automatic multi-model routing remains deferred (section 11). **Released in v1.2.1** (see below), including global provider settings and API keys in the Windows Credential Manager; practical cloud acceptance open (L13). |
| L06 | Secure local credential management | Environment variables first; prevents credential inheritance by supervisor, engine, shell processes, and stdio MCP servers. See binding decisions. **Foundation released in v1.2.0** (see below); provider-side use opens with L03/L04, OAuth and OS credential storage with L09/L10. |
| L07 | Provider-specific model parameters | Extends the existing per-project decision options to per-provider parameters; the agent logic stays provider-neutral. **Foundation released in v1.2.0** (see below); OpenAI and Anthropic parameters open with L03/L04. |
| L08 | Unified token and usage statistics | One usage format for all providers. **Released in v1.2.3 (implemented and accepted)** (see the L08/L11 subsection below): per-call records in SQLite, run-wide totals across recovery and API restarts, aggregation per run, task, project, provider, model, authentication, and billing; unknown usage stays unknown. Cloud providers verified with simulated responses only (L13). |
| L09 | Official Sign in with ChatGPT | Only through an officially supported interface permitted for REAPER-AI. **Released in v1.2.2 (practically accepted)**: officially documented for open-source and local apps (dynamic client registration); second authentication method of the OpenAI provider, tokens in the Windows Credential Manager, streamed Responses API funded by the ChatGPT plan. Practical sign-in, coding run, and sign-out passed; broader provider acceptance stays with L13. See the L09 subsection above. |
| L10 | Evaluation of a permissible Claude subscription integration | Implementation only on an officially supported interface permitted for REAPER-AI. **Completed (evaluation, 10 December 2026; released in v1.2.2)**: a Claude.ai or Claude Code sign-in is not permitted for third-party apps; the permitted path is the monthly API credits of Claude Max, Ultra, and Team, used through a Console API key with the existing L04 provider. No new authentication or billing type; only a static GUI hint. See the L10 subsection above. |
| L11 | Provider-specific error handling | Authentication, quota and rate limits, context overflow, and network errors become explicit failures, like the existing Ollama failure handling. **Released in v1.2.3 (implemented and accepted)** (see the L08/L11 subsection below): one shared classification for all providers with the provider's own code, bounded retries only for temporary failures, no automatic provider, model, account, authentication, or billing switch. |
| L12 | Provider persistence and checkpoint recovery | Runs record their actual provider and model configuration; recovery uses it or fails explicitly (for example when a credential is missing). **Released for Ollama in v1.2.0** (see below); recovery of cloud-provider runs opens with L03/L04. |
| L13 | Functional provider acceptance | Practical runs for Ollama, OpenAI, and Anthropic on documented fixtures with independent functional checks, following the C01–C05 discipline. MODELCHOICE.md is updated with observed results only. Acceptance package of the Multi-Provider Integration within v1.2.x (adopted as the release condition of v1.2.0 before the foundation release; see release scope). |
| L14 | Cost overview and configurable cost budget | Local price configuration and optional estimated budget; see binding decisions. **Released in v1.2.3 (implemented and accepted)** (see the L14 subsection below): local official list prices with source and date, cost per provider call with a stored price snapshot, aggregation per run, task, and project, optional run and project budgets with atomic reservation, controlled budget stop and resume. Cloud providers verified with simulated responses only (L13). |
| L15 | OpenAI-compatible local endpoints | Optional; not release-blocking. After L01–L13. |

### L01/L02 — provider contract and Ollama migration (released in v1.2.0)

`src/reaper_ai/providers.py` is the provider-neutral call path. `ModelRequest` carries provider ID, model ID, system and user prompt, provider-dependent model parameters, the per-call timeout, and the remaining run wall-time budget (the effective timeout is the smaller of both). `ModelResponse` carries the parsed JSON decision object, input and output tokens when the provider reports them (`None` otherwise), the separate thinking text when present, and optional model information (Ollama: reported model, `done_reason`, durations). `parse_decision()` applies the existing JSON decision contract for every provider (text content, at most 80,000 characters, a JSON object). Every failure becomes a `ProviderError` with a `kind` (`configuration`, `timeout`, `connection`, `http`, `invalid_response`); `ProviderTimeout` keeps the previous `timed_out` run status, and every other provider error stays an invalid-decision observation for the next decision, as before. `get_provider()` rejects an unknown provider ID instead of falling back.

`OllamaProvider` holds everything Ollama-specific that was in `engine.py` and `api.py`: `REAPER_OLLAMA_URL`, `/api/chat` with `format: "json"`, `stream: false`, `think: false`, the decision options and their defaults (`temperature`, `top_p`, `top_k`, `num_ctx`), `prompt_eval_count`/`eval_count`, `message.thinking`, and the `/api/tags` model list used by `GET /models`. HTTP errors now carry Ollama's own error text (for example `HTTP 404: model '…' not found`). `engine.ask_json()` builds the request from `REAPER_MODEL` and `REAPER_MODEL_OPTIONS` and keeps its signature, metrics, and events; `model_activity` additionally carries `provider`, `usage_reported` on completion, and a new `failed` status with the error kind, which the run status panel treats as the end of the model call. At that stage the engine always used the default provider; per-run provider persistence and recovery followed in L12 (below), GUI selection remains L05. `httpx` stays the only HTTP client; there is no new dependency, LangGraph graph, tool, checkpoint, or database change.

Evidence: the existing 45 unit tests plus two new tests in `tests/test_providers.py` (Ollama request, options, budget timeout, tokens, events; error mapping) pass, 47 in total. Practical run on 10 December 2026 through the API with a real Ollama server and `qwen3.8-q5:latest` in a throwaway Git repository: the task to fix `median()` completed with six valid JSON decisions (five actions, one final), five tool calls including a failed shell command that Sentinel corrected, and a passing verification command. An independent check outside the run (odd, even, float, tuple, empty input, input not mutated) passed. The run usage (6 model calls, 18,093 input and 1,797 output tokens) equals the sum of the six `model_activity` events, all with `provider: "ollama"`. Against the real server, an unknown model produced `ProviderError(kind="http", status 404)` with Ollama's message, and an unreachable endpoint made `GET /models` return 503. Not practically checked: checkpoint recovery and cancellation against a real model after this change (covered only by the existing unit tests), and Linux/macOS.

### L06/L07/L12 — provider configuration, credentials, and recovery (foundation released in v1.2.0)

**Configuration and migration.** Projects gain `provider` (`TEXT NOT NULL DEFAULT 'ollama'`) and `provider_endpoint` (`TEXT`, `NULL` = the provider's default, for Ollama `REAPER_OLLAMA_URL`); runs gain `provider` and `provider_endpoint` (`TEXT`). The migration is additive through the existing `_add_column` path; historical runs without a provider are read as `ollama`. `POST /projects` and `PATCH /projects/{id}` accept `provider` and `provider_endpoint` (`""` returns to the default); an unknown provider ID or an endpoint that is not an http(s) URL without user information, query, or fragment is rejected with 422. At the v1.2.0 release only `ollama` was a valid provider ID; L03 adds `openai` and L04 adds `anthropic` (unreleased, below). No separate credential reference is stored: a provider declares the environment variable it needs (`credential_env`; Ollama none), so the provider ID is the reference. A selectable alternative reference is open until OAuth or OS credential storage is actually needed (L09/L10).

**Per-run configuration (L12).** At run start the API resolves the project's provider and endpoint (legacy runs without a project: Ollama, default endpoint), checks the model against that provider, and stores provider, the actually resolved endpoint (for Ollama also when it comes from `REAPER_OLLAMA_URL` or the built-in default), model, and the provider-normalized model parameters (`model_options_json`, unchanged column) with the run. The engine receives them as `REAPER_PROVIDER`, `REAPER_PROVIDER_ENDPOINT`, `REAPER_MODEL`, and `REAPER_MODEL_OPTIONS` and no longer hard-codes Ollama; without `REAPER_PROVIDER` (direct engine use) it keeps the Ollama default. `decision_trace` records the provider next to the model. Recovery (`POST /runs/{id}/resume`) builds the same environment from the run record only, so later changes to the project's provider, endpoint, model, or parameters, or to the global `REAPER_OLLAMA_URL`, do not affect it (historical runs without a recorded endpoint use the current default); an unknown recorded provider, an unreachable recorded endpoint, a missing model, or a missing credential fails explicitly with no provider or model change. Checkpoints are unchanged: they never held model configuration, so historical checkpoints stay valid.

**Model parameters (L07).** A provider normalizes its own parameters (`model_options()`); for Ollama these remain the existing project columns `temperature`, `top_p`, `top_k`, `num_ctx` with the previous defaults. A generic per-project parameter store for other providers was open until L03/L04 define real parameters; L03 adds `provider_options` (below).

**Credentials (L06).** `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` are the only recognized credential variables. `providers.take_credentials()` moves them out of the process environment when the API module loads and when the engine starts, so every later child process (supervisor, shell, Git, `taskkill`, MCP stdio servers, also those the API starts for MCP checks and Diff-tab Git) inherits an environment without them. Only `_engine_environment()` adds back the one credential the run's provider declares; for Ollama none. The checked process chains: API → supervisor (explicit environment, credential only for the run's provider), supervisor → engine (inherits the supervisor's environment), engine → shell (`run_shell_command` copies the cleaned environment), engine/API → Git (inherit the cleaned environment), engine/API → MCP stdio. The installed MCP SDK (`mcp` 2.3.0, `mcp/client/stdio.py`) starts stdio servers with `get_default_environment() | server.env`, a fixed allow-list (Windows: `APPDATA`, `HOMEDRIVE`, `HOMEPATH`, `LOCALAPPDATA`, `PATH`, `PATHEXT`, `PROCESSOR_ARCHITECTURE`, `SYSTEMDRIVE`, `SYSTEMROOT`, `TEMP`, `USERNAME`, `USERPROFILE`; POSIX: `HOME`, `LOGNAME`, `PATH`, `SHELL`, `TERM`, `USER`) plus the `env` configured in `mcp.json`; a credential reaches an MCP server only if the user configures it there. Credentials are not stored in SQLite, project or run configuration, checkpoints, or command-line arguments. This prevents unintended inheritance; it is no secret isolation: tools run with the user's rights and can read files or other processes the user can.

**Provider error messages.** Ollama errors carry Ollama's error text, the exception text of `httpx`, or at most 500 characters of the response body; `httpx` exception texts contain no request headers. Because future providers may echo a key, every `ProviderError` message passes through `redact()`, which replaces known credential values, `Authorization`/`x-api-key`/`api_key` values, bearer tokens, and URL user information with `[REDACTED]`. `ProviderError` is the only path by which provider failures reach events, decision prompts, logs, and API responses. Further error classification stays in L11.

**Open until later packages:** provider selection in the GUI (L05; configuration is API-only), OpenAI/Anthropic providers and their parameters and credential use (L03/L04), OAuth and OS credential storage (L09/L10), unified usage (L08), detailed provider error handling (L11), endpoint use for OpenAI-compatible servers (L15). At the v1.2.0 release `GET /models` listed only the default Ollama endpoint; L03 adds `provider` and `project_id` (below).

Evidence (10 December 2026): 50 unit tests pass (47 existing plus three new: v1.1.0 schema migration with old rows read as Ollama; recovery with the run's original configuration after the project changed model, parameters, and endpoint, and rejection of an unknown provider; a process probe with dummy `OPENAI_API_KEY`/`ANTHROPIC_API_KEY` in which a plain child, a PowerShell command, and an MCP stdio server receive neither key, the configured MCP `env` still arrives, an Ollama run environment holds no key, a provider declaring `OPENAI_API_KEY` receives only that key, and a provider error is redacted). Migration of copies of the real v1.1.0 database (3 projects, 9 runs, columns removed to the v1.1.0 shape) and of the older October backup (1 project, 11 runs) yields `ollama` everywhere, and all 20 historical checkpoints still load as valid. Practical recovery run through the API (port 8851, dummy keys in the API environment, `qwen3.8-q5:latest`, throwaway Git repository): the run was cancelled after a checkpoint, the project was then changed to `qwen3:8b`, temperature 0.8, `num_ctx` 8192, and the unreachable endpoint `http://127.0.0.1:9`; the resumed run continued at `agent_decide` with `qwen3.8-q5:latest`, temperature 0.0, and `num_ctx` 16384 (Ollama `/api/ps` showed only that model with context 16384), all 11 `model_activity` events (six calls, one interrupted by the cancellation) name provider `ollama` and that model, and the run completed. Sentinel's shell command `if ($env:OPENAI_API_KEY -or $env:ANTHROPIC_API_KEY) …` printed `NO PROVIDER KEYS`; an independent check of the written `median()` passed; neither dummy key appeared in the SQLite database, the supervisor logs, the API log, or the workspace. Note: importing `reaper_ai.api` in the unit tests then opened the default data directory, so one suite run on 10 December 2026 added the two additive columns to the local real database as well (left in place; no rollback).

**Correction: test isolation.** `tests/isolated_data.py` sets `REAPER_DATA_DIR` to a new temporary directory (removed at exit) and clears `REAPER_MCP_CONFIG`; every test module that imports `reaper_ai` imports it first, and it refuses to run once `reaper_ai.api` has already created its store. The store, `mcp.json`, and every test process started by the suite (supervisor/engine probes, credential and endpoint probes) therefore use the temporary directory; the test databases and configs that were created in the repository root now live there too. No production code changed for this. Evidence: 50 tests pass; size, modification time, and SHA-256 of every file in `%LOCALAPPDATA%\REAPER-AI` were identical before and after the suite run, and an isolated import resolves the store and `mcp.json` under `%TEMP%\reaper-ai-tests-*`. Recovery now also keeps the resolved endpoint: the recovery unit test changes `REAPER_OLLAMA_URL` and the project endpoint between start and resume and still gets the original endpoint.

### L03 — OpenAI Responses API (released in v1.2.1)

**Architecture.** `OpenAIProvider` (provider ID `openai`) in `providers.py` implements the existing contract (`ModelRequest` → `ModelResponse`, `ProviderError`, `parse_decision()`, `redact()`) on the existing `httpx`; no SDK, no new dependency. One decision is one `POST https://api.openai.com/v1/responses` with `Authorization: Bearer <OPENAI_API_KEY>`, `input` = a `developer` message with Sentinel's full system prompt and a `user` message with the full decision context, `text.format = {"type": "json_object"}`, and `store: false`. No `previous_response_id`, `conversation`, tools, hosted tools, agents, streaming, or response IDs are used or stored; every call is self-contained, so recovery depends on no provider-side state. There is no provider fallback.

**JSON mode instead of Structured Outputs.** Strict Structured Outputs require every object to list fixed properties with `additionalProperties: false`; free-form objects are not supported (OpenAI Structured Outputs guide, read 10 December 2026). Sentinel's decision contract carries arbitrary tool arguments (`action.args`) and optional fields, so a strict schema would either change the contract or reject valid decisions. The provider therefore uses the documented JSON mode, whose requirement that the word "JSON" appears in the context is met by Sentinel's system prompt, and keeps the shared local validation (`parse_decision()`) and the existing engine checks unchanged.

**Parameters (L07).** Projects gain `provider_options` (`provider_options_json TEXT NOT NULL DEFAULT '{}'`, additive migration). For OpenAI it accepts only `max_output_tokens` (integer ≥ 16), `reasoning_effort` (one of the documented values `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, sent as `reasoning.effort`), `temperature` (0–2), and `top_p` (0–1); anything else, including the Ollama parameters, is rejected with 422. Unset parameters are omitted, so the model's own defaults apply. Which effort values and whether `temperature`/`top_p` a model accepts is model-dependent (for example, the documentation says to omit `temperature` and `top_p` for GPT-6.2 Astra and Sol); REAPER-AI keeps no capability table and reports the API's rejection as an invalid request. Ollama keeps its project columns; `provider_options` must be `{}` for Ollama (send it with a switch to Ollama). The run stores the normalized parameters in the existing `model_options_json`.

**Model discovery.** `GET /models` is unchanged without parameters (default Ollama endpoint, now also returning `provider`). `GET /models?provider=openai` lists `GET /v1/models` (all model IDs available to the key; the endpoint reports no capabilities, so the list is not filtered), and `GET /models?project_id=…` uses the project's provider and endpoint. A missing credential returns 422 with the variable name; provider failures return 503 with the redacted message. Run start and recovery check the model against the same list.

**Credentials.** `OPENAI_API_KEY` is read only through the existing L06 path (`take_credentials()`, `credential_environment()`); only an OpenAI run's engine receives it. The provider sends it only to `https://api.openai.com/v1`: any other `provider_endpoint` for `openai` (another host, `http`, a local or OpenAI-compatible server) is rejected, redirects are never followed, and Ollama, shell, Git, and MCP processes never receive it. It is not stored in SQLite, checkpoints, prompts, logs, or project configuration; all provider error texts pass through `redact()`. No OAuth and no OS credential store.

**Error handling (minimal L11 for OpenAI).** `ProviderError` gains `disposition` (`observe`, `retry`, `fail`) and `retry_after`; Ollama keeps `observe`, its previous behavior. OpenAI mapping: HTTP 401 → `authentication`, 403 → `permission`, 404 or `model_not_found` → `model_unavailable`, 400/413/422 with `context_length_exceeded` or a context-length message → `context_overflow`, other 400/422 → `invalid_request`, 429 with a quota or spend-limit code → `quota` — all `fail`: the run ends as `failed` with the reason (for example `openai authentication error: … HTTP 401 (invalid_api_key) …`), a `model_activity` `failed` event, and its checkpoint kept. 429 rate limit (`retry_after` from `Retry-After`), 408/409/5xx → `server`, and network errors → `connection` are `retry`: the engine waits `Retry-After` or 2/4/8 s (at most 30 s and never beyond the run's wall-time budget), the failed call becomes a decision observation, and after three consecutive temporary failures the run ends. Timeouts stay `ProviderTimeout` (`timed_out`). Other 3xx/4xx → `http` (`fail`). A response with `status: incomplete` (`incomplete`, or `refusal` for `content_filter`), a refusal content part (`refusal`), and an invalid or empty JSON decision (`invalid_response`) stay invalid-decision observations, as before. The provider itself never retries.

**Usage.** From the reported `usage`: `input_tokens`, `output_tokens`, `input_tokens_details.cached_tokens` (`cached_input_tokens`), and `output_tokens_details.reasoning_tokens` (`reasoning_tokens`). Cached and reasoning tokens are parts of the input and output totals and are recorded separately, never added to them (the reasoning guide's example: total = input + output, reasoning included in output). Usage of a failed but billed response (for example incomplete) is counted too. A call without reported usage is counted in `calls_without_usage` instead of as zero usage; `cached_input_tokens`, `reasoning_tokens`, and `calls_without_usage` appear in the run's `usage` and the `model_activity` event only when reported or non-zero, so Ollama results are unchanged. Cost calculation and budgets stay in L14; unified usage across processes in L08.

**Recovery (L12).** An OpenAI run records `openai`, the endpoint `https://api.openai.com/v1`, the model, and the normalized parameters; resume uses exactly these, independent of later project changes, and obtains `OPENAI_API_KEY` again from the API's credential source (missing → 422, no provider or model change).

**Evidence (10 December 2026, simulated only).** 55 unit tests pass (50 existing, one adjusted because `openai` is now a known provider ID, plus five in `tests/test_openai_provider.py` against an in-process `httpx.MockTransport`): request body, header, endpoint, no redirects, budget timeout, parameters, JSON mode with free-form tool arguments, and usage accounting; 16 error cases with kind, disposition, single request, and redaction, plus the bounded retry backoff; endpoint and credential restrictions; a run that ends `failed` on HTTP 401; project parameters, `GET /models` with provider and project, run snapshot, and recovery on the original OpenAI configuration with the credential fetched again and absent from SQLite. `%LOCALAPPDATA%\REAPER-AI` was unchanged by the suite (SHA-256 of all 40 files). **Open:** no request was sent to the real OpenAI API (no cost approval); the practical cloud acceptance (real request/response, usage values, error texts, parameter acceptance of concrete models) remains open and belongs to L13. Not released; no version change.

### L04 — Anthropic Messages API (released in v1.2.1)

**Architecture.** `AnthropicProvider` (provider ID `anthropic`) in `providers.py` implements the same contract (`ModelRequest` → `ModelResponse`, `ProviderError`, `parse_decision()`, `redact()`) on the existing `httpx`; no SDK, no new dependency. The transport shared with OpenAI (one official endpoint, the provider's own credential, no redirects, no retries inside the provider) moved into a small `_CloudProvider` base class; OpenAI behavior is unchanged. One decision is one `POST https://api.anthropic.com/v1/messages` with `Authorization: Bearer <ANTHROPIC_API_KEY>` and `anthropic-version: 2026-10-21` (the current API version; Developer API keys documentation and API versions page, read 10 December 2026), `system` = Sentinel's full system prompt, one `user` message with the full decision context, and `max_tokens`. No tools, server tools, agents, Managed Agents, message threads, streaming, prefill, or provider-side conversation state are used; every call is self-contained. There is no provider fallback.

**JSON contract without structured outputs.** Anthropic structured outputs (`output_config.format` with `json_schema`) require `additionalProperties: false` on every object; an object without listed keys can only be returned as `{}` (structured outputs guide, "Objects with arbitrary keys", read 10 December 2026). Sentinel's decision carries free-form `action.args` and optional, mode-dependent fields (`tasks`, `task_updates`), so a schema would change the contract or reject valid decisions, and prefill is not supported on current models. The provider therefore sends Sentinel's existing JSON-only instruction unchanged and validates the answer locally with `parse_decision()`; the only normalization is removing one Markdown code fence around the whole answer. Thinking blocks (`type: "thinking"`) are read separately from the `text` blocks that carry the decision and feed the existing thinking display; `redacted_thinking` is ignored. The Sentinel engine logic is unchanged.

**Parameters (L07).** `provider_options` for Anthropic accepts only `max_tokens` (integer ≥ 1; required by the API, default 16,000, recorded with the run; thinking counts toward it), `effort` (`low`, `medium`, `high`, `xhigh`, `max`, sent as `output_config.effort`), `thinking` (`adaptive`, `disabled`, `between_tools`, sent as `thinking.type`), and `thinking_display` (`summarized`, `omitted`; only with `thinking: adaptive`). `temperature`, `top_p`, and `top_k` are rejected with 422: API version 2026-10-21 removed them and returns 400 on every model. `thinking: enabled` with `budget_tokens` is not offered (removed on current models). Documented incompatible combinations are rejected locally (`thinking_display` without adaptive thinking; `between_tools` with `xhigh`/`max`); model-specific limits (for example thinking that cannot be disabled on Claude Opus 5.5, or `between_tools` only on Claude Sonnet 5.5) are left to the API and end the run as `invalid_request`. Unset `effort`/`thinking` are omitted, so the model's defaults apply. No capability catalog.

**Model discovery.** `GET /models?provider=anthropic` and `GET /models?project_id=…` list `GET /v1/models` (all pages via `has_more`/`after_id`, `limit=1000`; active and deprecated models, as the API returns them by default). The list is not filtered by capabilities. The Ollama and OpenAI behavior is unchanged; the generic `provider`/`project_id` handling prepares L05.

**Credentials.** `ANTHROPIC_API_KEY` is read only through the L06 path; only an Anthropic run's engine receives it (not Ollama or OpenAI runs, not shell, Git, or MCP processes). It is sent only to `https://api.anthropic.com/v1`; any other `provider_endpoint` is rejected, and redirects are never followed. It is not stored in SQLite, checkpoints, prompts, logs, or project configuration; error texts pass through `redact()`. Organization-scoped keys that need the `anthropic-workspace-id` header, CLI sign-in tokens, Workload Identity Federation, and OAuth are not supported; a Claude subscription sign-in is not permitted for third-party apps, while the monthly API credits of Claude Max, Ultra, and Team work through an API key of the linked Console organization without any change (L10).

**Error handling.** Same `kind`/`disposition` model as OpenAI, mapped from the HTTP status, `error.type`, and `error.details.error_code` (errors reference, read 10 December 2026); the request ID is appended to the message. `fail` (run ends `failed`): 401 → `authentication`; 402 `billing_error` or `enforced_spend_limit_reached`, `contract_spend_limit_reached`, `linked_organization_spend_limit_reached`, `linked_organization_billing_unavailable` → `quota`; 403 or `organization_on_hold` → `permission`; 404 → `model_unavailable`; 400 "prompt is too long" (the documented context-window message) and `stop_reason: model_context_window_exceeded` → `context_overflow`; other 400/413/422 → `invalid_request`; other 3xx/4xx → `http`. `retry` (bounded engine backoff within the run budget, honoring `retry-after`): 429 → `rate_limit`, 529 or `overloaded_error` → `overloaded`, 408/409/5xx → `server`, network errors → `connection`; `x-should-retry: false` turns a retry into `fail`. Observations for the next decision, as before: `stop_reason` `max_tokens` or `pause_turn` → `incomplete`, `refusal` (with `stop_details.category`) → `refusal`, any other unexpected stop reason or an invalid or missing JSON decision → `invalid_response`; timeouts stay `ProviderTimeout`. A 400 user-set spend limit carries no documented error code and is reported as `invalid_request` (also `fail`). No retry architecture was added.

**Usage.** Anthropic's `input_tokens` excludes cache writes and reads ("Total input tokens in a request is the summation of `input_tokens`, `cache_creation_input_tokens`, and `cache_read_input_tokens`", Messages API reference), whereas OpenAI's `input_tokens` includes `cached_tokens`. REAPER-AI therefore records `input_tokens` as that sum, so the run total means all input tokens for every provider, and keeps `cache_creation_input_tokens` and `cache_read_input_tokens` as separate reported parts, never added again and not equated with OpenAI's `cached_input_tokens` (cache writes have no OpenAI counterpart and are billed differently). `output_tokens_details.thinking_tokens`, documented as part of `output_tokens`, is recorded as `reasoning_tokens`, like OpenAI's reasoning tokens. Missing `input_tokens`/`output_tokens` count as `calls_without_usage`, not as zero; absent cache fields are not reported. The engine now takes the part keys from `providers.USAGE_PART_KEYS`. Cost stays L14.

**Recovery (L12).** An Anthropic run records `anthropic`, `https://api.anthropic.com/v1`, the model, and the normalized parameters including the default `max_tokens`; resume uses exactly these and obtains `ANTHROPIC_API_KEY` again from the credential source (missing → 422).

**Evidence (10 December 2026, simulated only).** 61 unit tests pass (55 existing, one adjusted because `anthropic` is now a known provider ID, plus six in `tests/test_anthropic_provider.py` against an in-process `httpx.MockTransport`): request body, headers, API version, endpoint, no redirects, budget timeout, parameters, free-form tool arguments, separated thinking, cache-aware usage accounting, fenced answer, missing usage; parameter validation including the removed sampling parameters; 20 error and stop-reason cases with kind, disposition, single request, redaction, and request ID; endpoint and credential isolation from OpenAI and Ollama runs; a run that ends `failed` on HTTP 401; project parameters, paginated `GET /models` by project, run snapshot, and recovery on the original configuration with the credential fetched again and absent from SQLite. All OpenAI and Ollama tests still pass. `%LOCALAPPDATA%\REAPER-AI` was unchanged by the suite (SHA-256 of all 40 files). **Open:** no request was sent to the real Anthropic API (no cost approval); the practical acceptance (real request/response, JSON adherence without a format constraint, usage values, error texts, parameter acceptance of concrete models) remains open and belongs to L13. Not released; no version change.

### L05 — provider management and project model configuration (released in v1.2.1)

**Architecture decision.** Configuration is split into global provider settings and per-project model configuration, on the existing GUI (vanilla JavaScript, one new `static/providers.js`), API, and SQLite store; no new provider, agent, or frontend architecture and no new dependency. Details: [ARCHITECTURE.md](ARCHITECTURE.md), section 10.

**Global provider settings.** Settings > Model providers lists Ollama (local, editable endpoint, no credentials), OpenAI, and Anthropic (cloud, official endpoints only, API key) with endpoint and source, authentication method, credential status and source, a connection check (reachability, credential, model list; never a generation), the model list, and readable redacted errors. The global Ollama endpoint is stored in the additive table `provider_settings`. Endpoint priority: project (or recorded run) endpoint > global setting > `REAPER_OLLAMA_URL` > `http://127.0.0.1:11434`; existing project overrides are kept.

**API keys (L06 extension).** On Windows keys are saved, replaced, and removed from the GUI in the Windows Credential Manager (`credential_store.py`, `advapi32` through `ctypes`; no own storage or cryptography, no dependency). Priority: credential store before `OPENAI_API_KEY`/`ANTHROPIC_API_KEY`. Linux and macOS keep the environment variables; saving is refused there (409), with no insecure fallback. The store is read at every run start, model list, and recovery, so a change applies to the next run; active runs keep the key they started with. Keys never reach SQLite, project or run configuration, browser storage, GET responses, or logs; the change endpoints require a same-origin request (`X-Reaper-Request`, Origin, `Sec-Fetch-Site`, IP-literal or localhost Host). Not supported (unchanged): OAuth, subscriptions, organization-scoped keys.

**Project model configuration.** Project settings select provider, model (live list of the selected provider, also with an unsaved Ollama endpoint), provider parameters (Ollama: temperature, top P, top K, context size; OpenAI: max output tokens, reasoning effort, temperature, top P; Anthropic: max tokens, effort, thinking, thinking display), the run time budget (`projects.run_timeout_seconds`, additive, default 660), and the Ollama endpoint override. Empty optional parameters use the provider default. A provider switch takes over no parameters or model from the previous provider, never preselects an unavailable model, warns that a cloud provider receives project context and source code, and applies only on save. Anthropic model capabilities (`max_tokens`, `max_input_tokens`, supported thinking types and effort levels) come from the Models API and disable unsupported options; OpenAI and Ollama lists report none. No capability catalog, no fixed model lists.

**Run display.** The run panel shows the recorded provider and model and the token usage (input, output, reasoning, OpenAI cached input and Anthropic cache reads/writes as separate parts without double counting, calls without usage instead of zero). Anthropic reasoning tokens were already read from `usage.output_tokens_details.thinking_tokens`; unchanged. No cost calculation (L14).

**Shared request guard (security review before release).** The credential endpoints' protection is now one application-wide FastAPI dependency (`api._request_guard`) for all 35 state-changing endpoints, so a foreign web page can no longer start or resume runs, start project tasks, change project, provider, or MCP settings, run Git commit or push, write files, or delete projects, conversations, or runs through the user's browser. Browser requests (with `Origin` or `Sec-Fetch-Site`) must be same-origin, carry `X-Reaper-Request: 1` (sent by the GUI), and use a localhost or IP-literal Host or one listed in the new optional `REAPER_ALLOWED_HOSTS` (against DNS rebinding); requests without these browser headers (PowerShell, curl, scripts) are unchanged. No authentication, user management, or dependency added.

**Host check for all requests (DNS rebinding of reading endpoints).** An ASGI middleware (`api._HostGuard`) applies the Host validation to every request, independent of method, `Origin`, and `Sec-Fetch-Site`, including GET, HEAD, OPTIONS, SSE, the page, and static files: exactly one valid `Host` header naming localhost, an IP literal, or a name in `REAPER_ALLOWED_HOSTS`, otherwise 400. The state-changing request guard is unchanged; the default bind address stays 127.0.0.1. Reading endpoints were checked for side effects: none changes user state or makes a billable request (model lists only; the index GETs refresh the derived index cache). The host check is no authentication; REAPER-AI must not be exposed unprotected in a LAN or the Internet.

**Start scripts.** `start-reaper.ps1` no longer stops when Ollama is unreachable; it warns and starts the GUI, so cloud projects work without Ollama. It sets `REAPER_OLLAMA_URL` only when `-OllamaUrl` is given or the variable already exists, so the global GUI endpoint is not shadowed. The POSIX start (`uvicorn`) never checked Ollama.

**Recovery.** Unchanged: recovery uses the run's recorded provider, endpoint, model, and parameters; credentials are fetched again from the current source; no automatic provider or model change.

**Evidence (10 December 2026).** 64 unit tests pass (63 before the shared request guard; the new test sends cross-site, `Origin: null`, missing-header, and DNS-rebinding requests to every state-changing route and checks that the GUI, plain REST clients, and allow-listed host names still pass; it also sends GET, HEAD, and OPTIONS requests for the API, the page, static files, and SSE with a foreign or malformed Host). Against a running server on an isolated port, raw requests with a foreign, repeated, missing, or non-ASCII Host were answered with 400 for the API, the page, static files, SSE, HEAD, and OPTIONS, while `127.0.0.1` and `localhost` (GUI, PowerShell GET and POST) kept working. The original 63 ran with isolated databases and an isolated credential target (61 existing, two adjusted for the extended `GET /models` response, one of them now also checking the Anthropic capability extraction; two new in `tests/test_provider_settings.py`: credential save/priority/removal, request guard, no key in responses, SQLite, or validation errors, and redaction; global Ollama endpoint priority, project override, and run time budget). Practical GUI check on a copy of the real database (ports 8852–8854, `REAPER_DATA_DIR` and credential target isolated): a dummy Anthropic key was saved in and removed from the Windows Credential Manager through the GUI, appeared in no API response, page input, Local/Session Storage, SQLite file, or server log; the connection check listed 4 Ollama models, showed "Kein API-Key hinterlegt" for OpenAI, and showed the real Anthropic API's HTTP 401 for the dummy key with a readable hint (only `GET /v1/models`, no generation); switching a project to Anthropic took over no Ollama parameters, offered no model without a list, and refused to save; with a simulated Anthropic model list (patched in the check server only) unsupported effort and thinking values were disabled, `max_tokens` was capped from the reported limit, and the project saved provider, model, options, and a 900 s budget; switching back to Ollama restored the saved model and parameters. `start-reaper.ps1 -OllamaUrl http://127.0.0.1:9` started the GUI with a warning; the GUI showed "API verbunden · Ollama nicht erreichbar", and saving the global endpoint `http://127.0.0.1:11434` in the GUI loaded the models again. The 9 historical runs (provider, endpoint, model, options, timeout) were byte-identical before and after the project changes. `%LOCALAPPDATA%\REAPER-AI` was unchanged by the suite. The Windows Credential Manager was used only with isolated entries: every GUI check server ran with `REAPER_CREDENTIAL_TARGET=REAPER-AI-l05gui`, the store smoke test with a random `REAPER-AI-smoke-*` prefix, and the suite with a per-run `REAPER-AI-tests-*` prefix; `cmdkey /list` showed no `REAPER-AI/*` entry before or after, so no productive credential could be overwritten or deleted. **Open:** no run was started against a cloud provider (no cost approval); key handling while a run is active and recovery after a key change are covered by design and the existing tests, not by a practical cloud run; Linux/macOS behavior of the GUI without a credential store not practically checked. Not released; no version change.

### L08/L11 — unified usage accounting and provider error handling (released in v1.2.3; accepted)

Status: implemented on 10 December 2026 on top of v1.2.2 (`414fe06`), accepted on 11 December 2026, and released in v1.2.3.

**Findings in the v1.2.2 code.** (1) A failed call without `exc.usage` emitted no `usage_reported` flag, so it was neither counted as a call without usage nor visible as unknown. (2) `_record_usage()` wrote `0` for unreported input or output tokens into `model_activity`, and a call with only one reported total added that total while counting as "without usage". (3) Usage totals existed only in the memory of one engine process. (4) `Store.resume_run()` reset `result_json`, so after recovery the stored usage described only the resumed process; a process ended by cancellation, timeout, or an API restart left no usage at all. (5) Engine events reach SQLite only after the process ends, so events of a process lost to an API restart were never persisted. (6) Error kinds differed per provider (`http`, `overloaded`), invalid model JSON was indistinguishable from an invalid provider payload, and the provider's error code was only part of the message text. No double counting of reasoning or cache tokens was found: they were already kept as parts.

**Architecture decision.** One additive SQLite table, `provider_calls`, is the single source of usage. It is technically necessary because the event log is written only after a process ends (finding 5) and holds no stable call identity; the engine already writes checkpoints directly to SQLite, so it writes one row when a call starts and updates it exactly once when it ends (`UPDATE … WHERE status = 'started'`). Each call has its own `call_id`, so a repeated record changes nothing, while a call really executed again after recovery or a retry is a new row. No parallel telemetry database, no new dependency, no change to LangGraph, checkpoints, or the event format beyond additional fields. Direct CLI use without an API run ID writes no rows and keeps the process totals.

**Unified usage model (`providers.USAGE_KEYS`, `normalize_usage()`).** Per call: `input_tokens` (total input), `output_tokens` (total output), `total_tokens`, `cached_input_tokens` (OpenAI `cached_tokens`), `cache_read_input_tokens` and `cache_creation_input_tokens` (Anthropic), `reasoning_tokens` (OpenAI `reasoning_tokens`, Anthropic `thinking_tokens`), plus provider, model, authentication (`none`, `api_key`, `chatgpt`), billing (`local`, `api`, `chatgpt_plan`; Anthropic subscription API credits are `api`, L10), status (`started`, `succeeded`, `failed`, `interrupted`), duration, and the redacted error (kind, provider code, HTTP status, message of at most 500 characters). `NULL`/`None` always means "not reported". `total_tokens` is the provider's own total (OpenAI) or, only when both are reported, the exact sum of input and output; nothing is estimated. Provider semantics: OpenAI's `input_tokens` contains `cached_tokens` and `output_tokens` contains `reasoning_tokens`; Anthropic's `input_tokens` excludes cache writes and reads, so REAPER-AI records their sum as the total input (unchanged since L04) and keeps the cache fields as parts; Ollama reports `prompt_eval_count` (prompt tokens actually evaluated; a reused KV-cache prefix is not included) and `eval_count`. Parts are never added to the totals. The ChatGPT stream yields usage only from `response.completed`/`failed`/`incomplete`, so a replayed or partial stream cannot add usage twice.

**Persistence and recovery.** After every engine process the API marks the run's still-open calls as `interrupted` and replaces the process usage in the result with the run-wide record of all processes (`result.usage.scope = "run"`); on API startup the same happens for runs marked `interrupted`. Hence usage survives recovery, cancellation, timeouts, and restarts, a failed call is counted with any usage the provider reported for it, and an interrupted call is counted with unknown usage. `result.usage` keeps the earlier flat keys and adds `succeeded_calls`, `failed_calls`, `interrupted_calls`, `total_tokens`, `usage_complete`, `call_duration_seconds`, `auth`, and `provider`; a token key is present only when at least one call reported it. A storage failure while recording never ends a run; it is reported as `usage_recording_error` with `usage_complete: false`. Existing data stays compatible: runs that started before the table existed (`schema_meta` key `provider_calls_v1`) count as `legacy_runs` with unknown usage, never as zero.

**Aggregation.** `Store.usage_summary()` sums only recorded values and returns per token key the sum (`null` if no call reported it) and `reported_calls`, the call counters, `calls_without_usage`, `complete` (false when a call lacks input or output, a call is open or interrupted, or a legacy run is included), duration, and error kinds. Levels: run (`GET /runs/{id}/usage`, with every call record), task (all attempts in the task's conversation), project (`GET /projects/{id}/usage`, grouped by provider, model, authentication, and billing, plus per task). The records are the data basis for L14 (per call: provider, model, billing, and separately stored cache and reasoning parts); no costs are calculated.

**Error classification (L11, `providers.ERROR_KINDS`).** `authentication`, `permission`, `configuration`, `model_unavailable`, `invalid_request`, `context_overflow`, `rate_limit`, `quota`, `connection`, `timeout`, `server` (temporary failure or overload, including Anthropic 529 `overloaded_error`), `invalid_response` (malformed provider payload), `invalid_json` (model answer is not a JSON decision object), `incomplete`, `refusal`, `other` (formerly `http`). `ProviderError.code` keeps the provider's error code or type (for example `insufficient_quota`, `rate_limit_exceeded`, `subscription_sharing_usage_limit_exceeded`, `overloaded_error`). Rate limit and quota stay separate: OpenAI 429 with a quota or spend-limit code and a failed response with `insufficient_quota`, Anthropic 402 and spend-limit codes, and the ChatGPT usage limit are `quota` and end the run; plain 429 is `rate_limit` and is retried. Ollama now maps 401/403 to `authentication`/`permission`, 404 "model not found" to `model_unavailable` (end of run), 429 and 502–504 to temporary failures, an unreachable server to `connection` (retried), and other 5xx to `server` with the previous behavior (an observation for the next decision). Retries use the existing engine backoff only (at most three consecutive temporary failures, within the run budget); providers never retry themselves; a retry always uses the run's provider, model, endpoint, authentication, and account. A ChatGPT run still receives no API key, so it can never be repeated on API billing. A run ended by a provider error stores `result.provider_error` (provider, kind, code, HTTP status, disposition, redacted message).

**Credential protection.** Error messages pass through `redact()` before they reach events, results, SQLite, and the GUI; `provider_calls` stores no headers, request or response bodies, prompts, or credentials, and the error text is bounded to 500 characters.

**GUI.** The run panel shows provider, model, authentication, and billing for every provider, model calls with successful, failed, and interrupted counts, input, output, and total tokens with cache and reasoning parts, calls without complete usage, and a note when sums may be incomplete or the run predates per-call recording. A run ended by a provider error shows the classified error in German with HTTP status and provider code. Settings > Project has a "Verbrauch" section with the project total, one line per provider/model/authentication/billing combination, one line per task, and the observed error kinds. No new framework, no dashboard, no prices.

**Evidence (10 December 2026).** 71 of 71 unit tests pass with isolated data (68 existing, partly adapted to the consolidated kinds `other`, `server`, `invalid_json`, `model_unavailable`, and 3 new focused tests in `tests/test_usage_accounting.py`: provider usage semantics, unknown values, failed and interrupted calls, recovery without double counting, idempotent call records, task/project/legacy aggregation, error classification, rate limit versus quota, redaction in SQLite and events, no provider or authentication switch); `node --check` passes for the changed JavaScript files. Cloud providers were tested only with simulated responses; no paid request was sent. Local Ollama acceptance with `qwen3:8b` against an isolated API instance (own `REAPER_DATA_DIR`, own credential namespace, temporary workspace): run 1 completed with 2 calls (4,715 input, 329 output, 5,044 total tokens, `usage_complete: true`). Run 2 was cancelled during a call, resumed after an API restart, cancelled again during a call, and resumed to completion (correct answer): 20 calls in 3 processes, 18 succeeded and 2 interrupted, 73,068 input and 7,949 output tokens; the per-call rows matched the persisted `model_activity` events of all three processes exactly (20 unique call IDs, no mismatch), the stored result covered all processes (`scope: run`, `usage_complete: false` because of the 2 interrupted calls), the cancelled intermediate state stored the usage-only result, and the database contained no `Authorization` or bearer text. The project view showed 22 calls with the same totals and one Ollama/local group. Not verified: real OpenAI, Anthropic, and ChatGPT usage and error payloads (L13), Linux and macOS, a hard crash of the API process.

**Remaining limitations.** Ollama's prompt count excludes a reused KV-cache prefix; interrupted calls have unknown usage even if the provider billed them; runs from before L08 have unknown usage; per-call error text is limited to 500 characters; the ChatGPT stream's usage fields are not documented for that route, so plan runs may report no usage (shown as unknown); a forced token refresh retry inside one ChatGPT call is not a separate call.

**Basis for L14.** Each `provider_calls` row carries provider, model, billing, authentication, total input and output, and the separately stored cached, cache-write, and reasoning parts, so prices can later be applied per provider and model without re-reading events; `chatgpt_plan` and `local` calls must not be priced as API usage, and incomplete sums must stay marked as such.

### L14 — cost and budget management (released in v1.2.3; accepted)

Status: implemented on 10 December 2026 on top of L08/L11 (base `414fe06`), accepted on 11 December 2026, and released in v1.2.3. Real cloud billing reconciliation (L13) and practical Linux and macOS acceptance remain open.

**Pre-check of L08/L11 (before L14).** (1) *Token semantics*, checked against the official documentation (OpenAI prompt-caching and reasoning guides, Anthropic prompt-caching, pricing, and extended-thinking pages, read 10 December 2026). Anthropic was correct: `input_tokens` is only the uncached part after the last cache breakpoint, the total input is `input_tokens + cache_read_input_tokens + cache_creation_input_tokens` (REAPER-AI records that sum and keeps both cache fields), and `thinking_tokens` are part of the billed `output_tokens`. OpenAI's `cached_tokens` (part of `input_tokens`) and `reasoning_tokens` (part of `output_tokens`, billed as output) were correct, but L08 did not read `input_tokens_details.cache_write_tokens`: for GPT-5.6 and later, prompt caching writes the cache by default (implicit mode, 30-minute lifetime) at 1.25× (12-hour lifetime 2.5×) of the input price, so these tokens would have been priced as regular input. Fixed: OpenAI `cache_write_tokens` is recorded as `cache_creation_input_tokens` (a part of the total input, like Anthropic's cache writes), and the per-lifetime split of both providers (OpenAI `cache_write_tokens_details.ttl_30m_tokens`/`ttl_12h_tokens`, Anthropic `cache_creation.ephemeral_5m_input_tokens`/`ephemeral_1h_input_tokens`) is recorded in two additive columns, `cache_creation_short_input_tokens` and `cache_creation_long_input_tokens`. The normalized input and total sums are unchanged; parts are still never added to the totals. (2) *Parallel runs and recovery*: marking open calls as `interrupted` is scoped to the ended run (`interrupt_provider_calls(run_id)`) or, on API startup, to runs that were `running`/`cancelling`; a finished engine process never touches another run's calls. A hard kill of the API process with isolated data (`taskkill /F` on Windows during an Ollama call) showed a concrete defect: the supervisor and engine survived as orphans and kept calling the provider (four more calls after the restart, recorded on a run already marked `interrupted`; with a cloud provider these calls would be paid outside any control or budget). Fixed with no new recovery infrastructure: the API passes its process ID to the supervisor (`--parent-pid`), which polls it while waiting for the engine and, when the API is gone, ends the engine (Windows: the existing Job Object with kill-on-close; POSIX: the existing process group). Repeated with the fix: no engine process survived, the in-flight call became `interrupted`, and no further call was made. Calls with unknown outcome stay `interrupted` with unknown cost; a late outcome of a killed process is ignored, never counted as free or successful.

**Prices (`src/reaper_ai/model_prices.json`, `pricing.py`).** One local JSON file shipped with the release holds the official standard list prices of the supported API models in USD per 1,000,000 tokens: 23 OpenAI models (Standard processing tier, short and, where listed, long context above 272K input tokens, cached input, and for GPT-5.6 and later 30-minute and 12-hour cache writes) from https://developers.openai.com/api/docs/pricing, and 17 Anthropic models with a Claude API model ID (base input, 5-minute and 1-hour cache writes, cache hits, output; Claude Haiku 5.5 with its higher prices above 100,000 input tokens) from https://platform.claude.com/docs/en/about-claude/pricing, both read on 10 December 2026 and spot-checked again on 11 December 2026 (Anthropic unchanged; OpenAI removed `gpt-5`, `gpt-5-mini`, `gpt-5-nano`, `gpt-5-pro`, `o3`, and `o3-pro` from its price list, shut down on 11 December 2026 according to its deprecations page, so their entries were removed). Retired models (Claude Opus 4.1, Opus 4, Sonnet 4.5, Sonnet 4; the OpenAI models above) and models without a published price (Claude Mythos Preview) have no entry; their calls are `unknown` (`no_price`) unless the user adds a local price. Each entry states provider, exact model ID, billing mode (`api`), currency, input, output, cache read, cache write (short and long lifetime), optional long-context tier, source, and date. Aliases are explicit only: `claude-opus-4-5` and `claude-haiku-4-5` (documented aliases of the dated IDs); no fuzzy name matching, so a dated snapshot ID or an unknown model has no price. The user maintains own entries in `prices.local.json` in the data directory (Settings > Modellpreise or `PUT /prices/local`); a local entry replaces the shipped entry of the same provider, model, and billing mode. Prices are never fetched automatically. The prices assume the providers' standard global processing: REAPER-AI sends no service tier, data-residency, or `inference_geo` option; organization-level settings such as OpenAI regional processing (+10%) or Private Inference (+40%) are not visible to REAPER-AI and not modelled.

**Cost per call.** Before each call the engine looks up the price and stores the entry used in `provider_calls.price_json`; after the call it calculates the API consumption value from the reported usage and that snapshot, as an exact `Decimal` (stored as a decimal string in `cost_usd`, never rounded to cents). Later price changes therefore never alter recorded costs. OpenAI API: regular input (`input_tokens − cached_tokens − cache_write_tokens`) at the input price, cached tokens at the cached price, 30-minute and 12-hour writes at their write prices, output (reasoning included, never billed again) at the output price; above 272K input tokens the whole request uses the long-context prices. Anthropic API (also with subscription API credits, L10): regular input, cache reads, 5-minute and 1-hour cache writes, and output separately; Claude Haiku 5.5 above 100,000 total input tokens uses its higher prices. Ollama and local: `not_applicable`, shown as "keine externen API-Gebühren"; no electricity or hardware cost. ChatGPT plan: `not_applicable`, shown as "Subscription"; no API price, no quota, no share of the monthly fee. Anthropic credits: the regular API consumption value; the actual charge and remaining credits are not claimed and no credits are deducted.

**Cost status.** `calculated`, `unknown` (with a reason: `no_price` for an unknown model or missing price, `usage_missing`, `interrupted`, `cache_write_split_unknown` when cache writes have no per-lifetime split, `cache_write_unreported` for a GPT-5.6+ response without the write count, `cached_tokens_unreported`, `inconsistent_usage`), and `not_applicable`. Calls recorded before L14 have no snapshot and are shown as unknown (`no_price_snapshot`); they are never valued with today's prices and never re-valued automatically. Aggregates (`usage.cost` in run results, `GET /runs/{id}/usage`, `GET /projects/{id}/usage` per provider/model/auth/billing and per task) sum only calculated values and report unknown calls, open calls, reservations, and `complete`; an unknown value is never shown as zero.

**SQLite (additive).** `provider_calls`: `cache_creation_short_input_tokens`, `cache_creation_long_input_tokens`, `price_json`, `cost_usd`, `cost_status`, `cost_reason`, `reserved_usd`. `projects`: `run_budget_usd` (the budget each new run receives), `project_budget_usd`, `project_budget_since`. `runs`: `budget_usd`. New table `budget_changes` (every change of a run, default-run, or project budget with old and new limit, scope start, and time). No separate billing or reservation database.

**Budgets.** Optional run budget and project budget in USD, both disabled by default and independent; when both are active both must hold. The run budget is set per project as the budget of each new run and recorded with the run; it covers every call of the run including retries, recoveries, and resumes, and a resume never resets it; it can be adjusted or disabled for a stopped run (`PUT /runs/{id}/budget`, run panel). The project budget counts cumulatively from its activation (`project_budget_since`, shown in the GUI); earlier costs stay visible but are not counted; changing an active limit keeps the start, disabling ends the scope, and re-enabling starts a new one. No monthly budgets, periods, automatic resets, or budgets per provider, model, or task.

**Check and reservation before every paid call.** With an active budget the engine checks, before every API-billed call (retries and resumed runs included): provider, model, authentication, and billing of the run, the price, the calculated value so far, open reservations, the reserved estimate of calls with unknown value, and the estimated maximum of the planned call. The estimate is conservative and labelled as such: input tokens are bounded by the UTF-8 byte length of the request plus 2,000 tokens (no tokenizer, no extra counting request; byte-level tokenizers produce at most one token per byte), priced at the higher of the input and the default cache-write price and at the long-context tier when the bound exceeds its threshold; output at the enforced maximum (`max_output_tokens` for the OpenAI API, `max_tokens` for Anthropic, default 16,000). Without a price, or for an OpenAI API run without `max_output_tokens`, the call is not released while a budget is active. Check and reservation run in one SQLite `BEGIN IMMEDIATE` transaction that ends before the network call, so parallel runs (separate engine processes) cannot claim the same remaining project budget. After the call the actual cost replaces the reservation; a failed or interrupted call without usage keeps its reservation as an uncertain amount (never zero, never silently released). After every paid call the engine emits the budget situation again. A paid call with unknown value and no reservation inside a budget scope (e.g. before the run budget was set) makes the budget not safely evaluable and stops the next call.

**Budget stop.** If the call cannot be released, nothing is sent; the run ends with the new status `budget_exceeded` (distinct from a provider `quota` error), stores `result.budget_stop` (reason, scope, message, budgets, estimate), keeps its checkpoint and earlier results, and can be resumed after the budget is adjusted or disabled (recovery accepts `budget_exceeded`). No automatic retry of the blocked call, no automatic budget increase, no switch of provider, model, account, authentication, or billing mode (in particular never from a subscription to API billing). A task-list run stopped by its budget halts the task list like any other non-completed run. Local budgets rely on estimates and are not provider-side billing limits.

**GUI.** Run panel: API consumption value with currency and status, active run and project budget, remaining budget, reserved and uncertain amounts, the budget stop reason, and for a stopped run an input to adjust or disable its budget and a resume button. Settings > Project "Verbrauch, Kosten und Budget": run and project budget fields, total value, value per provider/model and per task, unknown values, budget use, and the start of the project budget scope. Settings > "Modellpreise (lokal)": the effective price list (official or local, date) and a JSON field for the user's own entries. No new framework, dependency, or dashboard.

**Security.** Price entries, snapshots, costs, budgets, and budget events contain no credentials; the existing redaction, request guard, and credential isolation are unchanged.

**Evidence (10–11 December 2026).** 76 of 76 unit tests pass with isolated data (the 71 existing tests, one of them extended on 11 December for the legacy-cost fix, plus 5 new focused tests in `tests/test_cost_budget.py`: OpenAI and Anthropic cost including cache categories and the long-context tier without reasoning double counting; unknown model, price, and usage; explicit aliases without fuzzy matching; unchanged history after a price change; local and ChatGPT-plan calls without costs; budget release and stop, a 529 retry through the check, resume after a budget increase, no provider or billing fallback; eight parallel reservations against one project budget with exactly one released; recovery after a hard end with the reservation kept, and the supervisor's parent watch ending within 5 seconds of the parent's kill). Cloud responses are simulated; no paid request was sent. Hard-kill experiment on Windows with isolated data (`taskkill /F` of the API during an Ollama run): before the fix supervisor and engine survived and made further provider calls; after the fix none survived and no further call followed. Local regression with real Ollama (0.40.4, `qwen3.8-q5:latest`, isolated data directory and credential target): a project and run budget were set through the API (invalid value rejected with 422), the run completed with 3 calls, 6,292 input and 270 output tokens, all calls `not_applicable` (no external API fees), budgets unchanged at 0 used, and the price list served 46 entries (40 since the removal of the shut-down OpenAI models). Final acceptance on 11 December 2026: a wheel built from the working tree contains `pricing.py` and `model_prices.json`, a fresh virtual environment loads the prices from the installed package independent of the working directory, `prices.local.json` lives in the data directory (so updates keep it), and a database created by the v1.2.2 code migrated additively with its runs intact. A visual and operating check in a browser against an isolated instance (own data directory and port, simulated provider responses, provider network blocked) covered Ollama without API fees, OpenAI API with fully calculated costs, Anthropic API with cache costs, ChatGPT plan as subscription, unknown usage, an interrupted call with an uncertain reservation, the budget stop, budget change and resume, project aggregation per provider/model and task, budget activation and deactivation, local price editing, and rejected invalid input. It found and fixed three defects: the run budget control was visible on every run (CSS overrode `hidden`), a project with cloud API runs from before per-call recording reported its cost sum as complete (now `incomplete`/`unknown` with `legacy_api_runs`), and the long-context label read "from" instead of "above" the threshold. Not verified: real OpenAI and Anthropic billing against invoices (L13), the Linux and macOS parent watch in practice.

**Remaining limitations.** Costs are REAPER-AI's calculation from reported tokens and list prices, not invoices: discounts, taxes, credits, minimums, organization-level uplifts, tool fees, and price changes on the provider side are not included; the official price list must be updated by a release or locally. The pre-call estimate is an upper bound that can block calls a provider would have billed lower; OpenAI API runs need `max_output_tokens` under a budget. Interrupted or failed calls without usage keep their reservation, so a budget can be exhausted by uncertain amounts until it is adjusted. A request that already reached the provider can still be billed although the local process was stopped (cancel, timeout, API kill): REAPER-AI records such a call as `interrupted` with unknown cost and keeps its reservation, but cannot know the provider's charge. Disabling and re-enabling the project budget deliberately starts a new scope; changing an active limit keeps the scope and its reservations. Cloud usage and price semantics are verified with simulated responses only (L13); the ChatGPT stream's usage fields remain undocumented for that route.

## 8. v1.3.0 — Context & Memory Quality (planned)

**Goal:** Give each model decision the relevant knowledge within a consistent context budget, across tasks and chats.

**Starting point (v1.1.0):** Sentinel receives the six most recent project-knowledge entries per scope (section 6); the checkpointed working memory keeps fixed recency windows (for example the last 10 tool facts and 8 open questions in `_work_memory_snapshot()`); Ollama runs with `num_ctx` 16,384; each task runs in its own conversation. Embeddings or a vector database are introduced only with a measured need (ARCHITECTURE.md, section 14).

| ID | Work package |
| --- | --- |
| M01 | Relevance-based project knowledge |
| M02 | Consistent context budget |
| M03 | Knowledge handover between tasks |
| M04 | Long-term memory for general chats |
| M05 | Relevance-based selection of the working memory |
| M06 | Integrated practical acceptance (acceptance package of v1.3.0). Includes the formal acceptance of P08, based on existing evidence; no separate test campaign and no repetition of already demonstrated functions without a concrete reason. |

## 9. v1.4.0 — Autonomous Reliability (planned)

**Goal:** Make long autonomous work reliable across providers. IDs are assigned for reference.

| ID | Work package | Known facts |
| --- | --- | --- |
| R01 | Cross-provider evaluation | Builds on L13 with identical fixtures and independent checks (MODELCHOICE.md discipline). |
| R02 | Long-running autonomous tasks | A run is currently bounded by the engine's 600 s limit (`MAX_WALL_SECONDS`). |
| R03 | Recovery after a hard API process crash | On API start, runs still marked `running`/`cancelling` are set to `interrupted` (`Store.interrupt_active_runs()`). L14 (v1.2.3) tested it on Windows: supervisor and engine survived a forced API end and kept calling the provider; fixed by the supervisor's parent watch (`--parent-pid`), after which no process survived (see the L14 subsection). Before L14 not practically tested: whether supervisor and engine survive a hard crash on Windows or POSIX, and whether a later resume can then run alongside a surviving engine. |
| R04 | Technical analysis quality | D01 factual result quality was grade 4; factual interpretation remains model-dependent (section 2). |
| R05 | Avoiding unproductive agent loops | Known limitation in untested model/task combinations (section 2); no artificial tool-call limits (section 12). |
| R06 | Context and token efficiency | Takes over the open P03 item; optimize only where measured runs show a benefit. |
| R07 | Integrated overall acceptance | Consolidates the evidence from R01–R06 and assesses the autonomous work quality actually achieved. No additional comprehensive benchmark campaign if the existing evidence is sufficient. Acceptance package of v1.4.0. |

## 10. Residual items after v1.1.0

Checked on 10 December 2026 against the v1.1.0 source (`a7c5543`) and the recorded evidence. "Open" means that no observable evidence of completion exists.

| Item | Check result | Assignment |
| --- | --- | --- |
| Platform-neutral `shell` description in the decision prompt | Implemented in v1.1.0 (section 6) | Closed |
| Practical macOS acceptance | Open; no macOS runtime available so far | Optional; when a macOS runtime is available. Until then P02 applies with its limitations. |
| Linux only tested under WSL2 (Debian 13) | Open | Optional |
| Formal acceptance of P08 | Open; implemented and checked in v0.11.0, never formally accepted | M06 |
| Hard crash of the API process during a running run | Open; startup marking exists, not practically tested | R03 |
| P03: context and token efficiency | Open | R06 |
| P03: CLI/IDE integrations and skills | Open; no concrete workflow need demonstrated | Optional |
| Diff tab: no pull, fetch, or merge; push without upstream only with exactly one remote | Confirmed in source (`tools.git_push()`; no pull/fetch/merge endpoint) | Optional |
| Usage totals of a recovered run cover only the resumed process | Fixed by L08 (v1.2.3): run-wide totals from per-call records | L08 |
| Repeated tool calls and verification loops in untested combinations | Open | R05 |
| Model-dependent factual interpretation | Open | R04 |
| Project knowledge limited to the six most recent entries | Open | M01 |
| Task change attribution for shell and MCP changes | Open | Optional |
| P08: project type cannot be changed, conversations cannot be moved, shared `chat-workspace` | Open | Optional |
| Task planning: `task_updates` verified only with a crafted result | Open | Optional |

## 11. History before v0.9.1

The v0.9.1 roadmap consolidation shortened the earlier record. The following sections retain its milestones, acceptances, and evidence; the complete wording is available in Git (`git show c6bff4c:ROADMAP.md`, state of v0.9.0).

### Milestones M0–M6

| Milestone | Completed scope |
| --- | --- |
| M0 — Foundation | Python package, local workspace conventions, development baseline |
| M1 — Engine | LangGraph-based execution and Ollama-backed structured decisions |
| M2 — Reliability | File/Git/process adapters, explicit errors, bounded execution, source and write conflict evidence |
| M3 — FastAPI | Local API, run control, SSE events, supervisor integration, persisted run access |
| M4 — Web UI | Functional browser UI with projects, conversations, run status, events, recovery, and diagnostics |
| M5 — Persistence | SQLite conversations, messages, runs, events, stage results, checkpoints/recovery, and scoped durable memory |
| M6 — Autonomous Agent | Iterative `Prepare → Decide → Execute → Observe → Finalize` graph, dispatcher, decision traces, evidence-based completion, and recovery |

Variante B (multi-project) steps 1–5 were completed: project core, repository index, hybrid run working memory, Sentinel integration, and multi-project UI. v0.6.0 completed the GUI modernization G01–G06. Historic BUG-003 through BUG-019 work is consolidated in these capabilities; detailed incident logs remain in Git history and persisted run records.

### Release history v0.4.0–v0.9.0

| Release | Notes |
| --- | --- |
| v0.4.0 | Historical pre-release: earlier M5/M6 and Variante-B baseline |
| v0.5.0 | P0/P1, `think: false`, repository-index endpoint, copyright notices, and checkpoint-recovered autonomous coding acceptance (D02: published autonomous-coding baseline) |
| v0.6.0 | GUI modernization: project tabs, settings entry point, compact chat/result presentation, activity dashboard, bounded diagnostic scrolling |
| v0.7.0 | Accepted D01 read-only completion, source-fact/context and verification-closure corrections, permanent chat/project-history deletion, full-width chat output |
| v0.8.0 | Native optional MCP client integration (stdio and Streamable HTTP) through the existing dispatcher |
| v0.9.0 | Expandable project file tree and browser editor with hash-guarded text saves |

### Early acceptance evidence

- **Autonomous coding (v0.5.0):** run `f852b6ce174e` resumed a valid checkpoint, changed `persistence.py` and `api.py` with hash-protected `apply_patch`, corrected its own failed verification script, and verified `GET /projects/{project_id}/index/top-python-files` through FastAPI `TestClient` against real index data.
- **MCP (v0.8.0):** a real stdio server and a real Streamable-HTTP server advertised and executed `join_words`; autonomous run `c17192807e47` (`qwen3.8-q5:latest`) called `mcp:local-test:join_words` and completed with exit code 0 without writes; regression run `d95118cd1436` completed without an MCP configuration.
- **D01 (accepted 2026-10-20):** overall grade 3 (technical execution 2, factual result quality 4). Run `d01-1792496155` completed in 128.9 seconds with 18 model calls, 17 tool calls, and no file changes. Further D01 criteria: existing changes protected in run `33ea6c56dd7a`; API cancellation of `218b6ffa761b` reached `cancelled` with a terminal event and was rendered in the browser.

### REAPER-AI — development, test, and acceptance history

This history records evidence that remains available in project documents, source, Git history, focused tests, or persisted run data. Historic runs whose logs are no longer retained are identified by their recorded symptoms rather than reconstructed as new evidence.

- Earlier D01 runs showed repeated reads of `engine.py:220–450` and later `engine.py:320–549`. The retained diagnosis attributed this to successful range fragments that produced no source fact when they could not be parsed independently, and to prompt selection that could demote a current truncated range.
- The corrective path retains every successful read as a hash- and range-bound observed source fact, even for a fragment inside a declaration; independently parseable excerpts add declarations, signatures, and imports. An identical later read is recorded as no new confirmed knowledge. This state is checkpointed.
- Range selection now scores individual excerpts and does not treat a truncated, targeted range as a weak full-file capture. Persisted source coverage and `visible_source_coverage` remain separate, so the decision trace shows only what was actually sent to the model.
- A final decision may explicitly reconcile a satisfied read-only proof with `open_verifications: []`; it does not implicitly remove unrelated verification requirements. This fixed the former stale-proof closure path while preserving failed-check evidence.
- The fresh D01 integration run `d01-1792496155` demonstrated progressive source navigation, autonomous recovery from invalid requested line ranges, a regular terminal state, and no writes. Its report was reviewed as sufficient rather than perfect; it retained one false timeout claim and minor API/replay observations.
- Focused dispatcher, persistence, checkpoint/recovery, project-isolation, UTF-8, supervisor timeout/cancellation, source-coverage, and agent-decision tests were run during the corresponding changes. Python syntax and `git diff --check` were also used as targeted technical checks. No claim is made for historical raw logs that have since been removed with application history.

### Deliberately deferred functionality (state of v0.9.0)

- Multi-agent delegation
- Automatic multi-model routing
- Embeddings, vector databases, or RAG without a measured need
- Cloud services — superseded for model providers by the v1.2.0 decision (section 7)
- Automated releases or deployments
- Enterprise roles, tenants, and permission systems

## 12. Binding development principles

REAPER remains a lean local single-user coding agent. These principles apply to every work package, including v1.2.0–v1.4.0.

- No overengineering and no enterprise architecture.
- No speculative implementations; implement only what the current work package requires.
- No role, tenant, or approval systems.
- No additional agents or orchestration layers.
- No redundant databases or services, and no unnecessary dependencies or frameworks.
- No custom shell, file-type, or workspace whitelists.
- No artificial tool-call or repair limits. The optional, user-configured cost budget (L14) is an estimated cost limit, not such a limit.
- No model-specific special mechanisms in the agent logic. Provider adapters and necessary provider-dependent parameters are not such mechanisms.
- Qwen 3.8 Q5 remains the local reference model; OpenAI and Anthropic are additional reference providers for comparative acceptance (section 7).
- Reuse existing architecture and components.
- No changes outside the current work package.
- Do not remove existing functions without an explicit request.
- Retain HTML, CSS, and vanilla JavaScript for the frontend; no unnecessary frontend frameworks.
- Prefer small, reviewable changes.
- Keep tests proportional to the actual change; no test marathons.
- No automatic commits, pushes, tags, or releases.
- No acceptance without observable evidence.
- Mark unknown or unverifiable facts explicitly.
- Update documentation when relevant behavior changes.
