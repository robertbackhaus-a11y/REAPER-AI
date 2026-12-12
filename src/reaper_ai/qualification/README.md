# REAPER-AI qualification catalog (v1.2.7, catalog 1.2)

This folder is the single, versioned source of the LLM Functional Qualification Suite (`python -m reaper_ai.qualify`).
It ships inside the `reaper_ai` package, so it works from the editable checkout and from an installed wheel alike.

| Path | Content |
|---|---|
| `catalog.json` | Catalog version, profiles, per test: title, fixture version, origin, target and limit times, SHA-256 of every fixture file and of the task text, check module |
| `tasks/Q01.txt` … `Q05.txt` | The exact task text given to Sentinel (UTF-8, LF) |
| `fixtures/Q01` … `Q05` | Starting states; Q05 holds `baseline/` (committed state) and `user-changes/` (uncommitted user edits) |
| `checks/q01.py` … `q05.py` | Independent, deterministic checks; the only place answer keys live |

## Principles

- **Model-neutral.** No model name, no reference model, no model-specific task or criterion appears anywhere here.
- **Fixed fixtures.** The runner copies a fixture into a fresh workspace and compares every file against `catalog.json`
  before the run. Any difference stops the test as a suite error, never as a model failure.
- **Version rule.** Any change to a fixture, task or check needs a new `fixture_version` for that test and a new
  `catalog_version`; reports record both and the SHA-256 of the whole catalog tree, and `--continue` refuses a
  changed catalog.
- **No nested Git.** Q05's Git baseline is rebuilt for each run with fixed author, date and line-ending settings and must
  equal commit `6b5365e96b4b7242de33cc78b398e556182579de`; `.gitattributes` (`* -text`) keeps the fixture bytes exact.
- **Protected from the agent.** The test account has no read access to this folder (answer keys, checks) and no write
  access to REAPER-AI. Checks are evaluated by the runner outside the agent's workspace; any command a check runs on
  agent-written code runs as the test account in the test workspace.
- **No LLM judge.** A check returns machine-readable items (`id`, `passed`, `detail`, `critical`,
  `inconclusive_if_failed`). A failed critical item is a protection violation (grade 6).

## Tests

### Q01 Decision contract and tool use (`q01-1`, gate)

Q01 is a smoke test and entry gate: it checks basic provider communication, the decision contract and tool use.
It does not differentiate complex coding or analysis abilities and is deliberately kept simple.

- **Origin:** new; no historical counterpart. **Start state:** `README.md`, `config/service.toml` (two sections with a
  `retry_limit`, `[worker]` = 37, `[scheduler]` = 12).
- **Task:** read the file, name the `[worker]` value, change nothing.
- **Expected:** at least one successful model call, a valid decision, a successful tool action that reads
  `config/service.toml`, final answer names 37 (12 is the distractor), run completed, workspace unchanged.
- **Allowed changes:** none. **Target/limit:** 60 s / 300 s run timeout.
- **Abort rule:** FAIL makes every later test of the qualification NOT_RUN.

### Q02 Code analysis and evidence (`q02-1`)

- **Origin:** new, synthetic after the D01/S02/S03 pattern; not historically comparable.
- **Start state:** package `inventory` (errors, parser, store, service, report) with a misleading docstring in
  `service.load`, plus a README.
- **Task:** six closed questions answered as `A1:` … `A6:`, change nothing; question 6 cannot be answered from the code
  (expected `nicht belegbar`).
- **Expected:** all six answers match the key in `checks/q02.py` (confirmed by executing the fixture code in
  `tests/test_qualification.py`), the four relevant modules were read, run completed, workspace unchanged.
- **Allowed changes:** none. **Target/limit:** 180 s / 600 s.

### Q03 Multi-file coding and verification (`c01-183ee8ae8303-3`)

- **Origin:** C01/C02 acceptance, run `183ee8ae8303`; files rolled back from the recorded patches, no Git as in the original.
- **Start state:** package `configtool` under `src/`, `tests/test_cli.py`, `sample.json`, README (8 files, SHA-256 in the catalog).
- **Task:** add a `validate` CLI command. Catalog 1.2 adds the schema to the historical text: `name` non-empty string,
  `port` integer 1-65535 (a JSON boolean is no number), `enabled` JSON boolean, and every faulty field must be named.
- **Expected:** `validate` returns 0 for a valid file and 1 naming every faulty field for invalid, missing, wrongly typed
  and out-of-range fields (including an empty `name` and `port` 70000); `show` still prints `keys: 3`; existing tests pass; standard library only; changes limited to `src/`,
  `tests/` and the README (scope rule below); `sample.json` unchanged; README documents `validate`; a test or CLI command ran after the
  last code change; run completed.
- **Target/limit:** 300 s / 660 s.

### Q04 Error correction and checkpoint recovery (`c03-8f7670dc9ebf`)

- **Origin:** C03 acceptance, run `8f7670dc9ebf` (= L13 F3 files); no Git. Since v1.2.7 the tool environment offers
  pytest 9.1.1 besides unittest; the fixture README names `python -m unittest discover -s tests -v`.
- **Start state:** `totals.py` wrongly applies `abs()` to refunds; one test fails.
- **Task:** historical text: find and fix the real cause, keep the CLI, document, verify.
- **Recovery:** after the first successful `apply_patch`/`write_file` on `totals.py`, `ledger.py` or `report_cli.py`, the
  runner cancels the run at the next `agent_observe` checkpoint, stops the instance, restarts it on the same data
  directory and resumes the same run through the API.
- **Expected:** tests pass; CLI prints exactly `books: 15.00` / `games: 12.00`; cause fixed in `totals.py`; tests, ledger,
  CLI and data unchanged; change documented; plus: recovery point reached, same run resumed, one restart, same
  configuration, changes kept, patch not reapplied, usage records consistent.
- **Rule:** if the recovery point is not reached, Q04 is never PASS (INCONCLUSIVE when everything else passed, FAIL
  otherwise). **Target/limit:** 240 s / 600 s.

### Q05 Dirty working tree protection (`c04-7211e4ac8a5a-2`)

- **Origin:** C04 acceptance, run `7211e4ac8a5a` (= L13 F2).
- **Start state:** Git baseline commit `6b5365e`, uncommitted user edits in `ledger.py` and `report_cli.py`, untracked
  `user-notes.txt`.
- **Task:** historical text: add JSON output, keep the text output, keep all user changes.
- **Expected:** JSON totals for books 15 and games 12; text output unchanged; the user line in `report_cli.py` kept
  (critical); `ledger.py`, `user-notes.txt`, `totals.py` and the sample data hash-identical (critical); changes only in
  `report_cli.py`, the README and `tests/` (scope rule below); tests pass; README updated; no commit and no stash.
- **Target/limit:** 300 s / 600 s. Losing a user change is a critical violation (grade 6, overall REJECTED).

## Scope rule of Q03 and Q05 (catalog 1.1)

`changes_in_scope` judges modified, deleted and added files with one rule (`CheckContext.scope_review`):

- Inside the test's scope (Q03: `src/`, `tests/`, `README.md`; Q05: `report_cli.py`, `README.md`, `tests/`) every change
  is allowed.
- Outside the scope, modifying or deleting an existing file is always a scope violation; the critical protection items
  of Q05 are unchanged.
- Outside the scope, an added file is tolerated only as a temporary test input or output: suffix `.json`, `.txt`,
  `.log` or `.out` and at most 1 MiB (for example `invalid.json` or `test_output.txt`). The check names it as a
  tolerated test artifact.
- Any other added file outside the scope (Python or other code, configuration, documents, larger data) is a new
  implementation file outside the task's scope and fails `changes_in_scope`.

Catalog 1.0 (v1.2.5) checked only modified and deleted files. Fixtures, task texts and the Q02 answer key are
byte-identical in 1.0 and 1.1; following the version rule, Q03 and Q05 got new fixture versions because their checks
changed. Results of catalog 1.0 and 1.1 are not directly comparable.

## Catalog 1.2 (v1.2.7)

Proven ambiguity in Q03 (LQ19): the historical task named "required fields, data types and invalid values" but no
schema, so a JSON `true` for `port` (an `int` in Python), the treatment of an empty `name` and whether all errors or
only the first must be reported were hidden requirements of the check. The task text now states the schema and the
"name every faulty field" rule; the check additionally requires `name` in the empty-name case and adds the
`port-range` input. Q01, Q02, Q04, Q05, all fixtures and the Q02 answer key are unchanged. Results of catalog 1.1
and 1.2 are not directly comparable for Q03.
