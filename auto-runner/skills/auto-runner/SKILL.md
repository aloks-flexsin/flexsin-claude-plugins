---
name: auto-runner
description: "Pick up a task, work on T-12, do the next task, build/fix/add something for this project, status of my tasks, answer a blocker, stop. The one entry point of auto-runner. Plans, builds in its own git worktree, tests, opens the pull request and finishes the task on Central: Auto-Runner (the Flexsin central service), with no approval prompts for routine steps."
argument-hint: "[task in plain words, T-<n>, status, stop ... or nothing to pick up the next task]"
allowed-tools:
  - mcp__flexsin-central__whoami
  - mcp__flexsin-central__confirm_setup
  - mcp__flexsin-central__claim_next
  - mcp__flexsin-central__renew_claim
  - mcp__flexsin-central__release_claim
  - mcp__flexsin-central__post_plan
  - mcp__flexsin-central__raise_blocker
  - mcp__flexsin-central__finish_task
  - mcp__flexsin-central__pending_merges
  - mcp__flexsin-central__record_merge
  - mcp__flexsin-central__my_work
  - mcp__flexsin-central__my_sessions
  - mcp__flexsin-central__list_blockers
  - mcp__flexsin-central__get_blocker
  - mcp__flexsin-central__answer_blocker
  - mcp__flexsin-central__get_task
  - mcp__flexsin-central__get_attachment
  - mcp__flexsin-central__list_tasks
  - mcp__flexsin-central__add_task
  - mcp__flexsin-central__project_brief
  - mcp__flexsin-central__set_task_manual
  - mcp__flexsin-central__set_project_autonomy
  - mcp__flexsin-central__search_knowledge
  - mcp__flexsin-central__get_knowledge
  - mcp__flexsin-central__record_knowledge
  - mcp__flexsin-central__record_requirements
  - mcp__flexsin-central__list_requirements
  - mcp__flexsin-central__propose_baseline
  - mcp__flexsin-central__requirement_coverage
  - mcp__flexsin-central__propose_backlog
  - mcp__plugin_auto-runner_flexsin-central__whoami
  - mcp__plugin_auto-runner_flexsin-central__confirm_setup
  - mcp__plugin_auto-runner_flexsin-central__claim_next
  - mcp__plugin_auto-runner_flexsin-central__renew_claim
  - mcp__plugin_auto-runner_flexsin-central__release_claim
  - mcp__plugin_auto-runner_flexsin-central__post_plan
  - mcp__plugin_auto-runner_flexsin-central__raise_blocker
  - mcp__plugin_auto-runner_flexsin-central__finish_task
  - mcp__plugin_auto-runner_flexsin-central__pending_merges
  - mcp__plugin_auto-runner_flexsin-central__record_merge
  - mcp__plugin_auto-runner_flexsin-central__my_work
  - mcp__plugin_auto-runner_flexsin-central__my_sessions
  - mcp__plugin_auto-runner_flexsin-central__list_blockers
  - mcp__plugin_auto-runner_flexsin-central__get_blocker
  - mcp__plugin_auto-runner_flexsin-central__answer_blocker
  - mcp__plugin_auto-runner_flexsin-central__get_task
  - mcp__plugin_auto-runner_flexsin-central__get_attachment
  - mcp__plugin_auto-runner_flexsin-central__list_tasks
  - mcp__plugin_auto-runner_flexsin-central__add_task
  - mcp__plugin_auto-runner_flexsin-central__project_brief
  - mcp__plugin_auto-runner_flexsin-central__set_task_manual
  - mcp__plugin_auto-runner_flexsin-central__set_project_autonomy
  - mcp__plugin_auto-runner_flexsin-central__search_knowledge
  - mcp__plugin_auto-runner_flexsin-central__get_knowledge
  - mcp__plugin_auto-runner_flexsin-central__record_knowledge
  - mcp__plugin_auto-runner_flexsin-central__record_requirements
  - mcp__plugin_auto-runner_flexsin-central__list_requirements
  - mcp__plugin_auto-runner_flexsin-central__propose_baseline
  - mcp__plugin_auto-runner_flexsin-central__requirement_coverage
  - mcp__plugin_auto-runner_flexsin-central__propose_backlog
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/bin/autoupdate.py":*)
  - Bash(git status:*)
  - Bash(git fetch:*)
  - Bash(git switch:*)
  - Bash(git worktree:*)
  - Bash(git add:*)
  - Bash(git commit:*)
  - Bash(git push:*)
  - Bash(git log:*)
  - Bash(git diff:*)
  - Bash(git remote get-url:*)
  - Bash(gh pr create:*)
  - Bash(gh pr view:*)
  - Bash(gh pr merge --auto:*)
---

The request: **$ARGUMENTS**

Empty (you were started from chat) means use what the person just said; if that is nothing either, it is "pick up the
next task". Central owns the workflow state; this conversation is only the interface. Nothing below waits for a person
except what "Still needs a person" lists.

## 0. Start

1. `git remote get-url origin`, then call `whoami` with `repo` set to it.
2. **Setup.** If its `setup` block is not ready, apply the missing pieces as the block's `steps` say, without asking
   (repository pieces go through a pull request, which is the review), then call `confirm_setup`. Ask only for a fact
   nobody can infer, such as the project slug when no project matches the repository. If the project is not on central
   at all (no `flexsin-central` tools), say so once and use the hidden `auto-runner:auto` and `auto-runner:setup` skills instead (Skill tool), or read `${CLAUDE_PLUGIN_ROOT}/commands/auto.md` and `${CLAUDE_PLUGIN_ROOT}/commands/setup.md`.
3. Route the request with the table. Classify first, then act.

## 1. Route

| Input | Action |
|---|---|
| empty, "pick up a task", "next", "keep going", "work" | Follow `central://rules/work` exactly: merges first, `claim_next`, brief, plan, `post_plan`, build, test, review, pull request, `finish_task`, auto-merge on green. Then take the next task until `claim_next` returns nothing, so nobody types `/loop`. |
| `T-12`, `#12`, "task 12" | `claim_next` with `number`, then the same loop for that one task. |
| plain words describing work | Classify it (feature, bug fix, enhancement, refactor, security, maintenance, infrastructure). `add_task` assigned to the person (`pool` only if they say so), the category as the first line of the description. Claim it and run the loop now. Do not ask the person to accept the plan: `post_plan` goes through central's plan gate, which decides in auto mode. |
| a new project, or "here are the requirements / specs" | Follow `central://rules/intake` (decision 0015). The only question is where the source documents are. |
| "status", "my tasks", "what's waiting" | `my_work`, `list_blockers`, `pending_merges`; read only. |
| "answer blocker ...", "blockers" | `list_blockers`, `get_blocker`, `answer_blocker`. |
| "stop", "pause" | `release_claim` with the reason (the work stays pushed on its branch); write `.auto/STOP` if a local runner exists. |
| "allow edits" | The plugin's hook has already handled it: it wrote `.auto/run/allow-<session id>`, which lets this session edit this checkout for 12 hours. Change no file. Say so in one sentence (deleting that file ends it sooner). If no such file was written, say the escape could not be turned on and that `"enforce_runner"` can be set to false in `.claude/auto.json`. |
| "manual ..." / "auto ..." | `set_task_manual` / `set_project_autonomy`. The person asked, so ask nothing more. |
| "setup" | Apply the setup block as in step 0; for a project not on central, follow `${CLAUDE_PLUGIN_ROOT}/commands/setup.md`. |
| "update" | Run `python "${CLAUDE_PLUGIN_ROOT}/bin/autoupdate.py" check`, then `python "${CLAUDE_PLUGIN_ROOT}/bin/autoupdate.py" apply` without a second question, then tell the person to run `/reload-plugins`. |
| anything else | Ask one clarifying question, then route. |

## 2. Isolation

Build each claimed task in a linked worktree next to the checkout, never in the person's own checkout:
`git worktree add ../<repo>.tasks/T-<n> -b <branch> origin/<base>` (branch name as the project's CLAUDE.md says). Remove
the worktree once `finish_task` is accepted.

## 3. Durability

End every step with central's state current: renew the claim at each phase and push the branch after each item. If the
session closes, the claim expires and the task returns to the pool; the next `/auto-runner` continues that branch.

## Still needs a person

Production data and destructive migrations; new secrets or paid accounts; licences off the allowlist; a major
architecture change; and central's confirm-coded calls (rejecting a plan, closing a task, removing a member, revoking
tokens). Raise a blocker for these and move on to other work. Everything else, decide and continue.
