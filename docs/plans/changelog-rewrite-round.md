# Changelog sentence: tell the agent the rules, and retry instead of stopping

## Intent
A changelog sentence that breaks a rule (most often: longer than 200 characters) must not stop an unattended run. For:
everyone running with `changelog.enabled`. Success: the prompt states the limits, and a refused sentence gets one
rewrite round on the same item instead of "stopping so a person can look". Seen 4 times in 5 runs today.

## Context
- `changelog_paragraph()` (`auto-runner/bin/auto_run.py:1019`) never states the length limits (`autochange.MIN_LEN`,
  `MAX_LEN`) or the one-line/one-sentence rules checked by `autochange.validate_sentence`.
- A refused sentence sets result `changelog` and stops the run (`auto_run.py:~2334`), although the item's code is
  committed and green. Red suites already get fix rounds (`reopen`, `fix_note`, `review.max_fix_rounds`).

## Key decisions
- **State the rules in the prompt** from the constants, so they never drift.
- **One rewrite round, reusing the fix-round machinery:** on a refused sentence, reopen the item with a note that the
  code is done and only `.auto/changes/<item>.txt` must be rewritten (naming the errors), counted in the item's fix
  rounds; when the rounds are used up, stop as today.

## Slices
- **Slice 1 A too-long sentence no longer stops the run.**

## Journeys
None; tests with a fake agent prove it.

## Reuse check
Not applicable.

## Needs a person
None.

## Queue items
- [ ] **AC1 The agent is told the changelog rules and gets a rewrite round.** In `auto-runner/bin/auto_run.py`, make `changelog_paragraph` say the sentence must be one line, one sentence, between `autochange.MIN_LEN` and `autochange.MAX_LEN` characters (numbers taken from the constants). Where a refused changelog sentence now stops the run (`entry['result'] == 'changelog'`), instead, while the item's fix rounds (`fix_rounds`, `review.max_fix_rounds`) are not used up: `reopen` the item with why "changelog refused", set `pending_fix[item]` to a new `changelog_note(item, errors, round, max)` saying the code is already committed and only `.auto/changes/<item>.txt` must be rewritten to fix the listed errors before ticking the box again, set the item `queued` with "changelog refused; rewrite round N of M", remember the first attempt's code commit (`changelog_commit[item] = entry['commit']`), give the round its own iteration (`budget[0] += 1`) and continue; on the rewrite round pass that saved commit to `changelog_step` and use it as `entry['commit']`; when the rounds are used up, stop exactly as today. Update `auto-runner/README.md` (changelog gate).
  *Slice:* 1 A too-long sentence no longer stops the run
  *Kind:* fix
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_runner.py tests/auto_runner/test_changelog.py tests/auto_runner/test_docs_check.py` passes, with new tests driving `run()` with a fake `claude`: the prompt contains "10 to 200 characters"; a first attempt writing a 250-character sentence and a second writing a valid one ends with exit 0, one changelog entry that cites the first attempt's commit, and the item done, and the second prompt contains the rewrite note naming the error; a sentence still invalid after the rounds stops with reason `changelog` as today. If `tests/auto_runner/test_changelog.py` does not exist, leave it out of the command.

## Verification
Runner's run, then I read the diff and run the acceptance command in the worktree.

## Spec check
First run: 1 finding (which commit the entry cites after a rewrite). Fixed: the first attempt's commit is kept and cited, with a test assertion.
