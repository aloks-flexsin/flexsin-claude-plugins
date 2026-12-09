# Plan: project memory on central, a knowledge graph that stays when people leave (decision record 0013)

## Context
Too much of what a project depends on is known only by individual people. When someone resigns, goes on leave or moves to another project:
- nobody knows why decisions were made,
- access and credentials have to be handed over, and nobody has a list of them,
- the project's history ends up scattered, and the next person (or agent) spends days piecing it together.

Central already records a lot of the "why", but nothing connects it. It is spread across `project_task` (plan, `decision_comment`, `decided_by`), answered blockers (`blocker` and `decision`), Supervisor merge and deploy rows (`audit` `supervisor.merge.*` and `supervisor.deploy.*`), run failures and frictions, and members. Nothing records systems, client commitments, incidents or who holds which access.

**Goal:** a person or agent taking over a project gets one brief covering its history, current state and outstanding obligations. Each item links to its evidence and to the people involved. When someone leaves, central lists what only that person held.

**Owner's answers (2026-12-09):**
1. Access is an **inventory only**: which system, who holds the access, and where the secret is kept. Central never stores secret values (this keeps decision record 0008).
2. Version 1 has two sources: what central **derives from its own records**, and what people **record through their Claude sessions (MCP) or a form**. Syncing a repo's ADRs and pulling from Meetings, Jira or Confluence come later.
3. **All project members** can read everything in their project's graph, client commitments and the access inventory included.

**Out of scope:** storing secrets, embeddings or semantic search (version 1 uses plain text search), knowledge shared across projects, and automatic import from outside tools.

## Key decisions
1. **Two new tables and an append-only history, not a graph database.** The schema stays portable ANSI SQL, so it runs on both SQLite (tests) and Postgres. The data is small and lives inside one project, so adjacency rows are enough.
   - `knowledge_node`: `id`, `project_id`, `kind`, `title`, `body`, `attrs` (JSON), `state`, `source` (`derived` or `recorded`), `source_ref` (UNIQUE per project, so a derivation run twice adds nothing), `owner_id` (the account), `created_by`, `created_at`, `updated_at`, `superseded_by`.
   - `knowledge_edge`: `project_id`, `from_ref`, `rel`, `to_ref`, `created_by`, `created_at`. An edge endpoint is a **ref** to a row that already exists, not a copy of it: `node:<id>`, `task:<n>`, `account:<id>`, `blocker:<id>`. Tasks, people and blockers therefore stay in their own tables.
   - `knowledge_revision`: the earlier text of a node, plus who changed it and why. Nothing is ever deleted; a node is superseded instead (this follows the central MCP's "nothing deletes" rule).
2. **Kinds are a closed list,** each with its own small set of allowed `attrs`:
   - `decision`: context, choice, reason, alternatives.
   - `system`: kind, url, environment.
   - `commitment`: client, due_on, state `open`, `met`, `broken` or `dropped`.
   - `incident`: when, impact, cause, fix.
   - `access`: system, holder, location (a vault or entry name), scope, rotate_on.
   - `note`.

   Relations are a closed list too: `decided_in`, `about`, `owns`, `holds`, `depends_on`, `caused`, `fixed_by`, `supersedes`, `for_client`. `knowledge.py` checks both lists, the same way `ingest.validate_friction` checks friction kinds.
3. **Secrets can never be stored.** Every recorded title, body and attr goes through the existing `ingest.redact_text` and `SECRET_VALUE` patterns.
   - An `access` node whose text matches is **refused**, not redacted. The error tells the person to record only where the secret is kept.
   - For any other kind, matching text is replaced with `[redacted]`.
4. **Derivation runs as hooks on existing write paths,** plus an idempotent backfill. The hooks call `knowledge.derive_*` inside the caller's transaction, so the graph cannot drift from the record. Each derived node links to its evidence (the `task:N` link and the audit row).
   - When `tasks.decide` approves or rejects a plan, it adds a `decision` node with the plan summary, `decision_comment` and the person who decided.
   - When a blocker is answered (the `decision.record` path in `deliveries.py` and `blockers.py`), it adds a `decision` node with the question, the chosen option, the answer text and who answered.
   - A Supervisor deploy that fails, a UAT check that fails, or a run that stops with an error (`notifications.run_stopped`) adds an `incident` node in state `open`, linked to the task.
   - A merge or deploy record adds an edge between the task and the `system` it deployed to, when that system exists.
   - The backfill command `python -m central knowledge-backfill [--project slug]` replays existing rows through the same functions. Because `source_ref` is unique, running it twice changes nothing.
5. **The brief is computed when asked for, not stored.** `knowledge.brief(db, project, moment)` returns a dict and markdown. It contains:
   - what the project is,
   - its current state: open and claimed tasks, waiting blockers, runners and the last deploy,
   - open commitments, overdue first,
   - decisions from the last 90 days, each with its reason,
   - systems and their owners,
   - the access inventory,
   - open and recent incidents,
   - **gaps**: access or systems only one person holds, decisions with no reason, commitments with no owner, and owners who are disabled or no longer members.

   It is built only from recorded facts, like `summary.py`: a fact nobody recorded reads `NOT_RECORDED`.
6. **Handover when someone leaves.**
   - `accounts.set_disabled`, `projects.remove_member` and the matching MCP tools call `knowledge.departure(db, account, project?)`. It lists what that person owns or holds: access items, systems, open commitments, and claimed or assigned tasks.
   - It notifies the project's managers through the existing `notifications.notify`, with one deduplicated notification per project.
   - The project gets a "Handover" section until every listed item has a new holder, or a person marks it `accepted_as_is` with a reason (audited).
7. **Permissions** go through the existing `access.py` role guard:
   - viewers and above can read,
   - developers and above can record and link,
   - the node's creator or owner, or a manager and above, can edit or supersede,
   - the Supervisor can derive but not edit recorded nodes.

   Every write is audited (`knowledge.record`, `knowledge.edit`, `knowledge.supersede`, `knowledge.link`, `knowledge.handover`). The new tables go into `db.TABLES` so that `lock_tables` turns on row-level security for them.
8. **Agents read the brief first.**
   - The `claim_next` guidance (`mcp_work.py`, `work-rules.md`) says to call `project_brief` before planning.
   - `post_plan` and `finish_task` accept an optional `decisions` list (title and reason) that becomes `decision` nodes linked to the task, so an agent's choices are captured without extra steps.

## Changes (each phase is its own PR)
**P1: model and recording**
- `auto-runner/central/schema.sql`: the three tables and indexes `(project_id, kind, state)` and `(project_id, from_ref)` / `(project_id, to_ref)`. Add the tables to `db.TABLES`.
- New `auto-runner/central/knowledge.py`: `record`, `edit`, `supersede`, `link`, `get` (node with its edges and history), `search` (`LIKE` on title and body, filters on kind and state), and the kind, attr and relation checks with the secret guard.
- New MCP tools in a new `mcp_knowledge.py`, registered with the existing `@tool` decorator and a `knowledge` toolset (`mcp.toolsets_of`):
  - read level: `search_knowledge`, `get_knowledge`,
  - tasks level: `record_knowledge`, `link_knowledge`, `supersede_knowledge`.
- New `docs/decisions/0013-project-memory.md`.

**P2: derivation and backfill**
- Hooks in `tasks.decide`, the blocker-answer path, `supervisor.deploy_record` / `merge_record` and `notifications.run_stopped`.
- `cli.py`: the `knowledge-backfill` command.
- `mcp_runner.py`: the optional `decisions` in `post_plan` / `finish_task`.

**P3: brief and pages**
- `knowledge.brief`, the MCP tool `project_brief`, and `GET /projects/<slug>/knowledge`, a "Knowledge" tab in `templates/_tabs.html` with brief, search, a list per kind, a node page and a record form. It reuses the `_ui.html` macros and `central.css`.
- `GET /projects/<slug>/knowledge/brief.md` for copying.
- The `claim_next` guidance update.

**P4: departures and obligations**
- `knowledge.departure` hooked into disable and remove-member, and the Handover section.
- A daily check, run in the Supervisor pass, that notifies the owner and managers about commitments due within 7 days or overdue and access items past `rotate_on`.

**Each phase also:**
- updates `auto-runner/central/README.md` (the layout table and the routes; the doc-map requires this for `central/**`),
- adds one line under `## [Unreleased]` in `CHANGELOG.md`,
- writes its plan to `docs/plans/project-memory.md`.

Progress: P1 is built (merged). P2 to P5 are built together in one pull request (central tasks T-67 to T-70):
derivation and backfill, an agent's decisions, the brief and the Knowledge pages, departures and handover, due
reminders, and `sync_decisions` for a repository's decision records (P5, which the first version had left for later).
Not built: the merge/deploy edge to a `system` entry (no merge row names its system yet) and failed UAT checks (central
records none yet).

## Reuse
- `ingest.redact_text` and `SECRET_VALUE` for the secret guard.
- `audit.record`.
- `notifications.notify`, `members_with`, `task_link`.
- The `access.py` role guard.
- `summary.py`'s recorded-facts-only approach and `NOT_RECORDED`.
- `supervisor.last_deploy`.
- The `mcp.py` `@tool` decorator, `check_arguments` and toolsets.
- `db.COLUMNS_ADDED` for later columns.
- `tests/central/conftest.py` fixtures.

## Verification
- New tests:
  - `tests/central/test_knowledge.py`: kinds, attrs, relations, the secret refusal on `access`, history, supersede, permissions by role.
  - `test_knowledge_derive.py`: each hook creates exactly one node, the backfill is idempotent, and nodes link back to their evidence.
  - `test_knowledge_brief.py`: sections, gaps (single holder, disabled owner), `NOT_RECORDED`.
  - `test_knowledge_handover.py`: disable or remove triggers one notification per project, plus reassign and accept-as-is.
  - `test_mcp_knowledge.py`: the tools, levels and toolset filtering.
- Existing tests to extend: `test_mcp_parity.py`, `test_rls.py` (new tables locked) and `test_pages_style.py`.
- Run only the affected tests per phase, for example `python -m pytest -q tests/central/test_knowledge*.py tests/central/test_mcp*.py`. Run the full suite on P1 and P2 because they touch the schema and `tasks.decide`.
- End to end, on SQLite through the Flask test client:
  1. Seed a project.
  2. Approve a plan, answer a blocker and record a failed deploy.
  3. Record an access item ("prod DB: held by A, in vault X") and a commitment due tomorrow.
  4. Disable account A.
  5. Check that `project_brief` lists the decisions with their reasons, the incident, the overdue commitment, and a gap saying A was the only holder. Check that the managers got one handover notification, and that recording `password=hunter2…` as access is refused.
