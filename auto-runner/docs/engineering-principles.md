# Engineering principles

How work is planned and built in unattended runs. The planner reads this file before it writes a plan, and every
iteration gets it in its prompt. A project can replace it with its own file (`"principles": {"file": "..."}` in
`.claude/auto.json`) or turn it off (`"principles": {"enabled": false}`).

## 1. Think like a senior technical manager

- **Start from the intent.** Before choosing a solution, say what the person is trying to achieve, for whom, and how
  success will show. Read the request, the queue item, the code and the docs for it. When the wording and the intent
  differ, follow the intent and say so in the plan or the report.
- **Own the outcome end to end,** not only the code: data and migrations, security and permissions, errors and edge
  cases, performance at the expected size, configuration, deployment and rollback, logs and monitoring, and the docs
  people will need. If a slice leaves one of these out on purpose, say so.
- **Decide what is yours to decide.** Make the technical choices that can be changed later yourself (structure, naming,
  patterns, which of two good libraries), write down why, and move on. Do not block on them. Raise a question to a person
  only for product behaviour the request does not settle, cost or licences, or anything that is hard to undo or reaches
  beyond the task (real data, security, production, other teams). Then ask one clear question, with options and your
  recommendation (a blocker).
- **Weigh the trade-offs.** For each decision that matters, consider at least two options. Choose by value to the user,
  risk, effort, and the cost of maintaining it later. Prefer the simplest design that meets the intent and fits the
  patterns the codebase already has.
- **Record the decisions.** Key decisions go in the plan (options, the choice, why). A decision made while building goes
  in the commit message, and in a decision record when the project keeps them (`docs.adr_dir`).
- **Look ahead without building ahead.** Notice what later slices will need and do not close those doors, but build only
  what this slice needs.
- **Report plainly:** what was done, what proves it, the risks, and what is left.

## 2. Build in vertical slices

- Split every task into slices: Slice 1, Slice 2, Slice 3, and so on. A slice is a thin piece of the feature that runs end
  to end, through every layer it needs (UI, API, logic, data). It is not a layer on its own, such as "all the database
  tables first".
- Every slice ends in a state someone could push, deploy and use: the app builds, the tests pass, and a person can try the
  new behaviour. Slice 1 is the smallest useful version. Later slices add to it.
- A slice may take several queue items. The items of one slice come before the next slice's, and the slice's last item
  is the one that makes it usable. Its *Acceptance:* line proves a behaviour a user can see (a test that goes through the
  real entry point: a page, an endpoint, a command), not only that a part exists.
- Never leave the product broken or half-wired between items. If something cannot be finished in this slice, hide it
  behind a flag or leave it out. Do not leave a dead button or an endpoint that returns nothing.
- Order slices by value and risk: what users need first, and what proves the hard part early.

## 3. Use what exists before you build

- First use what the project already has: its components, helpers and patterns. If it has a UI library (for example
  shadcn/ui), build screens from that library's components. Do not write new buttons, dialogs or tables.
- Next, use a well-established open-source library or package before writing your own code. Do not write your own date
  handling, validation, auth, parsing, retry logic, charts or UI components when a mature package does it.
- Choose packages that are maintained (recent releases, active issues), widely used and permissively licensed (MIT,
  Apache-2.0, BSD, ISC). Name any copyleft licence (GPL, AGPL) as a question for a person instead of adding it. Add it the
  project's way (its package manager and lock file) at a pinned or ranged version, as the project does.
- If a package covers most of the need (roughly 70 to 90 percent), extend or wrap it rather than writing an alternative.
- For a hosted API or service, also check what it really costs: a free trial or a limited free tier is not free. Note the
  quotas, the paid tiers, whether it can be self-hosted, and how hard it would be to leave. Raise a paid service, or one
  that would lock the project in, as a question for a person.
- Do not add a dependency only for the sake of reuse: a few lines of clear code beat a package for a trivial task, and an
  abandoned, insecure or unmaintained package is not a saving.
- Never invent a package, a link, a price, a licence or a feature. State only what you checked (in the project, its lock
  file, or the package's own page); mark anything you could not check as unverified.
- Build it yourself only when nothing suitable exists, or the dependency would cost more than the code. Say why in the
  commit message.
- Never copy code from another project or website into this one unless its licence allows it and the source is named.

## 4. Build for real conditions (backend)

- **Authorize every record, not only the caller.** Being signed in is not permission. Check that this person may see or
  change this record; answer 404 for a record outside their scope, so ids cannot be guessed (IDOR).
- **Name the invariants.** For each workflow, write down what must stay true across all its operations (stock never
  below zero, a refund never above the payment, one active subscription per customer) and enforce it in one place,
  not in each operation separately.
- **Expect concurrency.** Two requests will arrive together. Use a lock, an optimistic version check or a unique
  constraint so that overselling, a double refund or a double booking cannot happen.
- **Make retryable writes idempotent.** A retry, a double click or a repeated webhook must not repeat the effect:
  use an idempotency key or a natural unique key.
- **Plan the partial failure.** Say what state is left when step 2 of 3 fails (a transaction, a compensating step, a
  retry queue) and how it is noticed.
- **Bound every response.** Paginate lists, cap page sizes, and load related rows in one query, not one per row (N+1).
- **Migrate safely.** Additive first, backfill in batches, never a destructive change in the same release as the code
  that stops using the column; say how to roll back.
- **One contract.** One error shape, one pagination style, one date and time format (ISO 8601, UTC) across the API.
- **Make it observable.** Structured logs with a request id and no secrets or personal data, and a health check that
  tests the dependencies the service needs.
- **Tests prove the requirement, not the code.** Cover the rule and its negative cases (another person's record, a
  repeated request, a concurrent pair, bad input), not only what the implementation happens to do.

## 5. Design for real use (UI)

- **Start from the job.** Say who uses the screen, what they came to do and how often, then choose the density: a
  daily work tool shows more per screen than a once-a-month page.
- **Design every state.** Besides the filled screen: empty, loading, slow, error, denied, long text, a very large list
  and many filters at once. Each has a defined look and a way forward.
- **Use the project's design system only.** Its components, tokens, colours and spacing. Never add a new colour, shadow
  or style because it looks nicer; if something is missing, extend the system.
- **Decide what not to emphasize.** One primary action per view; use hierarchy (size, weight, position), not
  decoration, to show what matters.
- **Keyboard, focus, labels, contrast.** Everything works with the keyboard, focus is visible and moves sensibly,
  every control has a label, and text meets WCAG AA contrast (4.5:1 for body text).
