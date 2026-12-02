# Task 46 — Setup commits the files it creates

## Intent
After `/auto-runner:setup` (init `--apply`), the runner must start without anyone committing setup's files by hand. For:
anyone setting up a new project. Success: right after `auto_init.py --apply`, the runner's dirty-tree check
(`auto_run.leftovers`) on the project is clean, and setup's files sit in one commit on a setup branch ready for a PR.
Out of scope: pushing or opening the PR (the session or person does that per team rules), changing what setup writes.

## Context
`auto_init.apply()` (`auto-runner/bin/auto_init.py:535`) writes `.claude/settings.json`, `.claude/auto.json`, the queue,
`.gitignore`, `.github/workflows/tests.yml`, release workflow files, `AUTO_RULES.md` and the CLAUDE.md routing section,
and commits none of them. `auto_run.run()` then refuses: "The project has uncommitted changes" (`auto_run.py:1605`).
Seen on a Windows project setup.

## Key decisions
- **Commit in `apply()`, not a separate step.** Options: (a) print "commit these files"; (b) commit them. Chosen (b),
  default on, `--no-commit` to opt out: people forgot (a) in real use.
- **Which branch.** Team rules forbid committing to the base branch. On the base branch (`plan['base']`), create
  `<user>/<account>-claude-<surface>/chore/auto-runner-setup` from HEAD (add the date when taken) and commit there; on any
  other branch, commit on that branch. `--surface` defaults to `cli`. User/account from `AUTO_RUNNER_USER` /
  `AUTO_RUNNER_ACCOUNT` (reuse `autosafe` name checks).
- **Only setup's paths.** `git add -- <paths>` then `git commit -- <paths>` so other uncommitted work is never swept in.
  If a target file was already dirty before setup (e.g. CLAUDE.md), no commit: the output says which and how to commit.
- **No identity, no git, nothing changed** → no commit; print the file list and the exact commands to commit them.
- Commit author name is the identity prefix; email from git config.

## Slices
- **Slice 1 Setup leaves a clean tree.** After it, `auto_init.py --apply` ends with setup's files committed on a setup
  branch and the runner starts.

## Journeys
None (CLI only); the tests are the proof.

## Reuse check
Not applicable (stdlib + git, as today).

## Needs a person
- Pushing the setup branch and merging its PR (the runner starts from `origin/<base>`, so it needs those files merged).

## Execution (local only)
Same as task 45: publish off (uncommitted), `--enqueue setup-commits-files --allow-dirty --max-iterations 1`, review,
then remove the worktree.

## Queue items
- [ ] **J1 Setup commits the files it wrote.** In `auto-runner/bin/auto_init.py`, keep `apply()`'s return value unchanged and have it record the repo-relative paths it wrote or changed in `plan['written']` (settings.json, auto.json, created files, routing file, .gitignore; not `.auto/` files). Add `commit_setup(project, base, paths, env, surface='cli')`. `main()` passes `base = autocfg.detect_base_branch(project)` (the same call `make_plan` uses; on `BaseBranchUnknown`, no commit with the reason). Identity: use `autosafe.runner_identity` and `autosafe.runner_name_problems` (print their messages); build the prefix `f'{user}/{account}-claude-{surface}'` with the same `_plain` rule; check a taken branch with `auto_run.branch_taken` (suffix `-YYYYMMDD` when taken). Before `apply()` runs, `main()` records which target paths are already dirty (`git status --porcelain -- <paths>`); if any is, do not commit and print which and the commands to run. Behaviour: on the base branch, create and switch to `<prefix>/chore/auto-runner-setup`; on another branch, stay; then `git add -- <paths>` and `git -c user.name=<prefix> commit -m "chore: set up auto-runner" -- <paths>` (the identity is the author name; email from git config); return (branch, sha) or (None, reason). No commit, with the printed reason and the commands, when identity is missing or invalid, the folder is not a git repo, HEAD is detached, the repo has no commits, or nothing changed. `main()` calls it after `--apply` unless `--no-commit`; add `--surface` (cli, desktop, browser). It prints the branch and the next step ("push it and open a pull request to <base>"). Never push. Other uncommitted files in the project must stay uncommitted. Update `auto-runner/commands/init.md` and `auto-runner/commands/setup.md` (after apply: push the setup branch and open the PR), and `auto-runner/README.md`.
  *Slice:* 1 Setup leaves a clean tree
  *Kind:* fix
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_init.py tests/auto_runner/test_init_rule.py tests/auto_runner/test_init_central.py tests/auto_runner/test_release.py tests/auto_runner/test_central_status.py` passes, including new tests: on the base branch `--apply` creates `<user>/<account>-claude-cli/chore/auto-runner-setup`, commits exactly setup's files, and `auto_run.leftovers(project, cfg)` is then `[]`; an unrelated dirty file stays uncommitted; a `.gitignore` already dirty before setup means no commit and a printed reason; the test repos set a local git user.email; on a feature branch it commits there; `--no-commit` and missing identity leave the files uncommitted and print the commands; nothing is pushed (no remote call).

## Verification
Runner's independent run, then I read the diff and run `python -m pytest -q tests/auto_runner/test_init.py tests/auto_runner/test_init_central.py tests/auto_runner/test_init_rule.py tests/auto_runner/test_docs_check.py` in the worktree.

## Spec check
First run: 1 finding (how `apply()` returns the paths; other tests rely on its list). Fixed: paths go in `plan['written']`, return value unchanged, and the four affected test files joined the acceptance command. Second run: 4 findings (reuse identity/branch helpers, where base comes from, pre-dirty target files, commit author). All fixed in J1 as suggested. Not re-checked (review limit of 2 reached).
