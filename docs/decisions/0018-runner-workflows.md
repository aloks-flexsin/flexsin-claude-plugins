# 0018: The unattended runner may use the shipped workflows

Status: **accepted** (2026-12-15, decided by Claude on the person's brief, see "Assumed"). Step 3 of 0017, which left the
unattended runner (`auto_run.py`) out on purpose. Builds on 0012 (autonomy by default) and 0017 (the `## Workflow plan`
section and the three shipped workflows).

## Context

`auto_run.py` launches one `claude -p` per queue item in an isolated git worktree, with a narrow `--allowedTools` list, a
`--disallowedTools Bash(git push:*)` rule and `--max-budget-usd`. 0017 let a person's interactive Claude run a workflow for
a task whose plan says so. This record lets the runner do the same, safely, and only when a project asks for it.

## Decisions

1. **Opt in, off by default.** A `workflows` object in `.claude/auto.json`: `enabled` (false), `allow` (the shipped names
   `understand`, `implement`, `verify`), `max_agents` (40), `max_usd` (15), `max_concurrent` (4), `timeout_minutes` (120).
   Validated like every other section; a name in `allow` that the plugin does not ship is ignored.
2. **Per item, from the approved plan.** The runner uses workflows for an item only when the config is on AND the item's
   approved plan (`.auto/applied/*/plan.md` or `.auto/pending/*/plan.md` of the newest request holding the item) has a real `## Workflow plan`. It re-reads the
   plan with the plan gate's own parser (`autogates.workflow_parse` and `workflow_numbers`, the same code the gate runs). A plan above
   `max_agents` or `max_usd` is not run with workflows: the item runs the old way and a `gate_stop` friction
   (`workflow_over_cap`) says why. The item's `--max-budget-usd` is the run's own, never above `max_usd` (see "Amended"). The plan
   text supplies two numbers and nothing else: it never decides a permission.
3. **Permissions.** `--allowedTools` gains only `Workflow(auto-runner:<name>)` for each allowed, shipped workflow (the syntax
   verified by trial, below). `--disallowedTools Bash(git push:*)` stays. The child gets
   `CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS=<max_concurrent>` and `--plugin-dir <this plugin>` so the workflows load. When
   `CLAUDE_CODE_DISABLE_WORKFLOWS` or `disableWorkflows` (project or user settings) is set, or the stream's init event lists no
   `Workflow` tool, the item runs the old way with a `gate_stop` friction (`workflow_disabled`, `workflow_unavailable`).
4. **Prompt.** An item with workflows gets a short block: run the planned stages by name through the Workflow tool, one at a
   time (`ultracode` does nothing in `-p`); the session merges slice branches, runs the tests and makes the ONE commit;
   never push; if the tool is refused, build the item the usual way and say so.
5. **Wall clock and claim.** `run_claude` gets a timeout (`workflows.timeout_minutes` for a workflow item; for any other
   item only when the config sets it, so nothing changes today) that stops the agent and its process group. A timeout is
   handled like a budget stop: the unfinished work is set aside as a `wip` commit and the item continues from it (at most
   `MAX_BUDGET_HANDOVERS` times), friction `usage_stop:timeout`. While the agent runs, the runner beats the item's central
   claim every 10 minutes (a claim lasts 2 hours) when the run has a central task (for every item, so the agent then runs in its own process group); a lost claim stops the agent, sets the work
   aside and ends the run as `claim_lost`. A run without a central task has no claim to beat. Ctrl-C on the runner stops the agent's process group too.
6. **Observability.** `step_label` shows `running the <name> workflow`. A new event kind `workflow_stage` (name, denied,
   agents seen, the three caps) is written per Workflow tool call, and central's `ingest.TYPES` knows it. `permission_denials`
   now reads the LAST result event: a workflow makes the CLI emit two (one when it launches, one at the end).
7. **Workflow worktrees.** Isolated agent worktrees live in `.claude/worktrees/` inside the item worktree. The runner never
   counts that path as leftovers or commits it (`set_aside`), adds it to the worktree's `info/exclude`, and after the run
   removes the agent worktrees whose branch is merged (and the branches); worktrees holding unmerged work stay and are
   reported.

## Amended (2026-12-28)

- `enabled` stays false. A proposal to turn it on by default (pull request 192) was dropped: see 0017, "Amended".
- The plan's Budget used to become the item's `--max-budget-usd`, so a plan could raise the run's ceiling or starve an item.
  It is now only an estimate the gate and the caps check.
- The prompt block passes `max_agents`, which the shipped scripts enforce per run.

## Probe facts (claude 2.1.347, 4 paid calls; trusted over guesses)

- Allow rule `Workflow(auto-runner:pushprobe)` works; the tool input is `{"name": "auto-runner:pushprobe"}`. Without a rule the
  call is refused with "Review dynamic workflow before running" and the final result is NOT an error: only
  `permission_denials` shows it.
- `--plugin-dir <dir>` loads `<dir>/workflows/*.js` as `<plugin>:<name>`; the `Workflow` tool then appears.
- A launch is asynchronous: the first `result` event arrives right after "Workflow launched in background", the second one
  carries the final text. Both carry the same cumulative `total_cost_usd`, which includes the subagents.
- Deny rules (`Bash(git push:*)`) reach workflow subagents. Subagents' tools must be in the allow list (`-p` cannot prompt).
- `CLAUDE_CODE_DISABLE_WORKFLOWS=1` removes the tool; `CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS=1` serialised two agents.

## Still unverified (treated conservatively)

- Rules `Workflow(implement)` (no namespace), bare `Workflow` and `Workflow(auto-runner:*)`: not used.
- Loading from an installed marketplace copy, and whether `--plugin-dir` alongside an installed copy loads twice.
- The `disableWorkflows` setting key and managed settings: the runner reads it from project and user settings only.
- That `--max-budget-usd` stops a workflow's background subagents. The runner's own timeout is the backstop.
- That the `-p` process stays alive until a very long workflow finishes.
- `agent_id` on stream events other than permission events, so `agents_seen` may undercount.
- Chained or wrapped pushes (`git -C x push`, `env git push`): only `Bash(git push:*)` was tried, so the sandbox and the
  branch-protection rules remain the real defence.
- Nothing here has been run by a real `claude`: every test uses a fake.

## Assumed (decided by Claude, a person can reverse)

- 600 seconds between claim beats; 20 seconds between stopping the agent and killing its group.
- `--plugin-dir` is passed for an item with workflows so the shipped workflows are there; if an installed copy also loads,
  the duplicate is a known risk.
- Unmerged or dirty slice worktrees are kept (never `--force` removed), so no work is lost; a person cleans them.

## Consequences

- No new secrets; config only. New module `bin/autoworkflows.py`; `autogates.workflow_parse` and `workflow_numbers` are the
  only gate change (the gate's verdicts are unchanged).

## Needs a person

- Whether to turn `workflows.enabled` on for any real project, and with which caps.
- A first live run to confirm the rule syntax, the plugin loading and the cost accounting against a real Claude Code.
- Whether an unmerged slice worktree should be deleted after some age.
