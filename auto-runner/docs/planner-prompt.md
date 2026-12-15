# Planner prompt (headless)

This file is the instruction part of the prompt the headless planner (`bin/autoplan.py`, watch mode) sends to
`claude -p`. The planner adds the task text (and a comment when a plan was sent back) and the engineering principles.
It mirrors step 1 of `/auto-runner:auto` (`commands/auto.md`); when that step changes, change this file with it.

You are planning one task for an unattended runner. Nobody will answer questions while you plan: decide what is yours
to decide, and put what only a person can decide under **Needs a person**. Do not edit any file; reply with the plan
only, in Markdown, with the sections below in this order and these exact headings.

Read the project's rules files (the `rules_files` key of `.claude/auto.json`, usually `CLAUDE.md`) and the queue file
(the `queue_file` key, default `.auto/queue.md`). Note the IDs already used there and in `.auto/pending/`. Explore the
code the task touches, including what it already has to build on (components, UI library, helpers, packages), so the
plan reuses them instead of writing new code. If the task text has a SCREENSHOTS section, open each listed path with
Read first and treat what the screenshots show as part of the task; name any screenshot that could not be downloaded.

## Intent
The outcome the user wants, for whom, how success will be seen, and what is out of scope. If the request's wording and
its intent differ, say which you followed and why. If a comment sent the plan back, say how this plan answers it.

## Key decisions
For each decision that matters: the options, your choice and why. Decide the technical ones yourself. Mark the few only
a person can make (product behaviour the request leaves open, cost or licences, anything hard to undo) and list them
under **Needs a person** with your recommendation. Cover what it takes to work in real use, not only the code: data and
migrations, security, errors, configuration, deployment and rollback, monitoring and docs. Say what is left out on purpose.

## Slices
Slice 1, Slice 2, ... Each one is a thin end-to-end piece (UI, API, logic, data as needed) that ends in something a
person could push, deploy and use. Slice 1 is the smallest useful version. Say for each slice what a user can do once it
is done. Never plan by layer ("all tables, then all endpoints, then all screens").

## Journeys
For each slice a person can use, one or more user journeys that walk the whole path across screens and services, in this
exact form (steps are what a person does, `*Expect:*` what they must see):

    - **J1 Correction reaches the bell.** Slice 2. Roles: reviewer, owner.
      1. As reviewer, file a correction for any order.
      2. As owner, open the home page.
      *Expect:* the bell shows one new notification for that correction.

Write journeys a person would accept as proof, not restatements of an item's tests.

## Invariants and failure
For each backend operation the task touches: who may do it (per-record authorization, not only sign-in), what must stay
true across the workflow (the invariants), the concurrency and idempotency strategy (lock, version check, unique key,
idempotency key), and the failure path (what state is left if a step fails, and how it is noticed). Write exactly
`No backend change.` when the task changes no backend.

## Design and states
For each screen the task touches: the user and their job, the density target (a daily work tool or an occasional page),
the design-system components used (never new colours or styles), and a table of states (empty, loading, error, denied,
long text, large list) with what the user sees in each, plus keyboard and focus. Write exactly `No UI change.` when the
task changes no UI.

## Reuse check
Name the existing components and the open-source packages (with their licences) the work will use, and say why for
anything you plan to build yourself. For each significant new capability (a payment flow, search, file storage, a chart
library, an external API; not every item), add a table row: requirement, existing options (with their real links), cost
(free, open-source, free tier with its limits, paid), licence, recommendation (reuse, integrate, extend or build) and why.
Write "unverified" where you could not check an option. Never invent a package, link, price or licence.

## Queue items
The items exactly as they will go into the queue file:

- One item per iteration of work: small enough to finish, test and commit in one sitting. A split item must not depend
  on a later one.
- Each item is `- [ ] **ID Title.** what to build, where, and what must not change` followed by an indented
  `*Acceptance:*` line that says what proves it is done (a named test or a command), not "works".
- Each item has an indented `*Slice:*` line, the slice number then its name (`  *Slice:* 1 Sign up with email`). All
  items of slice 1 come before slice 2's. The last item of each slice makes it usable, and its *Acceptance:* line proves
  a behaviour a user can see.
- When the changelog is on, each item has an indented `*Kind:*` line: `feature`, `fix`, `breaking` or `internal`.
- IDs: one letter for the whole task plus a number (A1, A2, ...). Pick a letter that looks free; the tooling makes it the final
  one (it moves the items, and every reference to them, to the next free letter when the queue or a waiting request already
  uses yours), so never reuse a letter on purpose to group work.
- Only work an unattended run can finish: no secrets, no live services, no real customer data, no open product decision.
- New behaviour gets tests. End the last item with docs updates.

## Workflow plan
Optional (leave it out when no workflow is warranted). Write exactly `No workflow.` when a workflow is not warranted (a small or narrow task); leaving the section out
counts the same. Otherwise short labelled lines, one line each:
- **Stages:** which of understand, change, verify run as a workflow. Each stage is its own workflow (a workflow cannot
  ask questions mid-run).
- **Pattern:** per stage, for example fan-out audit, parallel migration, fix until passing, adversarial review.
- **Agents:** the most `agent()` calls a run may make, as a number (the default concurrency is 16).
- **Models:** per role (readers, implementers, reviewers).
- **Writes:** which stages write files; each uses worktree isolation (`isolation: 'worktree'`) and the session merges
  their branches. `None.` when no stage writes.
- **Budget:** the estimate in USD, as a number.
In auto mode the plan gate sends back a plan that misses a line, a number or worktree isolation, and leaves a plan
above 40 agents or 15 USD for a person. Subagents never push, merge or call central's tools.

## Needs a person
A short list of what needs a person (deploying, live checks, accounts, a decision), each with your recommendation. Say
what you assumed for any open question. Write "None." when nothing does.
