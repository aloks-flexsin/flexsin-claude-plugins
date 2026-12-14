# 0015: The intake stage: requirements, an approved baseline and traced tasks before task work

Status: **accepted** (2026-12-14, decided with the owner; central task T-71). Builds on 0012 (autonomy by default) and
0013 (project memory).

## Context

Central planned and built one task at a time; nothing ran before that. For a new project or a large change, the
requirements and the specifications written from them (often by AI) were read by whoever planned the first task, and
nothing checked that the specifications said what the client asked for, that open questions reached a person, or that
the tasks together built every requirement. AI-written specifications in particular invent business behaviour
(limits, roles, rules) that nobody asked for.

## Decisions

1. **Requirements live in project memory**, as two more kinds: `requirement` (ref, type, source, acceptance, the
   audit's finding; draft, confirmed, open, dropped) and `baseline` (version, refs; draft, approved, replaced), with
   two more relations (`implements`: task to requirement; `includes`: baseline to requirement). Memory already has
   numbering, history with reasons, relations, the secret guard, pages and MCP tools on SQLite and Postgres, so there
   is no new table and no migration. A separate table, or an external tool (Jira with Xray, Azure DevOps, Doorstop),
   would split requirements from the tasks and plans they must trace to.
2. **Requirement IDs are the person's Claude's** (`FR-001`, `NFR-001`, `BR-001`) and unique per project (`source_ref`
   `req:<ref>`): recording a known ref is refused (409); an intake re-run updates it through `record_requirements`,
   keeping the earlier version.
3. **Source documents are not uploaded.** They are read where they are (the repository, the person's files); each
   requirement keeps `source` (document and section). Central cannot re-check a source; the intake's report says what
   was read.
4. **Baseline approval follows the project's autonomy** (0012 holds). In auto mode a proposed baseline is approved at
   once; in manual mode a manager or above approves it (`decide_baseline`, or the Approve button). Managers are
   notified of every approval, so a person sees every change to the approved requirements even in auto mode. The
   owner chose this over keeping baseline approval with a person in auto mode.
5. **Change requests.** Changing a confirmed requirement the approved baseline includes opens the next baseline
   version listing it as changed; auto mode approves it at once, manual mode keeps the approved one until a manager
   approves the draft. Nothing is deleted.
6. **Plans trace to requirements once a baseline is approved.** Each item names the confirmed requirements it builds
   (`*Traces:* FR-003`) or `*Traces:* none (<why>)`. Central's gate sends back an auto-mode plan without them; in
   manual mode the approver sees them as warnings. The check is central's own: the plugin's plan gate
   (`bin/autogates.py`) and its copy in central stay equal. Projects without a baseline are unchanged.
7. **Built means done.** Coverage counts a requirement as built when a task that traces to it is `done`; closed,
   rejected and done-elsewhere tasks do not count.
8. **The audit, the architecture and the challenge are a prompt, not server code.** The `intake` prompt tells the
   person's Claude to extract on the planner model, audit in a separate read-only reviewer (the extractor never
   reviews its own work), raise one blocker per open question, record, get the baseline approved, have an architect
   record decisions and a separate read-only challenger review them, then preview and create the backlog. The intake
   runs on its own task, whose claim lets it raise blockers; it is closed when the backlog exists.
9. **Bulk writes are all or nothing**: `record_requirements` and `propose_backlog` check every row first and write in
   one transaction; `propose_backlog` previews by default and takes an idempotency key.

Left out: storing the sources on central, a text diff between baseline versions beyond the changed refs, a
release-readiness or handover stage, importing from Jira, Confluence or meeting tools, and a traces check in the
plugin's Supervisor gates.
