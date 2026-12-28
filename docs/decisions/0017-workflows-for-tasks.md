# 0017: A person's Claude plans and runs workflows for central tasks

Status: **accepted** (2026-12-15, decided by Claude on the person's brief, see "Assumed"). Builds on 0012 (autonomy by
default) and the MCP work flow (`claim_next`, `post_plan`, `renew_claim`, `finish_task`). Leaves the unattended runner
(`auto_run.py`, its allow-list and budgets) unchanged.

## Context

Claude Code can run a dynamic workflow: the Workflow tool takes a JavaScript script that orchestrates many subagents
with `agent()`, `pipeline()`, `parallel()`, `phase()` and `log()`, runs it in the background and returns the result.
Claude writes a new script per task; a plugin may also ship named workflows in a `workflows/` folder at its root
(namespaced `/<plugin>:<name>`). A run makes at most 1,000 `agent()` calls and 16 agents at a time by default, and it
cannot ask a question mid-run. The `ultracode` keyword is ignored in `-p`, scheduled and webhook prompts.

A person working through MCP has an interactive Claude session. Today it builds each item with one subagent. For a
wide task (understand a large codebase, many independent slices, adversarial verification) a workflow is a better
fit, but nothing tells the session when to use one, what it may do, or lets a plan say so and be checked.

## Decisions

1. **Interactive only, for now.** A person's Claude may plan and run workflows for a central task in the usual loop:
   `claim_next`, `post_plan`, build, `finish_task`. The headless runner is not changed (see "Out of scope").
2. **The plan says so.** A plan may carry an optional `## Workflow plan` section (plan template). It is exactly
   `No workflow.` when a workflow is not warranted, otherwise short labelled lines: **Stages**, **Pattern**,
   **Agents** (the most `agent()` calls), **Models**, **Writes** and **Budget** (an estimate in USD). A plan with no
   such section counts as `No workflow.`, so plans in flight and existing tests are unaffected.
3. **One workflow per stage.** The stages are understand, change and verify. Each is its own workflow, because a
   workflow cannot ask questions mid-run and a person's review or the plan gate sits between stages.
4. **The plan gate checks it** (`plangate.plan_gate` and its plugin copy `autogates.plan_gate`, kept equal). When the
   section is present and not `No workflow.`: every labelled line must be there, Agents and Budget must hold a number,
   and a writing stage without worktree isolation sends the plan back (`changes`). In auto mode a plan above the caps
   (`WORKFLOW_MAX_AGENTS` = 40 agent() calls, `WORKFLOW_MAX_USD` = 15) gets the `person` verdict with the reason. In
   manual mode a person reads every plan, so the caps add nothing.
5. **Guard rails** (also in the work rules and the CLAUDE.md block):
   - Subagents never push, merge or call central's tools. Only the orchestrating session commits (one commit, with
     the usual trailers), runs the tests itself and calls `finish_task`.
   - A stage that writes runs its agents with `isolation: 'worktree'`; the session merges their branches.
   - The session calls `renew_claim` between stages: a claim lasts 2 hours.
   - A workflow never approves a plan or merges a pull request. In manual mode (0012) a person does both.
   - The usual safety rules hold inside a workflow: no secrets, no deploys, no production data.
   - When the session cannot run workflows, it builds as before and says so in the `finish_task` note.

## Amended (2026-12-28, decided by a person)

- Workflows and ultracode mode are not needed for most of this team's work and use tokens fast. The guidance no longer says
  when one is "warranted" or names the shipped scripts: a session never starts or suggests one, and a plan carries the
  section only when the person asked for a workflow in their own words. The gate and the shipped scripts stay. The
  CLAUDE.md block already only restricts, so its version stays 3.
- The gate read `1,000` as 1. A figure with a thousands separator or a `k` now counts in full, and an ambiguous one reads high.
  Agents and Budget are one total each; a list per stage is still read as its largest number.
- The shipped scripts start at most 40 agents per run and check that before the first one starts.

## Assumed (decided by Claude, a person can reverse)

- The caps of 40 agents and 15 USD are a first guess at what a person would let run unattended in auto mode; they are
  constants, not configuration.
- The numbers in a plan are the planner's estimates; central cannot measure a session's real spend, so the gate checks
  the plan, not the run.
- `worktree` on the Writes line is how a plan states isolation; the gate reads the word, not the script.
- A model name per role in a plan is guidance for the session; central cannot force a model.

## Out of scope on purpose

- **The unattended runner.** Running workflows from `auto_run.py` needs a change to its allow-list, budgets and the
  `-p` limits above; that is a later step with its own record.
- **A structured `post_plan` field.** The section is read from the plan text; a field would be a schema change.
- **A per-project cap configuration.** The caps are constants until a project asks for different ones.
- **More plugin-shipped workflows:** `auto-runner/workflows/` holds `understand`, `implement` and `verify` (one per stage); others wait for a real plan that needs them. That the plugin loader lists them as `/auto-runner:<name>` follows the Claude Code docs and has not been confirmed in a live session.

## Consequences

- `plan-template.md`, `commands/auto.md` and `docs/planner-prompt.md` describe the section; `work-rules.md` gains a
  "Workflows" block; the CLAUDE.md block of `mcp_setup` gains one bullet and its version becomes 3 (this repository's
  `CLAUDE.md` carries the same text).
- No schema change and no new config.

## Needs a person

- Whether 40 agents and 15 USD are the right auto-mode caps for this team's budget.
- Whether to take the unattended runner as the next step, and with which limits.
- Whether the shipped workflows do what a real task needs once a person has run them.
