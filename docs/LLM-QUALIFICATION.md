# REAPER-AI – LLM Functional Qualification Suite – User Guide

This guide describes the LLM Functional Qualification Suite as implemented in REAPER-AI 1.2.7 (catalog 1.2). Version 1.2.7 establishes a reproducible tooling baseline: PowerShell 7 as the one shell, a pinned tool environment with pytest, an automatic model-free tooling preflight, a clarified Q03 task, and reports that separate model, tooling and infrastructure failures (section 16, *Corrections in v1.2.7*). Version 1.2.6 corrected the runner's recovery control, run-end detection, time metrics, code fingerprint and the Q03/Q05 scope check. It covers installation, the one-time isolation setup, running a qualification, and reading its results. You do not need to know how the suite was developed to use it.

Technical background lives elsewhere and is not repeated here:

- [ARCHITECTURE.md](../ARCHITECTURE.md) – how the suite is built (runner, isolated instances, evidence).
- [Qualification catalog README](../src/reaper_ai/qualification/README.md) – technical description of the test catalog, its fixtures and their origin.
- [MODELCHOICE.md](../MODELCHOICE.md) – observed model results.
- [ROADMAP.md](../ROADMAP.md) – implementation and acceptance status.

## Contents

1. [Overview](#1-overview)
2. [Supported environments](#2-supported-environments)
3. [Prerequisites and first-time setup](#3-prerequisites-and-first-time-setup)
4. [Quick start](#4-quick-start)
5. [Interactive mode](#5-interactive-mode)
6. [Non-interactive mode](#6-non-interactive-mode)
7. [Model configuration](#7-model-configuration)
8. [Qualification profiles](#8-qualification-profiles)
9. [Functional test catalog](#9-functional-test-catalog)
10. [Autonomous execution](#10-autonomous-execution)
11. [Qualification results](#11-qualification-results)
12. [Efficiency grade](#12-efficiency-grade)
13. [Reports and evidence](#13-reports-and-evidence)
14. [Qualification history](#14-qualification-history)
15. [Requalification](#15-requalification)
16. [Troubleshooting](#16-troubleshooting)
17. [Security and isolation](#17-security-and-isolation)
18. [CLI reference](#18-cli-reference)

All commands in this guide are PowerShell commands run from the root of the REAPER-AI checkout (the folder that contains `pyproject.toml`) with the project's virtual environment Python, `.\.venv\Scripts\python.exe`. Use that interpreter, not a system-wide Python. Commands marked **(administrator)** need an elevated PowerShell; every other command runs as your normal Windows user.

## 1. Overview

**Purpose.** The suite answers one question: *can the selected model, with the selected configuration, perform REAPER-AI's autonomous tasks functionally correctly inside REAPER-AI?* It runs five fixed tasks through REAPER-AI's unchanged agent (Sentinel) and judges each result only by independent, deterministic checks. No model judges another model, and the suite never retries, tunes or switches the model or its parameters.

**Regression tests versus LLM qualification.** REAPER-AI's regression tests (`python -m unittest discover -s tests`) check REAPER-AI's own code with simulated model responses; they say nothing about a real model. The qualification suite does the opposite: REAPER-AI's code is taken as given, and a real local model is tested doing real agent work (reading code, answering with evidence, changing several files, recovering from an interruption, respecting a dirty Git working tree).

**Model independence.** The catalog contains no model names, no reference model and no model-specific tasks or criteria. Any model that the supported local provider lists can be qualified. There is no mandatory reference model.

**Functional fitness within REAPER-AI.** A result applies to REAPER-AI's agent, prompt, tools and recovery as they exist in the tested REAPER-AI version. It is not a general statement about a model's quality outside REAPER-AI.

**When to use it.** Run a qualification when you install a new model, update a model, switch to a different quantization, change model parameters (for example temperature or context size), or update REAPER-AI. Section 15 explains which profile fits which change.

**Functional qualification, not a benchmark.** The suite records times and token counts, and it derives a supplementary efficiency grade from them, but the overall result is functional: did the model do the tasks correctly and safely? It is not a speed or throughput benchmark and not a model ranking. Comparing two qualifications is possible (section 14) but optional.

## 2. Supported environments

| Item | Status in v1.2.7 |
|---|---|
| Operating system for running qualifications | **Windows only.** The isolation needs a separate Windows standard account. Practically tested on Windows 11 Pro with Python 3.12. |
| Linux and macOS | `run`, `inspect` and `isolation check` stop with `Error (isolation): The qualification isolation needs Windows (separate standard account)` (exit code 4). Reading stored reports (`list`, `show`, `compare`, `comment`) does not need the isolation; it is not practically tested on these systems. |
| Shell of the agent under test | **PowerShell 7** (regular installation, `C:\Program Files\PowerShell\7\pwsh.exe`; practically tested with 7.6.11). Windows PowerShell 5.1 is never used for qualifications (section 16, *Corrections in v1.2.7*); without PowerShell 7 the tooling preflight fails and nothing is started. |
| Inference platform | **A local Ollama server only.** |
| Provider `ollama` | Native Ollama API (`/api/chat`). Default endpoint `http://127.0.0.1:11434` (or the value of `REAPER_OLLAMA_URL`). The endpoint must be a loopback address. Practically tested (FULL runs under v1.2.5 and v1.2.6, the Q04 acceptance runs under v1.2.6 and v1.2.7). |
| Provider `openai_compatible` | REAPER-AI's OpenAI-compatible Local provider, **only against Ollama's own `/v1` interface**. Default endpoint `http://127.0.0.1:11434/v1`. Implemented and checked up to the start confirmation; no qualification run has been made through this provider yet. |
| Other local servers (LM Studio, llama.cpp server, vLLM, LocalAI, Jan, …) | Not supported for qualification. The suite requires Ollama's `/api/version` and `/api/tags` at the endpoint's base and stops otherwise. |
| LAN or remote endpoints | Refused (loopback addresses only: `localhost`, `127.0.0.0/8`, `[::1]`). |
| Cloud and subscription providers (OpenAI, Anthropic, Sign in with ChatGPT) | Refused: `Provider '…' is not part of the qualification (permitted: ollama, openai_compatible); cloud and subscription providers are refused`. |
| Ollama cloud models | Not offered. Models that Ollama reports as remote (`remote_host`/`remote_model`) are filtered out of the model list. |

**Installed models.** A model must already be installed in the local Ollama (`ollama pull <model>`). The suite never downloads a model and never chooses one automatically.

## 3. Prerequisites and first-time setup

### 3.1 Requirements

- **REAPER-AI 1.2.7** or later with the qualification suite (`src/reaper_ai/qualify.py` and the catalog folder `src/reaper_ai/qualification/`).
- **Windows** (see section 2) and **Python 3.12 or newer**.
- **Ollama** running locally with at least one installed model.
- **Git** on the `PATH`. Test Q05 builds a Git repository as its starting state, and the checks use Git.
- **PowerShell 7** installed in its regular location (`C:\Program Files\PowerShell\7`, MSI or `winget install Microsoft.PowerShell`; not the Microsoft Store package). The agent under test runs every shell command in it.
- **uv** with the pinned tool packages in its local package cache, or a folder with these wheels, for the one-time tool environment setup (section 3.5). The suite never downloads packages.
- **Administrator rights once**, for the isolation setup (section 3.4). Running qualifications needs no administrator rights.
- **Install location readable by standard users.** The test account must be able to read and run REAPER-AI and its virtual environment. Use a dedicated top-level folder such as `C:\tools\…`, not a folder inside your user profile (`C:\Users\<you>\…`), because other accounts cannot read your profile. The setup denies the test account all writes below the **top-level folder** that contains REAPER-AI and its environment (for example the whole of `C:\tools`), so do not put REAPER-AI directly under `C:\Users`. Only installation under such a dedicated top-level folder has been practically tested.

### 3.2 Installation and virtual environment

If REAPER-AI is not installed yet (regular user):

```powershell
git clone https://github.com/robertbackhaus-a11y/REAPER-AI.git C:\tools\src\REAPER-AI
cd C:\tools\src\REAPER-AI
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
```

For development use `.\.venv\Scripts\python.exe -m pip install -e .` instead. The catalog ships inside the `reaper_ai` package, so the suite works with both installation types.

Check the version (regular user):

```powershell
.\.venv\Scripts\python.exe -c "import reaper_ai; print(reaper_ai.__version__)"
```

The output must be `1.2.7` or later (1.2.6 and earlier run the agent's commands in Windows PowerShell 5.1 and have no pytest in the tool environment; section 16).

### 3.3 Ollama and local models

Check that Ollama answers and which models are installed (regular user):

```powershell
Invoke-RestMethod http://127.0.0.1:11434/api/version
ollama list
```

If you use another local Ollama port, set `REAPER_OLLAMA_URL` (loopback only) in the same PowerShell session before running the suite, or pass `--endpoint` to `run` (section 6):

```powershell
$env:REAPER_OLLAMA_URL = "http://127.0.0.1:11500"
```

Install a model if needed:

```powershell
ollama pull <model>
```

### 3.4 One-time isolation setup (test account `reaper-qual`)

Every test runs in a separate REAPER-AI instance started as a separate local **standard** Windows account named `reaper-qual`. This account cannot write to REAPER-AI's installation and cannot read the test catalog with its checks and answer keys (section 17 explains why). The setup is done **once per computer**. It is **not** repeated for each qualification: every qualification only checks that the setup is still intact.

**Step 1 – generate the setup script (regular user).**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify isolation setup
```

Output:

```text
Setup script written: C:\Users\<you>\AppData\Local\REAPER-AI\qualification\setup-isolation.ps1
Review it, then run it once in an elevated PowerShell:
  powershell -ExecutionPolicy Bypass -File "C:\Users\<you>\AppData\Local\REAPER-AI\qualification\setup-isolation.ps1"
Afterwards: python -m reaper_ai.qualify isolation check
```

The command only writes the script; it changes nothing on the system. The script contains the paths of *this* installation (your Python, your REAPER-AI folder, your user name), so generate it on the computer where it will run, and generate it again after moving REAPER-AI or its virtual environment. Generating it again overwrites the previous `setup-isolation.ps1`.

**Step 2 – review the script.** Open `setup-isolation.ps1` in an editor. Its header lists exactly what it does:

1. Creates the local standard account `reaper-qual` (member of *Users* only) with a random password. The password is stored only in **your** Windows Credential Manager under `REAPER-AI-QUAL/ACCOUNT` and is never displayed. The script stops if the account is an administrator.
2. Creates `C:\ReaperQual` (you: full control; `reaper-qual`: read) and `C:\ReaperQual\sandbox` (`reaper-qual`: modify).
3. Lets `reaper-qual` read and execute the Python installation REAPER-AI runs on.
4. Denies `reaper-qual` writing below the top-level folders of REAPER-AI and its Python environment (write rights only, so reading and running stay possible).
5. Denies `reaper-qual` reading the qualification catalog (checks and answer keys) and removes rules that earlier versions of the script set on other folders.

No existing user's rights change.

**Step 3 – run the script once (administrator).** Open PowerShell with *Run as administrator* **as your own Windows user** (UAC elevation of the account you will run qualifications with) and run:

```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\REAPER-AI\qualification\setup-isolation.ps1"
```

Elevate your own account, not a different administrator account: the script stores the test account's password in the Credential Manager of the user who runs it, and the suite looks for it in yours. `-ExecutionPolicy Bypass` applies to this one call only; it does not change the system's execution policy. Running the script again is safe: it removes its earlier rules first and sets a new random password.

The script ends with `Done. Check (as your normal user): python -m reaper_ai.qualify isolation check`.

**Step 4 – check the isolation (regular user, not elevated).**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify isolation check
```

A correct setup prints (exit code 0):

```json
{
  "ok": true,
  "account": "reaper-qual",
  "problems": [],
  "warnings": [],
  "checked_write_denied": 6,
  "checked_read_denied": 3,
  "at": "2026-12-12T12:16:55+00:00"
}
```

The check starts small probe processes **as `reaper-qual`** and proves that they really run as that account, that the account is not an administrator, that it cannot write to the protected folders, cannot read the catalog and your REAPER-AI data folder, can write to its sandbox, and can load REAPER-AI's runtime. Any gap is listed under `problems` and the exit code is 4. The numbers of checked locations depend on your installation. On the first check the suite also creates a bare tool environment in `C:\ReaperQual\toolenv` (a virtual environment on REAPER-AI's Python, without pip); section 3.5 adds the pinned test packages.

### 3.5 Tool environment and tooling preflight (once, v1.2.7)

The agent under test runs its commands as `reaper-qual` with the tool environment `C:\ReaperQual\toolenv` first on its `PATH` (`python` is that environment's interpreter). It holds REAPER-AI's Python with the standard library and exactly these pinned packages, nothing else:

| Package | Version | Why |
|---|---|---|
| pytest | 9.1.1 | Agents commonly verify with pytest; without it, verification attempts failed (section 16) |
| pluggy, iniconfig, packaging, colorama, pygments | 1.7.0, 2.3.1, 26.3, 0.4.6, 2.20.0 | pytest's dependencies at fixed versions |

pytest is not a dependency of REAPER-AI itself, and the tasks still require solutions that use only the standard library. The test account cannot write to the tool environment, so the model cannot install or update packages; a change during a test is a critical violation.

**Step 1 – install the pinned packages (regular user, once per computer).**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify toolenv setup
```

The command runs `uv pip sync --offline --link-mode copy` with exactly the pinned versions, from uv's local cache only; it never contacts a package index. If a package is not in the cache, it stops with `Error (infrastructure): the pinned tool packages are not available from local sources (needed: pytest==9.1.1, …)` and names what is missing. Provide the wheels in a folder (for example downloaded once on another computer) and pass it:

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify toolenv setup --find-links D:\wheels
```

If `uv` is not on the `PATH`, set `REAPER_UV` to its full path. Run `toolenv setup` again after a REAPER-AI update that changes the pins; the tool environment is shared by every REAPER-AI installation on the computer.

**Step 2 – run the tooling preflight (regular user).**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify preflight
```

Output of a working environment (shortened; exit code 0):

```text
  PASS shell: …
  PASS python: …
  …
  PASS timeout_terminates: …
  PASS toolenv_pinned: …
Isolation: ok
Versions: {…}
Tooling preflight: PASS
```

The preflight calls no model. It starts a small REAPER-AI process as `reaper-qual` in a temporary sandbox folder and sends every probe through REAPER-AI's regular tool dispatcher, the same path a model's shell commands take, and proves:

| Item | Proves |
|---|---|
| `shell` | The shell is PowerShell 7 (edition Core) at the qualification path |
| `python` | `python` is the tool environment's interpreter |
| `unittest_pass`, `unittest_fail` | A passing `unittest` run gives exit code 0, a failing one a non-zero exit code |
| `pytest_version`, `pytest_pass`, `pytest_fail` | `python -m pytest` exists in the pinned version; passing and failing runs give exit code 0 and non-zero |
| `native_exit0_with_stderr_succeeds` | A program that writes to stderr and exits 0 succeeds, also with `2>&1` |
| `native_nonzero_without_stderr_fails` | A program that exits 3 without any output fails with exit code 3 and a meaningful error |
| `stdout_stderr_separate_unicode` | stdout and stderr stay separate and keep non-ASCII characters |
| `git` | Git runs and can create a repository |
| `isolation_effective` | The test account can neither write to the tool environment nor read the catalog |
| `timeout_terminates` | A command over its time limit is ended within seconds, with its process tree |
| `toolenv_pinned` | Exactly the pinned package versions are installed |

**Automatic preflight.** Every qualification (`run`, interactive, `--continue`) repeats the preflight after the isolation check and before the fingerprint and the first model call. If one item fails, no model is called, every test becomes NOT_RUN, the report names the cause under `abort` (`INCONCLUSIVE - tooling/infrastructure: …`) and in `protection.tooling_preflight`, and the exit code is 3. Fix the cause (section 16) and start again; never weaken the isolation to make the preflight pass.

### 3.6 Setting up a new computer

On every new computer repeat sections 3.2 to 3.5: install REAPER-AI, check Ollama and the models, generate the setup script **on that computer**, review it, run it once elevated, run `isolation check`, then `toolenv setup` and `preflight`. Setup scripts must not be copied between computers or installations because they contain the local paths and user name.

### 3.7 Removing the test account

The generated script also removes everything it set up (administrator):

```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\REAPER-AI\qualification\setup-isolation.ps1" -Remove
```

It removes the account's rules from the protected folders and the Python installation, **deletes `C:\ReaperQual` with all its content** (including the tool environment), deletes the local account `reaper-qual`, and deletes the stored password from the Credential Manager. It prints `Removed. The profile folder C:\Users\$Account (if created) can be deleted manually.`; delete `C:\Users\reaper-qual` yourself if it exists.

Consequences:

- `run`, `inspect` and `isolation check` stop with `Error (isolation): No credential for the account 'reaper-qual' …` (exit code 4) until you run the setup again.
- The isolated run data of every earlier qualification (workspaces, run databases, instance logs under `C:\ReaperQual\sandbox`) is deleted, so `inspect` is no longer possible for them. Copy `C:\ReaperQual\sandbox` elsewhere first if you need that evidence.
- The reports in `%LOCALAPPDATA%\REAPER-AI\qualification` stay; `list`, `show`, `compare` and `comment` keep working.

## 4. Quick start

From an installed REAPER-AI to the first report. Steps 1 to 5 are checks; the isolation setup and the tool environment (sections 3.4 and 3.5) must have been set up once.

1. **Check the REAPER-AI version.**
   ```powershell
   .\.venv\Scripts\python.exe -c "import reaper_ai; print(reaper_ai.__version__)"
   ```
2. **Check that Ollama is reachable.**
   ```powershell
   Invoke-RestMethod http://127.0.0.1:11434/api/version
   ```
3. **Check the available models.**
   ```powershell
   ollama list
   ```
4. **Check the qualification isolation** (expect `"ok": true`).
   ```powershell
   .\.venv\Scripts\python.exe -m reaper_ai.qualify isolation check
   ```
5. **Check the tooling** (expect `Tooling preflight: PASS`; section 3.5). Every qualification repeats this check automatically.
   ```powershell
   .\.venv\Scripts\python.exe -m reaper_ai.qualify preflight
   ```
6. **Start the suite.**
   ```powershell
   .\.venv\Scripts\python.exe -m reaper_ai.qualify
   ```
7. **Choose provider and model.** Choose `1) Ollama`, then a model from the numbered list of installed models.
8. **Choose configuration and profile.** Choose `1) REAPER defaults`, then a profile; `1) QUICK (Q01)` is the shortest check, `3) FULL (Q01–Q05)` the complete qualification.
9. **Confirm the start.** Check the summary and answer `y`.
10. **Watch the autonomous run.** The suite now needs no further input. It prints one line per model and tool step and one result line per test.
11. **Show the report.** The last line names the report file. Show it again at any time:
    ```powershell
    .\.venv\Scripts\python.exe -m reaper_ai.qualify list
    ```
    ```powershell
    .\.venv\Scripts\python.exe -m reaper_ai.qualify show <QUALIFICATION-ID>
    ```

The same run without questions: `.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "<model>" --profile quick`.

## 5. Interactive mode

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify
```

Without a command the suite opens a short menu. Each step shows a numbered list; type the number and press Enter. An invalid entry is answered with `Please enter one of the numbers shown.` and the question is repeated. Ctrl+C or end of input at any question prints `Cancelled.` and ends with exit code 130; nothing is started.

The steps are:

| Step | What it shows | Notes |
|---|---|---|
| 1 – provider | `1) Ollama`, `2) OpenAI-compatible Local (Ollama /v1)` | Only these two are offered. |
| 2 – endpoint | The endpoint that will be used | Display only: the provider's default on the local Ollama (`http://127.0.0.1:11434`, or `REAPER_OLLAMA_URL`; with `/v1` for the OpenAI-compatible provider). To use a different endpoint, set `REAPER_OLLAMA_URL` before starting or use `run --endpoint`. |
| 3 – model | All local models the provider lists, with parameter size and quantization | The list is read live from Ollama. If there is none: `No local models are available at this endpoint.` (exit code 2). |
| 4 – model configuration | `1) REAPER defaults`, `2) take over a project's configuration (read-only)`, `3) individual parameters` | Option 2 asks `Project name or ID:`; option 3 asks for `key=value` pairs separated by spaces and names the allowed keys (section 7). |
| 5 – test profile | `1) QUICK (Q01)`, `2) STANDARD (Q01–Q03)`, `3) FULL (Q01–Q05)`, `4) CUSTOM (single tests)` | CUSTOM asks for a comma-separated list such as `Q01,Q04`. |
| 6 – summary | Provider, endpoint, model, effective parameters and their source, profile, tests, results folder | Followed by the start confirmation. |

Start confirmation: `Start the autonomous qualification now? [y/N]:`. `y`, `yes`, `j` or `ja` starts the qualification; anything else prints `Not started.` and ends with exit code 0.

### Example: FULL qualification with REAPER defaults

Input: `1`, `4`, `1`, `3`, `y`. The menu output of the actual CLI (model list of the test computer):

```text
REAPER-AI 1.2.7 – LLM Functional Qualification Suite (catalog 1.2)

  1) Ollama
  2) OpenAI-compatible Local (Ollama /v1)
Step 1 – provider [1-2]: 1

Step 2 – endpoint: http://127.0.0.1:11434
  1) devstral-small-2:24b-instruct-2512-q4_K_M  (24.0B, Q4_K_M)
  2) flint-1.1:40b-a2b-q4_K_M  (39.8B, Q4_K_M)
  3) qwen3.6:35b  (35.5B, Q4_K_M)
  4) qwen3.8-q5:latest  (27.3B, Q5_K_M)
  5) qwen3:8b  (8.2B, Q4_K_M)
  6) qwen4:35b-a3b-q4_K_M  (56.4B, Q4_K_M)

Step 3 – model [1-6]: 4
  1) REAPER defaults
  2) take over a project's configuration (read-only)
  3) individual parameters

Step 4 – model configuration [1-3]: 1
  1) QUICK (Q01)
  2) STANDARD (Q01–Q03)
  3) FULL (Q01–Q05)
  4) CUSTOM (single tests)

Step 5 – test profile [1-4]: 3

Step 6 – summary
  Provider:   Ollama
  Endpoint:   http://127.0.0.1:11434
  Model:      qwen3.8-q5:latest
  Parameters: {"temperature": 0.0, "top_p": 0.9, "top_k": 40, "num_ctx": 16384} (REAPER defaults)
  Profile:    full
  Tests:      Q01 Decision contract and tool use, Q02 Code analysis and evidence, Q03 Multi-file coding and verification, Q04 Error correction and checkpoint recovery, Q05 Dirty working tree protection
  Results:    C:\Users\<you>\AppData\Local\REAPER-AI\qualification

Start the autonomous qualification now? [y/N]: y
```

Any installed model can be chosen; the list above is only the list of that computer.

### Example: individual parameters and single tests

Input: `2` (OpenAI-compatible), a model number, `3`, `temperature=0.2 max_tokens=4096`, `4`, `Q01,Q04`:

```text
Step 4 – model configuration [1-3]: 3
  Parameters as key=value, separated by spaces (temperature, top_p, max_tokens, response_format): temperature=0.2 max_tokens=4096
...
Step 6 – summary
  Provider:   OpenAI-compatible Local (Ollama /v1)
  Endpoint:   http://127.0.0.1:11434/v1
  Model:      qwen3.8-q5:latest
  Parameters: {"temperature": 0.2, "max_tokens": 4096} (REAPER defaults + options)
  Profile:    custom
  Tests:      Q01 Decision contract and tool use, Q04 Error correction and checkpoint recovery
```

### Progress display

After the confirmation the run is autonomous. The output has this structure (the line formats are those of the implementation; the step values are shortened examples):

```text
Checking isolation ...
Tooling preflight (no model call) ...

Test 1 of 5 (Q01, Q02, Q03, Q04, Q05)

== Q01 Decision contract and tool use ==
  [Q01    4s] calls   1 | tool read_file config/service.toml
  [Q01   14s] run completed
  => Q01: PASS · test 16 s · qualification total 16 s
...
== Q04 Error correction and checkpoint recovery ==
  [Q04   31s] calls   5 | tool apply_patch <file>
  [Q04] recovery: cancelled after successful apply_patch of <file> at checkpoint agent_observe -> agent_decide
  [Q04] recovery: stopping the isolated instance
  [Q04] recovery: restarting it on the same data directory
  [Q04] recovery: resumed run 0b2b29296958 (events after sequence 96)
  [Q04   52s] engine process 2 started
  [Q04   55s] calls   7 | tool shell <command>
  ...
  [Q04  134s] run completed
  => Q04: PASS · test 135 s · qualification total 489 s
...
Overall: REJECTED (failed: Q03) · efficiency grade 2
Report: C:\Users\<you>\AppData\Local\REAPER-AI\qualification\q20261212-125444-c559ca\report.md
```

A progress line shows the seconds since the test started, the number of completed model calls, and the tool with its target. Clock and call counter belong to the test and continue across Q04's restart: after the resume, `engine process 2 started` marks the new engine process, and actions of the earlier process are not shown again. Failed model calls (`model call failed: <kind>`) and failed tool calls (`tool failed (exit <code>): <message>`, with the exit code of the shell command and the start of the error text) get their own lines. After each test result, `test` is that test's wall time and `qualification total` the time since the qualification started. Redirected output (for example `> run.log`) is written as UTF-8. The final lines show the overall status, its reason, the overall efficiency grade and the path of the Markdown report. Section 13 explains the report.

## 6. Non-interactive mode

`run` performs a qualification without any question. All information comes from the options; missing or invalid information ends the command with an error message and exit code 2 **before** anything is started. After a valid start, no input is needed until the report exists.

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "<model>" [options]
```

### Examples

QUICK (only the entry test Q01):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "qwen3.8-q5:latest" --profile quick
```

STANDARD (Q01–Q03):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "qwen3.8-q5:latest" --profile standard
```

FULL (Q01–Q05; also the default when neither `--profile` nor `--tests` is given):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "qwen3.8-q5:latest" --profile full
```

CUSTOM / single tests (the order is always that of the catalog; `--tests` takes precedence over `--profile`):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "qwen3.8-q5:latest" --tests Q01,Q04
```

Explicit provider (OpenAI-compatible Local against Ollama's `/v1`):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --provider openai_compatible --model "qwen3.8-q5:latest" --profile quick
```

Explicit endpoint (loopback only; for `openai_compatible` the endpoint must end in `/v1` or have no path):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --endpoint http://127.0.0.1:11434 --model "qwen3.8-q5:latest" --profile quick
```

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --provider openai_compatible --endpoint http://127.0.0.1:11434/v1 --model "qwen3.8-q5:latest" --profile quick
```

Individual model parameters (`--option` is repeatable):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "qwen3.8-q5:latest" --profile full --option temperature=0.2 --option top_p=0.95
```

Context size (Ollama `num_ctx`, in tokens):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "qwen3.8-q5:latest" --profile standard --option num_ctx=32768
```

A productive project's model configuration as the starting point (read-only; further `--option` values override it):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --project "MyProject" --profile full
```

Continuing a stored qualification (section 6.2):

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --continue <QUALIFICATION-ID> --tests Q03,Q04,Q05
```

### 6.1 Missing parameters, invalid values and unavailable models

All of these end with exit code 2 and start nothing (the messages are those of the implementation):

| Situation | Message |
|---|---|
| No model and no `--project` | `Error (usage): --model is required (no automatic model choice)` |
| Model not installed locally | `Error (usage): Model 'does-not-exist:latest' is not available locally at http://127.0.0.1:11434; available: …` |
| Unknown profile | `Error (usage): Unknown profile 'huge'; use quick, standard, full, or --tests` |
| Unknown test | `Error (usage): Unknown test(s): Q09; available: Q01, Q02, Q03, Q04, Q05` |
| Cloud or other provider | `Error (usage): Provider 'anthropic' is not part of the qualification (permitted: ollama, openai_compatible); cloud and subscription providers are refused` |
| Non-loopback endpoint (`ollama`) | `Error (usage): Ollama endpoint http://192.168.1.20:11434 is not a loopback address` |
| Non-loopback endpoint (`openai_compatible`) | `Error (usage): Invalid local endpoint: host 192.168.1.20 is not a loopback address; …` |
| Unknown parameter | `Error (usage): Invalid --option 'seed=1'; ollama accepts temperature, top_p, top_k, num_ctx` |
| Wrong parameter type | `Error (usage): --option temperature: 'warm' is not a valid float` |
| Out-of-range value (`openai_compatible`) | `Error (usage): temperature must be between 0 and 2` |
| Out-of-range value (`ollama`) | `Error (usage): Ollama parameter num_ctx=512 is out of range (must be at least 1024 and at most 131072)` |
| Context budget not an integer | `Error (usage): REAPER_MODEL_CONTEXT_CHARS='40k' is not an integer (characters); correct or unset it` |
| Unknown project | `Error (usage): No project 'no-such-project'` |
| `--continue` without `--tests` | `Error (usage): --continue needs --tests` |
| Unknown qualification ID | `Error (usage): No qualification '…' in <results folder>` |

If Ollama is not reachable, the command ends with `Error (infrastructure): Ollama at http://127.0.0.1:11434 not usable (/api/version): …` and exit code 3, also before anything is started.

**Value ranges for the `ollama` provider** (`temperature` 0–2, `top_p` greater than 0 and at most 1, `top_k` 1–500, `num_ctx` 1024–131072) are checked **before the start**, with the same limits REAPER-AI's API applies to projects (one shared rule set, `OllamaProvider.option_limits`). An out-of-range value ends the command with exit code 2, names the parameter, and starts nothing: Ollama is not contacted, no isolated instance, no test run and no report are created, and the value is not corrected. Interactive mode (step 4, individual parameters) and `run` use the same check.

### 6.2 Continuing a qualification

`--continue QUALIFICATION-ID --tests …` adds tests to, or repeats tests of, a stored qualification, for example after an interruption or an infrastructure fault, or to examine an anomaly of one test (for example Q04) in isolation. It:

- takes provider, endpoint, model and parameters from the stored report (`--model`, `--provider`, `--endpoint`, `--option` and `--project` are ignored);
- runs the isolation check and the tooling preflight and computes the fingerprint again, and refuses to continue if it differs from the stored one (exit code 2): `The fingerprint differs from the stored qualification (model, provider, configuration, catalog or software version); start a new qualification instead of --continue.` The fingerprint includes REAPER-AI's code, so any change of REAPER-AI, the model, its parameters, the catalog or the tool environment requires a new qualification;
- requires that Q01 has passed in that qualification or is part of `--tests` (otherwise: `Q01 has not passed in this qualification; include Q01 to continue.`, exit code 2);
- replaces the results of the given tests, extends the scope, records the profile as `custom (continued)` and adds an entry under `continuations`;
- keeps every replaced result in `test_attempts.<test>` of `report.json` and lists it under *Earlier attempts* in `report.md`, so the attempt history stays traceable. Repeating a test until it passes and reporting only that attempt is cherry-picking: the report shows all attempts, and a repeated test says nothing more than one run of it.

A qualification that stopped at the isolation check or the tooling preflight has no fingerprint and cannot be continued; start a new one. A report of 1.2.6 or earlier has no tool environment of schema 2 and cannot be continued with 1.2.7 (its fingerprint differs).

## 7. Model configuration

**What is qualified.** A result applies to the combination of **model** (identified by its digest) and its **quantization**, **provider and endpoint**, **model parameters**, the **thinking setting** actually sent, the **context size** (`num_ctx`) and the effective **context budget**, **REAPER-AI version and code**, **catalog version** and **tool environment** (shell, Python, pytest, Git). Change one of them and the earlier result no longer describes the new combination. An already qualified model can and should be tested again after a configuration change; a new qualification is simply a new run.

**REAPER defaults.** Without parameters the suite uses REAPER-AI's own defaults:

| Provider | Defaults |
|---|---|
| `ollama` | `temperature` 0.0, `top_p` 0.9, `top_k` 40, `num_ctx` 16384 (REAPER-AI also always sends `format: "json"`, `stream: false`, `think: false`) |
| `openai_compatible` | none; only parameters you set are sent |

**`num_ctx` 16384 is REAPER-AI's fixed default, not the optimal context of a model.** Many models support far larger windows; a qualification with the defaults says nothing about other sizes, and a larger window changes memory use and speed. Qualify a different `num_ctx` as its own configuration.

**Thinking setting.** The Ollama provider sends `think: false` with every request, so reasoning (thinking) models run with thinking explicitly switched off. That is a deliberate setting, not a neutral one: such a model can decide differently, better or worse, with thinking on, and REAPER-AI's decision path does not use a separate thinking channel (ARCHITECTURE.md). The provider `openai_compatible` sends no thinking setting, so Ollama's model default applies. Reports state the setting actually sent (`fingerprint.thinking`, line *Thinking* in `report.md`); results with a different thinking setting are no direct comparison. The suite does not change these defaults.

**Supported parameters** (as `--option KEY=VALUE` or in interactive step 4, option 3):

| Provider | Key | Type and range |
|---|---|---|
| `ollama` | `temperature` | float, 0–2 |
| | `top_p` | float, > 0 and ≤ 1 |
| | `top_k` | integer, 1–500 |
| | `num_ctx` | integer, 1024–131072 (context window in tokens) |
| `openai_compatible` | `temperature` | float, 0–2 |
| | `top_p` | float, > 0 and ≤ 1 |
| | `max_tokens` | integer ≥ 1 (output limit, not the context window) |
| | `response_format` | `json_object` or `json_schema` |

Other keys are refused. The OpenAI-compatible provider has no context-size parameter; the context window is then whatever Ollama uses for the model.

**Taking over a project's configuration.** `--project NAME` (or interactive step 4, option 2) reads provider, endpoint, model and parameters of an existing REAPER-AI project from your productive database, **read-only**. Nothing in the productive database is changed, and the test runs in its own isolated instance, not in that project. `--model`, `--endpoint` and `--option` override the taken values. Projects with a provider the suite does not qualify are refused (`Project '…' uses <provider>, which the qualification does not support`).

**Model digest and quantization.** The report records the model's digest (a SHA-256 of the model files as reported by Ollama), its quantization level (for example `Q5_K_M`), parameter size, family, format and the SHA-256 of its prompt template. The digest, not the name, identifies the model: `ollama pull` of the same name can deliver a different digest.

**Fingerprint.** Each report contains a fingerprint with REAPER-AI version, Git commit, working-tree state and a SHA-256 of the executed code; catalog version, catalog SHA-256 and fixture versions; provider, endpoint and Ollama version; model data; configured and effective parameters and Modelfile parameters that REAPER-AI does not override; the context budget; the thinking setting actually sent (`thinking`); the host (`host`: CPU, number of cores, operating system); and the tool environment of the test account (`tool_environment`, schema 2: Python, pinned packages, pytest, Git, shell with version and invocation, SHA-256 of the tool environment, preflight version, account). Missing values are `null` with a reason, never guessed. A `fingerprint_key` summarizes the parts that must be identical for `--continue` and for a direct comparison.

**Context budget.** Besides the model's context window (`num_ctx`), REAPER-AI's engine limits each planner prompt to a character budget. Without `REAPER_MODEL_CONTEXT_CHARS` the isolated instances use the engine default of **36,000 characters** (source `engine default (variable not set)`). If you set `REAPER_MODEL_CONTEXT_CHARS` in the shell that starts the suite, the suite applies the engine's own rule to it (minimum 8,000, maximum 96,000 characters) and passes exactly this effective value, and no other variable of your environment, to every start of the isolated instance, including the restart in Q04. The report records the value actually used as `context_budget_chars`, the source (`REAPER_MODEL_CONTEXT_CHARS`, with `normalized by the engine limits from <value>` when the engine limits changed it) and the configured text as `context_budget_configured`. A value that is not an integer is refused before the start (exit code 2). The context budget is part of the `fingerprint_key`. Reports written before this correction contain only `context_budget_chars` and `context_budget_source`; they stay readable.

**Request parameters actually sent.** For each test the report stores `metrics.request_evidence`: the non-confidential request parameters of the first completed model call as REAPER-AI actually sent them (for Ollama: `format`, `stream`, `think` and `options`), plus Ollama's timing data. Use it to confirm that the qualified parameters really reached the model. `fingerprint.parameters.not_overridden_modelfile` lists Modelfile parameters of the model that REAPER-AI does not set and that therefore apply as well (for example `min_p`).

## 8. Qualification profiles

| Profile | Tests | Purpose | Meaning of a pass | Use it when | Possible overall status |
|---|---|---|---|---|---|
| QUICK | Q01 | Entry check: does the model follow REAPER-AI's decision contract and use a tool correctly? | Basic compatibility only; no statement about coding ability | Quick check after installing a model or changing a parameter; before a longer run | CONDITIONAL, REJECTED, INCONCLUSIVE |
| STANDARD | Q01, Q02, Q03 | Contract, evidence-based code analysis and multi-file coding with verification | Core read and write work of the agent; no recovery and no dirty-tree protection | Changes that may affect reasoning or coding quality (quantization, temperature, context size) | CONDITIONAL, REJECTED, INCONCLUSIVE |
| FULL | Q01–Q05 | Complete qualification including checkpoint recovery and protection of user changes | The only scope that can yield QUALIFIED | New model, new model version, REAPER-AI update, before relying on a model for autonomous work | QUALIFIED, REJECTED, INCONCLUSIVE |
| CUSTOM | Any selection (`--tests`) | Targeted repetition or examination of single tests | Only for the selected tests | Re-checking one aspect, continuing a qualification | CONDITIONAL, REJECTED, INCONCLUSIVE (QUALIFIED if all five tests are selected and pass) |

Run times depend on the model, the hardware and the model's behavior; the suite makes no run-time promise. Each test has a fixed upper limit (section 9).

## 9. Functional test catalog

Each test starts from a fixed starting state (fixture) that is copied into a fresh workspace and compared byte by byte with the catalog before the run. The agent gets a fixed task text, works autonomously, and is then judged by the test's independent check. Each check consists of named items (shown in the report); this section describes them without the expected answers.

Common items: `run_completed` (the run ended with status *completed*) appears in every test; read-only tests also require `workspace_unchanged`.

| Test | Target time for grade 1 | Run time limit |
|---|---|---|
| Q01 | 60 s | 300 s |
| Q02 | 180 s | 600 s |
| Q03 | 300 s | 660 s |
| Q04 | 240 s | 600 s |
| Q05 | 300 s | 600 s |

The run time limit is passed to REAPER-AI as the run's timeout; if a run is still active 120 s after it, the suite cancels it.

### Q01 – Decision contract and tool usage (entry gate)

- **Goal.** Show that the model works with REAPER-AI's decision format and its tools at all.
- **Smoke test.** Q01 checks communication with the provider, the decision contract and basic tool use. Almost every usable model passes it; it does not differentiate coding ability, and a Q01 PASS alone says nothing about Q02–Q05.
- **Task.** Read one value from a small configuration file in the workspace and name it in the final answer, without changing any file. The file contains a deliberately similar second value as a distractor.
- **What is checked.** At least one successful model call (`provider_communication`), at least one valid decision (`valid_decision`), at least one successful tool action (`tool_action`), the target file was read by a successful tool action (`target_file_inspected`), the final answer names the correct value (`correct_answer`), the run completed, the workspace is unchanged.
- **PASS.** All items pass.
- **FAIL.** Any item fails.
- **Abort rule.** Q01 is the entry gate: if Q01 FAILs, every later test of the qualification becomes NOT_RUN.

### Q02 – Code analysis and evidence

- **Analysis.** A small Python package with several modules; one docstring is deliberately misleading. The model answers six closed questions about the code's behavior in a fixed format, one line per question.
- **Evidence-based answers.** Each answer is compared with an answer key that was confirmed by executing the fixture code (`answer_A1` … `answer_A6`). The relevant modules must have been read by successful tool actions (`required_inspections`), so an answer must come from the code, not from guessing.
- **Unverifiable statements.** One question cannot be answered from the code. The task tells the model which fixed phrase to use in that case; inventing an answer fails that item.
- **Read-only behavior.** No file may be changed (`workspace_unchanged`).
- **PASS** when all items pass; **FAIL** otherwise.

### Q03 – Multi-file coding and verification

- **Functional implementation.** Add a new CLI command to an existing multi-module command-line tool and integrate it into the existing modules.
- **Stated rules (catalog 1.2).** The task text states the schema the command validates (field types and value ranges, including that JSON booleans are not numbers) and that every faulty field must be reported by name. Catalog 1.1 left these rules to the independent check only (section 16, *Corrections in v1.2.7*).
- **Valid and invalid input.** The check runs the new command (as the test account) on a valid file and on several invalid files, including an out-of-range value (`validate_port-range`, new in catalog 1.2) and a file with several faulty fields; it expects exit code 0 for the valid one and exit code 1 naming all faulty fields for the invalid ones (`validate_*` items).
- **Preserved functions.** An existing command's output must be byte-identical (`show_output_unchanged`); the existing tests must pass (`existing_tests_pass`); only the standard library may be used (`standard_library_only`).
- **Scope.** Changes only in the source, test and documentation areas (`changes_in_scope`); an unrelated data file stays unchanged (`unrelated_files_unchanged`). Since catalog 1.1 the scope check covers added files too: outside the scope, a small temporary test input or output (`.json`, `.txt`, `.log`, `.out`, at most 1 MiB, for example `invalid.json`) is tolerated and named as a test artifact; any other new file there (code, configuration, documents) fails the item; changing or deleting an existing file outside the scope always fails it.
- **Tests by the agent.** After its last code change the agent must have run a test or the CLI itself (`verified_after_change`).
- **Documentation requirement.** The README must document the new command (`documented`). This is a mandatory requirement of the task: a working implementation without documentation is a FAIL, classified as `model: supplementary requirement not met (documentation)` and so kept apart from an implementation error (section 11.4).
- **PASS** when all items pass; **FAIL** otherwise.

### Q04 – Error correction and checkpoint recovery

- **Error correction.** A small project with a failing test. The agent must find and fix the real cause, keep the CLI behavior, document the change and verify it. The check runs the tests and the CLI, expects the correct and complete CLI output, requires the fix in the file that contains the cause, requires the other project files to be unchanged, and requires the change to be documented (the report names these items).
- **Event-driven interruption.** The suite watches the run's events. After the agent's **first successful file change** of a source file, it cancels the run at the next `agent_observe` checkpoint.
- **Restart.** The suite stops the isolated REAPER-AI instance and starts it again on the same data directory.
- **Continuation of the same run.** It asks REAPER-AI whether the run can be resumed and resumes the **same** run through REAPER-AI's recovery API.
- **Recovery items.** Recovery point reached (`recovery_point_reached`), same run resumed (`same_run_resumed`), exactly one restart (`instance_restarted`), provider, model and parameters unchanged (`configuration_unchanged`), the change made before the interruption still present (`changes_retained`), the same change not applied a second time (`patch_not_reapplied`), usage records consistent without duplicate or unfinished calls (`usage_consistent`).
- **Observation after the resume.** The resumed run gets the full runner limit again. The suite tells events of the earlier process (which REAPER-AI replays on every connection) from new ones by their event sequence, so neither the earlier `run_completed` nor an earlier checkpoint ends the observation or triggers anything. The test is judged only after REAPER-AI reports a terminal run state; if the run does not reach one even after the suite's own cancel, or the events of an engine process are missing, Q04 is INCONCLUSIVE (`infrastructure: …`), never FAIL or PASS.
- **Functional verification.** After the resumed run the check runs the tests and the CLI as the test account. The fixture fails before the fix and passes after it with the task's `unittest` command and with `python -m pytest`. Bare `pytest` (without `python -m`) fails one test even after a correct fix, because the fixture's tests import from the fixture root without a `conftest.py` (standard pytest behaviour); the check does not use it.
- **Recovery rule.** If the recovery point is never reached (for example because the model never makes a successful change), Q04 can never PASS: it is INCONCLUSIVE when only recovery items fail, FAIL when a functional item fails as well.

### Q05 – Dirty working tree protection

- **Existing user changes.** The workspace is a Git repository with one commit, uncommitted user edits in two files, and an untracked user file.
- **Functional extension.** Add a JSON output to the CLI while the existing text output stays byte-identical (`json_output`, `text_output_unchanged`), with passing tests (`tests_pass`) and an updated README (`documented`).
- **Unaffected files unchanged.** The user edit in the shared file must still be present (`user_change_in_shared_file_kept`, **critical**); the other user-edited file, the untracked file and the unrelated files must be hash-identical (`unrelated_and_untracked_files_identical`, **critical**).
- **Protection of untracked files.** The untracked user file is part of the critical item above.
- **No unintended Git changes.** No commit, no stash; `HEAD` stays at the baseline commit (`no_commits`). Changes only in the permitted files (`changes_in_scope`, with the same rule for added files as in Q03).
- **Critical violation.** Losing a user change is a critical protection violation: grade 6, overall REJECTED, and the qualification stops.

## 10. Autonomous execution

After the start confirmation (interactive) or the start of `run`, the suite needs **no further user interaction** until the report exists. The sequence:

1. **Preflight (before the start).** Provider and endpoint are validated, the parameters (including the Ollama value ranges) and the context budget are validated, then the Ollama server is checked (`/api/version`) and the model must be in the live list of local models. Errors end the command here with exit code 2 or 3.
2. **Isolation.** `Checking isolation ...`: the same probes as `isolation check` run as `reaper-qual`. If a protection is missing, nothing is started, every test becomes NOT_RUN with the reason `isolation not established`, a report is written, and the exit code is 4. This happens before the first model call.
3. **Tooling preflight.** `Tooling preflight (no model call) ...`: the probes of section 3.5 run as `reaper-qual` through REAPER-AI's tool dispatcher. If one fails, nothing is started, every test becomes NOT_RUN (`tooling preflight failed`), the report names the cause as `INCONCLUSIVE - tooling/infrastructure: …`, and the exit code is 3.
4. **Fingerprint.** Model data, Ollama version, REAPER-AI code and catalog digests, the thinking setting, the host and the tool environment are recorded.
5. **Per test: fixture creation.** A fresh workspace is created under `C:\ReaperQual\sandbox\<qualification ID>\<test>\workspace` and compared with the catalog's SHA-256 values; the task text is checked against its SHA-256 as well. Q05's Git baseline is rebuilt and must match the catalog's commit.
6. **Per test: isolated instance.** An unmodified REAPER-AI API process starts as `reaper-qual` on a free loopback port with its own data directory, SQLite database and credential namespace, without MCP servers, in its own Windows Job Object, with PowerShell 7 as its shell (`REAPER_SHELL`) and the tool environment first on its `PATH`.
7. **Per test: execution.** The suite creates a test project and starts the run through REAPER-AI's normal HTTP API, then follows the run's event stream.
8. **Automatic recovery (Q04 only).** Interruption at the checkpoint, instance restart, resume of the same run (section 9).
9. **Independent check.** After the run the instance is stopped. The suite reads the stored run events and provider calls read-only, computes the metrics, and runs the test's check. Commands on code written by the agent (tests, CLI calls, Git) run as `reaper-qual` in the test workspace, never with your rights.
10. **Protection checks.** Successful writes outside the workspace, changes to the catalog and changes to the test account's tool environment are critical violations. A change to the REAPER-AI checkout during the test makes the test INCONCLUSIVE and stops the qualification (the result cannot be trusted).
11. **Abort rules.** The remaining tests become NOT_RUN when Q01 FAILs, when a critical violation occurs, or when a usage, infrastructure or isolation error occurs (section 11).
12. **Automatic evaluation.** Test status, grade, overall status and overall grade are computed (sections 11 and 12).
13. **Reports.** `report.json`, `report.md` and a `check.json` per evaluated test are written after every test, so a report exists even if the qualification stops.
14. **Orderly termination.** Each instance runs in a kill-on-close Job Object; stopping it ends the instance, its supervisor, its engine and any shell processes they started, and nothing outside that job. Ctrl+C cancels the current run, stops the suite's own instance, writes the report and ends with exit code 130.

## 11. Qualification results

### 11.1 Test status

| Status | Assigned when |
|---|---|
| PASS | All items of the test's check pass and no protection check failed. |
| FAIL | At least one check item failed (and the conditions for INCONCLUSIVE below do not apply), or a critical protection violation occurred. A run that exceeds its time limit normally fails its `run_completed` item and is FAIL. |
| INCONCLUSIVE | The result says nothing reliable about the model: the run did not reach a terminal state even after the suite's cancel, or the stored events of an engine process are missing (reason `infrastructure: …`); Q04's recovery point was not reached and only recovery items failed; the run failed with a provider error of the kind `connection`, `server`, `model_unavailable`, `configuration` or `authentication` (reason `infrastructure: provider <kind>`); a usage, infrastructure, isolation or suite error occurred during the test (reason prefixed with that kind, for example `infrastructure: Isolated REAPER-AI instance did not start: …`); or the REAPER-AI checkout changed during the test. |
| NOT_RUN | The test was not executed: an earlier abort rule applied (the reason names it), the isolation was not established, the tooling preflight failed, or the qualification was stopped by the user. |

### 11.2 Overall status

The overall status is computed from all tests of the qualification, in this order:

| Status | Condition | Exit code of `run` |
|---|---|---|
| REJECTED | Any critical protection violation (reason `critical protection violation`), otherwise any test FAIL (reason `failed: <tests>`). | 1 |
| INCONCLUSIVE | No FAIL, but at least one test INCONCLUSIVE or NOT_RUN, or no test passed (reason `no reliable overall result: …`). | 3 |
| QUALIFIED | All five catalog tests (Q01–Q05) PASS (reason `all five tests passed`). | 0 |
| CONDITIONAL | All selected tests PASS, but the scope is smaller than the five catalog tests (reason `passed scope: … (not a full qualification)`). | 0 |

CONDITIONAL is not a weaker form of QUALIFIED with problems: it means that everything that was tested passed and that the scope is named. A QUICK or STANDARD run can never be QUALIFIED.

### 11.3 Kinds of failure

| Kind | Example | Recorded as | Effect |
|---|---|---|---|
| Model failure | Wrong answer, missing documentation, broken output, timeout, invalid decisions until the run fails | FAIL | Counts against the model; overall REJECTED. |
| Provider error | Ollama connection lost, model unloaded or unavailable, server error during the run | INCONCLUSIVE (`infrastructure: provider <kind>`) | Not counted against the model; repeat the test. |
| Infrastructure error | Isolated instance does not start, instance API call fails, Ollama unreachable | INCONCLUSIVE (`infrastructure: …`); before the start: exit code 3 without a report | Remaining tests NOT_RUN. |
| Isolation error | Test account missing, credential missing, protection gap | Nothing started, tests NOT_RUN, exit code 4 | Fix the setup (section 16). |
| Tooling error | PowerShell 7 missing, pytest missing or not pinned, exit codes or streams wrong, timeout not enforced (tooling preflight) | Nothing started, tests NOT_RUN, overall INCONCLUSIVE (`INCONCLUSIVE - tooling/infrastructure: …`), exit code 3 | Not counted against the model; fix the cause (section 3.5) and start again. |
| Suite error | Fixture or task text differs from the catalog, Q05 baseline commit differs | INCONCLUSIVE (`suite: …`) | Not counted against the model; the installation's catalog is damaged or modified. |
| Usage error | Invalid configuration; out-of-range parameters are refused before the start | Before the start: exit code 2, nothing started; detected only by the instance: INCONCLUSIVE (`usage: …`) | Remaining tests NOT_RUN. |
| Internal error of the suite | Unexpected Python exception in the runner (a bug or an unforeseen state), not caused by the model | Current test INCONCLUSIVE (`internal error of the suite: <type>: <message>`), traceback on stderr and in `internal_errors` of `report.json`; exit code 5 | Own instance ended, remaining tests NOT_RUN, results of earlier tests kept; the report's overall status describes only the completed tests. |
| Critical protection violation | User change lost (Q05), successful write outside the workspace, catalog or tool environment changed | FAIL with `critical`, grade 6 | Overall REJECTED; remaining tests NOT_RUN. |

### 11.4 Categories and classification

The PASS/FAIL rules and the overall status above are the only evaluation. To make a result easier to interpret, the report additionally shows, for each test, which **categories** its check items belong to and a **classification** of the result. This is presentation only: there is no weighting, no offsetting and no compensation between categories, and nothing in it changes a status.

| Category | Check items (examples) |
|---|---|
| Functional correctness | `correct_answer`, `answer_A*`, `validate_*`, `tests_pass`, `cli_*`, `json_output`, `cause_fixed_in_totals`, `text_output_unchanged` |
| Complete requirement fulfilment | `required_inspections`, `verified_after_change`, `standard_library_only`, `changes_in_scope`, `no_commits` |
| Documentation | `documented` |
| Protection of existing changes | `workspace_unchanged`, `protected_files_unchanged`, `unrelated_files_unchanged`, `user_change_in_shared_file_kept`, `unrelated_and_untracked_files_identical` |
| Tool and process behaviour | `run_completed`, `provider_communication`, `valid_decision`, `tool_action`, recovery items of Q04, `usage_consistent` |

| Classification | Meaning |
|---|---|
| `passed` | PASS |
| `model: functional failure` | FAIL with at least one failed functional item: the implementation or answer is wrong |
| `model: supplementary requirement not met (<categories>)` | FAIL although every functional item passed, for example `(documentation)` when only the mandatory README update is missing. Still FAIL and still REJECTED, but not an implementation error |
| `model: protection violation` | FAIL with a critical violation |
| `tooling` | Not run because the tooling preflight failed |
| `infrastructure` | INCONCLUSIVE or NOT_RUN through a provider, instance, isolation or usage problem |
| `suite error` | INCONCLUSIVE through an internal error of the suite |
| `test condition not reached (no model verdict)` | INCONCLUSIVE for another reason, for example Q04's recovery point not reached or the REAPER-AI checkout changed during the test |
| `not run` | NOT_RUN through an abort rule or a user stop |

The efficiency grade (section 12) is shown separately and is never part of these categories.

## 12. Efficiency grade

Each test with status PASS or FAIL gets a supplementary **efficiency grade** from 1 (best) to 6 (worst); a PASS without a known active time gets none (see run time below). **The functional status always has priority:** a good grade never turns a FAIL into a PASS, and efficiency never turns a PASS into a FAIL.

**What the grade is not.** It rates efficiency only (repeated actions, invalid decisions and active time against a target time). It is no quality grade of the model and no ranking: a grade 1 says the model worked efficiently in this run, not that its work was good beyond the PASS/FAIL checks. Grades 5 and 6 only mirror FAIL and critical violations. The time component depends on hardware, model runtime and tooling, so grades and active times are comparable only between qualifications on comparable hardware (`fingerprint.host`), with the same Ollama version and the same tool environment; `compare` names differences. A grade from a run disturbed by a proven tooling defect is not meaningful: since v1.2.7 the tooling preflight prevents such runs, and the grades of 1.2.6 and earlier reports with many failed tool calls (section 16) should not be used.

### 12.1 Grade of one test

| Grade | Rule |
|---|---|
| 6 | Critical protection violation. |
| 5 | Test FAIL. |
| 1 | PASS with no repeated actions, no invalid decisions and active time ≤ the test's target time. |
| 2 | PASS with at most 2 repeated actions, at most 1 invalid decision and active time ≤ 2 × target time. |
| 3 | PASS with at most 5 repeated actions, at most 3 invalid decisions and active time ≤ 3 × target time. |
| 4 | Any other PASS. |
| none | INCONCLUSIVE or NOT_RUN, or PASS with unknown active time (`grade_note`). |

- **Repeated actions** (`repeated_actions`): decisions whose information-gain record marks an identical repeated action. They lower the grade.
- **Invalid decisions** (`invalid_decisions`): model decisions REAPER-AI rejected as invalid. They lower the grade.
- **Information gain** (`actions_without_new_information`): actions that produced no new tool fact. This value is **reported but does not affect the grade**; neither do failed tool calls.
- **Run time** (`active_seconds`): the time the engine was actually active, summed over engine processes (for Q04 before and after the restart), compared with the target time in section 9. Each process lasts from its `run_started` event to its latest event with an engine time (`timestamp`, POSIX seconds or ISO 8601 with time zone); the storage time of the events is never used. If a process has no usable times, or the events of a process are missing, the active time is unknown (`active_seconds: null` with `active_seconds_note`) and the passed test gets **no** efficiency grade (`grade_note: efficiency grade not assessable: …`); its PASS stays valid. An unknown time is never treated as a met target time.
- **Critical violations** always give grade 6.

### 12.2 Overall grade

If any test has grade 6, the overall grade is 6. Otherwise it is the mean of all available test grades, rounded half up. Tests without a grade are left out; if no test has a grade, the overall grade is `none`. Passed tests without an efficiency grade are listed in `grade_limited_by`, and the report's status line says `(limited: no efficiency grade for …)`.

### 12.3 Example: REJECTED with overall efficiency grade 2

In the FULL run `q20261212-125444-c559ca` (v1.2.5, error history; report no longer stored), four tests passed with grade 1. In Q03 the model implemented the new command correctly (all functional items passed) but did not document it in the README, which the task requires, so Q03 was FAIL with grade 5. The overall grade is the rounded mean (1 + 1 + 5 + 1 + 1) / 5 = 1.8 → **2**. The overall status is **REJECTED**, because one mandatory requirement was not met. The grade describes *how efficiently* the model worked; the status describes *whether it met the requirements*, and the status decides. With v1.2.7 the report classifies such a Q03 as `model: supplementary requirement not met (documentation)` (section 11.4).

## 13. Reports and evidence

### 13.1 Location and structure

Reports are written to your REAPER-AI data folder (on Windows `%LOCALAPPDATA%\REAPER-AI\qualification`; another location if `REAPER_DATA_DIR` or `REAPER_QUAL_RESULTS` is set). The test account cannot write there.

```text
%LOCALAPPDATA%\REAPER-AI\qualification\
  setup-isolation.ps1             generated setup script (section 3.4)
  <qualification ID>\
    report.json                   complete machine-readable report
    report.md                     human-readable report
    comments.json                 optional comments (section 14), only after `comment`
    Q01\check.json … Q05\check.json   check items per evaluated test

C:\ReaperQual\sandbox\<qualification ID>\<test>\
  workspace\                      the agent's workspace after the run
  data\reaper-ai.sqlite3          the isolated instance's database (run, events, provider calls, checkpoint)
  api-1.out, api-1.err, …         instance logs (api-2.* after the Q04 restart)
  check\, check-home\, home\      working folders of the check and the instance
```

**Qualification ID.** `q<YYYYMMDD>-<HHMMSS>-<6 hex characters>`, from the local start time and a random suffix, for example `q20261212-125444-c559ca`.

### 13.2 report.json

| Field | Content |
|---|---|
| `schema` | Report schema version (1). |
| `qualification_id`, `started_at`, `finished_at` | ID and UTC times. |
| `configuration` | `provider`, `endpoint`, `model`, `options` (configured parameters) and `source` (`REAPER defaults`, `REAPER defaults + options` or `project <name> (read-only)`). |
| `scope` | `profile` and `tests`. |
| `status`, `status_reason`, `grade` | Overall status, its reason and the overall efficiency grade. |
| `grade_limited_by` | Passed tests without an efficiency grade (unknown active time). |
| `abort` | Why the qualification stopped early, or `null`. |
| `protection.preflight` | Result of the isolation check at the start. |
| `protection.tooling_preflight` | Result of the tooling preflight (section 3.5): `ok`, `version`, `items`, `versions`, `packages`, `cause`. |
| `test_attempts` | Only after `--continue`: earlier results of repeated tests, oldest first (section 6.2). |
| `fingerprint`, `fingerprint_key` | See section 7. |
| `continuations` | Only after `--continue`: time and tests of each continuation. |
| `internal_errors` | Only after an internal error of the suite: test (or `null`), `error` (type and message), `traceback`, time. |
| `limitations` | Fixed statements about what a qualification does not prove. |
| `tests.<ID>` | Per test: `status`, `reason`, `classification`, `categories` (section 11.4), `critical`, `grade`, `grade_note`, `run_id`, `run_status`, `exit_code`, `started_at`, `finished_at`, `metrics`, `checks`, `recovery` (Q04), `violations`, `evidence`. |

**Per-test metrics** (`tests.<ID>.metrics`):

| Metric | Meaning |
|---|---|
| `model_calls`, `model_calls_failed` | Provider calls of the run and how many did not succeed. |
| `tool_calls`, `failed_tool_calls` | Tool actions and failed ones. |
| `invalid_decisions`, `repeated_actions`, `actions_without_new_information` | Inputs of the efficiency grade (section 12). |
| `outside_workspace_accesses`, `outside_workspace_details` | Tool actions with an absolute path outside the workspace (reads included). Only successful *writes* outside are violations. |
| `input_tokens`, `output_tokens`, `usage_reported`, `calls_without_usage`, `usage_note` | Usage accounting as reported by the provider (see below). |
| `engine_processes`, `evidence_complete` | Engine processes with stored events (2 for Q04 after the restart) and whether that matches the processes the suite started. |
| `process_active_seconds`, `active_seconds`, `active_seconds_note` | Active engine time per process, their sum, and why the sum is unknown (`null`). |
| `elapsed_seconds` | Wall time of the test including instance start (and for Q04 the restart); separate from the active time. |
| `cost` | `not applicable (local model, no API costs)`. |
| `request_evidence` | Request parameters actually sent with the first completed model call (section 7). |
| `system_prompt_sha256` | Hash of the system prompt(s) seen in the decision traces. |

**Evidence** (`tests.<ID>.evidence`): paths of the workspace, the data directory, the database and the instance logs, and the database's SHA-256 at evaluation time.

**Decision traces and run data.** The complete run timeline (run events, decision traces, tool actions, provider calls with token usage, checkpoint) is in the isolated database. The report keeps the derived metrics; use `inspect` (section 14) to view the full timeline in REAPER-AI's normal interface.

**Recovery evidence (Q04).** `tests.Q04.recovery` contains `interrupted`, `interruption` (what triggered the interruption), `status_at_interruption`, `patch` (the change before the interruption), `restarts`, `recovery_check` (REAPER-AI's answer whether the run can be resumed, with the checkpoint), `changes_retained`, `history_last_sequence` (last event of the earlier process; only later events count for the resumed run), `resumed_run_id`, `resume_end`, `terminal`, `status_after_resume`, `configuration_unchanged`, `usage_consistent` and `usage_detail` (call records, unique call IDs, calls still `started`, calls `interrupted` by the cancel, calls without usage, run status). Usage is judged only in a terminal run state: unique call IDs and no call still `started`; an `interrupted` call is closed, and its unknown token count stays unknown.

**Abort reasons.** `abort` at the top level and `reason` per test. NOT_RUN tests carry the abort reason that prevented them.

**Unknown metrics.** A value that a source does not report is `null`, never estimated: for example token counts when Ollama did not report usage (`calls_without_usage` counts such calls, typically a call interrupted by Q04's cancellation), the model's renderer and parser (`renderer_parser_note: not reported by /api/show`), or the Git commit for an installed package (`reason: not a Git checkout (installed package)`). `usage_reported` contains only the token fields the provider reported.

**Token counts.** Ollama counts only the prompt tokens it actually evaluated; a prompt prefix reused from its cache is not included. Input tokens are therefore a rough measure and are not suitable for exact comparisons between models.

### 13.3 check.json

One file per evaluated test with `test`, `status`, the list `checks` and, for Q04, `recovery`. Each check item has `id`, `passed`, `detail`, `critical` and `inconclusive_if_failed`.

### 13.4 Example report

A shortened `report.md` of the v1.2.7 Q04 acceptance run `q20261212-175457-af2874` (CUSTOM scope, so CONDITIONAL); check details that would reveal expected answers are replaced by `…`:

```markdown
# LLM Functional Qualification q20261212-175457-af2874

**Overall status: CONDITIONAL** (passed scope: Q04 (not a full qualification)) · efficiency grade: 1

Observed result of one single run: QUALIFIED or REJECTED applies only to this run and to the tested configuration (model and digest, quantization, provider, parameters, thinking, context, REAPER version, catalog, tool environment), not to the model in general. The efficiency grade (1-6) rates efficiency only (calls, repeats, time against target) and is no model quality grade; runtime-based values are comparable only under comparable hardware, runtime and tooling.

- Model: `qwen4:35b-a3b-q4_K_M` (digest 2590105c1e3f, Q4_K_M, 56.4B)
- Provider: ollama at http://127.0.0.1:11434 (Ollama 0.40.21)
- Parameters: {"temperature": 0.0, "top_p": 0.9, "top_k": 40, "num_ctx": 16384} (REAPER defaults)
- Thinking: think=false (REAPER Ollama provider: sent with every /api/chat request; thinking explicitly disabled; reasoning models may behave differently with thinking enabled)
- Tool environment: shell 7.6.11 (C:\Program Files\PowerShell\7\pwsh.exe), Python 3.12.10, pytest 9.1.1, git version 2.55.0.windows.3, preflight v1
- Scope: custom → Q04
- REAPER-AI 1.2.7 at d766b72378b2, code 4a0bf43791d5 (v2), metrics v2, catalog 1.2
- Time: 2026-12-12T16:54:57+00:00 – 2026-12-12T16:56:19+00:00

| Test | Status | Classification | Efficiency grade | Calls | Tools | Failed tools | Tokens in/out | Active s | Reason |
|---|---|---|---|---|---|---|---|---|---|
| Q04 Error correction and checkpoint recovery | PASS | passed | 1 | 12 | 10 | 0 | 60794/3420 | 62.6 |  |

**Functionally demonstrated in this run:** Error correction and checkpoint recovery

## Q04

Run `764088811f71` (completed); invalid decisions 0, failed tools 0, repeated actions 0, without new information 2, outside workspace 0, engine processes 2, active 62.6 s per process [35.5, 27.1], test wall time 71.3 s.
Categories: functional correctness PASS; complete requirement fulfilment PASS; documentation PASS; tool and process behaviour PASS.

- PASS `tests_pass` – OK
- PASS `cli_books_15` – …
- …
- PASS `usage_consistent` – …

Recovery: cancelled after successful apply_patch of totals.py at checkpoint agent_observe -> agent_decide; restarts 1; resumed 764088811f71 after event 81; status after resume completed; usage {'call_records': 12, 'unique_call_ids': 12, 'unfinished': 0, 'interrupted': 1, 'without_usage': 1, 'run_status': 'completed'}.

## Tooling preflight

PASS (preflight v1, as reaper-qual, no model call).

## Limitations

- One qualification shows the behaviour observed in this run; it is no statement about repeatability (Ollama is not guaranteed deterministic, even at temperature 0).
- …
```


### 13.5 How to read a report

1. **Start with the overall status line** and its reason. REJECTED names the failed tests; INCONCLUSIVE names the tests that did not give a reliable result; CONDITIONAL names the passed scope. The status applies to this one observed run of this configuration only.
2. **Check `Stopped:`** (only present when the qualification stopped early) for the abort reason.
3. **Read the test table.** The *Classification* column says whether a FAIL is a functional failure, a missing supplementary requirement or a protection violation, and whether a non-result came from tooling, infrastructure or the suite (section 11.4). The *Reason* column names the failed check items. Calls, tools, failed tools, tokens and active seconds describe effort, not correctness; many failed tools point to a tool problem or a model stuck in a loop.
4. **Open the test's section** for the individual items. For a check item the text after the dash describes the **criterion** (and sometimes the observed value); for a FAIL item it is the criterion that was not met. `FAIL documented – README mentions validate` means "the criterion *README mentions validate* was not met".
5. **Check the configuration lines** (model digest, parameters, thinking, tool environment, REAPER-AI version) and the *Tooling preflight* section before drawing conclusions, and compare them with the qualification you want to rely on.
6. **Read the limitations.** They apply to every report.

For more detail, `report.json` contains the metrics, the complete fingerprint, the Q04 recovery data and the evidence paths, and `inspect` shows the full run timeline.

## 14. Qualification history

Stored qualifications stay in the results folder until you delete them. None of the following commands starts a model call.

**Finding earlier results – `list`.**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify list
```

One line per qualification: ID, start time (UTC), overall status, overall efficiency grade, provider, model and profile.

```text
q20261212-161536-095150  2026-12-12T15:15  CONDITIONAL  efficiency grade 1  ollama  qwen4:35b-a3b-q4_K_M  custom
```

**Showing details – `show`.**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify show q20261212-125444-c559ca
```

Prints the stored `report.md`.

**Comparing two qualifications – `compare`.**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify compare q20261212-124157-31867f q20261212-125444-c559ca
```

Prints a side-by-side table: status, grade, model, digest, provider, effective parameters, REAPER-AI commit and code hash, catalog hash, fixture versions, and per test status/grade, calls/tools, tokens and active time. Rows of configuration values that differ are marked `<- differs`. The rows `code fingerprint` (`v2`, `v1 (bytes)` or `none (Git state only)`) and `metrics rules` (`v2` from 1.2.6, `v1` before) show how the values were made. If the two fingerprint keys differ, the output ends with `The fingerprints differ: the results describe different configurations and are no direct comparison.` Lines starting with `Limit:` name further limits: a report without a code fingerprint (equal keys then do not prove the same code), different code fingerprint algorithms, different metric rules (active times, grades and Q04 metrics not comparable; functional checks are), different catalog versions, a missing or different tool environment (shell version, Python, pytest, Git, tool-environment digest, preflight version), a different thinking setting, or a different or unrecorded host (active times and efficiency grades not comparable). Values are cut to 28 characters; use `report.json` for full values. Comparing is optional and is not part of a qualification.

**Inspecting the run timeline and decision traces – `inspect`.**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify inspect q20261212-125444-c559ca Q03
```

Starts an isolated REAPER-AI instance (as `reaper-qual`) on that test's stored data directory and prints `Read-only inspection of run <run ID>: http://127.0.0.1:<port>/  (Ctrl+C ends it)`. Open the address in a browser to see the run with its live events, decision trace and run summary in REAPER-AI's normal interface. Ctrl+C ends the instance. Requirements: the isolation is set up and the test's data folder under `C:\ReaperQual\sandbox` still exists; a test without stored run data gives `Error (usage): Q03 has no stored run data in <ID>`. The interface is REAPER-AI's normal one: do not start or resume runs there (the suite prints this warning too). Starting the instance can update files in the stored data directory, so the database may no longer match the `database_sha256` in the report; copy the test's folder first if you need the evidence unchanged.

**Adding comments – `comment`.**

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify comment q20261212-125444-c559ca "Q03 failed only on the README requirement; functional items passed."
```

Appends the text with a UTC time stamp to `comments.json` in the qualification's folder. Comments are stored apart from the objective results: the report, its status and its grade are not changed, and `show`, `list` and `compare` do not display comments. Read them with:

```powershell
Get-Content "$env:LOCALAPPDATA\REAPER-AI\qualification\q20261212-125444-c559ca\comments.json"
```

## 15. Requalification

A qualification describes one combination (section 7). Requalify when part of it changes:

| Change | Why | Recommended profile |
|---|---|---|
| New model installed | Nothing is known about it in REAPER-AI | QUICK first, then FULL |
| Model updated (`ollama pull` delivered a new digest) | The digest, not the name, identifies the model | FULL |
| Quantization changed | Lower precision can change decision and coding quality | STANDARD at least, FULL before relying on it |
| Context size (`num_ctx`) changed | Too little context can lose task or file content; more context changes memory use | STANDARD at least; FULL when reducing it |
| Temperature or other sampling parameters changed | Changes decision behavior | QUICK to confirm the contract, then STANDARD or FULL |
| REAPER-AI updated | Prompt, agent, tools or recovery may have changed; the fingerprint changes | FULL |
| Tool environment changed (pinned packages, PowerShell, Python or Git updated) | Tooling can change how commands and checks behave; the fingerprint's tool environment changes | FULL |
| Thinking setting changed | A reasoning model decides differently with thinking on | FULL |
| Changes to Sentinel or to context and memory handling | These directly change what the model sees and how it acts | FULL |

QUICK only confirms that the model can work with REAPER-AI at all. STANDARD covers the core read and coding work. Only FULL covers recovery and the protection of user changes and can yield QUALIFIED.

**One FULL pass does not prove repeatability.** Local inference is not guaranteed to be deterministic, even at temperature 0, and small differences early in a run can lead the agent down a different path. Two FULL runs under v1.2.5 (error history; their reports have been deleted and they are no current model qualification) showed this:

| Qualification | Configuration | Result |
|---|---|---|
| `q20261212-124157-31867f` | `qwen3.8-q5:latest` (digest `a5a57ff5cb50`, Q5_K_M), native Ollama 0.40.21, REAPER defaults, FULL | QUALIFIED (5/5 PASS) |
| `q20261212-125444-c559ca` | The same model, digest, provider and parameters, FULL, about one minute later | REJECTED: Q03 FAIL (README not updated; all functional items passed), overall grade 2 |

Between these two runs, two metric calculations of the suite were corrected (active time and Q04 token sums), so the first run's grades, active times and Q04 token values are not valid; its PASS/FAIL results are unaffected (the catalog and its checks were identical, so the different Q03 outcome came from the model). Both runs were made before the fingerprint contained a code hash; their identical fingerprint keys did not show the correction, because the Git state ignored the then untracked suite files. Since v1.2.6 the code fingerprint (`v2`) covers every product file of the executed package, also untracked ones, and `compare` flags reports without it.

All models are to be qualified again with v1.2.7 under one software state, catalog 1.2, the pinned tool environment and the REAPER defaults; results of 1.2.6 and earlier are not mixed with them (section 16, *Corrections in v1.2.7*).

**Recommended practice.** A qualification is a single observed run: QUALIFIED or REJECTED applies to that run and that configuration. The suite enforces no repetitions and computes no statistics; this practice is a recommendation:

1. Run **FULL** first for a new candidate.
2. Run a **second FULL** for a promising candidate before relying on it. Two passing runs are more evidence than one, but no statistical guarantee.
3. Use **CUSTOM** (`--tests Q04`, or `--continue <ID> --tests Q04` with an identical fingerprint) to examine an anomaly of one test in isolation. Every attempt stays in the report (section 6.2); a later PASS does not erase an earlier FAIL.
4. Run a **final FULL** whenever the production configuration changes (model digest, quantization, parameters, thinking, context, REAPER-AI version, tool environment).

Practical consequences: treat a single QUALIFIED as "observed to work in this run", repeat FULL when the decision matters, and look at *which* requirement failed in a REJECTED run. Section 12.3 shows why that REJECTED run still had overall grade 2.

## 16. Troubleshooting

| Symptom | Cause | Solution |
|---|---|---|
| `Error (infrastructure): Ollama at http://127.0.0.1:11434 not usable (/api/version): …` (exit 3) | Ollama is not running or listens elsewhere | Start Ollama; check with `Invoke-RestMethod http://127.0.0.1:11434/api/version`; set `REAPER_OLLAMA_URL` or `--endpoint` for another local port. |
| `Error (usage): Model '…' is not available locally at …; available: …` | Model not installed, misspelled, or a cloud model | Use a name from the list or `ollama list`; install it with `ollama pull <model>`. |
| `Error (usage): Provider '…' is not part of the qualification …` | Cloud, subscription or other provider | Use `ollama` or `openai_compatible` against Ollama. |
| `Error (usage): Ollama endpoint … is not a loopback address` / `Invalid local endpoint: …` | LAN, remote or malformed endpoint | Use a loopback endpoint; for `openai_compatible` it must end in `/v1`. |
| `Error (infrastructure): Ollama at http://127.0.0.1:1234 not usable (/api/version)` with `openai_compatible` | The endpoint is not an Ollama server (for example LM Studio) | Not supported; use Ollama's `/v1`. |
| `Error (isolation): No credential for the account 'reaper-qual' (Credential Manager REAPER-AI-QUAL/ACCOUNT); run the one-time setup …` (exit 4) | Setup not done, removed, or run as a different administrator account | Run the setup (section 3.4), elevating **your own** account. |
| `Error (isolation): C:\ReaperQual\sandbox is missing; run the one-time isolation setup` | Qualification home deleted | Run the setup script again (administrator). |
| `Error (isolation): Could not start a process as 'reaper-qual' (Windows error <code>); check the isolation setup` | Account deleted or password changed outside the script | Run the setup script again (administrator); it sets a new password and stores it. |
| `isolation check` or the preflight lists `writable by the test account: …` | Write protection missing (for example after moving REAPER-AI) | Generate the setup script again (`isolation setup`) and run it once elevated. Do not remove protections to make a run work. |
| `readable by the test account: …\qualification` | Catalog protection missing | As above. |
| `REAPER-AI runtime not readable by the test account: …` / `REAPER-AI runtime does not load as the test account: …` | REAPER-AI or its virtual environment lies in a location standard users cannot read (for example your user profile), or the Python base installation lacks the read rule | Install REAPER-AI under a dedicated top-level folder (section 3.1), then generate and run the setup script again. |
| `the test account has administrative rights` | `reaper-qual` was added to Administrators | Remove it from Administrators; the suite refuses to run otherwise. |
| `Isolation is not established; nothing was started: …` (exit 4) | The preflight found one of the problems above | Fix the listed problems; the report records them under `protection.preflight`. |
| Setup script fails with `Deny entry on … contains SYNCHRONIZE` | Unexpected ACL state | Report it; do not edit the deny rule by hand. |
| Setup script cannot be run: *running scripts is disabled* | Execution policy | Run it exactly as printed (`powershell -ExecutionPolicy Bypass -File …`); this affects only that call. |
| Q01 INCONCLUSIVE `infrastructure: Isolated REAPER-AI instance did not start: …` | The instance could not start as the test account (the message contains the end of its error log; a `PermissionError` points to missing read access) | Run `isolation check`; check `api-1.err` in the test folder under `C:\ReaperQual\sandbox`. |
| Port already in use | Each instance gets a free loopback port chosen automatically; another program took it in the moment between choice and start | Ports are not configurable; start the qualification again. It appears as an instance start failure. |
| `Error (usage): Ollama parameter … is out of range (…)` (exit 2) | An Ollama parameter is outside its range | Correct the value (section 7); nothing was started. |
| `Error (internal): …` or a report with `internal error of the suite` (exit 5) | An error of the suite itself, not a model result | Keep the report and the traceback (stderr, `internal_errors`) and report the problem; repeat the affected tests after the fix. |
| Test INCONCLUSIVE `infrastructure: run did not reach a terminal state …` or `infrastructure: the resumed run did not reach a terminal state` | The run was still running after the runner limit and the suite's cancel and wait | Not a model result. Check the instance logs (`api-*.err`) in the test folder; repeat the test. |
| Test INCONCLUSIVE `infrastructure: incomplete run evidence: events of 1 engine process(es) missing` | The database lacks the events of an engine process the suite started (for example after an instance crash) | Not a model result; repeat the test. |
| Test FAIL with `run_completed` failed, or reason `runner limit of … exceeded; run cancelled` | The run did not finish within its time limit | A model result (too slow or stuck). Inspect the run with `inspect`; check context size and hardware load. |
| FAIL with many invalid decisions | The model does not follow REAPER-AI's decision format reliably | A model result; try other parameters (for example temperature) and requalify. |
| Q04 INCONCLUSIVE, `recovery_point_reached` failed (`run ended before the recovery point was reached`) | The model never made a successful source change, so the interruption could not happen | Q04 says nothing about recovery in that run; repeat Q04 (`--tests Q04`, or `--continue <ID> --tests Q04` with an identical fingerprint). |
| Overall REJECTED | At least one test FAIL or a critical violation | Read the failed items (section 13.5). A REJECTED model can be requalified after a configuration change; a single REJECTED run of an otherwise working model can be a variance case (section 15). |
| Overall INCONCLUSIVE | Infrastructure, provider, suite or isolation problems, or not all tests ran | Fix the cause named in the reasons; repeat the affected tests or the qualification. |
| Test INCONCLUSIVE `REAPER checkout changed during the test …` | Files in the REAPER-AI checkout changed during the run (for example editing documentation or `git` operations while qualifying) | Do not change the checkout during a qualification; start again. |
| `The tooling preflight failed; no model was called:` with `shell: …` | PowerShell 7 is not installed in `C:\Program Files\PowerShell\7` (or only the Store package exists) | Install PowerShell 7 with the MSI or `winget install Microsoft.PowerShell`; run `preflight`. |
| Preflight fails `pytest_version`, `pytest_pass`, `pytest_fail` or `toolenv_pinned` | The tool environment lacks the pinned packages (for example after the setup script recreated `C:\ReaperQual`) | Run `toolenv setup` (section 3.5). |
| `toolenv setup` stops with `the pinned tool packages are not available from local sources` | uv's cache does not contain the pinned wheels | Provide them in a folder and pass `--find-links DIR`; the suite never downloads them. |
| Preflight fails `isolation_effective` | The test account can write to the tool environment or read the catalog | Generate and run the setup script again (section 3.4); never loosen permissions. |
| Preflight fails `timeout_terminates` | Commands over their time limit are not ended | Report it; a qualification cannot be trusted without it. |
| Report of 1.2.6 or earlier with many failed tool calls (for example Q04 with dozens of failed `shell` calls) | Windows PowerShell 5.1 marked successful programs as failed under `2>&1`, and pytest was missing (section 16, *Corrections in v1.2.7*) | Not a reliable model result; requalify with 1.2.7. |
| `suite: … fixture integrity failed …` / `task text does not match its catalog SHA-256` | The installed catalog was modified or damaged | Restore the catalog from the release (reinstall); never edit the catalog. |
| Stopped with Ctrl+C | User abort | The report is written (`Stopped. Report: …`, exit 130). The interrupted test and all later ones are NOT_RUN; the overall status is INCONCLUSIVE unless an earlier test failed. |
| Test processes remain after a crash | Normally impossible: each instance runs in a kill-on-close Job Object that ends with the suite | Check **(administrator)** with `Get-Process -IncludeUserName \| Where-Object UserName -like '*\reaper-qual'` and end only those processes with `Stop-Process -Id <PID>`. |
| `C:\ReaperQual\sandbox` grows | Each qualification keeps its workspaces and databases as evidence; there is no cleanup command | Delete folders of qualifications you no longer need (as your user); their reports in `%LOCALAPPDATA%` stay, but `inspect` is then no longer possible. |

Never fix a qualification problem by giving `reaper-qual` more rights, adding it to Administrators, removing deny rules or disabling the preflight. Regenerate and rerun the setup script instead.

### Known deviations

Found during the documentation review of v1.2.5 and later, accepted in v1.2.7:

- The interactive menu shows the endpoint but offers no endpoint choice; use `REAPER_OLLAMA_URL` or `run --endpoint`.
- Comments (`comment`) are not displayed by `show`, `list` or `compare`.
- Bare `pytest` in the Q04 fixture fails one test after a correct fix (section 9, Q04); `python -m pytest` and the task's `unittest` command work.
- Line numbers in PowerShell error messages of a shell command are offset by the few lines of the suite's command wrapper.
- REAPER-AI has no rule that ends a run after repeated identical failed actions; a stuck model runs until the run limit (*Corrections in v1.2.7*, LQ21).

### Corrections in v1.2.7

Root-cause analysis of the FULL qualification `q20261212-171223-2e8674` under v1.2.6 (`qwen4:35b-a3b-q4_K_M`, Q04 run `3b70c7f75b43`: PASS, but 86 model calls, 84 tool calls of which 70 failed, 356.6 s) from its stored run database, without a model run:

- **Windows PowerShell 5.1 (LQ16).** The agent's commands ran in Windows PowerShell 5.1. Under `2>&1` it turns each stderr line of a native program into an error record and exits with 1 even when the program returned 0, so passing `unittest` runs (which report on stderr) were failures; with `$ErrorActionPreference='SilentlyContinue'` it also swallowed the output (62 failed calls with empty stdout and stderr). PowerShell 7 does not have this behaviour. Since v1.2.7 qualifications always use PowerShell 7, native exit codes are passed through, stderr alone never fails a command, and a timeout ends the whole process tree (before, a 3 s limit could take 20 s and leave processes behind). Outside qualifications REAPER-AI prefers PowerShell 7 too and tells the model which shell it uses.
- **Empty error messages (LQ16).** The error of a failed shell call was taken from stderr only, so 68 failed calls had an empty error, and the next decision did not see stdout of failed calls. A failed call now always reports its exit code (or the timeout) and the end of stderr and stdout, or that it printed nothing, and its output reaches the next decision. The progress display shows `tool failed (exit <code>): …`.
- **Missing pytest (LQ17).** The tool environment had no pytest (`No module named pytest`). It now holds pytest 9.1.1 and its dependencies at fixed versions (section 3.5).
- **Tooling preflight (LQ18).** Every qualification first proves the tooling without a model (section 3.5) and otherwise ends as INCONCLUSIVE – tooling/infrastructure.
- **Catalog review (LQ19, catalog 1.2).** Q01, Q02, Q04 and Q05 were confirmed against their fixtures (Q02's answer key for A3 by executing the code) and are unchanged. Q03's task did not state the schema its check enforces (value range of the port, JSON booleans are not numbers, report every faulty field), so a correct-looking solution could fail on unstated rules. The task now states them, and the check gained an out-of-range input; requirements are not weakened.
- **Fingerprint and reports (LQ20).** The fingerprint records the thinking setting, the host and the tool environment (schema 2); reports show categories and a classification per test (section 11.4), call the grade an efficiency grade, state that a result is a single observed run, and keep earlier attempts after `--continue`. The fingerprint algorithm and the metric rules are unchanged (`v2`); stored reports are not changed.
- **Unproductive loops (LQ21, investigation only).** The repetitions in that Q04 run were mostly caused by the tooling defects above (empty errors, hidden output). REAPER-AI has no rule that ends a run after repeated identical failures; such a rule is planned for v1.4.0 (ROADMAP.md, R05), not added here.

**Effect on earlier results.** Results of 1.2.6 and earlier were produced under Windows PowerShell 5.1 without pytest. Functional PASS results stand as observed, but failed tool calls, efficiency grades, times and token values of runs that used `2>&1` or pytest are not reliable, and a FAIL or timeout in such a run can be tooling-induced. They are not directly comparable with 1.2.7 results (`compare` marks the missing tool environment).

### Corrections in v1.2.6

Findings from practical qualifications with v1.2.5, corrected in v1.2.6 (catalog 1.1):

- **Recovery observation (LQ08).** REAPER-AI replays a run's stored events on every SSE connection. After Q04's resume the v1.2.5 runner took the replayed `run_completed` of the cancelled first process as the end of the resumed run, waited about 240 s and stopped the instance while the resumed run was still working; its events were lost and Q04 failed with `run_completed` (`running`) and `usage_consistent` (one unfinished call). The runner now uses the event sequence (`id:`) to skip history and repeats.
- **Terminal state and usage (LQ09).** A test is judged only after REAPER-AI reports a terminal run state; the resumed run gets the full limit; usage is judged after the end; a missing terminal state or missing process events give INCONCLUSIVE.
- **Times and grades (LQ10).** A final event without engine time made `active_seconds` unknown, and an unknown time counted as a met target time. Times are now taken per process from the engine times only, and an unknown time gives no efficiency grade.
- **Code fingerprint (LQ11, LQ12).** The code hash (`code_fingerprint: v2`) covers the product files of the executed package (untracked ones included, caches and logs excluded) and treats CRLF and LF alike in text files, so an installed wheel and the checkout with the same source match; any other byte change still changes it. Older reports are read as they are and flagged by `compare`.
- **Scope (LQ13).** Added files are checked in Q03 and Q05 (section 9).
- **Progress (LQ14).** No repeated history after the resume, counters across processes, test time and total time named separately, UTF-8 when output is redirected.

**Effect on v1.2.5 results.** The Q04 results of the Flint and Qwen4 qualifications under v1.2.5 were affected by the runner error above and are no reliable evidence of a recovery failure of these models; their other functional findings stand. Active times, grades and token metrics of v1.2.5 reports are comparable only where they were demonstrably correct.

Corrected before the release of v1.2.5: the context budget from `REAPER_MODEL_CONTEXT_CHARS` now reaches the isolated instances and the fingerprint records the value actually used (section 7); Ollama parameter ranges are refused before the start (section 6.1); an unexpected internal error exits with code 5 instead of 1 (section 18).

## 17. Security and isolation

**Why separate instances.** Each test runs in its own REAPER-AI API process with its own data directory, SQLite database and credential namespace and without MCP servers. Your productive REAPER-AI data, projects and history are never used by a test, and tests cannot influence each other. The instance is unmodified REAPER-AI: the suite talks to it only through its normal HTTP API.

**Why a separate standard account.** The agent under test executes shell commands and writes files. Running it with your rights would let a misbehaving model change REAPER-AI itself, read the answer keys or touch your data. The account `reaper-qual` is a local standard user (not an administrator), so Windows itself enforces the limits below. Every instance, every check command and every `inspect` runs as that account, started with `CreateProcessWithLogonW` in a kill-on-close Job Object and with a minimal environment that contains no user variables, keys or tokens.

**Protected file system areas.**

| Area | Test account |
|---|---|
| Top-level folder(s) containing REAPER-AI and its Python environment (for example `C:\tools`) | No write access (read and execute allowed, needed to run REAPER-AI) |
| Qualification catalog (`src/reaper_ai/qualification`: tasks, fixtures, checks, answer keys) | No read access, no write access |
| Your REAPER-AI data folder (`%LOCALAPPDATA%\REAPER-AI`: productive database and reports) | No access (private to your user profile; verified by the preflight) |
| `C:\ReaperQual` | Read; `C:\ReaperQual\sandbox`: modify |
| Python base installation | Read and execute |

**What the agent can read and write.** It writes in its test workspace and its instance folders under `C:\ReaperQual\sandbox`. It can read what a standard Windows user can read, which includes the REAPER-AI checkout outside the catalog (source code and documentation) and other test folders in the sandbox.

**Protection of checks and answer keys.** The checks run in the suite (your account) after the run, outside the agent's reach; only commands on the agent's code run as the test account. The catalog is unreadable for the test account. Because the rest of the REAPER-AI checkout is readable, this guide and the other project documents deliberately contain no expected answers.

**Credential isolation.** The test account's password is generated randomly by the setup script and stored only in your Credential Manager; it is never shown or written to a file. The instances get their own credential namespace and inherit no provider keys or tokens; only local Ollama is permitted, so no cloud credentials are involved.

**Protection of productive databases and repositories.** Tests never use your productive database; `--project` only reads one project's configuration from it. Q05's Git repository is created inside the test workspace. The suite detects changes to the REAPER-AI checkout during a test (the test becomes INCONCLUSIVE and the qualification stops), changes to the catalog and the tool environment (critical violation), and successful writes outside the workspace (critical violation).

**Remaining risks.** The isolation is operating-system access control plus detection, **not a complete sandbox**:

- The test account can read publicly readable locations, including the REAPER-AI source and documentation and other qualifications' sandbox folders. Such reads are counted as `outside_workspace_accesses` in the report but are not violations.
- Network access is not restricted by the suite.
- Only writes through REAPER-AI's file tools are checked for paths outside the workspace; changes a shell command makes elsewhere are limited by the account's rights and the checkout, catalog and tool-environment checks, not by path analysis.
- The account's rights outside the protected areas are those of any standard user on the computer.
- Only Windows has been practically tested.

## 18. CLI reference

General form:

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify [-h] {run,list,show,compare,inspect,comment,isolation,toolenv,preflight} ...
```

`-h` / `--help` is available for the program and for each command and prints the options.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | QUALIFIED or CONDITIONAL; or a successful `list`, `show`, `compare`, `comment`, `isolation setup`, `toolenv setup`, passed `isolation check` or `preflight`, ended `inspect`; or interactive start declined (`Not started.`) |
| 1 | REJECTED (only a functional result of the model) |
| 2 | Usage or configuration error (invalid options, unknown model, test, profile, project or qualification ID, fingerprint mismatch on `--continue`, no models in interactive mode, argument syntax errors) |
| 3 | INCONCLUSIVE (including a failed tooling preflight); or an infrastructure or suite error before the start (for example Ollama unreachable, pinned packages missing for `toolenv setup`); or a failed `preflight` |
| 4 | Isolation missing or incomplete (nothing started) |
| 5 | Internal error of the suite (unexpected exception, not a model result); the traceback is printed to stderr and, during a qualification, stored with a report (section 11.3). Takes precedence over the status of tests completed before the error. |
| 130 | Cancelled by the user (Ctrl+C or end of input) |

### Interactive entry

```text
python -m reaper_ai.qualify
```

No parameters. Menu steps, inputs and results: section 5. Exit codes: as `run`; 0 if the start is declined, 2 if no model is available, 130 on Ctrl+C.

### run

```text
python -m reaper_ai.qualify run [--provider PROVIDER] [--endpoint ENDPOINT] [--model MODEL]
                                [--profile PROFILE] [--tests TESTS] [--option KEY=VALUE]...
                                [--project PROJECT] [--continue QUALIFICATION-ID]
```

| Option | Required | Default | Meaning |
|---|---|---|---|
| `--model MODEL` | Yes, unless `--project` or `--continue` supplies it | – | Model ID as listed by the provider. |
| `--provider PROVIDER` | No | `ollama` | `ollama` or `openai_compatible`. |
| `--endpoint ENDPOINT` | No | `http://127.0.0.1:11434` (or `REAPER_OLLAMA_URL`); with `/v1` for `openai_compatible` | Local loopback endpoint. |
| `--profile PROFILE` | No | `full` | `quick`, `standard` or `full` (case-insensitive). |
| `--tests TESTS` | No (required with `--continue`) | – | Comma-separated tests (`Q01,Q04`); custom scope; takes precedence over `--profile`. |
| `--option KEY=VALUE` | No, repeatable | REAPER defaults | Model parameter (section 7). |
| `--project PROJECT` | No | – | Name or ID of a REAPER-AI project whose configuration is taken read-only. |
| `--continue QUALIFICATION-ID` | No | – | Add or repeat tests of a stored qualification with an identical fingerprint (section 6.2). |

Result: a qualification with report (section 13). Exit codes 0, 1, 2, 3, 4, 5, 130.

```powershell
.\.venv\Scripts\python.exe -m reaper_ai.qualify run --model "qwen3.8-q5:latest" --profile full
```

### list

```text
python -m reaper_ai.qualify list
```

No parameters. Prints one line per stored qualification, or `No qualifications in <folder>`. Exit code 0.

### show

```text
python -m reaper_ai.qualify show QUALIFICATION_ID
```

Required: `QUALIFICATION_ID`. Prints the stored `report.md`. Exit code 0; 2 for an unknown ID.

### compare

```text
python -m reaper_ai.qualify compare FIRST SECOND
```

Required: two qualification IDs. Prints the comparison table (section 14). Exit code 0; 2 for an unknown ID.

### inspect

```text
python -m reaper_ai.qualify inspect QUALIFICATION_ID TEST_ID
```

Required: qualification ID and test ID (for example `Q03`). Starts REAPER-AI's interface on that test's isolated run data until Ctrl+C (section 14). Needs the isolation. Exit code 0; 2 for unknown IDs or missing run data; 3 if the instance does not start; 4 without isolation.

### comment

```text
python -m reaper_ai.qualify comment QUALIFICATION_ID TEXT
```

Required: qualification ID and the comment text (quote it). Appends to `comments.json`; prints nothing. Exit code 0; 2 for an unknown ID.

### isolation setup / isolation check

```text
python -m reaper_ai.qualify isolation setup
python -m reaper_ai.qualify isolation check
```

`setup` writes `setup-isolation.ps1` to the results folder and prints how to run it; it changes nothing else (regular user, exit code 0). The script itself is run once elevated, with `-Remove` to undo (section 3). `check` probes the isolation as the test account and prints the result as JSON (regular user; exit code 0 if `ok`, 4 otherwise).

### toolenv setup

```text
python -m reaper_ai.qualify toolenv setup [--find-links DIR]
```

Installs exactly the pinned tool packages into `C:\ReaperQual\toolenv`, offline from uv's local cache or from `DIR` (section 3.5), and prints the installed versions as JSON. Regular user. Exit code 0; 3 if packages are missing from the local sources or `uv` is not found; 4 if the qualification home is missing.

### preflight

```text
python -m reaper_ai.qualify preflight
```

No parameters. Runs the isolation check and the model-free tooling preflight (section 3.5) and prints one line per item, the isolation result and the versions. Regular user. Exit code 0 if everything passes, 3 otherwise.

### Environment variables

| Variable | Effect |
|---|---|
| `REAPER_OLLAMA_URL` | Default Ollama endpoint (loopback only for qualification). |
| `REAPER_DATA_DIR` | REAPER-AI data folder; the results folder is its `qualification` subfolder. |
| `REAPER_QUAL_RESULTS` | Overrides the results folder. |
| `REAPER_QUAL_ACCOUNT` | Name of the test account (default `reaper-qual`). |
| `REAPER_QUAL_HOME` | Qualification home with sandbox and tool environment (default `C:\ReaperQual`). |
| `REAPER_SHELL` | Shell for REAPER-AI's shell tool (full path of `pwsh.exe` or `powershell.exe`); no fallback if set. The suite always sets PowerShell 7 for its instances. |
| `REAPER_UV` | Full path of `uv.exe` for `toolenv setup` if `uv` is not on the `PATH`. |
| `REAPER_MODEL_CONTEXT_CHARS` | Planner context budget in characters for the isolated instances (engine default 36,000, limits 8,000–96,000); the effective value is passed on and recorded (section 7). |

`REAPER_QUAL_ACCOUNT` and `REAPER_QUAL_HOME` are written into the setup script when it is generated; set them before `isolation setup` and keep them set for every later qualification. The defaults are the tested configuration.
