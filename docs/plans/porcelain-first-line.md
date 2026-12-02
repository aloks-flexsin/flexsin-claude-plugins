# Task 45 — Dirty-tree check misreads the first `git status` line

## Intent
The runner must stop flagging its own queue file as uncommitted work. For: anyone running auto-runner unattended (seen on a
Windows project, but it happens on every OS). Success: a modified queue file that is the first `git status --porcelain`
line is ignored, so the runner starts and continues. Out of scope: other dirty-tree policy changes, Windows quoting (task 48).

## Context
`git()` (`auto-runner/bin/auto_run.py:114`) returns `r.stdout.strip()`. For porcelain output this removes the leading space
of the first line only (` M .auto/queue.md` → `M .auto/queue.md`). `leftovers()` (`auto_run.py:1091`) then reads the path as
`ln[3:]` → `auto/queue.md`, which `_is_ignored()` doesn't match, so the run refuses to start (`auto_run.py:1605`) or stops
with result `leftovers` (`auto_run.py:2198`).
Trivial size (about ten minutes); run through the runner anyway, as asked.

## Key decisions
- **Fix in `leftovers()`, not `git()`.** `git()` has many callers that rely on stripping; changing it is riskier. Choice:
  `leftovers()` calls git with its own `subprocess.run` (or a `git(..., strip=False)` keyword defaulting to today's
  behaviour) and uses `rstrip('\n')` per line. Chosen: add `strip=True` keyword to `git()`, pass `strip=False` here.
- Other porcelain users (`autochange.py:174`, `autocentral.py:346`) only test emptiness, so they are unaffected.

## Slices
- **Slice 1 The queue file never blocks the runner.** After it, a run with a modified queue file as the first status line starts and finishes cleanly.

## Journeys
None (no UI); the acceptance test is the proof.

## Reuse check
Not applicable (no new capability; stdlib only).

## Execution (local only)
- Before the run, set `"publish": {"push": false, "pull_request": false}` in `.claude/auto.json` **uncommitted** (run with
  `--allow-dirty`), so the runner commits on its own local branch and pushes nothing. Restore the file after all tasks.
- Request folder `.auto/pending/porcelain-first-line/`; run `auto_run.py --enqueue porcelain-first-line --allow-dirty --max-iterations 1 --max-budget-usd 5`.
- After the run: review the diff, then `git worktree remove ../flexsin-claude-plugins-auto` (branch kept) so task 46 gets a fresh branch from `origin/main`.

## Needs a person
- Pushing/merging the local branch (local-only run). Central task 45 stays open on the service until then; a runner
  elsewhere could take it, so pause other watchers or mark it in progress.

## Queue items
- [ ] **X1 Dirty-tree check keeps the first status line intact.** In `auto-runner/bin/auto_run.py`, give `git()` a keyword `strip=True` (today's behaviour by default); with `strip=False` return stdout with only trailing newlines removed. Make `leftovers()` call `git(cwd, 'status', '--porcelain', '-uall', check=False, strip=False)` so each line keeps its two status columns and `ln[3:]` is the path. Do not change any other caller of `git()`. Add a test in `tests/auto_runner/test_runner.py` that, in a temp repo, commits the queue file, modifies it (unstaged, so the porcelain line starts with a space and sorts first) and asserts `leftovers()` returns `[]`, plus one where another first-line file is still reported with its full path. Update `auto-runner/README.md` (dirty-tree check note).
  *Slice:* 1 The queue file never blocks the runner
  *Kind:* fix
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_runner.py` passes, including the new tests `test_leftovers_ignores_queue_file_on_first_status_line` and `test_leftovers_keeps_full_path_of_first_line`.

## Verification
The runner's independent test run, then I read the diff and rerun `python -m pytest -q tests/auto_runner/test_runner.py tests/auto_runner/test_docs_check.py` in the worktree.

## Spec check
`autospec.py check`: no findings. Nothing changed; nothing open.
