# REAPER-AI

**Local autonomous software engineering agent**

Provider-independent model inference, repository-aware execution, recoverable runs and evidence-based reporting.

REAPER-AI is a single-user application for carrying out software engineering tasks in an existing workspace. Given a development objective, it can inspect a codebase, identify relevant source, edit files, run commands and tests, respond to failures and report its findings. Its agent, Sentinel, uses a language model to make engineering decisions while the local application supplies the execution environment, tools, context, persistence and technical safeguards.

The product is designed for developers and engineers who want an autonomous agent without a mandatory hosted orchestration service or a dependency on a single model vendor. Local inference is supported through Ollama and OpenAI-compatible servers; OpenAI and Anthropic are available as additional providers.

> The Windows installer distribution is prepared for release. v2.0.0 is not published until product approval is given.

![REAPER-AI coding project with the task list, repository tree, source editor and activity panel](assets/reaper-ai-warm-paper-project-workspace.png)

*Actual application screenshot: a coding project in the Warm Paper interface.*

[Download](#download-and-install) · [Capabilities](#capabilities) · [How it works](#how-it-works) · [Support and security](#support-and-security)

## Why REAPER-AI?

Generating a plausible patch is only one part of software engineering. A useful autonomous agent also has to understand an existing implementation, select relevant files, preserve unrelated work, execute appropriate checks, interpret errors and retain enough context to continue after an interruption. This becomes particularly important when a local model has a finite context window, limited inference throughput or inconsistent tool-use behaviour.

REAPER-AI approaches these problems at the agent-runtime level rather than by adding a second model to supervise every decision. The model remains responsible for investigating the problem and choosing an engineering approach. The runtime manages the mechanics of execution and provides a factual record of what happened. It can therefore distinguish a successful command from a model's assertion that the underlying requirement is satisfied.

### Design principles

- **Local, single-user operation.** A lightweight browser interface and local persistence; no required server-side agent platform, tenant system or account management.
- **Model independence.** Local and cloud providers are supported through one product workflow.
- **Autonomy within technical bounds.** The model chooses its plan, tools, tests and completion decision. The product controls execution, context budgets, resource limits, file-conflict checks, process supervision and recovery.
- **Repository and execution evidence.** Current source, Git state, file hashes, exit codes and test output take precedence over remembered or generated claims.
- **Recoverability.** Run history and checkpoint state are preserved rather than treating an interrupted run as a disposable conversation.
- **Explicit publication.** A completed run does not automatically commit, push, publish or deploy its changes.

Normal REAPER-AI runs operate with the permissions of the initiating Windows user. **REAPER-AI is not a security sandbox, and a completed run is not proof of correctness.**

## Capabilities

| Area | Capability |
| --- | --- |
| Autonomous execution | Iterative source investigation, implementation, command execution, verification, correction and final reporting |
| Repository intelligence | Indexed files, definitions, imports, references, related tests and task-relevant project context |
| Editing | Hash-guarded file writes, exact text patches, symbol-level reads and replacements, browser editor |
| Project workflow | Coding and general chat projects, conversations, project knowledge, sequential tasks and Sentinel-assisted planning |
| Run management | Live events, cancellation, time budgets, optional cost budgets, checkpoint recovery and attempt history |
| Observability | Decision traces, tool observations, file-change evidence, verification timing and provider usage accounting |
| Model providers | Ollama, OpenAI-compatible endpoints, OpenAI Responses and Anthropic Messages |
| Integrations | Model Context Protocol (MCP) integrations for configured local or remote tools |
| Code review | Working-tree diffs, task-attributed changes and explicit Git actions |

## How it works

REAPER-AI combines a browser user interface, a local execution service, model-provider adapters, repository intelligence and local persistence. The application communicates with the selected model provider, executes the model's requested actions in the configured workspace, and records factual observations such as tool output and file changes.

The model decides what to investigate and how to approach a task. REAPER-AI provides the technical execution environment, safeguards changes against stale file state, supervises child processes and records the outcome. This separation makes the product useful without turning the runtime into a second decision-making agent.

## Web interface

The browser interface uses the Warm Paper visual design with an optional dark theme and German labels. It provides a project navigator and task queue with completed-task history, a repository tree, Chat, Editor, Diff and Knowledge views, and a run-activity panel. It also exposes provider connection checks, current version information, project settings and model parameters.

The editor supports multiple file tabs, syntax colouring, word wrap and a confirmation before unsaved changes are discarded. Git changes can be inspected before the user explicitly commits or pushes them.

![REAPER-AI global provider connections and model configuration](assets/reaper-ai-warm-paper-provider-settings.png)

*Actual application screenshot: global connection settings and default model selection.*

## Download and install

Public releases are published on the [Releases page](https://github.com/robertbackhaus-a11y/REAPER-AI/releases). Each release contains only:

- `REAPER-AI-Setup-vX.Y.Z.exe`
- `SHA256SUMS.txt`

REAPER-AI currently supports 64-bit Windows 10 and Windows 11.

1. Download the installer and `SHA256SUMS.txt` from the same release.
2. Verify the installer checksum before running it.
3. Run the installer. A later installer updates the existing installation and preserves application data.

To verify a download in PowerShell:

```powershell
Get-FileHash .\REAPER-AI-Setup-vX.Y.Z.exe -Algorithm SHA256
```

Compare the reported hash with the corresponding entry in `SHA256SUMS.txt`.

## Model providers

At least one configured inference provider is required. REAPER-AI supports local inference through Ollama and OpenAI-compatible servers, with OpenAI and Anthropic available as additional providers. A remote provider may receive task-relevant prompts, code and context; review its own privacy terms before use.

## Data and updates

REAPER-AI keeps its application data locally. Before installing an update, finish or cancel active runs and close the application. The installer keeps the existing application data while replacing the program files. Release-specific notes should be consulted before an update or rollback.

## Known limitations

- Autonomous completion is not proof of correctness. A model can overlook requirements, repeat assumptions or declare an incomplete result complete.
- Normal execution is not isolated from resources accessible to the Windows user. Use suitable workspaces for unfamiliar code.
- Model context, reasoning behaviour, inference performance and tool quality influence results.
- Recovery is conditional on valid checkpoint state and a compatible saved configuration.
- Published releases do not carry a maintenance or security-response SLA.

## Support and security

- For usage questions, open an [application support issue](https://github.com/robertbackhaus-a11y/REAPER-AI/issues/new?title=Support%3A%20).
- For reproducible problems, open a [bug report](https://github.com/robertbackhaus-a11y/REAPER-AI/issues/new?title=Bug%3A%20).
- Do not report security vulnerabilities in public issues. Follow [SECURITY.md](SECURITY.md).

## License

REAPER-AI is distributed under the [REAPER-AI Proprietary End-User License
Agreement](LICENSE.md). Third-party components included with a release remain
subject to their respective license terms.

For the product background, visit the [REAPER-AI project page](https://www.okami.de/projekte/reaper-ai-from-a-local-chat-interface-to-an-autonomous-coding-agent/).

This repository is limited to public release artifacts and product documentation. It intentionally contains no application source code, build scripts, test fixtures, or development history.
