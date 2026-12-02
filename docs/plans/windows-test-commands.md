# Task 48 — Test commands and the agent's test runs work on Windows

## Intent
On native Windows, the runner's own test run and the agent's test runs must work with a normal project command such as
`.venv/Scripts/python.exe tests/run_all.py`. For: Windows users (the weakest platform today). Success: the runner's
independent run doesn't fail on the path, and the agent isn't refused for running the project's tests. Out of scope:
the Windows background service (task 49), per-item defaults (task 50), a sandbox on Windows.

## Context
- `run_tests()` (`auto-runner/bin/auto_run.py:902`) runs `test_command` with `shell=True`; on Windows that is `cmd.exe`,
  which reads `/` in an unquoted executable path as a switch, so `.venv/Scripts/python.exe ...` fails unless quoted.
- The agent's allowlist (`auto_run.py:1652`) is `Bash(<test_command>:*)` only. The agent is refused when it chains
  (`cd x && ...`, `... | tail`, `;`), and is never allowed `item_test_command`'s prefix, even though the runner uses it.
- The prompt (`build_prompt`, `auto_run.py:1043`) never tells the agent to run the command on its own.

## Key decisions
- **Fix the runner's own run with a pure helper.** `shell_command(cmd, windows=None)`: on Windows, when the first token
  contains `/`, turn it into backslashes and quote it; otherwise unchanged. Pure, so tests run on Linux.
- **Don't widen the allowlist to arbitrary chains** (safety). Instead: add `item_test_command`'s prefix (the text before
  `{tests}`) to the allowlist, and tell the agent to run test commands alone (no `cd`, `&&`, `;`, pipes or redirects)
  because chained commands are refused.

## Slices
- **Slice 1 Windows test runs work.** After it, the runner's own test run works with a venv path on Windows and the
  agent can run the project's per-item tests without being refused.

## Journeys
None (runner internals); tests prove it.

## Reuse check
Not applicable (stdlib).

## Needs a person
- A real Windows run to confirm (this container is Linux; tests simulate Windows).

## Execution (local only)
As before: `--enqueue windows-test-commands --allow-dirty --max-iterations 3`, review, remove the worktree.

## Queue items
- [ ] **Z1 The runner's own test run works with a venv path on Windows.** In `auto-runner/bin/auto_run.py`, add `shell_command(cmd, windows=None)` (`windows` defaults to `os.name == 'nt'`): on Windows, when the first whitespace-separated token of `cmd` contains `/` and is not already quoted, replace its `/` with `\` and wrap it in double quotes; anything else is returned unchanged; on other systems always unchanged. `run_tests()` runs `shell_command(command)`. Log lines and events keep the command as configured. Update `auto-runner/README.md` (test_command on Windows).
  *Slice:* 1 Windows test runs work
  *Kind:* fix
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_windows_commands.py` passes (new file): `shell_command('.venv/Scripts/python.exe tests/run_all.py', windows=True)` == `'".venv\\Scripts\\python.exe" tests/run_all.py'`; `'python -m pytest -q'` unchanged on Windows; an already quoted first token unchanged; any command unchanged with `windows=False`; and `run_tests` passes the converted command to `subprocess.run` (monkeypatched `os.name`/`subprocess.run`).
- [ ] **Z2 The agent may run per-item tests and is told not to chain commands.** In `auto-runner/bin/auto_run.py`, extend the allowed tools built at the `allowed = ...` line: when `item_test_command` is set and differs from `test_command`, also allow `Bash(<item_test_command up to {tests}, stripped>:*)` (the whole command when it has no `{tests}`); no duplicate entries. In `build_prompt`, when a test command is set, add one sentence: run test commands on their own, starting exactly with the configured command (no `cd`, `&&`, `;`, pipes or redirects), because chained commands are refused. Update `auto-runner/README.md` (allowed tools and the prompt).
  *Slice:* 1 Windows test runs work
  *Kind:* fix
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_windows_commands.py tests/auto_runner/test_runner.py` passes, including new tests: with `item_test_command` `python -m pytest -q {tests}` and `test_command` `python tests/run_all.py`, the agent's `--allowedTools` holds both `Bash(python tests/run_all.py:*)` and `Bash(python -m pytest -q:*)` once each; with them equal only one entry; the prompt contains the no-chaining sentence when a test command is set and not when the project is check-only.

## Verification
Runner's run, then I read the diff and run `python -m pytest -q tests/auto_runner/test_windows_commands.py tests/auto_runner/test_runner.py tests/auto_runner/test_docs_check.py` in the worktree.

## Spec check
`autospec.py check`: no findings.
