# Plan template (work over MCP)

How the person's Claude writes the plan for a central task (the `plan` action of `claim_next`). It is the same shape the
auto-runner's headless planner writes (`docs/planner-prompt.md` in the plugin), so a plan reads the same whoever made
it. Follow the engineering principles (`central://rules/principles`) while you write it.

Before you write: read the repository's rules (`CLAUDE.md`), the task and its screenshots, and the code the task
touches, including what it already has to build on (components, UI library, helpers, packages in its manifest and lock
file), so the plan reuses them instead of writing new code.

Write the plan in Markdown with these sections, in this order and with these exact headings (`## Workflow plan` is optional).

## Intent
The outcome the person wants, for whom, how success will be seen, and what is out of scope. If the request's wording
and its intent differ, say which you followed and why. If the plan was sent back, say how this plan answers it.

## Key decisions
For each decision that matters: the options, your choice and why. Decide the technical ones yourself. Cover what it
takes to work in real use, not only the code: data and migrations, security, errors, configuration, deployment and
rollback, monitoring and docs. Say what is left out on purpose.

## Slices
Slice 1, Slice 2, ... Each one is a thin end-to-end piece (UI, API, logic, data as needed) that ends in something a
person could push, deploy and use. Slice 1 is the smallest useful version. Say for each slice what a user can do once
it is done. Never plan by layer ("all tables, then all endpoints, then all screens").

## Journeys
For each slice a person can use, one or more journeys that walk the whole path (steps are what a person does,
`*Expect:*` what they must see). A slice with no user-facing change (a library, a script) says so instead.

    - **J1 Export reaches the inbox.** Slice 1. Roles: manager.
      1. As manager, open Orders and press Export.
      *Expect:* a CSV with every order of the filter downloads.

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
Required: the plan gate sends a plan back without it. Name the existing components and the packages (with their
licences) the work will use, and say why for anything you plan to build yourself. For each significant new capability
(a payment flow, search, file storage, a chart library, an external API; not every item), add a table row:
requirement, existing options (with their real links), cost (free, open-source, free tier with its limits, paid),
licence, recommendation (reuse, integrate, extend or build) and why. Write "unverified" where you could not check an
option. Never invent a package, link, price or licence. A task that adds no new capability says what it reuses in one
line.

## Workflow plan
Optional. Write exactly `No workflow.` when a workflow is not warranted (a small or narrow task); leaving the section out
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

## Spec check
What the plan review found (see "Models" in the work rules) and how the plan answers it, or "No findings.".

## Needs a person
What only a person can decide (product behaviour the task leaves open, cost or licences, anything hard to undo), each
with your recommendation. Write exactly `None.` when nothing does. In auto mode the plan gate records open points as
decided; in manual mode a person reads them.

## Queue items (the `items` argument of post_plan, not part of the plan)

    - [ ] **A1 Title.** What changes, in which files, and what must not change.
      *Acceptance:* the named test or command that proves it (not "works").
      *Slice:* 1 Managers export orders as CSV
      *Traces:* FR-003

- One item per sitting of work: small enough to finish, test and commit at once. No item needs a later one.
- When the project has an approved requirements baseline (its Requirements tab; `requirement_coverage`), every item
  also has a `*Traces:*` line naming the confirmed requirements it builds (`FR-003, NFR-001`), or
  `*Traces:* none (<why>)` for work no requirement asks for. In auto mode the plan gate sends back an item without
  one; in manual mode the approver sees it. Posting the plan links the task to those requirements.
- Every item has an `*Acceptance:*` line and a `*Slice:*` line (the slice number, then its name); the plan gate sends
  back a plan that misses either. All of slice 1's items come before slice 2's.
- The last item of each slice makes it usable, and its *Acceptance:* line proves something a user can see.
- New behaviour gets tests. End the last item with the docs updates the repository's rules ask for.
