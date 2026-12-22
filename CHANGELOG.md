# Changelog

All notable product changes are recorded here. Public Windows-installer
distribution begins with version 2.0.0.

## 2.5.0 — HTTP/API and Git Tooling

- HTTP/API requests (T08) in the existing fetch MCP server: `fetch` accepts any HTTP method, free request headers
  (no allowlist), query parameters and one request body (JSON, form, text, the bytes of a file, or a multipart upload
  with form fields), a timeout, redirect and TLS-verification switches. The original GET call and its output are
  unchanged.
- Results name the HTTP outcome (`ok` = status below 400), `status`, `reason`, `content_type`, `final_url`,
  `redirects`, `elapsed_ms`, set cookies, and on request all response headers. A redirect that is not followed is a
  result with `status` and `location`.
- HTTP error semantics: 4xx/5xx stay tool errors by default; `error_as_result` returns them as results with status,
  body and requested headers, `ok` false. Transport failures are tool errors in every mode and are named by kind
  (timeout, DNS, TLS, connection, transport); invalid arguments, including conflicting request bodies, are named as
  such. No automatic retries.
- Cookies from responses are kept per server process and sent with later matching requests; with `"session": "run"`
  they last for the run and never pass to another run. New installations register `fetch` with `"session": "run"`;
  an existing `mcp.json` is not changed; a documented one-line PowerShell step adds `"session": "run"` to an
  existing `fetch` entry only (docs/REFERENCE.md). The first sentence of both tool descriptions, which the compact
  tool catalog shows, names the cookie behaviour for `session: run` and `session: call`.
- `save_to` streams a response body (binary too) into a file without loading it into the context and without the
  10 MB bound of context responses; incomplete files are removed. Relative paths for `save_to`, `body_file` and
  `files` are workspace-relative: REAPER passes the run's workspace to the stdio MCP servers it starts as
  `REAPER_WORKSPACE`.
- `fetch_batch` runs several independent requests in one call, sequentially, through the same implementation; each
  result keeps its index, status and error, and one failure does not drop the others.
- Native Git read tools (T09): `git_status` returns branch, HEAD, detached state, upstream with ahead/behind against
  the locally known upstream (no fetch), remotes, staged, unstaged, untracked and conflicting files (renames with the
  old path) and keeps its former short text; a directory outside a repository is named as such. `git_diff` adds
  `mode` `staged`, `unstaged`, `commit`, comparisons against a branch, tag or commit and between two refs, and marks
  cut output; without arguments it is unchanged. New `git_log`: bounded history (default 20) with sha, date, author,
  refs and tags, subject, optionally from a ref and for a path. All three take an optional `cwd` for another
  repository. Git write operations stay shell commands; the web UI's Git views and buttons are unchanged.
- System prompt: commit, push, tag and release are allowed when the task asks for them, with the configured Git
  identity; no change of authorship, no AI or agent identity, a missing identity is reported; published history and
  tags are not rewritten or force-pushed without an explicit request, and a general release task is not one.
- Validation: automated tests with a local HTTP server and temporary Git repositories, and one practical run with a
  local model. In that run the model used the new Git tools but did all HTTP work through the shell, so the agent's
  practical use of the extended `fetch` tools is not yet demonstrated; no efficiency gain is claimed.

## 2.4.0 — Shell, File Tools & Browser-MCP Setup

- Shell (T05): output and input of PowerShell commands are UTF-8. Before, PowerShell wrote its own output and decoded
  native output in the console's OEM code page, so every character outside ASCII arrived garbled (`Write-Output`,
  `Get-Content` of a UTF-8 file, `cmd /c echo`); text piped into a native program is UTF-8 (Windows PowerShell 5.1 sent
  `?`), so the UTF-8 output of Python programs (runs start the engine with `PYTHONUTF8=1`) is no longer garbled.
- Shell: a command longer than the Windows command-line limit (32,767 characters) runs instead of failing with
  `[WinError 206]`; it is passed in a temporary UTF-8 file that is removed afterwards. Normal commands are unchanged.
- Shell: optional `cwd` argument (workspace-relative or absolute) instead of a `Set-Location` prefix.
- File tools (T06): a UTF-8 byte order mark is hidden from the model and kept by `write_file`, `apply_patch` and
  `replace_symbol` (before, a whole-file write or a replacement of line 1 removed it).
- File tools: reading a directory names it as a directory (before: "Permission denied" on Windows); a file that is not
  UTF-8 is named with the reason (UTF-16, binary, invalid byte and offset) and a shell alternative. `search_text` of
  one such file returns that error instead of "no match", and a directory search lists skipped non-UTF-8 text files in
  `skipped_not_utf8`.
- `apply_patch`: an expected text that is not unique names how often and on which lines it occurs; one that is not
  found says where the same lines occur with other indentation or whitespace, or where its first line occurs.
- Browser MCP setup in the installer: `scripts\Install-BrowserMcp.ps1` and its pinned package files are installed with
  REAPER-AI. In an installed version the script needs no paths (`-Register` is enough); it no longer fails in Windows
  PowerShell 5.1, keeps an installed pinned version, updates an existing `browser` entry in place and keeps its other
  settings. Browser MCP stays optional; Setup installs and registers nothing, Node.js is checked, not installed.
- Installer (INS01): a build on GitHub Actions no longer packages the files that `actions/setup-python` adds to its
  Python (`python-<version>-amd64.exe`, about 26 MB, `python3.exe`, `share\man`); the v2.3.0 installer had 63.2 MB
  instead of about 35 MB. The runtime is otherwise unchanged.
- `installer\build-installer.ps1 -TestBuild` builds an isolated development installer (own AppId, name, folder,
  shortcuts and port) for checking the packaging without touching the regular installation.

## 2.3.0 — Browser Tooling & Dynamic Tool Discovery

- Browser tools through the official Microsoft Playwright MCP server (`@playwright/mcp` 0.0.88, pinned by
  `scripts/browser-mcp/package-lock.json`), registered as a regular MCP server: navigation, tabs, accessibility
  snapshots, interaction, console and network diagnostics, JavaScript evaluation, screenshots. Optional; needs
  Node.js 20+; installed once with `scripts/Install-BrowserMcp.ps1` (`npm ci`, no global package). Default: Edge,
  headless, in-memory profile, capabilities `network,devtools`; every server option stays configurable.
- MCP servers can keep one connection per run (`"session": "run"`, default stays one per call), so a server's state
  (open pages) survives between tool calls; closed with the run, after a timeout or a lost connection, reported on
  reconnect.
- Images in MCP results are stored as run files (`<data>/run-images/<run>/`) instead of base64 text and reach the next
  decision of a vision-capable model; not sent to a model reported as unable to read images. `view_image` accepts
  absolute image paths. Thumbnails in the decision trace (`GET /runs/{run_id}/images/{name}`).
- Dynamic MCP tool discovery (T12): a large MCP tool set reaches the model as a catalog with one line per tool
  (name, top-level arguments, short description) instead of full schemas at every decision; for the 42 browser tools
  about 5.1 KB instead of 33.2 KB. The new engine tool `describe_tool(names)` returns the complete descriptions and
  input schemas of one or several tools from the run's own discovery. Tools stay directly callable; a call rejected
  for arguments that violate the schema returns the schema with the error. Small tool sets keep their full schemas.
  The form is fixed per run. Replaces T01's step-by-step shortening of MCP tools.
- T02 needs no separate change: it is functionally covered by T01.
- A missing stdio MCP command (for example Node.js not installed) is named instead of `[WinError 2]`.

## 2.2.0 — Task Management, Usability & Image Inputs

- Task overview: compact planning-order groups with state, counts and progress; completed groups and planning
  descriptions collapsed by default; short display titles without Markdown, instruction prefixes or
  `[… N characters omitted …]` markers (stored titles and prompts unchanged); planning runs name their order.
- Task detail: hierarchical navigation, Markdown task text, the repeated planning goal shown separately and collapsed,
  collapsible attempt history with model, outcome, abort reason, files and chat per attempt.
- Fixed *Chat öffnen*: it now switches to the Chat tab, finds conversations outside the newest 100 and shows the
  chosen attempt's run; it never starts a run.
- Choosing a chat in the conversation list (or *Neuen Chat beginnen*) now switches to the Chat tab from the Editor,
  Diff, Tasks or Knowledge view; before, the chat loaded invisibly behind the open view.
- Fixed tasks added by a running task's `task_updates` landing outside their planning order.
- Targeted execution: start, resume, pause and cancel per planning order; start, rerun, pause and cancel per task;
  project-wide cancel. Pause keeps the checkpoint, cancel discards it, rerun keeps earlier attempts; after a targeted
  start nothing else starts automatically.
- Image inputs: attach images by file picker, drag and drop or Ctrl+V in chat, planning and task forms; images are
  sent natively to Ollama, OpenAI, Anthropic and OpenAI-compatible models with the first decision of a run; new
  read-only tool `view_image`; models known not to read images are refused with a clear message, never switched.
- Data model (additive): `projects.task_queue_scope`, `project_tasks.stop_reason`, table `attachments`.

## 2.1.2 — Execution Efficiency

- Fixed S01: shell commands and the PowerShell parser diagnostic no longer inherit
  `REAPER_OPEN_TASKS`; the queue context remains available to the supervisor and
  engine.
- Reduced the serialized queue-task context to the same 800-character prompt
  representation already supplied to the LLM. Canonical task prompts, task IDs,
  queue processing and task-update validation are unchanged.
- Documented S05 as a separate P2 follow-up: an unbounded number of open tasks
  can still make the API-to-engine environment value exceed the Windows limit.
  It is not an S01 release blocker and has no implementation in this change.
- R09 Execution Efficiency (practical acceptance on a test instance: quality kept; with the run-variable fix the
  development task ran 638 s against 785 s historically):
  - `search_text` shows a match in a line longer than 500 characters: the part around the match with marked cuts,
    `column` and `line_length`. Before, such a line was cut to its first 500 characters without a marker.
  - `read_file` and `read_file_range` accept `line_numbers: true`, a numbered view of the read in the model's
    context only; stored content, hashes and guarded changes are unchanged. A patch error names copied `N| ` prefixes.
  - Shell `diagnostics` list failing tests first, so a test run with many failures still names them.
  - The decision contract states the shell output bound and `diagnostics`, and which reads are observations for a
    guarded change.
  - Shell commands no longer inherit the run's own engine configuration (`REAPER_PROVIDER`, `REAPER_API_RUN_ID`,
    `REAPER_PROJECT_ID`, `REAPER_TASK_MODE`, `REAPER_RESUME` and the other names in `system_tools.RUN_VARIABLES`);
    installation and user configuration such as `REAPER_DATA_DIR` stays inherited. Inherited run variables had made
    REAPER-AI's own suite fail inside every run (5 to 15 tests depending on the run kind, a hang for OpenAI runs).

## 2.1.1 — Planning-Order Assignment Fix

- Fixed planning-run task assignment: generated tasks now retain the planning
  order that started their run.

## 2.1.0 — Task Workspace Visual Acceptance Correction

- Added compact, collapsible planning-order groups with task status and
  progress, plus a separate group for unassigned tasks.
- Replaced permanent task-entry forms with on-demand planning-order and
  single-task forms without new character limits.
- Added the accepted exclusive master-detail task view with complete task
  text, attempts, result details and chat, change and edit actions.
- Moved project conversations to a readable searchable vertical navigation
  and retained the editor-local file tree and optional diagnostics panel.
- Preserved the existing API, persistence, task scheduling, providers and
  production data. No architecture or dependency change was made.

## 2.0.1 — Bugfix Release: Unjustified Input Limits

- Removed unjustified fixed character limits and silent content cuts from
  chat tasks, planning goals, task descriptions and project descriptions.
