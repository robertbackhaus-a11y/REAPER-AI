# Changelog

All notable product changes are recorded here. Public Windows-installer
distribution begins with version 2.0.0.

## 2.14.1 — Context Continuity

Released on 2 January 2027. The research history of a long run is preserved better when its context is compacted. No data
change; earlier runs and checkpoints stay readable and resumable.

- **More complete one-line history (AB11).** When the history of a long run is compacted, the oldest steps become one
  line each. That line now names all addresses of a batch request (the common beginning once, within 200 characters,
  with the number of addresses left out), the arguments of tools whose target was missing before (SQL queries, browser
  actions), and up to 300 instead of 120 characters of the reason. A structured result of up to 200 characters, such
  as a count from a SQL query, stays in the line.
- **Targets before reasons (AB11).** When these lines exceed their share of the context, the oldest reasons are dropped
  before any target, as before. The compaction limits and the system prompt are unchanged.
- **Limitation.** Larger results are still shortened. The line shows what was checked; for the result itself the model
  has to keep a note or repeat the request. The change was checked by replaying a recorded run, not with new model
  runs; an effect on the results of a model is not shown.

## 2.14.0 — Combined Tools & Undo

Released on 1 January 2027. Fewer tools for reading and searching, and taking back the file changes of a run. No
data change; earlier runs and checkpoints stay readable and resumable.

- **One read tool (TI02).** `read_file` reads a whole file, a line range, one definition (`symbol`) or a file's
  outline (`outline`), and with `targets` up to eight places in one call. A cut read names the lines that are missing
  (`not_shown`).
- **One search tool (TI02).** `search_text` names the definition a hit is in and shows the source of a definition
  whose name was searched. `find` asks the repository index, or the running C# language server: `definition`,
  `references`, `imports`, `importers`.
- **Smaller tool catalog (TI02).** The model is offered 15 built-in tools instead of 23. `read_file_range`, `read_symbol`
  and the `index_*` tools are no longer offered, but recorded runs that used them still resume. That this saves steps
  in practice is not shown yet.
- **Undo for a run's file changes (OC-UNDO).** *Änderungen zurücknehmen* in the Diff view of a task shows what the run
  changed and by whom, restores the chosen files byte for byte to their state before the run, including uncommitted
  work, and never overwrites later changes. The undo can be reversed. The Git repository is only read; commits stay.
- **Settings.** Retention (30 days) and size limits (10 MB per file, 200 MB per run) of the saved file states under
  *Einstellungen → Global → Allgemein*. They never restrict a run; 0 days switches the saving off.
- **Model runs.** Three runs of Airbench V1 (no vision) with Qwen4 on a local server solved 29, 30 and 29 of 30
  challenges in 3:45, 4:42 and 4:29 minutes; both misses were mistakes in programs the model wrote. The combined
  read tool was used in two of the three runs. Every run gets other challenge instances, so the times do not prove a
  gain from this version.

## 2.13.0 — Semantic Code Intelligence

Released on 1 January 2027. Optional C# language server (Roslyn) for compiler errors after changes and for
type-resolved navigation, and C# namespaces in the repository index. No new tool and no data change; the repository
index parses every file once more after the update. Without the language server REAPER-AI works as before.

- **C# language server (OC-LSP1).** `scripts\Install-CSharpLanguageServer.ps1` installs the pinned Roslyn language
  server (`roslyn-language-server.win-x64` 5.13.0-1.26514.10, Microsoft, MIT license, about 67 MB from nuget.org,
  SHA-512 checked); it needs a .NET SDK with runtime 10 or newer. A run that touches C# files starts it in the
  background; it ends with the run.
- **Compiler errors after a change.** A write to a `.cs` file returns its compiler errors in `diagnostics` (at most
  five, then a pointer to `index_status(path)`, which lists all errors and warnings of the file). Errors the file
  already had are marked `pre_existing`; errors in XAML code-behind that may only need a build are marked
  `possibly_stale`. Information only: nothing is built and no write is blocked.
- **Type-resolved navigation (SCI02).** While the server runs, `index_references` returns the uses of the exact
  definition and `index_symbols` adds properties, fields and events; otherwise both answer from the index as before.
- **C# namespaces in the index (SCI01).** `index_imports` shows how many workspace files declare each `using`d
  namespace; `index_importers` of a C# file lists the files that use one of its types and see its namespace. A
  `using` alone never counts as a dependency.
- **Model acceptance.** Two runs with Qwen4 on the same C# task, with and without the language server, both solved
  it completely; with the server REAPER reported no false error. In these runs no compiler error arose for the
  server to report, and the model did not choose the index tools, so a practical benefit in autonomous runs is not
  yet shown.

## 2.12.1 — Maintenance

Released on 1 January 2027. Less stored and repeated data, fewer process starts. No new dependency, setting or tool. An existing
database gets four derived columns and one index at the first start; nothing is deleted or rewritten, older checkpoints
continue, and v2.12.0 can use the database and the checkpoints again after a rollback.

- **Task list (ME07).** The query the web interface sends every 3 seconds took about 90 ms for a project with 51 tasks
  and 99 attempts and takes about 5 ms: one database connection per request, and the status fields of an attempt come
  from an index instead of the complete stored results. SQLite derives the fields, so they follow every change of a run.
- **Conversations (ME08).** The result in a chat message no longer repeats the tool history; it carries the number of
  steps (`checks_count`). `GET /conversations/{id}` shortens older messages and all runs but the last in the same way
  (3.3 MB became 0.2 MB in the largest production conversation). The complete result stays with the run
  (`GET /runs/{run_id}`).
- **Checkpoints (ME09).** A checkpoint stores the observations once instead of twice.
- **Finished runs (ME10).** The server drops a run from memory once it is stored. The log of a finished run is read from
  its file, also after a restart, as long as the file exists.
- **File search (TI03).** `list_files`, `search_text` and the repository index share one walker that asks Git once per
  repository and folder level, and not at all outside of repositories (a folder with 7,700 subfolders: about 1 s instead
  of 37 s). A search across several repositories now follows the ignore rules of each of them. The index no longer
  follows directory junctions, like the file tools.
- **Long shell output (ME11).** Output is read in blocks; REAPER keeps its beginning and end and still reports errors
  from the middle (105 MB of output: about 6 MB of memory instead of over 200 MB).
- **Corrections (ME12).** `replace_symbol` with an empty source leaves no empty line; cancelling a run calls `taskkill`
  by its full path.

## 2.12.0 — Reliable Changes

Released on 1 January 2027. Syntax diagnostics after changes (OC-LSP1, first part), a clearer write-tool contract
(TI01) and browser catalog lines (OC-BRW1). No data change, no new dependency, setting or tool; older checkpoints
continue. An airbench V1 comparison run with Qwen4 on Basalt (reasoning effort high) scored 29/30 like the reference
run of 2.11.0.

- **Syntax error visible right after a change (OC-LSP1, first part).** When `write_file`, `apply_patch` or
  `replace_symbol` leaves a Python, JSON or TOML file that does not parse, the tool result lists the first syntax error
  in `diagnostics` (file, line, column, message; `pre_existing` when the file did not parse before the change either).
  The check runs in the REAPER process, takes well under a millisecond, starts no process and adds nothing when the file
  parses; the write stands. JSON files that by convention allow comments (`tsconfig.json`, `.vscode`) are
  not checked. A replay of the 336 stored `write_file` contents of Python and JSON files in production
  found the 8 known syntax errors and no false report. Not a linter, type check or language server: semantic errors
  (undefined names, wrong types, C# compiler errors) still show only when the model runs the build or the tests.
- **Write tools refuse less and say why (TI01).** Stored runs had 203 failed writes out of 1,621; three causes are
  fixed. Arguments written beside `args` instead of inside it are taken as the arguments, and a write with no
  arguments at all names the keys it received instead of "requires a file path". An `expected_hash` that the run never
  observed for that file (copied wrongly or from an earlier run) counts as missing, so the engine supplies the observed
  hash as for a missing one; a hash of an older own state is still refused as stale, and the file's current hash is
  kept. A patch whose expected text is not in the unchanged file now gets the text error (with the existing
  near-match hint) instead of "requires expected_hash". A patch of a file the run has not read (or read only in part)
  is accepted when every expected text occurs exactly once in the file and the file did not change after the run's
  last look at it; the unique text guards the change as the read hash does.
- **Browser tools (OC-BRW1).** The catalog line of a large MCP tool set now shows allowed values, non-string types and
  the fields of object lists, for example `browser_fill_form(fields*[{element, target*, name*, type*=textbox|...,
  value*}])`; half of the stored browser failures were arguments the old line could not show (`ref` instead of
  `target`, `level: "all"`). The browser catalog grows by about 1 KB. The detection of files a tool wrote no longer
  takes escaped line breaks in page text for network paths, which cost about 5.5 s each (33 s in one stored run).
  The catalog note asks for relative file names, since servers refuse paths outside their own directory.

## 2.11.1 — Loaded Assignment Parts

Released on 1 January 2027. OC-CTX2, the second part of the context management work. No data change, no new
dependency, setting or tool; older checkpoints continue.

- **Loaded assignment parts survive compaction (OC-CTX2).** A tool answer from a source the assignment names explicitly
  (a URL in the task or the original assignment, fetched with GET, or a local file named there that the run has not
  changed) is kept whole at every compaction level, within 25 % of the history budget, newest first. A newer answer to
  the identical request, or with the same content, replaces an older one; another query string or page is another
  request. The kept set changes only at a compaction event, so the prompt cache stays valid between events; the
  `context_compacted` event lists the kept steps and every such answer left out, with source, size and reason. Fixes
  the known limitation of 2.11.0 (run `99bae1c7d826`: `temporal-2` and `implement-1`). No new tool, setting, rule or
  model call; older checkpoints continue.

## 2.11.0 — Context Management

Released on 1 January 2027. Delivery 1 of OC-CTX1. No data change, no new dependency, setting or
tool; older checkpoints continue. In four airbench V1 runs with Qwen4 on Basalt the prompt cache covered about 94 % of
the input instead of 8 %, and a run took 4:01 to 6:20 instead of 8:28.

- **Cache-stable requests (1a).** Every CURRENT STATE stays in the history as it was sent, so each decision request
  begins with the whole previous request and the provider's prompt cache can reuse it. A later CURRENT STATE lists only
  the changed values (`update`, `cleared`); the full state follows a compaction. In run `8dede18ae355` the cache had
  covered only the system prompt, and about 41 % of the run time went into reading the rest again.
- **Budget from reported input tokens (1b).** Once the provider reports input tokens, the context budget uses the
  measured bytes per token of the run, also above the former fixed 2.5, so the window is used and the history is
  compacted later. Without reported usage the estimate stays; output reserve and safety margin are unchanged.
- **Low-loss compaction (1c).** List items of a tool answer stay whole while the list fits (AB10). Every cut names its
  step, field, tool and source (command, URL or path) and the total length. The overall assignment of a planning order
  is shortened only with the task; the work state lists up to 40 changed files, and the current task and notes keep
  1,200 characters, cut visibly.
- **Known limitation.** A task text that arrives later through a tool (for example challenge texts fetched from a
  web service) is still compacted like any other tool answer; the cut marker names where to read it again, but the
  model does not always do so. Planned as OC-CTX2.

## 2.10.9 — Correctness, Lifecycle & Index Efficiency

Released on 1 January 2027. One additive data change (a nullable column in `project_tasks`), applied at the first start; no new
dependency or setting.

- **Browser files (PT01).** Workspace and artifact HTML and SVG are downloads. The browser
  can still preview plain text, raster images and PDFs. Raw files and both editor operations
  share the resolved workspace boundary, including Windows junctions.
- **Task and editor state (PT02).** A rerun replaces the task's previous attempt only after
  launch. A saved editor file returns its new hash even when indexing fails. The editor
  displays the index diagnostic alongside the successful save.
- **Repository index (PT03).** One Git ignore query per directory level on the ordinary
  scan preserves directory pruning, nested rules and exceptions. File-level ignore patterns
  still allow files in included directories to be indexed.
- **Lifecycle and queue (PT04).** Start records the run, attachment bindings and user message
  in one transaction. Start and resume share supervisor launch and registration. A failed
  resume keeps its terminal record and checkpoint. Queue selection and reservation happen
  under a short lock. The watcher waits for the task's run ID before applying its outcome.
- **Lossless task changes (GA06, part 1).** A run of the task list saw only the first 800
  characters of a later task but could replace its whole text; requirements beyond them and
  the overall goal were lost. Before a change replaces or removes a shortened task, REAPER now
  returns the complete current text once and asks for the decision again. The *Overall goal*
  line stays with changed tasks and is added to new ones. The run that executes a replaced
  task receives the original text as a reference; the current text stays binding. A task the
  user edited meanwhile stays as the user left it, and an edit by the user (by hand or in the
  planning chat) becomes the new original. Changes that were not applied are named in the
  chat. New nullable column `project_tasks.original_prompt`.
- **Open required points (GA06, part 2).** An entry of the model's `verification_checks` can
  carry `"required": true` for a point the task explicitly asks for; the contract asks the model
  to list every such point it did not do or check. The run summary marks these points, and an
  open one comes first, uncut, in the next task's handover. The marking never returns a final
  decision and never changes the outcome. This is the model's own report, not an independent
  quality check.
- **Goal comparison (GA06, part 3).** The run of the last open task of a planning order receives
  `goal_comparison`: what every earlier task of the order reported (result, verification, open
  required points, assumptions, tasks it added; about 600 characters per task as a guideline,
  cuts marked, open required points and assumptions never cut). It compares the overall goal
  with the results, closes small gaps itself and adds a task for larger ones. No additional
  run, no fixed limit of correction rounds.
- **Complete handover between tasks.** The next task of a planning order received at most 6,000
  characters about the previous one; decisions were dropped as early as the command list. Replayed
  on the 92 stored handovers of production, 68 lost decisions and 23 had a cut summary. The limit
  is now 10,000 characters, summaries, verification and decisions are complete for every stored
  run, and executions are shortened first. Replayed again, no summary, verification or decision is
  cut or dropped. Shortened decisions are now named in `omitted` too.
- **Importing `reaper_ai.api` changes no run.** The recovery of interrupted runs and tasks ran when
  the module was imported. A run that imported it with the live server's `REAPER_DATA_DIR` marked
  itself interrupted. Only the starting server does this now.
- **Cleanup (PT05).** Removed the private `_image_environment` alias. Its sole test caller now
  uses `_attachment_environment`.

## 2.10.8 — Status of OpenAI-compatible servers

The Windows installer includes the status indicator below and the improvements from 2.10.6 and 2.10.7.

- **Header chip for OpenAI-compatible servers:** besides OpenAI, Anthropic and Ollama the header now shows
  *OpenAI-compatible* (for example Basalt) with the same check as the other chips: the connection's model list, no
  generation, every five minutes and after every change; the tooltip names each configuration and its result.
- **Only configurations in use count:** an OpenAI-compatible configuration counts when the default or a project uses
  it, so the built-in one without a server (port 1234) no longer turns the chip red; without one in use there is no
  chip. The chips are checked again when the project list is loaded.

## 2.10.7 — Context Overflow Recovery

Included in the 2.10.8 public installer. Runs can recover when a provider rejects a request that exceeds its context window.

- **Safety margin in the context budget (AB14 a):** a known window is budgeted as (window − output reserve) × bytes
  per token × 0.95. The 5 % cover several times the deviation measured in BENCH04 (0.2 % of the window, about 0.6 %
  in density) and cost about 2,700 tokens of input room at 65,536 / 12,288; compaction starts correspondingly
  earlier. An explicit byte budget (`REAPER_MODEL_CONTEXT_CHARS`) and the 36,000-byte fallback are unchanged.
- **One recovery on a context overflow (AB14 b):** when the provider refuses a decision request as larger than the
  context window (`context_overflow`), the engine lowers the run's bytes-per-token value by 15 %, builds the request
  again (history compacted to the smaller budget) and sends it once. A second refusal ends the run with
  `context_overflow` as before, its message naming the attempt. Event `context_overflow_recovery` with `retrying`
  (budget before and after), `recovered` or `failed`. Other provider errors are unchanged; no tokenizer, no
  automatic `max_tokens` change, nothing provider-specific.
- **Margin only where it fits:** when the window holds the minimal decision request (system contract, task and state)
  only without the margin (for example Ollama `num_ctx` 8,192 with a task that must be shortened), the run uses the
  budget without margin instead of ending with `context_window_too_small`; one `context_budget_warning` with
  `margin_skipped` names it, and a refusal is caught by the one resend. The smallest usable window is unchanged.

## 2.10.6 — Agent Completion & Inference Reliability

Included in the 2.10.8 public installer. The update adds two nullable columns to `provider_calls` to record reasoning-budget information.

- **Reasoning budget recorded (AB06 stage 1):** the OpenAI-compatible provider keeps the server's
  `usage.completion_tokens_details.reasoning_wrap_up` (Basalt: `budget` or `loop`) as `reasoning_wrap_up` and derives the
  provider-neutral `reasoning_budget_reached` (true only for `budget`). A missing field stays unknown, never false; OpenAI,
  Anthropic and Ollama report nothing equivalent and stay unmapped. Both values are stored per provider call
  (`provider_calls.reasoning_wrap_up`, `reasoning_budget_reached`), sent with `model_activity` and `model_thinking`,
  recorded in the step's Decision Trace (`context.reasoning`) and counted in the run usage
  (`reasoning_budget_reached_calls`). The run panel shows *Reasoning-Budget erreicht in N Aufruf(en)*; the thinking view
  marks such a step.
- **One-off budget note (AB06 stage 2):** a valid decision whose thinking the server ended at its budget is used as sent;
  the next decision request carries one short note in `CURRENT STATE.work_state.feedback` (not in the system prompt, not
  in the history, not in the request after that).
- **Cause on a cut answer (AB06 stage 3):** an answer cut at the output limit (`finish_reason` `length`, OpenAI
  `max_output_tokens`, Anthropic `max_tokens`) goes through the existing invalid-output recovery with its cause and what
  to do instead (shorter decision, content in smaller write steps or by a script, smaller steps). No retry of the same
  request, no budget change.
- **Partial final checked once (AB05):** a final with outcome `partial` while plan items are `open` or `in_progress` and
  more run time remains than the low-time boundary (max(120 s, 20 % of the engine working time)) goes back once per run
  through the AC03 feedback path, naming the open items and the remaining seconds. The next final is accepted as sent.
  When the same call also ended its thinking at the budget, both notes form one message.
- **HTTP tool choice and shell quoting (AB01):** when an MCP tool with `url`, `method` and `json` arguments is active
  (REAPER's fetch server), the RUN CONTEXT recommends it for HTTP requests with a JSON body (`http_requests`); the fetch
  description names `json` as the way to send a JSON body. The shell description now states `$` expansion inside double
  quotes (PowerShell and `/bin/sh`) and recommends single quotes, files or quoted here-strings.
- **Model identity (AB04):** the RUN CONTEXT names model, provider type and configuration as separate values (`model_identity`: `model`, `provider`, `configuration`), with one short note that `model` is the model name alone.
- **Cut fetch results say so (AB09):** a fetch page longer than the 12,000 characters an observation keeps used to be
  cut in the middle, while fetch's own result still claimed the page was complete. Such a page now keeps its first
  12,000 characters, and its `truncated` note names the range kept, the total length and the `start_index` of the rest,
  plus the advice to use `max_chars` 12,000 or less. Single fetch results and `fetch_batch` items alike; other tool
  output keeps its head/tail cut. Nothing larger enters the context than before.

## 2.10.5 — Configurations

Named configurations replace connections, model profiles and REAPER-wide inference defaults (CFG06, ROADMAP section
9zi), released on 28 December 2026. One automatic data migration at the first start keeps the effective values of every
project; no new table, column or dependency.

- **One configuration per model server:** *Einstellungen → Global → Konfigurationen* lists configurations such as
  "Ollama" or "Basalt" (type OpenAI-compatible). Each holds everything in one place: endpoint and credential, the model,
  and all inference parameters (temperature, Top P, Top K, context size, thinking/reasoning, max tokens, model call
  timeout), edited and saved together under *Modell und Parameter*. Several configurations per server are possible.
- **Default for new projects:** one configuration is marked *Standard für neue Projekte* (button *Als Standard für neue
  Projekte* on every other one). A new project starts with its model and its values.
- **In the project:** *Konfiguration und Modell* selects the configuration; switching takes over its model. Every
  parameter field shows **Konfiguration** (inherited, value as placeholder) or **Projekt** (own value, with ↺); empty
  fields use the configuration's value, else the provider default. `0` and `off` stay values.
- **Simpler resolution:** project value → configuration → provider or model default. The separate model profiles per
  model and the *Inferenz-Standardwerte* section are gone; Top K now works the same for every provider that has it.
  Configuration values a model reports as unsupported (for example `think` for a model without thinking) are left out
  and named in the run information, like the former REAPER defaults; explicit project values are still refused.
- **Migration with unchanged effective values:** each connection becomes a configuration with its default model (else
  the model most of its projects use) and that model's profile on top of the former REAPER defaults of its provider
  type. When the projects of one connection use several models, each further model gets its own configuration
  ("Ollama · gemma") with the same endpoint and credential, and those projects move to it. The stored v2.10.4 data stay
  for a rollback. The central reset (*Projektwerte zentral zurücksetzen*) now affects projects only.
- **API:** `PUT /provider-instances/{id}/configuration` with `{"model", "parameters"}` replaces
  `PUT /provider-instances/{id}/model-parameters`; connections report `model` and `parameters` instead of
  `model_parameters`. `GET /app-settings` no longer reports `inference_defaults`; `PUT /provider-defaults` without
  `model` keeps the configuration's model.

## 2.10.4 — Reasoning Effort and Top K for OpenAI-compatible servers

Optional reasoning effort and Top K for the OpenAI-compatible provider (OC01, ROADMAP section 9zh), released on
28 December 2026. No database migration, no new dependency; existing projects, connections and inference parameters
are unchanged.

- **Reasoning Effort and Top K for OpenAI-compatible servers:** projects and model profiles of an OpenAI-compatible
  connection can set `reasoning_effort` (`none`, `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`) and `top_k`
  (integer, −1 or more). Both are sent only when set; an empty field sends nothing and the server's own setting applies.
  `0` and `off` are values. Useful for Basalt, LM Studio, llama.cpp and vLLM; checked against Basalt 0.11.0, where a
  value in the request overrides the server configuration.
- **REAPER default for the reasoning effort:** *Global → Inferenz-Standardwerte* has a new field
  *OpenAI-kompatibel: Reasoning Effort*; the central reset of *Thinking / Reasoning* includes it. The shared *Top K*
  default stays Ollama-only, so existing OpenAI-compatible projects send exactly what they sent before.
- **Run information:** the effective values are recorded with the run (`model_options`) and with each model call, like
  the other inference parameters.

## 2.10.3 — Planning Order Revision & Management

Planning orders can be corrected in their planning chat and managed in the task list (PL01, ROADMAP section 9zg),
released on 27 December 2026. Two added database columns, filled once at the first start; no new dependency, no new
setting; agent autonomy unchanged.

- **Correct a plan in its planning chat:** a message in the chat of a planning order now reaches the order: the model
  sees its title, text and tasks and may correct the title and order text and change, add, remove or reorder the tasks
  that never started. Questions change nothing. Started tasks, other planning orders and the task list stay as they
  are, and nothing starts automatically.
- **Status line in the planning chat:** every answer there is followed by REAPER's own line of what was actually saved
  (*Planung geändert* with the changes, or *Planung unverändert*), including changes that could not be applied and why.
- **Repository deviations visible:** deviations between the order and the repository that the model reports (for
  example a version that does not exist yet) appear in the chat after the planning run and after a correction.
- **Manage planning orders:** each planning order in *Aufgaben* has a „⋯“ menu with *Planungschat öffnen*,
  *Umbenennen*, *Bearbeiten* and *Löschen*. When editing the order text, *Speichern und Aufgaben abgleichen* saves it
  and runs a sync in the planning chat that changes, adds or removes never-started tasks to match the new text;
  *Nur speichern* only updates the "Overall goal" line of open tasks, without a model call. Deleting removes the order
  with all its tasks and keeps chat and run history.
- **Long texts stay intact:** a task or order text that the model could see only shortened is never replaced by text
  written from that excerpt; the status line names it, and it can still be edited by hand.
- **Planning results survive an API stop:** a completed planning run or correction whose result was not saved because
  the API stopped is applied once at the next start. A deleted planning order is never created again by a run that
  was still active.
- Database: two added columns (`planning_orders.conversation_id`, `runs.plan_applied_at`), filled once for existing
  data; no other migration.

## 2.10.2 — Lifecycle & Reliability Fixes

Targeted correction release on top of v2.10.1 from the QA02 code-quality audits (points 1–7 of the consolidated list;
ROADMAP section 9zf), released on 27 December 2026. No database
migration, no new dependency, no new setting; the agent's autonomy, prompts, tools and provider behaviour are unchanged.

- **A completed task is no longer run twice (QA02 X-F01):** if the API stopped after saving a task's finished run but
  before recording the task, the next start marked the task failed and *Fortsetzen* ran it again. Now the task receives
  the run's recorded outcome at the next start (completed with its proposed task changes, or failed), and the list
  continues with the next task. The task's completion and the task changes its run proposed are saved in one
  transaction, and so are a planning run's tasks.
- **Long tasks start on Windows (QA02 C-F01, X-F03):** the API passes the run ID instead of the task text to the
  supervisor and the engine, which reads the stored task. Tasks above about 32,500 characters failed with
  `WinError 206` before; a 40,000-character task now starts and resumes. `python -m reaper_ai.engine --task …` and
  `python -m reaper_ai.supervisor --task …` work as before.
- **Resume after a model-server outage (QA02 C-F02):** a run that still failed after the three retries for temporary
  provider failures ends as `failed` with cause `provider_unavailable` and can be resumed from its checkpoint (before,
  it was not resumable). Retry count and delays are unchanged.
- **Run history survives an API stop (QA02 C-F03):** the structured events of a run whose API ended during the run, or
  after the run ended but before its events were stored, are imported from its log at the next start, once and without
  duplicates; each recovery writes its own log instead of overwriting the previous recovery log.
- **A failed first checkpoint is reported (QA02 X-F02):** when the checkpoint after the preparation step cannot be
  saved, the run ends as `failed` with the storage error before any model call; before, the following decision could
  turn it into a success.
- **Task handover within a planning order (QA02 X-F04):** a task receives the handover of the previous completed task of
  its own planning order (tasks without an order: of the previous one without an order). Before, the first task of an
  order could receive another order's result.
- **Installer stops on a failed backup (QA02 X-F09):** Setup checks the creation of the backup folder and every copy and
  stops with the failed path before replacing program files.
- **Tests:** 17 new regression tests (15 of them fail on the code before the respective correction, two cover the
  installer script); full Windows suite 409/409.

## 2.10.1 — Prompt Cache Efficiency

Targeted efficiency release on top of v2.10.0, released on 26 December 2026. Nothing the model sees changes: system
prompt, run context, current state, history, compaction, handover, thinking, context window, agent autonomy and tools
are unchanged. No database migration, no new dependency, no new GUI setting.

- **Ollama adapter default `num_batch: 2048`:** every Ollama chat request now carries `num_batch: 2048` (Ollama's own
  default is 512); the value actually sent is recorded with the run's parameters and the request evidence.
- **Override per project and model profile:** a project or a connection/model profile sets `num_batch` in its
  `provider_options` (integer 32–8,192; the project value wins). `{"num_batch": 512}` restores the previous behaviour.
  Saving a project or model profile in the web UI keeps a value set through the API.
- **Better prompt-cache reuse for hybrid recurrent models:** such models (for example Qwen4) can reuse Ollama's prompt
  cache only from checkpoints stored near the end of each prompt. REAPER replaces the current-state block at the end of
  every request; when it was longer than the batch size of 512 tokens, the next request re-evaluated most of the
  history. With 2,048 the cache is reused up to shortly before that block.
- **Measured in a DEV comparison (Qwen4, 65,536-token context):** about 79 % fewer newly evaluated prompt tokens per
  model call (median 4,200 instead of 19,821 for prompts above 20,000 tokens) and about 81 % shorter median prompt
  evaluation (0.70 s instead of 3.59 s), compared with historical runner logs. Calls after a context compaction still
  evaluate the rewritten history.
- **Cost:** about 1 GB more VRAM in the qualified Qwen4 scenario (larger runner buffers). Changing the value reloads the
  Ollama runner once; other clients that use the same model with a different batch size cause a reload on each switch.
- **Estimated effect:** about 10–14 % shorter total local run time, estimated from historical runner logs; not yet
  confirmed in production. No performance statement is made for other models; pure-attention models already reused
  their cache and mainly see the higher VRAM use. Model outputs are not guaranteed to be numerically identical to v2.10.0.
- **Qualification:** the fingerprint of the LLM qualification suite records `num_batch` among the effective parameters;
  fingerprints of earlier versions therefore differ.
- **Tests:** eight new regression tests; full Windows suite 392/392.

## 2.10.0 — Maintainability & Efficiency

Narrow maintenance release on top of v2.9.0, released on 25 December 2026. Nothing the model sees changes: context
compaction, the system prompt, the working principles and the 6,000-character task handover are unchanged, and so are
the agent's autonomy, provider and tool behaviour, checkpoint frequency and resume semantics. No database migration, no
new dependency; no general run-time gain is claimed.

- **Less written data:** each run event is stored once (until now every event was written identically to two tables);
  existing rows stay readable and the stage-result view of a run returns the same entries as before. A checkpoint now
  keeps the agent state once instead of twice; resuming, including the protection against repeating an interrupted
  action, works as before and also with checkpoints written by v2.9.0. In a model-free 30-step comparison the written
  serialized event and checkpoint payload fell by 41.5 %. This is the payload REAPER writes, not the database size or
  the physical disk writes. Historical rows are not deleted and the database is not compacted.
- **One definition of the Ollama defaults:** temperature, top-p, top-k and context length (num_ctx) for new projects come
  from one place in the code; the values themselves are unchanged.
- **Open-task list size (S05):** the suspected start failure with many open tasks was not confirmed; the transport of a
  list above the Windows variable limit is now covered by a regression test. Nothing in the transport changed.
- **Tests:** six new regression tests; the full Windows suite passes 384 of 384 tests.

## 2.9.0 — Autonomous Quality

Feature release on top of v2.8.2, released on 25 December 2026. A run's result can now say which of its statements are
backed by which recorded step, and the next task of a task list receives what was left open. Everything is additive
and optional: no database migration, no new dependency, no additional model call, and the agent's autonomy and the
completion rules of v2.8.2 are unchanged.

- **Evidence-referenced verification:** a final decision may list `verification_checks`, optional and additive to the
  unchanged free-text `verification`: each claim with the model's status (`confirmed`, `refuted`, `partial`,
  `unchecked`, `not_checkable`) and the numbers of the steps that support it. REAPER resolves the cited steps from the
  run's recorded observations (tool, compact command or path, exit code, execution state, failing tests with "N of M
  recorded failing tests shown", other diagnostics, file state) and stores them in the result field
  `verification_checks`.
- **Model judgement and technical evidence kept apart:** the status stays the model's judgement. REAPER never
  reclassifies it, never changes the outcome and never treats a failed command as a contradiction (an exit code 1 can
  confirm a claim such as "invalid input is rejected"); only a cited step that does not exist is marked as a reference
  error. File state is shown for reads and writes (the file, its hash at that step, later changes in the run and the
  state at the end); for shell, test, MCP and other steps it is shown as unknown, because the files that influenced
  them are not recorded. Malformed data is named in `verification_checks_notes` and never blocks a valid final answer;
  an unknown status is kept as `unrecognized`. REAPER does not judge whether a step supports a claim, and there is no
  automatic completion barrier.
- **Improved task handover:** the next task of a task list receives the previous run's claims in the fixed order
  refuted, partial, unchecked, not_checkable, confirmed, with bounded evidence and the current state of each cited file
  re-hashed at handover time (same content, changed since the check, unknown). The 6,000-character bound is kept;
  confirmed claims are dropped first and every drop is counted.
- **Checks in the run summary:** a new row *Prüfpunkte* shows per claim the model's judgement, the recorded evidence
  and the file state on separate, neutrally styled lines; the copied summary text contains the same lines. Runs without
  checks, including all earlier runs, look exactly as before.
- **Resizable right panel:** the right panel (*Agentenaktivität*) can be resized with the mouse like the left panel: a
  separator between the central area and the panel, double-click restores the default width, arrow keys change it in
  steps. Both panels keep their own width independently, and the width is stored in the browser and restored after a
  reload. The default widths stay the minimum, and the central area keeps its minimum width; collapsing, expanding and
  the narrow-window layouts are unchanged.
- **Python environment awareness:** the general working principles of the system prompt gained one principle: prefer
  project-specific environments for code execution and dependency installation, verify the target environment before
  installing dependencies (a bare `python` or `pip` may resolve to a shared installation), consider a temporary
  environment in the workspace or scratch directory when none fits, and avoid unintended changes to shared or
  unrelated environments while keeping the ability to change them when the task requires it. Background: an
  evaluation run installed packages into the user-wide Python because the shell inherits REAPER's `PATH` without an
  activated virtual environment and the workspace had none. No technical isolation: no change to the shell, no
  interpreter enforcement, no new setting and no restriction of the agent.
- **Test isolation:** `test_credentials_go_only_to_the_official_endpoint` (`tests/test_openai_provider.py`) now also
  disables the Windows credential store, as `tests/test_openai_compatible_provider.py` already does; on a machine with
  a stored OpenAI key it attempted a connection. Test only; the provider code is unchanged.
- **Limits:** the structured checks are optional, and whether and how well a model uses them is not yet measured; their
  practical benefit is assessed on regular engineering tasks. Domain-wrong confirmations remain possible.

## 2.8.2 — Targeted Autonomy Corrections

Patch release on top of v2.8.1. It corrects three v2.8.1 changes that restricted the model or the user's settings
beyond what correctness requires; every other v2.8.1 correction stays as it is. No new feature, no new dependency.

- **Context size for cloud models (AC01):** OpenAI, ChatGPT and Anthropic inherit the REAPER-wide context size again,
  now as a fallback: project → model profile → window reported by the provider → REAPER default → REAPER's internal
  estimate of 36,000 bytes. A reported window (Anthropic) is no longer reduced by it. When the model's window is not
  known (REAPER default or internal estimate), REAPER no longer ends the run before the first model call and no
  longer shortens the task: the request is sent with a one-time `context_budget_warning`, and a real refusal by the
  provider is reported as before. With a known window (Ollama `num_ctx`, a project or profile window, a reported
  window) the structured reduction and `context_window_too_small` stay unchanged.
- **Resuming interrupted tools (AC02):** `background_process` with `action: status` counts as read-only. An MCP tool
  whose server annotates it `readOnlyHint` or `idempotentHint` is executed again after an interruption instead of
  being reported as uncertain; its result says that it was repeated and on which hint (`execution:
  repeated_after_interruption`). Tools without such a hint keep the v2.8.1 protection (`execution: uncertain`, no
  second execution).
- **Deliverables and verdict (AC03):** a deliverable given as a URI (`https:`, `mcp:` and similar) is recorded as
  `unverified` instead of `missing`. A declared `completed` that names missing local files is returned to the model
  once per run, also when the next answer names a different list. When the model confirms, its `completed` stands
  (principle E1); the contradiction is kept in the result as `contradictions`. The run is no longer downgraded to
  `partial`, and `declared_outcome` is no longer written.
- Update note: no data migration. Projects of OpenAI, ChatGPT and Anthropic without their own context window use the
  REAPER-wide context size again when one is set.

## 2.8.1 — Correctness & Reliability

Bugfix release. It brings no new feature and no new dependency and keeps the v2.8.0 inheritance order (project →
model profile → REAPER default → provider default).

- **Run verdict:** a final decision without `outcome` is no longer counted as `completed`; it is returned to the model
  as an invalid answer. A planning run is judged by its validated task list. When the model declares `completed`
  while naming missing deliverables in its own verification, it is asked once to resolve this; if it confirms, the
  run is reported as `partial` with `contradictions` and `declared_outcome`. An explicit, consistent `completed`
  stays `completed` (no blanket rule, no additional model review).
- **Run status from types, not texts:** the status of a finished run follows the model's outcome only; an error text
  that happens to contain "budget exhausted" no longer decides it. A run that ends through the cost budget or an
  unexpected error keeps the changed files, notes and artifacts recorded in its last checkpoint.
- **Interrupted actions:** before a non-repeatable tool (write, patch, shell, background process, MCP and similar)
  starts, the checkpoint records that it is about to run. A resume after an interruption at that point does not run
  the action again; it reports it as `execution: uncertain` with a note to check the state first
  (`uncertain_executions` in the result). Read-only tools run again as before.
- **Context budget:** the run context is reduced as a structure (always valid JSON, largest values first, the task
  last and with a visible note) instead of cutting a JSON string. The decision request stays within the configured
  budget. A context window too small for the fixed parts ends the run before the first model call with cause
  `context_window_too_small` and the required size.
- **Planned tasks** get the project's run time budget instead of a fixed 1,260 seconds (planning and manual add).
- **Search tools:** a failing reference search reports the error instead of an empty hit list; a missing path is
  distinguished from a path without hits; truncation information is kept.
- **MCP calls** are bounded by the remaining run time.
- **Task attempts:** a run is assigned to the task that started it (`runs.task_id`, additive column). A chat question
  in a task's conversation is no longer listed as an attempt. Older runs without that column are shown as before and
  marked as reconstructed.
- **Inference parameters (INF01 follow-up):**
  - An inherited max output tokens above the model's reported limit is lowered to that limit instead of refusing the
    run; an explicit project or profile value above the limit is still refused, and the message names its origin.
    The Anthropic provider default of 16,000 is lowered the same way for models with a smaller limit.
  - An inherited thinking or effort value that conflicts with an explicit value is left out (for example Anthropic
    interleaved thinking with effort xhigh/max).
  - OpenAI (API key): inherited temperature and Top P are not sent together with a reasoning effort other than
    `none`; the run start lists them as not sent.
  - Sign in with ChatGPT: reasoning levels reported by the model list are checked at run start.
  - The REAPER-wide context size applies only to Ollama (`num_ctx`) and OpenAI-compatible servers. OpenAI, ChatGPT
    and Anthropic no longer inherit it as their context window, so a provider-reported window is no longer reduced
    by it; a project or profile value still applies.
  - Legacy conversations without a project inherit the REAPER defaults like project runs.
- **Settings validation and reset:** malformed `thinking` defaults are refused with 422 instead of a 500 or a silent
  removal of other defaults; an explicit `false` is kept. The central reset changes all projects and profiles in one
  transaction and changes nothing when it fails.
- **Efficiency:** the database schema is initialized once per version instead of on every connection, and a run
  start reads the settings once. Measured on a test database: reading the settings 88 → 3 SQL statements, starting an
  Ollama project run 1,145 → 40 statements.
- The prior-run note in the decision context is labelled "Prior run" instead of "Verified prior run".
- Update note: one additive column (`runs.task_id`) and one marker row in `schema_meta`; existing data stays readable
  and is not rewritten. Projects that relied on a REAPER-wide context size for a cloud model now use the
  provider-reported window or REAPER's standard budget; set the window in the project or model profile if needed.

## 2.8.0 — Global Inference Defaults

- REAPER-wide inference defaults (INF01) under *Einstellungen → Global → Inferenz-Standardwerte*: temperature, Top P,
  Top K, context size and max output tokens with one value each, and thinking/reasoning per provider type with that
  provider's own parameters and values (Ollama `think`, OpenAI `reasoning_effort` for API key and ChatGPT separately,
  Anthropic `effort` and `thinking`). Each provider receives only the parameters it supports (no temperature for
  Anthropic or the ChatGPT subscription; the context size goes to Ollama as `num_ctx` and is REAPER's context budget
  elsewhere).
- Resolution per parameter: explicit project value, else the connection/model profile, else the REAPER default, else
  the provider or model default. `0`, `0.0` and `false` are values. Running and resumed runs keep the parameters
  recorded at their start.
- Origin display on every parameter field of a project and a model profile (*Projekt*, *Modellprofil*,
  *REAPER-Standard*, *Standard*) with the effective value; reset to inheritance per parameter in projects and, new, in
  model profiles; reset of all parameters of a project.
- Central reset: one selected parameter returns to inheritance in all projects and model profiles after a
  confirmation that names the affected entries. Only on this explicit action, never on update.
- An inherited thinking/reasoning default that the provider's model list reports as unsupported for the selected
  model is left out instead of blocking the run. Explicit project and model profile values are refused as before.
- API: `GET/PUT /app-settings` with `inference_defaults` and `inference_defaults_by_provider`;
  `POST /inference-defaults/reset` (preview, then `apply`).
- **Behavior correction:** from v1.7.0 to v2.7.0 the `temperature` and `top_p` of a model profile (global model
  parameters of a connection) for OpenAI (API key) and OpenAI-compatible connections were saved and shown but dropped
  at run start, so the provider default applied. They now reach the provider. A project that inherits such a profile
  value runs with that value from now on; check those profiles after the update. Ollama and Anthropic are not affected.
- Note for updates: nothing is migrated or changed. Without REAPER defaults the parameters resolve exactly as in
  v2.7.0. Projects created before v1.7.0 still hold all four Ollama values as their own values and inherit nothing until
  they are reset (per project or centrally).
- Limitations: the context size as REAPER default is at most 131,072 (Ollama's `num_ctx` range; larger cloud context
  windows stay possible as project or profile values); the run history records the effective values, not their origin.

## 2.7.0 — Process Lifetime

- Background processes with an explicit lifetime (T03): new agent tool `background_process` with `start`, `status`
  and `stop`. `lifetime: "run"` (default) ends with the run like every shell child; `lifetime: "persistent"` keeps a
  server or development instance running after run end, pause, cancel and a restart of REAPER-AI until it is stopped.
  An optional readiness check (`ready_url` or `ready_port`) is waited for, and `ready` is reported only when it
  succeeded. Status and exit code are read from the operating system and stated only when observed; a launcher that
  starts the application and exits leaves the application identifiable and stoppable. Records and logs are kept in
  `data\processes` after a stop.
- REST API: `GET /processes` lists background processes with their current state, `POST /processes/{id}/stop` stops
  one with everything it started.
- Shell fix (T03-1): a command that starts a background process with redirected output (`Start-Process
  -RedirectStandardOutput …`) no longer runs into the timeout. The call returns when the shell ends, with its output,
  and no longer reports a termination that did not happen; a real timeout still ends the process tree and says so
  only when confirmed.
- System prompt: process lifetime of shell children, `Start-Process -Wait` waits for the whole process tree, when to
  use `background_process` and how to report a persistent process.
- The run's Job Object now permits breakaway (`JOB_OBJECT_LIMIT_BREAKAWAY_OK`), so a persistent process can leave it;
  every other process stays in the job and is ended with the run as before. API cancellation no longer ends the
  supervisor's process tree by parent PID (`taskkill /T`), which would have ended persistent processes; the Job Object
  close ends the run's processes.
- T04 (services and scheduled tasks) evaluated: covered by the shell's PowerShell cmdlets, no change.
- Note for updates: stop persistent background processes started from the installation before updating it if they
  run from its files.

## 2.6.0 — Multimodal & Artifact Integration

- Files of any type as attachments (MM-04) in chat, single tasks and planning orders: file picker, drag and drop and
  Ctrl+V as before; images keep their preview, other files show name, type, size and a file symbol; removal before
  sending deletes an already stored upload again. There is no file type allowlist and no REAPER size or count limit.
  Files are stored once (content-addressed) and given to the agent by reference (name, stored path, type, size); the
  agent reads them with `read_file`, `view_image`, `search_text`, the shell or MCP tools. Large files are uploaded as
  the raw request body (`POST /attachments/raw`, streamed); the base64 JSON upload stays.
- Conversation continuity (MM-03): images and files of earlier messages stay available in later runs of the same
  conversation, listed by reference in the run context with unique names for repeated file names (`shot-2.png`);
  images reopen with `view_image`, nothing is re-sent automatically, nothing is copied. Attachments of the current
  request are listed separately from earlier ones, and an earlier upload of the same bytes names the current file. The same names apply after
  pause, resume and restart.
- Provider-aware image preparation with Pillow (MM-02): a copy of an image is scaled or converted only when a
  provider's documented limits require it (Anthropic: formats, 5 MB per image on the base64 string, 8,000 px, 2,000 px
  with more than 20 images, 100 images and 32 MB per request; OpenAI: formats, static GIF, 1,500 images and 512 MB per
  request); Ollama and OpenAI-compatible servers document no limits and get the original. Aspect ratio is kept, PNG is
  switched to JPEG only to meet a byte limit. The original stays unchanged; original and sent size, dimensions and the
  preparation steps are recorded without image data. Raster formats other than PNG/JPEG/GIF/WebP (BMP, TIFF, …) are
  converted when the provider does not accept them. The images per request (default 8, documented maximum caps it)
  are configurable with `REAPER_MAX_IMAGES_PER_REQUEST`; images beyond it follow with the next request.
- Rejected images (MM-01): a provider rejection that is about the images (limit exceeded, unsupported format, damaged
  image, missing vision support) no longer ends the run. Size and format problems lead to a new preparation with at
  most two bounded retries (2,000 px, then 1,000 px); then the decision is asked without the images with a note that
  names them. Vision is switched off for the run only when the provider says the model cannot read images. General
  HTTP 400 errors without an image reference are not treated as image errors. User images that could not be processed
  are named to the model (it must not describe them and says so in its answer) and in the run result
  (`images_not_delivered`). No automatic model switch.
- PDF (MM-06, pypdfium2): `read_file` returns the text of a PDF page by page (`--- page N of M ---`, optional `pages`
  such as `3`, `2-5`, `1,4-6`), stops at a bounded size after a whole page and names the next page; a page without a
  text layer says so. `view_image(path, page=N)` renders one page as an image for the vision path (scans, diagrams).
  No OCR engine, no Office parser, no provider-native PDF upload.
- Deliverables (MM-08): the final decision may name `deliverables` (path and description); REAPER records name, path,
  type, size, SHA-256 and time. Files a shell command or MCP tool names by absolute path and wrote during that call are
  recorded as observed output files (no file system scan). The run result keeps both in `artifacts`, separate from the
  ordinary changed files; a missing or since modified file is shown as such. The web UI lists the work results under the
  answer with download links.
- Estimates (MM-09): the documented image token calculations (Anthropic w·h/750 after its downscaling; OpenAI GPT-4o
  tiles) join the context estimate and the cost reservation, from the sizes actually sent; providers without a
  documented calculation stay unknown. The provider's reported usage stays authoritative. No image budget and no
  automatic quality reduction.
- REST API (MM-05): `GET /attachments` (by project, conversation, run, task, planning order, or `unbound=true`),
  `DELETE /attachments/{id}` (unsent uploads), `POST /attachments/raw`, `GET /attachments/{id}/content?download=`,
  `GET /runs/{id}/images` (sent, not sent and stored run images with sizes and preparation), `GET /runs/{id}/images/{id}`,
  `GET /runs/{id}/artifacts`, `GET /runs/{id}/artifacts/{artifact_id}/content`, `GET /projects/{id}/files/raw`,
  `GET /capabilities`, `GET /projects/{id}/capabilities`. Existing endpoints are unchanged; the limit of 8 attachment
  ids per request is removed. The web UI reads limits and vision support from the capabilities endpoint and run images
  from the run images endpoint instead of decision traces.
- Lifecycle (MM-07): deleting a project removes its attachment rows, the stored attachment files no other row refers
  to, and its runs' image folders. Workspace files and work results outside REAPER's data directory are never deleted.
  No time-based deletion.
- Dependencies: Pillow 12.3 and pypdfium2 5.16 (PDFium bundled in the wheel), both installed by the installer; the
  build checks that both native libraries load and render. THIRD-PARTY-NOTICES.txt now includes license files in
  subfolders of a package's `licenses` folder (PDFium and its bundled libraries).
- Fixes from the practical and manual acceptance: the attachment references of the run context now reach every
  decision request (before, they were stored but not sent); attachments of the current message or task are listed
  apart from earlier ones (`attached_to_this_task`), and an earlier upload with the same content names the current
  file (`same_file_as`); MIME types from Python's own table instead of the Windows registry; run images listed from
  the run's events; a PDF read is no longer reported as a changed file; the raw project file download stays inside
  the workspace.
- Limits: cloud providers (OpenAI, Anthropic, OpenAI-compatible services) are checked at interface level against their documented formats and limits, without practical paid calls; scanned PDF pages are read visually through the vision path (`view_image` per page), there is no separate OCR engine; audio, video and image generation are not part of this release (MM-10 to MM-13 deferred); image token estimates exist only where a provider documents a calculation (Anthropic, OpenAI), otherwise they stay unknown; the number of images per model request is configurable (`REAPER_MAX_IMAGES_PER_REQUEST`, default 8), further images stay available by reference through `view_image`.
- Validation: 315 automated tests; practical runs with a local vision model (image and CSV, PDF text and a rendered
  page, an earlier image in a follow-up, a newly attached file told apart from an earlier one with the same name).
  No quality or efficiency gain is claimed.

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
