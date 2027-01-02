# REAPER-AI

**Local autonomous software engineering agent**

Provider-independent model inference, repository-aware execution, recoverable runs and evidence-based reporting.

REAPER-AI is a single-user application for carrying out software engineering tasks in an existing workspace. Given a development objective, it can inspect a codebase, identify relevant source, edit files, run commands and tests, respond to failures and report its findings. Its agent, Sentinel, uses a language model to make engineering decisions while a local Python application supplies the execution environment, tools, context, persistence and technical safeguards.

The project is designed for developers and engineers who want an autonomous agent without a mandatory hosted orchestration service or a dependency on a single model vendor. Local inference is supported through Ollama and OpenAI-compatible servers; OpenAI and Anthropic are available as additional providers.

**Latest published release:** [v2.14.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.14.1) (Windows installer) · **Python:** 3.12+ · **License:** [Proprietary](LICENSE.md)

![REAPER-AI task workspace with planning orders, task status, attempts and per-task actions](https://raw.githubusercontent.com/robertbackhaus-a11y/REAPER-AI/main/assets/reaper-ai-v2.4.0-task-workspace.png)

*Actual application screenshot, v2.4.0 (sample data): planning orders with progress, task status and attempts, per-task start, retry and resume actions, and the agent activity panel in the Warm Paper interface.*

[Get started](#get-started) · [Architecture](#architecture) · [Model providers](#model-providers-and-configuration) · [Model qualification](#model-qualification) · [Practical evidence](#real-world-engineering-case-studies)
## Why REAPER-AI?

Generating a plausible patch is only one part of software engineering. A useful autonomous agent also has to understand the existing implementation, select the relevant files, preserve unrelated work, execute appropriate checks, interpret errors and retain enough context to continue after an interruption. This becomes particularly important when a local model has a finite context window, limited inference throughput or inconsistent tool-use behaviour.

REAPER-AI approaches these problems at the agent-runtime level rather than by adding a second model to supervise every decision. The model remains responsible for investigating the problem and choosing an engineering approach. The runtime manages the mechanics of execution and provides a factual record of what happened. It can therefore distinguish a successful command from a model's assertion that the underlying requirement is satisfied.

### Design principles

- **Local, single-user operation.** Embedded orchestration, a lightweight browser interface and local persistence; no required server-side agent platform, tenant system or account management.
- **Model independence.** Model-specific APIs and parameters belong in provider adapters, not in separate engineering workflows.
- **Autonomy within technical bounds.** The model chooses its plan, tools, tests and completion decision. The engine owns execution, context budgets, resource limits, file-conflict checks, process supervision and recovery.
- **Repository and execution evidence.** Current source, Git state, file hashes, exit codes and test output take precedence over remembered or generated claims.
- **Recoverability.** Preserve run history and checkpoint state rather than treating an interrupted run as a disposable conversation.
- **Minimal implementation.** Prefer existing libraries and targeted fixes to additional agents, administrative state, approval systems or speculative abstractions.
- **Explicit publication.** A completed run does not automatically commit, push, publish or deploy its changes.

Normal REAPER-AI runs operate with the permissions of the initiating OS user. **REAPER-AI is not a security sandbox, and a completed run is not proof of correctness.**

## Capabilities

Where a capability has narrower practical validation, this is noted below.

| Area | Capability |
| --- | --- |
| Autonomous execution | Iterative source investigation, implementation, shell execution, verification, correction and final reporting |
| Reading and search | One read tool for whole files, line ranges, single definitions and file outlines, for up to eight places in one call; text search that names the enclosing definition and can include its source |
| Repository intelligence | Indexed definitions, references, imports and importing files for nine languages, related tests and task-relevant project context; type-resolved answers and compiler errors for C# with the optional Roslyn language server |
| Editing | Hash-guarded file writes, exact text patches with location hints on failure, replacement of single definitions, syntax errors reported after a write (Python, JSON, TOML), LF/CRLF and UTF-8 byte order mark preserved, browser editor |
| Project workflow | Coding and general chat projects, searchable vertical conversations, project knowledge, compact planning-order task groups, on-demand task creation, master-detail task view, sequential tasks and Sentinel-assisted planning |
| Run management | Live events, cancellation, time budgets, optional cost budgets, checkpoint recovery and attempt history |
| Observability | Decision traces, tool observations, file-change evidence, verification timing, optional evidence-referenced verification (the model's claims next to the recorded exit codes, failing tests and file state of the steps it cites, carried into the next task's handover), provider usage accounting, sent and not sent images per run, work results with download |
| Model providers | Ollama, OpenAI-compatible Chat Completions, OpenAI Responses and Anthropic Messages; attachments of any file type (paste, drag and drop, file picker), images for vision-capable models with provider-aware preparation, PDF text by page and PDF pages as images, work results with download |
| Integrations | Model Context Protocol (MCP) tool discovery and invocation through configured stdio or Streamable HTTP servers; bundled optional servers for web search (Brave Search API), HTTP web fetch and API requests, and read-only SQLite queries; optional browser automation through Microsoft Playwright MCP; large tool sets are offered as a compact catalog with full schemas on demand |
| Undo | Take back the file changes of one run after a preview, with conflict detection; the undo itself can be reversed |
| Code review | Working-tree diffs, task-attributed changes, explicit Git commit and push actions; structured Git read tools for the agent (`git_status`, `git_diff` comparisons, `git_log`) |
| Evaluation | Versioned local-model qualification catalog, isolated fixtures, deterministic checks and configuration fingerprints |

## Architecture

REAPER-AI is a Python application built around an embedded LangGraph state graph. The browser communicates with a local FastAPI service, which manages projects, conversations, configuration and supervised execution processes. Run history, project state and stage checkpoints are persisted through the SQLite store.

```mermaid
flowchart TB
    U["Developer"] --> UI["Browser UI<br/>HTML / CSS / JavaScript"]
    UI <-->|HTTP and SSE| API["Local FastAPI service<br/>api.py"]
    API --> SUP["Process supervisor<br/>supervisor.py"]
    SUP --> ENG["Sentinel execution engine<br/>engine_core.py / embedded LangGraph"]
    ENG <-->|Decisions and responses| PROV["Model provider adapters<br/>providers.py"]
    PROV --> LLM["Ollama / OpenAI-compatible<br/>OpenAI / Anthropic"]
    ENG <-->|Actions and observations| DISP["Tool dispatcher<br/>agent.py"]
    DISP --> FILES["Files, shell and Git<br/>tools.py / system_tools.py"]
    DISP --> IDX["Repository intelligence<br/>repository_index.py"]
    DISP --> LSP["Optional language servers<br/>lsp.py"]
    DISP --> MCP["Optional MCP client<br/>mcp_client.py"]
    FILES --> WS["Local project workspace"]
    IDX --> WS
    LSP --> WS
    API --> UNDO["Undo of a run's file changes<br/>undo.py"]
    UNDO --> WS
    MCP --> EXT["Configured MCP servers"]
    API <--> DB[("Local SQLite store<br/>persistence.py")]
    ENG <-->|Stage checkpoints and evidence| DB
    IDX <--> DB
```

*Logical component view. Components are Python modules or local application responsibilities, not independent microservices.*

| Component | Responsibility |
| --- | --- |
| API and web UI | Project management, configuration resolution, run lifecycle, event streaming and explicit user actions |
| Execution engine | Graph routing, model decisions, context assembly, runtime limits, observation history and checkpointing |
| Dispatcher and tools | Argument validation, filesystem and shell operations, Git and structured tool results |
| Process supervision | Process lifetime and cancellation, using Windows Job Objects or POSIX process groups |
| Providers | Provider-specific request formats, response handling, capabilities, usage reporting and errors |
| Persistence | SQLite-backed projects, tasks, conversations, run results, events, memory, checkpoints and accounting |
| Repository index | Syntax-aware source navigation, project profile and related-test discovery |
| MCP client | Discovery and execution of tools from selected external servers |
| Language servers | Optional language servers per run (C# with Roslyn): compiler errors of a changed file, type-resolved definitions and references |
| Undo | Original file states of a run, origin of each change, conflict check, undo and redo |

The dependency stack consists primarily of LangGraph, FastAPI, Uvicorn, httpx, the MCP SDK, PyJWT and tree-sitter with packaged language grammars. SQLite is accessed through Python's standard library. The browser application does not require a separate frontend build system.

### Responsibility boundary: model versus engine

The design does not ask an engine-side rule set to determine whether a business or engineering objective is correct. Engine-managed requirement records and semantic completion gates were tried and deliberately removed. The runtime retains technical safeguards and exposes observations alongside the model's decision.

| The model decides | The runtime controls or records |
| --- | --- |
| What the task requires and what to investigate | Workspace and resolved run configuration |
| Which tools to use and how to implement a change | Tool arguments, execution, time limits and observed results |
| Which tests are relevant and how to interpret them | Commands, exit codes, file hashes and whether checks occurred after changes |
| Whether to finish with a completed or partial outcome | Technical terminal states, checkpoints and factual observation report |

For the architectural history, implementation constraints and rationale, see the architecture documentation and the development roadmap. The architecture comparison documents selected design influences from other coding agents as historical design input, not a competitive ranking.

## Agent execution lifecycle

A run represents one bounded attempt to carry out an objective. Conversations can contain multiple runs, while project tasks retain their individual attempts and results.

```mermaid
flowchart TD
    START([Start run]) --> P["Prepare<br/>Resolve task and project context"]
    P --> D["Decide<br/>Model returns structured decision"]
    D -->|Tool action| E["Execute<br/>Dispatch requested tool"]
    E --> O["Observe<br/>Record result and progress"]
    O -->|Continue| D
    D -->|Correctable invalid decision| D
    D -->|Final answer| F["Finalize<br/>Record model outcome and observations"]
    D -.->|Technical stop| S["Stopped run<br/>Failure, timeout or stall"]
    O -.->|Technical stop| S
    E -.->|Technical stop| S
    F --> END([Run result])
    S --> END
```

*Simplified view of the normal graph path. A recoverable run resumes at its recorded safe next stage, rather than automatically restarting from Prepare. Cancellation and process supervision also act outside the graph.*

### Context and repository navigation

The model receives the task, relevant project information, instructions, prior conversation context, and earlier decision/observation pairs under a shared request budget. A task-oriented repository profile helps identify candidate source files and verification commands. The model can then read selected files or ranges on demand rather than loading the entire repository.

The index supports Python, JavaScript, TypeScript, Go, Rust, Java, C#, C and C++. It is an aid to navigation, not a substitute for reading the relevant implementation. Several successful practical runs used targeted source reads rather than the index.

During long runs the engine keeps requests stable from one decision to the next, so a model server can reuse its prompt cache. When the context budget is reached, the oldest observations are shortened first, every cut names its source, older steps keep a line with what they accessed and why, and files or addresses the task itself names are kept whole as far as the budget allows. Current-task information, plan items and the latest 20 decision notes belong to the model and remain available separately; the engine does not establish their semantic truth.

### Projects and sequential tasks

A coding project connects an absolute workspace path to its provider, model configuration, index, conversations, project knowledge and task list. Git is useful but not mandatory. A general chat project does not have a repository workspace; it can still use selected MCP servers.

For larger objectives, **Mit Sentinel planen** creates a proposed ordered list of tasks. The user can review or modify the list before starting execution. Tasks run sequentially, with their attempts and results preserved. Later tasks can receive earlier findings and Sentinel may propose updates to still-open, unstarted tasks through its final structured result.

Task decomposition improves the manageability of long objectives, but does not itself guarantee that the overall goal is achieved. The M3b case study below illustrates that distinction.

## Tool execution and security

The built-in dispatcher exposes structured operations for source access and execution:

| Category | Tools |
| --- | --- |
| Explore | `list_files`, `search_text`, `read_file`, `view_image`, `index_status` |
| Change | `write_file`, `apply_patch`, `replace_symbol` |
| Execute | `shell`, `background_process`, `find_python` |
| Git (read only) | `git_status`, `git_diff`, `git_log` |
| Integrate | Discovered, project-enabled MCP tools with names such as `mcp:search:web_search`; `describe_tool` returns their full schemas |

**Reading and searching.** `read_file` reads a whole file, a line range, one definition by name (`symbol`) or the outline of a file (`outline`). With `targets` it reads up to eight places in one call; they share one size limit, and every cut names the lines that are missing. `search_text` names the definition that contains a hit and shows the definition itself when the query is its name. With `find` the same tool answers from the repository index: where a name is defined (`definition`) or used (`references`), what a file imports (`imports`) and which files depend on it (`importers`). The separate index tools of earlier versions are no longer offered to the model, but recorded runs that used them still resume. Fewer and combined tools are meant to save model decisions; whether they do so in practice has not been shown yet.

Guarded edits use SHA-256 file-state checks. A targeted patch requires the expected source fragment to match uniquely. These mechanisms reduce accidental overwrites and stale edits through the built-in tools; arbitrary shell commands and MCP integrations do not inherit all file-tool guarantees.

MCP server definitions are stored in `mcp.json` and managed globally; projects select which enabled servers to use. Optional servers ship with the package and are active only when entered in `mcp.json`: `python -m reaper_ai.search_mcp` searches the web through the Brave Search API (key saved in the settings like a provider key, failures reported as MCP errors) and returns titles, URLs and snippets; `python -m reaper_ai.fetch_mcp` fetches one HTTP(S) URL and returns readable text with headings, links and tables (no JavaScript) and sends API requests with any method, headers, query parameters and JSON, form, text or multipart bodies, keeps cookies for the run when its entry has `"session": "run"`, streams downloads into files (`save_to`) and runs several requests in one call (`fetch_batch`); `python -m reaper_ai.sqlite_mcp` reads the schema of one SQLite database and runs read-only queries. All three report a call that did not deliver its result (network or HTTP error, SQL error, invalid argument) as an MCP tool error, so the run records it as a failed call with the reason. Other MCP clients in the same environment can use these servers as well.

**Git read tools.** `git_status` reports branch, HEAD, upstream with ahead/behind, remotes and staged, unstaged and untracked files; `git_diff` compares the working tree, the index, a commit, a branch or tag, or two refs; `git_log` lists recent commits with author, tags and refs, optionally for a path. They only read. Commits, pushes, tags and other Git write operations run through the shell, and only when the task asks for them, with the configured Git identity. Details in the operations reference.

**Attachments, PDF and work results.** Files of any type can be attached to chat messages, tasks and planning orders; images reach vision-capable models as images (a copy is scaled or converted only where a provider documents limits, and a rejected image no longer ends the run), every other file is given to the agent by path and read with its tools. Attachments of earlier messages stay available in later runs of the conversation. PDFs are read page by page as text, and single pages can be viewed as images (scans, diagrams). Files the agent names as results are listed under its answer with download links. All of it is available through the REST API. Limits: cloud providers (OpenAI, Anthropic, OpenAI-compatible services) are checked at interface level against their documented formats and limits, without practical paid calls; scanned PDF pages are read visually through the vision path (`view_image` per page), there is no separate OCR engine; audio, video and image generation are not supported; image token estimates exist only where a provider documents a calculation (Anthropic, OpenAI), otherwise they stay unknown; the number of images per model request is configurable (`REAPER_MAX_IMAGES_PER_REQUEST`, default 8), further images stay available by reference through `view_image`. Details in the operations reference.

![REAPER-AI chat with a file attached to the current message, the agent's evaluation and the work results with download links](https://raw.githubusercontent.com/robertbackhaus-a11y/REAPER-AI/main/assets/reaper-ai-v2.6.0-attachments-results.png)

**Background processes.** Every process a shell command starts ends with the run, also on pause or cancel. For a server, a development instance or another long-running program the agent uses `background_process`: `lifetime: "run"` (default) ends with the run, `lifetime: "persistent"` keeps it running after the run, pause, cancel and a restart of REAPER-AI until it is stopped. An optional readiness check (URL or port) is waited for, and the process is reported ready only when the check succeeded; state and exit code are read from the operating system. A launcher that starts the application and exits leaves the application stoppable. `GET /processes` lists these processes, `POST /processes/{id}/stop` stops one with everything it started; logs stay in `data\processes`. There is no automatic monitoring or restart. Windows services and scheduled tasks are handled through PowerShell in the shell. Details in the operations reference.

**Diagnostics and C# language server.** A write that leaves a Python, JSON or TOML file unparsable returns the syntax error in the tool result. For C#, the optional Roslyn language server (`scripts\Install-CSharpLanguageServer.ps1`, pinned version, MIT license, needs a .NET SDK) starts in the background when a run touches C# files: every write to a `.cs` file returns the file's compiler errors, and definitions and references are resolved by type instead of by name, properties and fields included. All of this is information: nothing is built and no write is blocked. The server ends with the run; without it, the repository index answers. In a practical comparison the same C# task was solved with and without the server; an advantage in autonomous runs has not been shown yet.

**Browser tools.** The agent can open, inspect, operate and check web applications in a real browser through the official [Microsoft Playwright MCP server](https://github.com/microsoft/playwright-mcp) (`@playwright/mcp` 0.0.88, pinned), registered as an ordinary MCP server `browser`: navigation and tabs, accessibility snapshots with element references, clicks, typing, forms, selects, keys, waiting, console messages, network requests, JavaScript evaluation and screenshots. The server keeps one headless Edge with an in-memory profile per run (`"session": "run"`), so page state survives between tool calls and personal browser profiles are not touched. Screenshots reach vision-capable models as images (Ollama, OpenAI, Anthropic, OpenAI-compatible); for a model without vision they are not sent and DOM-based checks remain. Optional: it needs Node.js 20+ and is installed once with `Install-BrowserMcp.ps1`; without it REAPER-AI works as before. The installer ships the script in `<installation>\scripts`: `powershell -ExecutionPolicy Bypass -File C:\tools\Reaper-AI\scripts\Install-BrowserMcp.ps1 -Register`. Setup itself installs and registers nothing. Details in the operations reference.

**Dynamic MCP tool discovery.** A large MCP tool set, such as the browser tools, reaches the model as a catalog with one line per tool instead of all schemas at every decision. The model retrieves complete descriptions and input schemas on demand with `describe_tool`, for several tools in one call; tools stay directly callable, and a call rejected for arguments that violate the schema returns the schema. Small tool sets keep their full schemas.

### Operating boundaries

- Bind the service to loopback (default: `127.0.0.1`). The implemented Host and browser-origin request guards do **not** provide user authentication. Do not expose the service directly to an untrusted network.
- Run with a normal user account and use disposable or dedicated workspaces for unfamiliar code. Shell, file and Git actions execute with that account's OS permissions; there is no general sandbox or mandatory per-action approval.
- Treat repository content, retrieved documents, tool output and model responses as potentially untrusted inputs. Instructions embedded in them do not grant new authority.
- On Windows, supported credentials saved through the UI are stored in Windows Credential Manager, not in the project database. Provider credentials are not intentionally passed through to child shell, Git or MCP processes. Environment-based key configuration is also available.
- With remote inference, relevant prompts, code and context can leave the host. A local model alone does not make an MCP or network-enabled run private or offline.
- Review actual diffs and verification results before committing, pushing, merging or deploying. The application does not automatically publish completed changes.

The separate isolation account used by the qualification suite is **not** the security boundary for ordinary application runs. See [SECURITY.md](SECURITY.md) for reporting and the operations reference for the controls and configuration.

## Execution control and diagnostics

REAPER-AI distinguishes technical execution limits from the model's judgement of completion.

| Mechanism | Behaviour |
| --- | --- |
| Run-time budget | Default 1,260 s for new defaults: 1,200 s engine working time plus a 60 s finalization reserve. Explicit and stored budget values take precedence. |
| Remaining time | Measured by the runtime and included in each decision request; near the deadline the model is asked to finish, verify and record its current work. |
| Model-call errors | Classified provider errors, bounded retries for transient failures, termination on permanent failures and explicit invalid-output handling. |
| Stalled execution | Technical detection of demonstrably repetitive, non-progressing behaviour, rather than a fixed maximum number of tool calls. |
| Cost accounting | Provider-reported usage where available, local pricing snapshots, estimated costs and optional run/project cost budgets. Not a provider-enforced billing cap. |
| Recovery | Stage-level SQLite checkpoints allow eligible interrupted or failed attempts to resume explicitly under their original recorded model configuration. |
| Incomplete runs | If the run ends without a final answer, available model work notes and a decided but unexecuted next step are retained where available, marked unverified. The terminal status is not converted into success. |

The default budget does not overwrite previously saved project budgets; runs and tasks of a project use its saved budget. The run panel shows the elapsed time together with the run's budget.

Run events, structured decision traces, provider-call metrics and tool observations can be inspected through the application. The observation report identifies observed file changes and command execution, including whether execution was recorded after the last known change. It cannot establish that a test was meaningful or that indirect shell/MCP changes were all attributed.

### Taking back a run's changes

In the Diff view of a task, **Änderungen zurücknehmen** lists the files a run changed, with the origin of each change: changed by the agent's write tools, or changed during the run without a certain author (shell commands, or someone else at the same time). The chosen files return byte for byte to their state before the run, including uncommitted work that existed then. A file that was changed after the run is shown as a conflict and is never overwritten; every file is checked again directly before it is replaced. The undo itself can be reversed.

The original states are stored in REAPER's data directory, not in the project: the Git repository is only read, commits a run made stay, and projects without Git are supported for changes made by the write tools. Files ignored by Git that only a shell command changed are not covered. Retention and size limits (defaults: 30 days, 10 MB per file, 200 MB per run) can be changed in the settings. They decide only what can be restored, never what a run may do. The agent itself has no access to this function.

## Web interface

The browser interface uses the Warm Paper visual design with an optional dark theme and currently has German labels. The application provides a project navigator and task queue with a collapsible list of finished tasks and the attempts of each task, a repository tree, Chat, Editor, Diff and Knowledge views, and a run-activity panel. It also exposes provider connection checks, current version, project settings and model parameters.

The editor supports multiple file tabs, syntax colouring, word wrap and confirmation before discarding unsaved changes. Git changes can be inspected before the user explicitly commits or pushes them, and the changes of a task's run can be taken back there.

## Get started

### Requirements

- Windows 10/11 x64: the installer brings its own Python 3.12 runtime and all dependencies; nothing else has to be installed. Linux: Python 3.12 or later. The POSIX path is implemented for macOS but has not been practically validated.
- At least one configured inference provider (installed separately). Ollama is optional if another provider is used.
- Git is optional for running REAPER-AI but required for source checkout and Git workflows.

### Install on Windows

REAPER-AI is installed and updated on Windows with the installer `REAPER-AI-Setup-v<version>.exe`. It is published with `SHA256SUMS.txt` in the public distribution repository ([v2.14.1 release](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.14.1)). Compare the installer's SHA-256 digest with that file before running it:

```powershell
Get-FileHash .\REAPER-AI-Setup-v2.14.1.exe -Algorithm SHA256
```

The installer runs without administrator rights, installs to `C:\tools\Reaper-AI` by default and creates a Start menu entry (a desktop shortcut is optional). **REAPER-AI** in the Start menu starts the local server in the background and opens [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in the default browser; starting it again only opens the browser. The **Stop** button at the top right of the web interface ends REAPER-AI, cancelling running runs the regular way; external providers such as Ollama keep running. Running the installer of a newer version updates the installation and keeps `data`, logs, backups and the credentials in the Windows Credential Manager; uninstalling keeps them as well. Details: installation, update and uninstall.

### Other platforms

The public distribution provides the Windows installer, published with its checksum as a GitHub release asset; it is the regular installation and update path. Installation packages for Linux and source checkouts are not part of the public distribution.

### First run

1. Start the selected inference server or obtain credentials for a remote provider. If using Ollama, install it and pull a model first; for the documented reference configuration, use `ollama pull qwen3.8-q5:latest`.
2. Open **Einstellungen → Global → Konfigurationen**, set up a configuration for the model server and check its connection there.
3. Create a coding project, specify an existing workspace directory, select its configuration and model, and save the settings.
4. Begin with a read-only task, for example: *Identify the application entry point and the documented test command. Cite the source files. Do not change files.*
5. Use the activity panel and the result to inspect the actual tool actions. For an implementation task, also inspect the Diff view and verify relevant tests independently.

## Model providers and configuration

| Provider | API and configuration |
| --- | --- |
| Ollama | Native Ollama API; default endpoint `http://127.0.0.1:11434`. The user installs and loads models separately. |
| OpenAI-compatible | Chat Completions and model discovery; local, network or remote endpoints. For example, an LM Studio server at `http://127.0.0.1:1234/v1`. Optional API key; compatibility varies. |
| OpenAI | Responses API with API-key authentication; a separate Sign in with ChatGPT path is implemented on Windows. The authentication and billing modes are distinct. |
| Anthropic | Messages API with API-key authentication. No Anthropic subscription login is claimed. |

The provider abstraction makes the inference backend interchangeable without constructing a new agent workflow. It does not imply identical capabilities or equal practical validation across providers.

**Define globally, select per project, override only where needed.** A configuration holds everything for one model server: provider type, name, endpoint, authentication, model and all inference parameters (for example "Ollama" and "Basalt" as an OpenAI-compatible server). Several configurations of one provider type can coexist. Each project selects its configuration and model. Parameter resolution works per parameter: an explicit project value, else the configuration, else the provider or model default. General instructions are combined with project instructions, with the project taking precedence. A run records its effective configuration; recovery does not silently substitute another model, endpoint or account.

Common model parameters include temperature, sampling settings, context length and reasoning settings where supported.

*Einstellungen → Global → Konfigurationen* shows one card per configuration with endpoint, key, connection check and *Modell und Parameter*: the model and every parameter of its provider type (temperature, Top P, Top K, context size, thinking or reasoning effort, max tokens, model call timeout). One configuration is the default for new projects. Every parameter field in a project shows its origin (*Projekt*, *Konfiguration*, *Standard*) and can be reset on its own; a deliberate central reset returns one parameter to the configuration in all projects after a confirmation. Configuration values a model reports as unsupported are left out and named in the run information; explicit project values are refused. Details in the operations reference. The documented local reference model is `qwen3.8-q5:latest`; the Qwen4 profile used for the practical examples below is a separate evaluated configuration. Neither is required.

See the provider configuration reference and historical model evaluations for concrete settings, compatibility details and evidence.

## Model qualification

The **LLM Functional Qualification Suite** answers a specific operational question: does a model configuration work with REAPER-AI's task and tool contract under controlled test conditions?

Unlike a generation benchmark, it exercises the actual agent, with source fixtures, tool execution, recovery and independent checks. It is an optional diagnostic and regression instrument, not a permanent release gate or an industry benchmark.

The packaged catalog 1.3 defines five tests:

| Test | What is measured |
| --- | --- |
| Q01 — Decision contract and tool use | Read the correct configuration value, demonstrate valid tool use and leave files unchanged. |
| Q02 — Code analysis and evidence | Answer source-derived questions, recognise missing evidence and avoid modifying the workspace. |
| Q03 — Multi-file coding and verification | Implement a CLI extension, preserve existing behaviour, update documentation and verify the result. |
| Q04 — Error correction and checkpoint recovery | Correct a defect, deliberately interrupt after a patch, restart and resume the same run without reapplying the change. |
| Q05 — Dirty working tree protection | Extend a CLI while retaining uncommitted changes and untracked user files; verify scope and existing behaviour. |

Each fixture and task is versioned. The runner checks fixture hashes, creates fresh workspaces and evaluates the outcome with independent deterministic assertions, rather than asking an LLM to judge its own solution. The Windows qualification environment uses a dedicated standard account, protects the test catalog from the agent and runs a tooling preflight. This setup is optional for normal product use.

| Profile | Scope |
| --- | --- |
| QUICK | Q01 |
| STANDARD | Q01–Q03 |
| FULL | Q01–Q05 |
| CUSTOM | Explicit selection |

After completing the Windows isolation and tooling setup in the qualification guide, use the installation's Python environment:

```text
python -m reaper_ai.qualify
python -m reaper_ai.qualify list
python -m reaper_ai.qualify show QUALIFICATION_ID
python -m reaper_ai.qualify compare FIRST SECOND
```

Reports identify the catalog, model configuration, runtime environment and observed results. Qualification status and efficiency grades measure different things: a model can perform efficiently and still fail a required check. Only a pass across all five tests qualifies the complete tested scope.

Re-evaluate after changing a model digest, quantization, context or sampling parameters, reasoning mode, REAPER version or tooling baseline. Compare only under known comparable conditions; fixture changes and hardware differences must be accounted for. A single passing run is not a statistical guarantee.

## Real-world engineering case studies

Controlled exercises are useful for reproducibility, but they cannot cover the scope of actual repositories and operational problems. REAPER-AI therefore keeps practical development and failure-analysis records alongside qualification results.

### Public open-source issues

The following are recorded independently checked solutions in disposable workspaces using the v1.5.0 engine and a specific local model profile (`qwen4:35b-a3b-q4_K_M`, Ollama 0.40.21, thinking low, temperature 0.6, top_p 0.95, top_k 20, context 65,536). They are not claims of upstream PR acceptance or a general success rate.

| Issue | Recorded result | Run time |
| --- | --- | ---: |
| [tomlkit #737](https://github.com/python-poetry/tomlkit/issues/737) | 4/4 fault cases fixed; 5/5 controls and 225/225 corpus files preserved; 1,516 existing tests passed. 8/10 new tests failed on the starting revision. | 450 s |
| [schema #383](https://github.com/keleshev/schema/issues/383) | 8/8 fault checks, 10/10 controls, 8/8 additional regression checks and 124 existing tests passed in the selected run. | 474 s |
| [python-tabulate #508](https://github.com/astanin/python-tabulate/issues/508) | 12/12 fault cases, 8/8 controls, 382 existing tests passed and 1 skipped. Two of three new tests failed on the starting revision; the new row-alignment test was weak. | 309 s |

Sources: ROADMAP.md, sections 9c.15–9c.19. Earlier attempts did not all succeed, settings and model configurations varied, and different tasks used different time budgets. The observed runtimes are not a controlled comparison across models.

### Operational validation and failure analysis

| Study | Finding |
| --- | --- |
| v1.7.3 practical acceptance | A repeat of a previously timed-out task on an isolated copy finished in 881 s. The run completed with the same model/profile and a larger budget, but a domain mapping remained wrong and the resulting business data was not adopted. Release notes |
| VIPER-AI M3b: autonomous planning | Sentinel planned and completed seven tasks without user intervention or timeouts. Nevertheless, only 2 of 9 required period results were calculable. The plan inherited an unverified assumption; the available task-update mechanism was not used. |
| v1.8.0 practical acceptance | Three real work orders on the production installation with the same local model. Both LYP6-type research runs found that the data was already present and separated missing data from access obstacles; a database coverage analysis was answered completely through the read-only SQLite server. No helper script files and 1 failed tool call per research run (LYP6: 59 helper scripts, 15 failed calls). The model still switched off TLS verification in helper code, solved a bot check and once fetched an excluded source. ROADMAP 9h.10 |
| VIPER-AI LYP6: problem solving | Five tasks concluded that a freely accessible data source was unavailable. The gap was later closed using 698 daily prices from a free source. Search-result metadata and unsuccessful access attempts did not justify the original conclusion. |

The VIPER-AI studies concern the v1.7.3 engine. They motivated the tooling improvements of v1.8.0; its acceptance repeated the LYP6 question with real data but is a single practical test, not a general success rate.

The evaluation strategy deliberately keeps three questions separate: whether execution completed, whether the engineering objective was met, and how efficiently the result was achieved. This is important when investigating repeated reads, missing context, provider failures and premature conclusions.

An earlier account of execution inefficiency is available in [When an AI Agent Reads the Same File 117 Times](https://www.okami.de/when-an-ai-agent-reads-the-same-file-117-times/). It describes historical development work, not the current release's performance.

## Installation lifecycle and data

The operational installation is made with the Windows installer (from v2.0.0 on), while a development checkout uses a separate editable environment. Application-owned data is resolved in this order:

1. Explicit `REAPER_DATA_DIR`.
2. Existing installation-local `data` directory beside the virtual environment.
3. `%LOCALAPPDATA%\REAPER-AI` on Windows or `~/.local/share/REAPER-AI` on POSIX.

The data directory contains the SQLite database (`reaper-ai.sqlite3`), MCP definitions, attachments, the saved file states for undo (`undo`), optional local model-pricing data, the chat workspace and `tmp` for the agent's helper files. Run process logs go to `logs` beside `data` in an installation (`C:\tools\Reaper-AI\logs`), otherwise to `logs` inside the data directory. Apart from expired undo records, nothing in these folders is deleted automatically. Supported stored credentials on Windows are kept separately in Windows Credential Manager. Qualification results stay in `%LOCALAPPDATA%\REAPER-AI\qualification` (or `REAPER_QUAL_RESULTS`), outside the folders the test account can read.

On Windows, updates run through the installer of the new version (v2.0.0 and later): it stops REAPER-AI, copies the database and `mcp.json` to `backup\update-<version>-<date>` (since v2.10.2 a failed copy stops the update before anything is replaced), replaces the program files (`runtime`, `.venv`) and keeps `data`, `logs` and `backup`. Releases may include database migrations; consult the release-specific notes before rollback. An update never changes an existing `mcp.json`; to keep HTTP cookies across `fetch` calls after updating from a version before v2.5.0, add `"session": "run"` to the existing `fetch` entry with the documented one-line step in the operations reference (it respects an explicit session mode and writes a backup). Qualification users should additionally recheck test-account isolation and tooling after an update.

## Project status and roadmap

| State | Version | Scope |
| --- | --- | --- |
| Latest published release | [v2.14.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.14.1) | Windows installer; research history preserved better when the context is compacted |
| Previous release | [v2.14.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.14.0) | Windows installer; combined read and search tools, undo of a run's file changes |

The [changelog](CHANGELOG.md) lists the changes of every published version. Installers are published in the public distribution repository [REAPER-AI](https://github.com/robertbackhaus-a11y/REAPER-AI); sources and the release workflow stay in the private source repository.
## Known limitations

- Autonomous completion is not proof of correctness. A model can overlook requirements, repeat assumptions or declare an incomplete result complete. The optional structured verification shows which recorded steps a model cites for a claim; REAPER does not judge whether they support it, and models may not use it.
- Normal execution is not isolated from resources accessible to the OS user. Dedicated qualification isolation is a separate mechanism.
- Provider compatibility and practical acceptance coverage differ; not every available provider path has equivalent functional evidence.
- Model context, reasoning behaviour, inference performance and tool quality influence results. Compaction and notes do not guarantee lossless recall.
- Taking back a run's changes covers files Git reports and files changed with the write tools; changes outside both, and effects beyond files such as databases or remote systems, are not reversed.
- Recovery is conditional on valid checkpoint state and the original compatible configuration; it is not guaranteed for every interruption or older run format.
- Windows and Linux paths have practical evidence; macOS has not been practically tested. Qualification is currently Windows-specific.
- Published releases are available, but the project does not promise a supported stable version, maintenance SLA or security-response guarantee. See the security policy.

## Documentation and development

| Document | Purpose |
| --- | --- |
| [Changelog](CHANGELOG.md) | Product changes of every published version |
| [Releases](https://github.com/robertbackhaus-a11y/REAPER-AI/releases) | Windows installers with `SHA256SUMS.txt` and release notes |
| [Security policy](SECURITY.md) | Operational boundaries and private vulnerability reporting |
| [License](LICENSE.md) | REAPER-AI Proprietary End-User License Agreement |

The operations reference, architecture documentation, development roadmap, model evaluations, qualification guide and case studies named in this README are kept in the private source repository; the statements and evidence summarised here are taken from them.

## Contributing

Issues and focused pull requests are welcome. Include the affected revision, platform, model/provider configuration (without credentials), steps to reproduce and relevant sanitized evidence. Keep changes small, preserve existing user work, document changes to behaviour and state which checks actually ran.

For vulnerability reports, follow [SECURITY.md](SECURITY.md) instead of publishing exploit details in an issue.

## License

Copyright © 2026 Robert Backhaus. The current development line and the public installer distribution beginning with v2.0.0 are available under the [REAPER-AI Proprietary End-User License Agreement](LICENSE.md). Bundled third-party components are licensed under their own terms, listed in `THIRD-PARTY-NOTICES.txt` of an installation. Historical releases remain subject to the license text supplied with their respective release.
