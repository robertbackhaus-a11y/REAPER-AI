# REAPER-AI

**Local autonomous software engineering agent**

Provider-independent model inference, repository-aware execution, recoverable runs and evidence-based reporting.

REAPER-AI is a single-user application for carrying out software engineering tasks in an existing workspace. Given a development objective, it can inspect a codebase, identify relevant source, edit files, run commands and tests, respond to failures and report its findings. Its agent, Sentinel, uses a language model to make engineering decisions while a local Python application supplies the execution environment, tools, context, persistence and technical safeguards.

The project is designed for developers and engineers who want an autonomous agent without a mandatory hosted orchestration service or a dependency on a single model vendor. Local inference is supported through Ollama and OpenAI-compatible servers; OpenAI and Anthropic are available as additional providers.

**Latest published release:** [v2.13.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.13.0) (Windows installer) · **Python:** 3.12+ · **License:** [Proprietary](LICENSE.md)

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

The following capabilities are available in the published v2.13.0 product. Where a capability has narrower practical validation, this is noted below.

| Area | Capability |
| --- | --- |
| Autonomous execution | Iterative source investigation, implementation, shell execution, verification, correction and final reporting |
| Repository intelligence | Indexed files, definitions, imports, references, related tests and task-relevant project context |
| Editing | Hash-guarded file writes, exact text patches with location hints on failure, symbol-level reads and replacements, LF/CRLF and UTF-8 byte order mark preserved, browser editor |
| Project workflow | Coding and general chat projects, searchable vertical conversations, project knowledge, compact planning-order task groups, on-demand task creation, master-detail task view, sequential tasks and Sentinel-assisted planning |
| Run management | Live events, cancellation, time budgets, optional cost budgets, checkpoint recovery and attempt history |
| Observability | Decision traces, tool observations, file-change evidence, verification timing, optional evidence-referenced verification (the model's claims next to the recorded exit codes, failing tests and file state of the steps it cites, carried into the next task's handover), provider usage accounting, sent and not sent images per run, work results with download |
| Model providers | Ollama, OpenAI-compatible Chat Completions, OpenAI Responses and Anthropic Messages; attachments of any file type (paste, drag and drop, file picker), images for vision-capable models with provider-aware preparation, PDF text by page and PDF pages as images, work results with download |
| Integrations | Model Context Protocol (MCP) tool discovery and invocation through configured stdio or Streamable HTTP servers; bundled optional servers for web search (Brave Search API), HTTP web fetch and API requests, and read-only SQLite queries; optional browser automation through Microsoft Playwright MCP; large tool sets are offered as a compact catalog with full schemas on demand |
| Code review | Working-tree diffs, task-attributed changes, explicit Git commit and push actions; structured Git read tools for the agent (`git_status`, `git_diff` comparisons, `git_log`) |
| Evaluation | Versioned local-model qualification catalog, isolated fixtures, deterministic checks and configuration fingerprints |

## Architecture

REAPER-AI is a Python application built around an embedded LangGraph state graph. The browser communicates with a local FastAPI service, which manages projects, conversations, configuration and supervised execution processes. Run history, project state and stage checkpoints are persisted through the SQLite store.

```mermaid
flowchart TB
    U["Developer"] --> UI["Browser UI<br/>HTML / CSS / JavaScript"]
    UI <-->|HTTP and SSE| API["Local FastAPI service<br/>api.py"]
    API --> SUP["Process supervisor<br/>supervisor.py"]
    SUP --> ENG["Sentinel execution engine<br/>engine.py / embedded LangGraph"]
    ENG <-->|Decisions and responses| PROV["Model provider adapters<br/>providers.py"]
    PROV --> LLM["Ollama / OpenAI-compatible<br/>OpenAI / Anthropic"]
    ENG <-->|Actions and observations| DISP["Tool dispatcher<br/>agent.py"]
    DISP --> FILES["Files, shell and Git<br/>tools.py / system_tools.py"]
    DISP --> IDX["Repository intelligence<br/>repository_index.py"]
    DISP --> MCP["Optional MCP client<br/>mcp_client.py"]
    FILES --> WS["Local project workspace"]
    IDX --> WS
    MCP --> EXT["Configured MCP servers"]
    API <--> DB[("Local SQLite store<br/>persistence.py")]
    ENG <-->|Stage checkpoints and evidence| DB
    IDX <--> DB
```

*Logical component view of the v1.8.0 implementation. Components are Python modules or local application responsibilities, not independent microservices.*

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
| Language servers | Optional language servers per run (C# with Roslyn): compiler errors of a changed file, type-resolved `index_references` and `index_symbols` |

The dependency stack consists primarily of LangGraph, FastAPI, Uvicorn, httpx, the MCP SDK, PyJWT and tree-sitter with packaged language grammars. SQLite is accessed through Python's standard library. The browser application does not require a separate frontend build system.

### Responsibility boundary: model versus engine

Earlier versions experimented with engine-managed requirement records and semantic completion gates. These were deliberately removed in v1.4.0, which shipped as part of v1.5.0. The current design does not ask an engine-side rule set to determine whether a business or engineering objective is correct. Instead, it retains technical safeguards and exposes observations alongside the model's decision.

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

During long runs the engine shortens older observations to remain within the context budget. Model-owned current-task information, plan items and retained decision notes remain available separately. Since v1.7.3 the model is explicitly asked to preserve confirmed identifiers, paths, schemas and results in these notes, and label unconfirmed conclusions as assumptions. The latest 20 retained decision notes are kept; the engine does not establish their semantic truth.

### Projects and sequential tasks

A coding project connects an absolute workspace path to its provider, model configuration, index, conversations, project knowledge and task list. Git is useful but not mandatory. A general chat project does not have a repository workspace; it can still use selected MCP servers.

For larger objectives, **Mit Sentinel planen** creates a proposed ordered list of tasks. The user can review or modify the list before starting execution. Tasks run sequentially, with their attempts and results preserved. Later tasks can receive earlier findings and Sentinel may propose updates to still-open, unstarted tasks through its final structured result.

Task decomposition improves the manageability of long objectives, but does not itself guarantee that the overall goal is achieved. The M3b case study below illustrates that distinction.

## Tool execution and security

The built-in dispatcher exposes structured operations for source access and execution:

| Category | Examples |
| --- | --- |
| Explore | `list_files`, `search_text`, `read_file`, `read_file_range` |
| Navigate | `index_symbols`, `index_references`, `index_importers`, `read_symbol` |
| Change | `write_file`, `apply_patch`, `replace_symbol` |
| Verify | `shell`, `background_process`, `find_python`, `git_status`, `git_diff`, `git_log` |
| Integrate | Discovered, project-enabled tools with names such as `mcp:search:web_search` |

Guarded edits use SHA-256 file-state checks. A targeted patch requires the expected source fragment to match uniquely. These mechanisms reduce accidental overwrites and stale edits through the built-in tools; arbitrary shell commands and MCP integrations do not inherit all file-tool guarantees.

MCP server definitions are stored in `mcp.json` and managed globally; projects select which enabled servers to use. Optional servers ship with the package and are active only when entered in `mcp.json`: `python -m reaper_ai.search_mcp` searches the web through the Brave Search API (key saved in the settings like a provider key, failures reported as MCP errors) and returns titles, URLs and snippets; `python -m reaper_ai.fetch_mcp` fetches one HTTP(S) URL and returns readable text with headings, links and tables (no JavaScript), and since v2.5.0 also sends API requests with any method, headers, query parameters and JSON, form, text or multipart bodies, keeps cookies for the run when its entry has `"session": "run"`, streams downloads into files (`save_to`) and runs several requests in one call (`fetch_batch`); `python -m reaper_ai.sqlite_mcp` reads the schema of one SQLite database and runs read-only queries. All three report a call that did not deliver its result (network or HTTP error, SQL error, invalid argument) as an MCP tool error, so the run records it as a failed call with the reason. Other MCP clients in the same environment can use these servers as well. The former SearXNG bridge was removed in v1.9.0.

**Git read tools (since v2.5.0).** `git_status` reports branch, HEAD, upstream with ahead/behind, remotes and staged, unstaged and untracked files; `git_diff` compares the working tree, the index, a commit, a branch or tag, or two refs; `git_log` lists recent commits with author, tags and refs, optionally for a path. They only read. Commits, pushes, tags and other Git write operations run through the shell, and only when the task asks for them, with the configured Git identity. Details in the operations reference.

**Attachments, PDF and work results (since v2.6.0).** Files of any type can be attached to chat messages, tasks and planning orders; images reach vision-capable models as images (a copy is scaled or converted only where a provider documents limits, and a rejected image no longer ends the run), every other file is given to the agent by path and read with its tools. Attachments of earlier messages stay available in later runs of the conversation. PDFs are read page by page as text, and single pages can be viewed as images (scans, diagrams). Files the agent names as results are listed under its answer with download links. All of it is available through the REST API. Limits: cloud providers (OpenAI, Anthropic, OpenAI-compatible services) are checked at interface level against their documented formats and limits, without practical paid calls; scanned PDF pages are read visually through the vision path (`view_image` per page), there is no separate OCR engine; audio, video and image generation are not part of this release (MM-10 to MM-13 deferred); image token estimates exist only where a provider documents a calculation (Anthropic, OpenAI), otherwise they stay unknown; the number of images per model request is configurable (`REAPER_MAX_IMAGES_PER_REQUEST`, default 8), further images stay available by reference through `view_image`. Details in the operations reference.

![REAPER-AI chat with a file attached to the current message, the agent's evaluation and the work results with download links](https://raw.githubusercontent.com/robertbackhaus-a11y/REAPER-AI/main/assets/reaper-ai-v2.6.0-attachments-results.png)

**Background processes (since v2.7.0).** Every process a shell command starts ends with the run, also on pause or cancel. For a server, a development instance or another long-running program the agent uses `background_process`: `lifetime: "run"` (default) ends with the run, `lifetime: "persistent"` keeps it running after the run, pause, cancel and a restart of REAPER-AI until it is stopped. An optional readiness check (URL or port) is waited for, and the process is reported ready only when the check succeeded; state and exit code are read from the operating system. A launcher that starts the application and exits leaves the application stoppable. `GET /processes` lists these processes, `POST /processes/{id}/stop` stops one with everything it started; logs stay in `data\processes`. There is no automatic monitoring or restart. Windows services and scheduled tasks are handled through PowerShell in the shell. Details in the operations reference.

**C# compiler diagnostics (since v2.13.0).** With the optional Roslyn language server installed (`scripts\Install-CSharpLanguageServer.ps1`, pinned version, MIT license, needs a .NET SDK), a run that touches C# files starts the server in the background, and every write to a `.cs` file returns the file's compiler errors in the tool result, as information: nothing is built and no write is blocked. While it runs, `index_references` and `index_symbols` answer type-resolved (uses of the exact definition, properties and fields included). The server ends with the run. Without it, REAPER-AI works as before.

**Browser tools (since v2.3.0).** The agent can open, inspect, operate and check web applications in a real browser through the official [Microsoft Playwright MCP server](https://github.com/microsoft/playwright-mcp) (`@playwright/mcp` 0.0.88, pinned), registered as an ordinary MCP server `browser`: navigation and tabs, accessibility snapshots with element references, clicks, typing, forms, selects, keys, waiting, console messages, network requests, JavaScript evaluation and screenshots. The server keeps one headless Edge with an in-memory profile per run (`"session": "run"`), so page state survives between tool calls and personal browser profiles are not touched. Screenshots reach vision-capable models as images (Ollama, OpenAI, Anthropic, OpenAI-compatible); for a model without vision they are not sent and DOM-based checks remain. Optional: it needs Node.js 20+ and is installed once with `Install-BrowserMcp.ps1`; without it REAPER-AI works as before. Since v2.4.0 the installer ships the script in `<installation>\scripts`, so an installed version sets it up without a source checkout: `powershell -ExecutionPolicy Bypass -File C:\tools\Reaper-AI\scripts\Install-BrowserMcp.ps1 -Register`. Setup itself installs and registers nothing. Details in the operations reference.

**Dynamic MCP tool discovery (since v2.3.0).** A large MCP tool set, such as the 42 browser tools, reaches the model as a catalog with one line per tool (about 5 KB instead of about 33 KB of schemas at every decision). The model retrieves complete descriptions and input schemas on demand with `describe_tool`, for several tools in one call; tools stay directly callable, and a call rejected for arguments that violate the schema returns the schema. Small tool sets keep their full schemas.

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

| Mechanism | Released behaviour (v1.8.0) |
| --- | --- |
| Run-time budget | Default 1,260 s for new defaults: 1,200 s engine working time plus a 60 s finalization reserve. Explicit and stored budget values take precedence. |
| Remaining time | Measured by the runtime and included in each decision request; near the deadline the model is asked to finish, verify and record its current work. |
| Model-call errors | Classified provider errors, bounded retries for transient failures, termination on permanent failures and explicit invalid-output handling. |
| Stalled execution | Technical detection of demonstrably repetitive, non-progressing behaviour, rather than a fixed maximum number of tool calls. |
| Cost accounting | Provider-reported usage where available, local pricing snapshots, estimated costs and optional run/project cost budgets. Not a provider-enforced billing cap. |
| Recovery | Stage-level SQLite checkpoints allow eligible interrupted or failed attempts to resume explicitly under their original recorded model configuration. |
| Incomplete runs | If the run ends without a final answer, available model work notes and a decided but unexecuted next step are retained where available, marked unverified. The terminal status is not converted into success. |

The default budget does not overwrite previously saved project budgets. Since v1.8.0, project runs and tasks started in the browser use the saved project budget; up to v1.7.3 the browser could send the budget field of another settings tab or unsaved input instead. The run panel shows the elapsed time together with the run's budget.

Run events, structured decision traces, provider-call metrics and tool observations can be inspected through the application. The observation report identifies observed file changes and command execution, including whether execution was recorded after the last known change. It cannot establish that a test was meaningful or that indirect shell/MCP changes were all attributed.

## Web interface

The browser interface uses the Warm Paper visual design with an optional dark theme and currently has German labels. The application provides a project navigator and task queue with a collapsible list of finished tasks and the attempts of each task, a repository tree, Chat, Editor, Diff and Knowledge views, and a run-activity panel. It also exposes provider connection checks, current version, project settings and model parameters.

The editor supports multiple file tabs, syntax colouring, word wrap and confirmation before discarding unsaved changes. Git changes can be inspected before the user explicitly commits or pushes them.

## Get started

### Requirements

- Windows 10/11 x64: the installer brings its own Python 3.12 runtime and all dependencies; nothing else has to be installed. Linux: Python 3.12 or later. The POSIX path is implemented for macOS but has not been practically validated.
- At least one configured inference provider (installed separately). Ollama is optional if another provider is used.
- Git is optional for running REAPER-AI but required for source checkout and Git workflows.

### Install on Windows

From v2.0.0 on, REAPER-AI is installed and updated on Windows with the installer `REAPER-AI-Setup-v<version>.exe`. It is published with `SHA256SUMS.txt` in the public distribution repository ([v2.13.0 release](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.13.0)). Compare the installer's SHA-256 digest with that file before running it:

```powershell
Get-FileHash .\REAPER-AI-Setup-v2.13.0.exe -Algorithm SHA256
```

The installer runs without administrator rights, installs to `C:\tools\Reaper-AI` by default and creates a Start menu entry (a desktop shortcut is optional). **REAPER-AI** in the Start menu starts the local server in the background and opens [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in the default browser; starting it again only opens the browser. The **Stop** button at the top right of the web interface ends REAPER-AI, cancelling running runs the regular way; external providers such as Ollama keep running. Running the installer of a newer version updates the installation and keeps `data`, logs, backups and the credentials in the Windows Credential Manager; uninstalling keeps them as well. Details: installation, update and uninstall. Versions up to v1.9.0 used the wheel procedure described in their tagged README.

### Other platforms

The public distribution provides the Windows installer, published with its checksum as a GitHub release asset; it is the regular installation and update path. Installation packages for Linux and source checkouts are not part of the public distribution.

### First run

1. Start the selected inference server or obtain credentials for a remote provider. If using Ollama, install it and pull a model first; for the documented reference configuration, use `ollama pull qwen3.8-q5:latest`.
2. Open **Einstellungen → Global → Verbindungen**, configure a connection and use **Verbindung prüfen** to check it.
3. Create a coding project, specify an existing workspace directory, select its connection and model, and save the settings.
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

**Define globally, select per project, override only where needed.** Since v2.10.5 a configuration holds everything for one model server: provider type, name, endpoint, authentication, model and all inference parameters (for example "Ollama" and "Basalt" as an OpenAI-compatible server). Several configurations of one provider type can coexist. Each project selects its configuration and model. Parameter resolution works per parameter: an explicit project value, else the configuration, else the provider or model default. General instructions are combined with project instructions, with the project taking precedence. A run records its effective configuration; recovery does not silently substitute another model, endpoint or account.

Common model parameters include temperature, sampling settings, context length and reasoning settings where supported.

**Configurations (since v2.10.5).** *Einstellungen → Global → Konfigurationen* shows one card per configuration with endpoint, key, connection check and *Modell und Parameter*: the model and every parameter of its provider type (temperature, Top P, Top K, context size, thinking or reasoning effort, max tokens, model call timeout). One configuration is the default for new projects. Every parameter field in a project shows its origin (*Projekt*, *Konfiguration*, *Standard*) and can be reset on its own; a deliberate central reset returns one parameter to the configuration in all projects after a confirmation. Configuration values a model reports as unsupported are left out and named in the run information; explicit project values are refused. The update migrates connection profiles and the former REAPER-wide inference defaults (v2.8.0–v2.10.4) into the configurations once, so every project keeps its effective values. Details in the operations reference. The documented local reference model is `qwen3.8-q5:latest`; the Qwen4 profile used for the practical examples below is a separate evaluated configuration. Neither is required.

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

The data directory contains the SQLite database (`reaper-ai.sqlite3`), MCP definitions, optional local model-pricing data, the chat workspace and `tmp` for the agent's helper files. Run process logs go to `logs` beside `data` in an installation (`C:\tools\Reaper-AI\logs`), otherwise to `logs` inside the data directory; before v1.9.0 they were written to `%TEMP%`. Nothing in these folders is deleted automatically. Supported stored credentials on Windows are kept separately in Windows Credential Manager. Qualification results stay in `%LOCALAPPDATA%\REAPER-AI\qualification` (or `REAPER_QUAL_RESULTS`), outside the folders the test account can read.

On Windows, updates run through the installer of the new version (v2.0.0 and later): it stops REAPER-AI, copies the database and `mcp.json` to `backup\update-<version>-<date>` (since v2.10.2 a failed copy stops the update before anything is replaced), replaces the program files (`runtime`, `.venv`) and keeps `data`, `logs` and `backup`. Releases may include database migrations; consult the release-specific notes before rollback. An update never changes an existing `mcp.json`; to keep HTTP cookies across `fetch` calls after updating from a version before v2.5.0, add `"session": "run"` to the existing `fetch` entry with the documented one-line step in the operations reference (it respects an explicit session mode and writes a backup). Qualification users should additionally recheck test-account isolation and tooling after an update.

## Project status and roadmap

Status verified for the v2.13.0 release.

| Revision | Status | Scope |
| --- | --- | --- |
| [v2.13.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.13.0) | Latest published release (Windows installer only) | Semantic Code Intelligence: with the optional Roslyn C# language server, a write to a C# file shows its compiler errors and `index_references`/`index_symbols` answer type-resolved; the repository index knows C# namespaces and type uses; without the server nothing changes; no data change |
| [v2.12.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.12.1) | Previous release (Windows installer only) | Maintenance: the task list answers in about 5 ms instead of 90 ms, conversations and checkpoints no longer store the tool history twice, finished runs leave memory, file searches ask Git once per repository and folder level, long shell output is read in blocks; four derived columns and one index are added to the database, nothing is deleted |
| [v2.12.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.12.0) | Previous release (Windows installer only) | Reliable Changes: a write that leaves a Python, JSON or TOML file unparsable shows the syntax error in the tool result; write tools accept arguments written beside `args`, replace a wrongly copied file hash with the observed one, report a missing patch text as such and accept a patch of an unread file when its expected text is unique; browser tool lines show allowed values, types and list fields; no data change |
| [v2.11.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.11.1) | Previous release (Windows installer only) | Loaded Assignment Parts: an answer from a source the task names (a URL fetched with GET or a local file named in the task and not changed by the run) stays whole through context compaction, within a quarter of the history budget; another query or page is never mistaken for a repetition, the prompt cache stays valid between compactions, and answers left out are listed in the run's events; no data change |
| [v2.11.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.11.0) | Previous release (Windows installer only) | Context Management: requests stay stable between decisions so a server's prompt cache can reuse them (with Qwen4 on Basalt about 94 % of the input from the cache instead of 8 %), the context budget follows the input tokens the provider reports, and compaction keeps the order, the work state and whole list items and marks every cut with its source; no data change |
| [v2.10.9](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.9) | Previous release (Windows installer only) | Correctness, Lifecycle & Index Efficiency: complete handover between the tasks of a planning order, task changes that keep the original requirements, a comparison with the overall goal in the last task, more reliable run start and task list, a faster repository index, HTML and SVG files as downloads; one small additive data change, applied at the first start |
| [v2.10.8](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.8) | Previous release (Windows installer only) | Shows availability of OpenAI-compatible servers in use. Includes context overflow recovery and improvements to task completion and inference reporting. |
| [v2.10.5](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.5) | Previous release (Windows installer only) | Configurations: one named configuration per model server (for example Ollama and Basalt) with endpoint, key, model and all inference parameters; one is the default for new projects; projects select a configuration and override single values; replaces connection model profiles and REAPER-wide inference defaults; a one-time migration keeps the effective values of every project |
| [v2.10.4](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.4) | Previous release (Windows installer only) | Reasoning effort and Top K for OpenAI-compatible servers (for example Basalt, LM Studio, llama.cpp, vLLM): both optional per project and model profile, the reasoning effort also as REAPER default; sent only when set, so the server's own setting applies otherwise; `off` and `0` are values; existing projects unchanged, no migration |
| [v2.10.3](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.3) | Previous release (Windows installer only) | Planning order revision and management: a message in a planning order's chat can correct the order's title and text and change, add, remove or reorder tasks that never started, with a status line of what REAPER actually saved; planning orders can be renamed, edited (with an optional sync run that aligns the open tasks with the new text) and deleted with their tasks; repository deviations reported by the model are shown; a completed planning run whose tasks were not created because the API stopped is applied at the next start; two added database columns, agent autonomy unchanged |
| [v2.10.2](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.2) | Previous release (Windows installer only) | Lifecycle and reliability fixes from the QA02 code-quality audits: a completed task is not run again after an API stop (completion and proposed task changes saved together), long tasks start and resume on Windows (the engine reads the stored task by run ID), runs that failed after the provider retries can be resumed, run events of runs cut off by an API stop are imported at the next start, a failed first checkpoint ends the run as failed, task handover stays within its planning order, and the installer stops before replacing program files when its data backup fails; no migration, agent autonomy unchanged |
| [v2.10.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.1) | Previous release (Windows installer only) | Prompt cache efficiency: Ollama requests carry `num_batch: 2048` (override per project or model profile, `512` restores the previous behaviour), so hybrid recurrent models such as Qwen4 reuse their prompt cache instead of re-evaluating most of the history; in a DEV comparison with Qwen4 about 79 % fewer newly evaluated prompt tokens and about 81 % shorter median prompt evaluation, about 1 GB more VRAM; the total run-time effect (estimated 10–14 %) is not yet confirmed in production and no statement is made for other models |
| [v2.10.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.10.0) | Previous release (Windows installer only) | Maintainability and efficiency: each run event stored once and checkpoints without a second copy of the agent state (41.5 % less serialized event and checkpoint payload in a deterministic comparison run, not a database-size or run-time claim), one definition of the Python defaults for Ollama, the Windows transport of large open-task lists covered by a regression test; historical data and checkpoint compatibility preserved, nothing the model sees changed |
| [v2.9.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.9.0) | Previous release (Windows installer only) | Autonomous quality: optional evidence-referenced verification (claims with the model's status and the recorded exit codes, failing tests and file state of the cited steps, judgement and evidence kept apart), open claims carried into the next task's handover with the current state of cited files, checks in the run summary, independently resizable right panel, a working principle for project-specific Python environments; additive and backward compatible, no additional model call, agent autonomy unchanged; actual use by models is assessed in regular operation |
| [v2.8.2](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.8.2) | Previous release (Windows installer only) | Targeted autonomy corrections: REAPER-wide context size again a fallback for cloud models, no run end and no task shortening when the model's window is unknown, read-only or idempotent MCP tools and `background_process status` repeated after an interruption (named in the result), external deliverables marked unverified, the model's confirmed verdict kept with the contradiction recorded |
| [v2.8.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.8.1) | Previous release (Windows installer only) | Correctness and reliability: no `completed` without the model's verdict, run status from error types, structured context budget with a clear message for too small context windows, no blind repeat of an interrupted action on resume, project run budget for planned tasks, search errors reported, MCP calls bounded by the remaining run time, task attempts assigned by task, inherited inference defaults fitted to model limits and provider combinations (REAPER context size only for Ollama and OpenAI-compatible servers), validated settings and transactional central reset, fewer database operations per run start |
| [v2.8.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.8.0) | Previous release (Windows installer only) | Global inference defaults: REAPER-wide defaults for temperature, Top P, Top K, context size, max output tokens and thinking/reasoning per provider type, resolved per parameter (project → model profile → REAPER default → provider default), origin display, per-parameter reset in projects and model profiles, deliberate central reset of one parameter; model profile temperature/Top P of OpenAI and OpenAI-compatible connections now reach the provider (dropped since v1.7.0) |
| [v2.7.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.7.0) | Previous release (Windows installer only) | Process lifetime: background processes with an explicit lifetime (`background_process`: start, status, stop; `run` ends with the run, `persistent` keeps a server or development instance running after the run and a REAPER-AI restart until it is stopped), readiness check, REST API `GET /processes` and `POST /processes/{id}/stop`, shell commands that start background processes with redirected output no longer run into the timeout; services and scheduled tasks stay with the shell |
| [v2.6.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.6.0) | Previous release (Windows installer only) | Multimodal and artifact integration: attachments of any file type in chat, tasks and planning orders, provider-aware image preparation and robust handling of rejected images, earlier attachments reusable in later runs of a conversation, PDF text by page and pages as images, work results with download, complete REST API for attachments, run images, work results and capabilities, image token estimates where documented; no OCR engine, no audio, video or image generation |
| [v2.5.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.5.0) | Previous release (Windows installer only) | HTTP/API and Git tooling: API requests in the fetch MCP server (any method, headers, query parameters, JSON/form/text/file/multipart bodies, structured results, `error_as_result`, cookies per run, streamed downloads with `save_to`, `fetch_batch`), structured Git read tools (`git_status`, `git_diff` comparisons, `git_log`), Git commission rule in the system prompt; practical agent use of the HTTP tools not yet demonstrated |
| [v2.4.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.4.0) | Previous release (Windows installer only) | Shell, file tools and browser setup: UTF-8 shell output and input, commands beyond the command-line limit, `shell` working directory, kept UTF-8 byte order mark, readable encoding errors and patch location hints, browser MCP setup script in the installer (Windows PowerShell 5.1 compatible), smaller installer without build-runner Python files |
| [v2.3.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.3.0) | Previous release (Windows installer only) | Browser tooling and dynamic tool discovery: browser automation through Microsoft Playwright MCP, MCP connections kept per run, MCP images for vision-capable models, compact MCP tool catalog with `describe_tool` |
| [v2.2.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.2.0) | Previous release (Windows installer only) | Task management, usability and image inputs: compact planning-order overview and detail navigation, readable titles, Markdown task text, attempt history, targeted start/pause/cancel/rerun per planning order and task, image attachments for vision-capable models |
| [v2.1.2](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.1.2) | Previous release (Windows installer only) | Execution efficiency: long-line search matches, numbered reads, failing tests first in diagnostics; shell commands no longer inherit the run's own engine variables |
| [v2.1.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.1.1) | Previous release (Windows installer only) | Planning-order assignment fix: generated tasks retain the planning order that started their run | Windows installer (Inno Setup) with its own Python 3.12 runtime and a native (Cython) package, Start menu start with one server per installation, Stop button in the web interface |
| [v2.1.0](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.1.0) | Previous release (Windows installer only) | Accepted task-workspace correction: compact planning groups, on-demand creation, exclusive master-detail task view and readable vertical chat navigation | Windows installer (Inno Setup) with its own Python 3.12 runtime and a native (Cython) package, Start menu start with one server per installation, Stop button in the web interface |
| [v2.0.1](https://github.com/robertbackhaus-a11y/REAPER-AI/releases/tag/v2.0.1) | Previous release | Bugfix release: unjustified input limits removed; full content persisted |
| v1.9.0 | Previous release | Operational Hygiene & Lifecycle Management: run logs below the installation instead of `%TEMP%`, one installation and update procedure, the final answer stored whole, marked task-handover cuts, MCP tool errors for the fetch and SQLite servers, SearXNG bridge removed |
| v1.8.1 | Earlier release | Own Web Search (Brave): web search through the Brave Search API instead of SearXNG, key in the settings like a provider key, search failures as MCP errors |
| v1.8.0 | Earlier release | Tooling, Search & Usability: web fetch and read-only SQLite MCP servers, SearXNG diagnostics, marked instead of silent cuts, temporary work area, project run budget in the browser, task list and attempts, dark theme |
| v1.7.3, commit `259edac` | Earlier release | Operational reliability, default run budget, time awareness, retained notes and incomplete-run reporting |

### Development direction

v2.13.0 (Semantic Code Intelligence) is the current release; from v2.0.0 on, installers are published in the public distribution repository [REAPER-AI](https://github.com/robertbackhaus-a11y/REAPER-AI), while sources, earlier releases and the release workflow stay in the private source repository (release process). v1.10.0 (Goal-Oriented Adaptive Execution) stays deferred; the roadmap, section 1a, separates current planning from the development record.

The project's development order is technical foundation, functional completeness, integration, real-world evaluation, then targeted optimization. The development roadmap records work packages, decisions and historical acceptance.

## Known limitations

- Autonomous completion is not proof of correctness. A model can overlook requirements, repeat assumptions or declare an incomplete result complete. The optional structured verification shows which recorded steps a model cites for a claim; REAPER does not judge whether they support it, and models may not use it.
- Normal execution is not isolated from resources accessible to the OS user. Dedicated qualification isolation is a separate mechanism.
- Provider compatibility and practical acceptance coverage differ; not every available provider path has equivalent functional evidence.
- Model context, reasoning behaviour, inference performance and tool quality influence results. Compaction and notes do not guarantee lossless recall.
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
