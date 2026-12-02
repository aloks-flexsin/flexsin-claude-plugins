# Task 50 — Per-item tests by default, full suite once before push

## Intent
Fast runs without configuration: each item's gate runs only that item's tests, and the whole suite runs once before the
branch is pushed. For: every project with a pytest suite (a 5-item run spent ~75 min re-running a 15-min suite).
Success: with only `test_command` set to a pytest command, item gates are `scope: item`, one `scope: final` full run
happens before publishing, and a red final run stops the run. Out of scope: fix rounds after a red final run (queue items
T4/T5, task 27), per-item forms for non-pytest runners.

## Context
- `item_test_cmd(cfg, paths)` (`auto-runner/bin/auto_run.py:941`) returns None when `item_test_command` is empty, so the
  gate runs the full `test_command` after every item.
- Nothing runs the full suite before `publish()` when per-item runs were used.
- Queue item T3 (task 27, blocked, unbuilt) describes the final gate; this task builds it and supersedes T3.
- The `item_test_command` row in `auto-runner/README.md` wrongly says the helpers are unused.

## Key decisions
- **Derive, don't require.** New `effective_item_test_command(cfg)`: an explicit value wins; the value `off` disables;
  when empty and `test_command` is a pytest command (`<python> -m pytest ...` or `pytest ...`), derive
  `<test_command> {tests}`; otherwise ''. Used by `item_test_cmd`.
- **Final gate before publish:** when at least one item in this run used `scope: item` and the loop ended with no open
  items, run the full `test_command` once (event `tests`, `scope: final`, item None). Green → publish as today. Red →
  exit 1, reason `suite_red`, stop like any other red (the existing stop path pushes the work as a draft).
- Setup writes nothing new: deriving at run time covers existing projects too.

## Slices
- **Slice 1 Items test only what they touch, by default.** After it, pytest projects get per-item gates with no config.
- **Slice 2 The full suite guards the push.** After it, a branch is pushed for review only after one green full run.

## Journeys
None (runner internals); tests with fakes prove it.

## Reuse check
Not applicable.

## Needs a person
- Close queue item T3 (superseded) and decide whether T4/T5 (fix rounds after a red final run) are still wanted.

## Execution (local only)
`--enqueue per-item-tests-default --allow-dirty --max-iterations 3`, review, remove the worktree.

## Queue items
- [ ] **AB1 Per-item tests by default for pytest projects.** In `auto-runner/bin/auto_run.py`, add `effective_item_test_command(cfg)`: `item_test_command` stripped when set and not `off`; '' when it is `off`; when empty and `test_command` matches `^\S*python\S*(?:\.exe)?\s+-m\s+pytest\b` or `^pytest\b` (case-insensitive), `test_command + ' {tests}'`; else ''. `item_test_cmd` uses it instead of the raw setting. Document `off` and the default in `auto-runner/config.schema.json`'s description and in `auto-runner/README.md` (also fix the line saying the helpers are unused).
  *Slice:* 1 Items test only what they touch, by default
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_runner.py tests/auto_runner/test_config.py tests/auto_runner/test_docs_check.py` passes, with new tests: `test_command` `python -m pytest -q` and empty `item_test_command` → `python -m pytest -q {tests}`; `.venv/Scripts/python.exe -m pytest -q` → that plus ` {tests}`; `pytest -x` → `pytest -x {tests}`; `npm test` → ''; explicit `runitem {tests}` wins; `off` → '' and `item_test_cmd` returns None; and a `run()` with a fake `claude` on a pytest project whose item names `tests/test_a.py` gets a `tests` event with `scope: "item"` with no `item_test_command` set.
- [ ] **AB2 One full suite before the push; red stops the run.** In `run()` of `auto-runner/bin/auto_run.py`, track whether any item this run had `scope: "item"`. After the loop ends with no open items and before the publish step, when it did: run the full `test_command` through the same `tests` function, emit a `tests` event with `scope: "final"` (item None), and update the "suite at the last independent run" line. Green: publish as today. Red: say which command was red with the last 5 lines of its output, set `exit_code, reason = 1, 'suite_red'` and return 1 before the green publish (the existing stop path then pushes the work as a draft, as for any stop). Add `suite_red` to `auto-runner/central/ui.py` `REASONS` ("stopped: the full suite was red before the push") and `NEXT_STEP` ("Read the run log and fix the failing tests.") when missing. In the prompt's green-tests sentence, when per-item tests are in effect, say the runner runs the item's own tests after it and the whole suite before the branch is pushed. Update `auto-runner/README.md` and `auto-runner/central/README.md`.
  *Slice:* 2 The full suite guards the push
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_runner.py tests/auto_runner/test_docs_check.py` passes, with new tests driving `run()` with fakes: per-item gates then a green final run → `tests` events with `scope` item then `final`, publish called once and not as a draft; a red final run → exit 1, reason `suite_red`, only the draft publish, output names the command; a run whose items all used the full suite → no final run; `ui.REASONS['suite_red']` and `ui.NEXT_STEP['suite_red']` exist.

## Verification
Runner's run, then I read the diff and run the acceptance commands in the worktree.

## Spec check
`autospec.py check`: no findings.
