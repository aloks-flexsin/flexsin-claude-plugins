# Task 47 — Setup finds a project's existing tests

## Intent
Setup must propose a working `test_command` for common layouts it misses today, so new projects don't fall into
`check_only` (agent blocked from testing, results "unverified: no tests"). For: anyone setting up a project, especially
Python projects with a virtualenv on Windows. Success: a project with `tests/run_all.py`, nested `tests/**/test_*.py`,
`*_test.py` files or a `.venv` gets a test command that uses the project's own interpreter. Out of scope: running the
command on Windows (task 48), per-item commands (task 50).

## Context
`detect_test_command()` (`auto-runner/bin/auto_init.py:245`) only sees `tests/test_*.py` at top level, pytest.ini,
conftest.py, tox.ini or pyproject with "pytest", and always proposes `python -m pytest -q`. A Windows project with
`tests/run_all.py`, suites in subfolders and a `.venv` got "no known test setup found".

## Key decisions
- **Interpreter:** `.venv/Scripts/python.exe` or `venv/Scripts/python.exe` when that file exists, else `.venv/bin/python`
  or `venv/bin/python` when it exists, else `python`. Forward slashes (task 48 handles cmd.exe).
- **A runner script wins over pytest discovery:** `tests/run_all.py`, else a root `run_tests.py` → `<python> <script>`.
- **Pytest discovery widened:** `tests/**/test_*.py`, `tests/**/*_test.py`, or root `test_*.py`.
- **Share the venv:** git does not carry it into the runner's worktree, so a new auto.json also gets `share_dirs: [<venv folder>]`.
- **CI:** the generated workflow swaps the venv interpreter for `python` and reuses the Python setup steps.
- package.json `test` script stays first; .NET, Go, Rust unchanged.

## Slices
- **Slice 1 Setup proposes the right test command.** After it, setup's preview shows a test command for these layouts.

## Journeys
None (CLI); tests prove it.

## Reuse check
Not applicable.

## Needs a person
None.

## Execution (local only)
As before: publish off, `--enqueue setup-detects-tests --allow-dirty --max-iterations 2`, review, remove the worktree.

## Queue items
- [ ] **O1 Setup finds tests in more layouts and uses the project's venv.** In `auto-runner/bin/auto_init.py`, extend `detect_test_command(project)` (keep its `(command, reason)` return): pick the interpreter as `.venv/Scripts/python.exe` or `venv/Scripts/python.exe` when that file exists, else `.venv/bin/python` or `venv/bin/python` when it exists, else `python`; after the package.json check, a `tests/run_all.py` or root `run_tests.py` gives `<python> tests/run_all.py` / `<python> run_tests.py`; pytest is detected also from `tests/**/test_*.py`, `tests/**/*_test.py` and root `test_*.py`, giving `<python> -m pytest -q`. Keep the .NET, Go, Rust and package.json rules as they are. Reasons name what was found. In `make_plan`, when a new auto.json is proposed and the command uses a venv interpreter, also set `share_dirs` to that venv folder (`.venv` or `venv`) so the runner links it into the worktree (git does not carry it), and add a note naming it. In `ci_workflow(cmd)`, run CI with the venv interpreter replaced by plain `python` (the venv is not on the CI runner) and give any command starting with `python ` the existing Python setup steps from `CI_SETUP['python -m pytest -q']`. Update `auto-runner/README.md` (setup's test detection and CI).
  *Slice:* 1 Setup proposes the right test command
  *Kind:* fix
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_init.py` passes, with `test_test_command_detection` extended by cases: `tests/unit/test_a.py` → `python -m pytest -q`; `tests/a_test.py` → `python -m pytest -q`; `tests/run_all.py` with `tests/test_a.py` → `python tests/run_all.py`; `.venv/Scripts/python.exe` with `tests/test_a.py` → `.venv/Scripts/python.exe -m pytest -q`; `.venv/bin/python` with `tests/run_all.py` → `.venv/bin/python tests/run_all.py`; `package.json` with a test script → `npm test`; empty → `''`; and applying setup on a repo with `.venv/bin/python` and `tests/test_a.py` writes `"share_dirs": [".venv"]` and `"test_command": ".venv/bin/python -m pytest -q"` in `.claude/auto.json`; `ci_workflow('.venv/bin/python -m pytest -q')` ends with `- run: python -m pytest -q` and has the setup-python step; `ci_workflow('.venv/Scripts/python.exe tests/run_all.py')` ends with `- run: python tests/run_all.py`.

## Verification
Runner's run, then I read the diff and run `python -m pytest -q tests/auto_runner/test_init.py tests/auto_runner/test_docs_check.py` in the worktree.

## Spec check
First run: 1 finding (the venv isn't in the worktree unless shared). Fixed: setup also writes `share_dirs` with the venv folder, with an acceptance case. Second run: 1 finding (CI for the new commands). Fixed: CI uses plain `python` with the Python setup steps, with acceptance cases. Review limit reached.
