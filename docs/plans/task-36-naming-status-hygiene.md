# T-36 Task naming and status hygiene

(The autonomy plan that used to live in this file is kept in the repository at `docs/plans/autonomy-by-default.md`.)

## Intent
People reading the central board, My work and the runner's PRs should be able to trust what a task is called, whether it
is finished, how it relates to other tasks, and which number means what. Today titles cannot be corrected, a closed task
shows "rejected", duplicates and follow-ups are only words in titles, `#31` means both a task and a PR, slugs end
mid-word, the planner picks item letters by hand (21 of 26 used) and merged runner branches pile up (~60). Success: every
point in the task's "Done when" is covered by a test with fakes, and the READMEs describe it. Out of scope: deleting the
old branches, renaming existing branches or plan files, merging the person's accounts.

## Key decisions
- **Two new closed states:** `done_elsewhere` (needs a PR link, counts as done) and `closed` (needs a reason, counts as
  closed, not done). Plan reject keeps `rejected`. Existing rows are left as they are.
- **One choke point for titles:** a `clean_title()` used by `tasks.create()` and the new edit, so the page, the API, the
  supervisor, friction drafts and `autotasks.py add` all get the same rule: trim ends (spaces, stray punctuation,
  unbalanced quotes, replacement characters), capital first letter, at most 70 characters (refused with the reason),
  a warning for very short or vague titles, and refusal of agent chatter (a title that starts like a sentence of
  narration: "I ", "Let me", "Now I", "Sure", "Okay", or ends with a full stop after 6+ words). Friction drafts shorten
  their own generated title to fit instead of being refused.
- **Links as columns:** `follow_up_of` and `duplicate_of` (task numbers) on `project_task`, beside `depends_on`. Marking a
  duplicate closes the task (`closed`, reason "Duplicate of T-N"). Both ends show the link (reverse lookup query).
- **`T-N` is display only:** a `task_ref(n)` helper ("T-31") used in pages, notifications, activity sentences, confirm
  dialogs, the runner's PR title and body, its commit messages, the changelog entries and `autotasks` output. URLs, the
  API, branch names and folder slugs keep the number; inputs accept `T-31`, `#31` or `31` (`parse_task_ref`).
- **Slugs:** `autotasks.brief` and `auto_run.branch_brief` cut at the last word boundary within their limit, and the
  branch brief of a `task-N-...` request is not cut a second time mid-word.
- **Item IDs from the tooling:** the planner may write any letter; when a request is added to the queue
  (`apply_pending`, the one path every request takes) the runner re-letters it to the next free letter across the
  queue and every pending request, going to two letters (AA, AB, ...) after Z; references to the old IDs inside the
  request's own text change with them. Prompts say the letter is assigned by the tooling.
- **Branch cleanup:** the Supervisor deletes a runner branch (`*-claude-auto-runner/...`, never the base or a protected
  branch) on the forge right after a merge it recorded; the runner deletes its local merged branch when it starts a new
  one in the reused worktree. Old branches are a person's one-off cleanup.

## End to end
- Data: new columns `project_task.follow_up_of`, `duplicate_of` (INTEGER, nullable) via `db.COLUMNS_ADDED` and
  `schema.sql`; statuses are text, no migration. Needs `python -m central init-db` after deploy.
- Security: edit and link changes allowed for the assignee, a manager or above, an admin and the Supervise stage
  (`can_manage`); others get 403 (API) or 404 (page, as the existing guards do). Every change audited and in the
  activity feed.
- Errors: refused titles and missing PR link or reason come back as 400 with the reason, on the page as a form error.
- Rollback: revert the PRs; new columns stay unused. Docs: both READMEs and the central guide.

## Slices
1. **Edit a task** – a person corrects a title or description on the task page or through the API.
2. **Honest closed states** – Done elsewhere (with PR) and Closed, not done (with reason), counted correctly.
3. **Clean titles everywhere** – every way of adding a task gets the same title rules.
4. **Links between tasks** – follow-up and duplicate links, set on the page and by `autotasks.py add`.
5. **One way to refer to a task** – `T-N` in every text people read; `#N` still accepted.
6. **Clean names in the runner** – word-boundary slugs, tooling-assigned item letters, merged branches deleted.

## Journeys
- **J1 Fix a typo.** Slice 1. Roles: developer (assignee), viewer.
  1. As developer, open your task T-25, edit its title from "PR description rules fro autorunner" to "PR description rules for auto-runner" and save.
  2. As viewer, open the same task page.
  *Expect:* the new title shows, the activity says the title was edited, and the viewer sees no edit form.
- **J2 Close without pretending.** Slice 2. Roles: manager.
  1. As manager, close an open task as Done elsewhere with a PR link, and another as Closed, not done with a reason.
  2. Open the board's History.
  *Expect:* the first shows "Done elsewhere" with its PR link and counts as done; the second shows "Closed" with the reason and is not counted as done.
- **J5 A messy title is cleaned or refused.** Slice 3. Roles: developer.
  1. As developer, add a task titled ` "UI UX` and save it.
  2. Edit that task's title to a 71-character sentence and save.
  *Expect:* the task is saved as "UI UX" with a warning that the title is vague; the 71-character title is refused with the reason and the old title stays.
- **J3 A duplicate closes itself.** Slice 4. Roles: manager.
  1. As manager, open T-26 and mark it a duplicate of T-34.
  2. Open T-34.
  *Expect:* T-26 is closed with "Duplicate of T-34"; T-34 lists T-26 as its duplicate.
- **J4 T-N everywhere.** Slice 5. Roles: developer.
  1. As developer, open the bell after a plan of yours waits for approval, then the task list.
  *Expect:* the notification and the list say "T-N", and typing "#N" in a depends-on field still links that task.

## Libraries first / Reuse check
No new capability or package: Flask, the existing templates and `_ui.html` macros, `ui.confirm_page`, `audit.record`,
`shell._sentence`, `queue.ITEM`/`ITEM_ID` (already allow two-letter IDs), `autoforge.GithubForge` (one new call, the
GitHub REST `DELETE /repos/{owner}/{repo}/git/refs/heads/{branch}`), `autotasks` CLI. Nothing needs a Reuse check row.

## Changelog and docs
The changelog is on for this repository: the runner adds one `CHANGELOG.md` line per item (each item has a `*Kind:*`).
Each item updates the README(s) for what it changes, so every item passes the docs check on its own.

## Spec check
The separate reviewer (`autospec.py check`) found three things, all fixed: READMEs were left to the last item (now
each item updates the README for its own change, and the bin items run `test_docs_check.py`); slice 3 had no journey
(J5 added); Y6 did not say where a changelog entry gets its task number (now the run's current task, and an entry with
no task is unchanged). A second check found two more, both fixed: Y4 writes "T-N" itself before Y5's helper exists,
and Y4's acceptance now runs `test_supervisor_api.py` and `test_autonomy.py`, which read the added columns. The
revision limit (2) is reached; these last fixes were not re-checked.

## Needs a person
- Run `python -m central init-db` after the central part is deployed (two new columns).
- The one-off cleanup of the ~60 old merged runner branches (listed, never automatic).
- Assumed: existing `rejected` rows that were really closes stay as they are unless a person re-closes them (the task says so).

## Queue items
- [ ] **Y1 Edit a task's title and description.** In `auto-runner/central/tasks.py` add `edit(db, project, row, account, title, description, moment)` (allowed by `can_manage`, title through `_text` for now), a page route `POST /projects/<slug>/tasks/<n>/edit` with a form on `templates/task.html` (shown only to those who may edit) and an API route `PATCH /api/v1/tasks/<n>` (bearer token, 403 for others). Write audit `task.edit` with `{"number", "fields": [...], "from", "to"}` and make `shell._sentence` describe it in the activity feed. Nothing else on the task changes. Describe editing in `auto-runner/central/README.md` in this item.
  *Slice:* 1 Edit a task
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/central/test_task_edit.py` passes (new file: the assignee edits title and description from the page and the API; a manager may; a viewer gets 404 on the page and another developer 403 on the API; the audit row and the activity sentence exist).
- [ ] **Y2 Done elsewhere and Closed, not done.** Add statuses `done_elsewhere` and `closed` to `STATUSES`/`DESCRIBE` in `tasks.py` and labels in `ui.py` `STATUS`. Replace the single close with two actions on the task page and in the API: Done elsewhere (requires an `https://` PR link, stored in `pr_url`) and Closed, not done (requires a reason, in `note`); both from `CLOSABLE`, audited as `task.close` with `{"as": "done_elsewhere"|"closed"}`. Plan reject stays `rejected`. Count `done_elsewhere` with done and `closed` apart: the list tabs (`STATES`), `DONE_STATUSES` and the History count in `templates/tasks.html`, My work "Recently done" (`mywork.py`), `shell.open_tasks`, and `frictions.task_ended` (a `done_elsewhere` counts as fixed, `closed` as rejected). `task.html` shows "Done elsewhere" with the link or "Closed" with the reason. Describe both states in `auto-runner/central/README.md`.
  *Slice:* 2 Honest closed states
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/central/test_task_close_states.py tests/central/test_tasks.py tests/central/test_tasks_board.py tests/central/test_my_work.py tests/central/test_friction_loop.py` passes, including new tests that Done elsewhere needs a PR link, Closed needs a reason, a plan reject is still `rejected`, and History and My work count each correctly.
- [ ] **Y3 One title rule for every way of adding a task.** Add `clean_title(text) -> (title, warnings)` in `tasks.py` (raises `TaskError` with the reason): trim surrounding spaces, stray punctuation, unbalanced quotes and replacement characters at both ends, capitalise the first letter, refuse over 70 characters ("put the detail in the description"), refuse agent chatter (starts with "I ", "I'm", "Let me", "Now I", "Sure", "Okay", or six or more words ending in a full stop), warn on fewer than three words or a title of only generic words ("UI UX", "fix", "update"). Use it in `create()` and `edit()`; return the warnings to the page (shown under the form) and in the API reply (`"warnings": [...]`). In `frictions.py` shorten the generated "Runner friction[ came back]: <signature>" title at a word boundary to fit 70. `autotasks.py add` and the supervisor's add print the service's refusal reason as they do today. Describe the title rules in `auto-runner/central/README.md`.
  *Slice:* 3 Clean titles everywhere
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/central/test_task_titles.py tests/central/test_friction_drafts.py tests/central/test_supervisor_api.py tests/auto_runner/test_central_tasks.py` passes, including new tests feeding `"#14 : Approve�"`, `"#19 �0010)\""`, a 71-character title, `"UI UX"` and a chatter sentence through the page, the API, the supervisor route and `autotasks.add`.
- [ ] **Y4 Follow-up and duplicate links.** Add `follow_up_of` and `duplicate_of` (INTEGER, nullable) to `schema.sql` and `db.COLUMNS_ADDED`; accept `follow_up_of`, `duplicate_of` and `depends_on` on create (page, API) and on edit (Y1's routes), each checked to be another task of the same project. Setting `duplicate_of` closes the task as `closed` with the reason "Duplicate of T-N" (audited); write the `T-N` text with `f"T-{n}"` here, which Y5 switches to `task_ref`. `task.html` shows "Follow-up of", "Duplicate of", "Depends on" and, by reverse lookup, "Follow-ups", "Duplicates" and "Needed by". `autotasks.py add` gets `--follow-up-of N` and `--depends-on N[,M]`. Update the tests that pin the added-columns list if they include `project_task`. Describe the links in `auto-runner/central/README.md` and the new `add` flags in `auto-runner/README.md` (bin changed).
  *Slice:* 4 Links between tasks
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/central/test_task_links.py tests/central/test_repo_url.py tests/central/test_repo_projects.py tests/central/test_personal.py tests/central/test_frictions.py tests/central/test_supervisor_api.py tests/central/test_autonomy.py tests/auto_runner/test_central_tasks.py tests/auto_runner/test_docs_check.py` passes, including new tests that a link shows on both tasks, a duplicate closes, a link to another project's task or to itself is refused, and `autotasks.py add --follow-up-of 3 --depends-on 4,5` sends the fields.
- [ ] **Y5 T-N in the central service.** Add `task_ref(n)` ("T-31") and `parse_task_ref(text)` (accepts "T-31", "t-31", "#31", "31") in `tasks.py`; use `task_ref` in `notifications.task_text` and `run_stopped`, `shell._sentence`, every confirm question in `tasks.py`, and the templates that print a task number (`task.html`, `tasks.html`, `my_work.html` and the others found by searching for `#{{`); use `parse_task_ref` for every task-number input (depends-on and the link fields). URLs, the API and slugs are unchanged. Describe `T-N` in `auto-runner/central/README.md`.
  *Slice:* 5 One way to refer to a task
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/central/test_task_refs.py tests/central/test_notifications.py tests/central/test_tasks_pages.py tests/central/test_my_work.py` passes, including new tests that notifications, the task list and the activity say "T-N", and that "#N" and "T-N" both resolve in a depends-on field.
- [ ] **Y6 T-N in what the runner writes.** In `auto-runner/bin`: `autotasks.line` and the CLI messages print `T-N`; `autopr.py` writes "Linked Issue: T-N" and PRs as "PR #N"; `auto_run.pr_title` turns a `task-N-...` brief into "T-N ..." ; the runner's `Queue:` commit message for a task request names `T-N`; `autochange.format_entry` takes an optional `task` number and writes the entry as `- <sentence> _(T-31 · Y4 Title; commit ...; acceptance: ...; tests: ...)_`. The number comes from the run's current task (`autotasks.current(auto)['number']`, the task the run was started for), passed by `auto_run.changelog_step`; a run with no current task writes the entry exactly as today. `#N` input to `autotasks` (`decide`, `manual`, `start`) still works. Update `auto-runner/README.md` for all of this.
  *Slice:* 5 One way to refer to a task
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_autopr.py tests/auto_runner/test_team_rules.py tests/auto_runner/test_changelog.py tests/auto_runner/test_central_tasks.py tests/auto_runner/test_docs_check.py` passes, including new tests for the PR title and body, the queue commit message, a changelog entry and `autotasks list` output saying "T-N", and `autotasks.py decide '#12' approve` resolving task 12.
- [ ] **Y7 Slugs end on a whole word.** `autotasks.brief` (30) and `auto_run.branch_brief` (40) cut at the last `-` within the limit (a single long word is still cut at the limit), and a `task-N-<brief>` request slug is not cut again mid-word when it becomes the branch brief. The title used is the one fetched at build start, as today. Update `auto-runner/README.md` where it describes slugs and branch names.
  *Slice:* 6 Clean names in the runner
  *Kind:* fix
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_slugs.py tests/auto_runner/test_team_rules.py tests/auto_runner/test_central_tasks.py tests/auto_runner/test_docs_check.py` passes, including new tests that "PR description rules fro autorunner" and "Supervisor P0 – P1 (decision record 0010)" give slugs and branch names that end on a whole word.
- [ ] **Y8 The tooling assigns item letters.** Add `queue.next_letter(texts)` (the first letter A–Z, then AA, AB, ... not used by any item ID in the given texts) and `queue.reletter(items_text, letter)` (every ID of the request and every reference to those IDs in its text, as whole words). In `auto_run.apply_pending`, before validating, re-letter the request when its letter is used by the queue or by another pending request, and say so in the run's output. Update `docs/planner-prompt.md` and `commands/auto.md` (the line about choosing a letter) to say the tooling assigns the final letter, and `auto-runner/README.md` (bin and commands changed).
  *Slice:* 6 Clean names in the runner
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_item_letters.py tests/auto_runner/test_runner.py tests/auto_runner/test_run_scope.py tests/auto_runner/test_docs_check.py` passes, including new tests that a request using a taken letter is re-lettered (references too), two pending requests never share a letter, and after all 26 letters the next is AA.
- [ ] **Y9 Delete a runner branch once it is merged.** Add `delete_branch(branch)` to `autoforge.Forge`/`GithubForge` (REST `DELETE .../git/refs/heads/<branch>`; a 404/422 for a branch already gone counts as done). In `autosupervisor.merge_step`, after a merge recorded `done`, delete the PR's head branch when it matches `*-claude-auto-runner/*` and is neither the base nor `lanes.protected`; record the outcome in the merge result. In `auto_run.run`, when the reused worktree's branch is merged (`own == 0`) and a new branch starts, delete the old local branch (`git branch -d`). Update `auto-runner/README.md` (forge, Supervisor merge step, worktree reuse) and `auto-runner/central/README.md` (the merge records the deleted branch) for this item, marked unverified against the live service.
  *Slice:* 6 Clean names in the runner
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_autoforge.py tests/auto_runner/test_supervisor_pass.py tests/central/test_supervisor_e2e.py tests/auto_runner/test_runner.py tests/auto_runner/test_docs_check.py` passes, including new tests that a merged runner branch is deleted through the fake forge, a person's branch and the base never are, and the runner drops its merged local branch.
