# 0013: Project memory: a knowledge graph on central that stays when people leave

Status: **accepted** (2026-12-09, decided with the owner). Builds on 0001 (central service), 0007 (central tasks),
0008 (no shared secrets) and 0010 (the Supervisor). The work is described phase by phase in
`docs/plans/project-memory.md`; this record keeps the decisions.

## Context

Critical knowledge sits in individual people's heads. When someone resigns, takes leave or changes projects, nobody
knows why decisions were made, nobody has a list of who holds which access, the project's history is scattered, and
the next person (or agent) spends days rebuilding the picture. Central already records much of the "why": plans and
their approvals, answered blockers, merges, deploys and failures. But it is not connected, and nothing records
systems, client commitments, incidents or access.

## Decisions

1. **Central keeps a per-project memory**: entries (decisions, systems, client commitments, incidents, access items,
   notes) and relations between them and the rows central already has (tasks, people, blockers). It is stored in
   three tables in the same ANSI SQL schema (`knowledge_node`, `knowledge_edge`, `knowledge_revision`), not in a graph
   database. The data is small and lives inside one project; adjacency rows are enough and run on SQLite and Postgres.
2. **Access is an inventory, never a vault.** An access item records the system, who holds it, where the secret is
   kept (vault and entry), its scope and when to rotate it. Text that looks like a secret is refused for access items
   and redacted elsewhere (the patterns ingest already uses). This keeps 0008: central holds no shared secrets.
3. **Two sources in the first version**: what central derives from its own rows (plan decisions, blocker answers,
   failed deploys and runs; phase 2), and what people record through their Claude (MCP tools) or a page. Syncing a
   repository's decision records and importing from meeting, Jira or Confluence tools come later.
4. **All project members read everything** in their project's memory, client commitments and the access inventory
   included. Developers and above record; the creator or owner of an entry, and managers and above, change it.
5. **Nothing is deleted.** An edit needs a reason and keeps the earlier version; an entry that no longer holds is
   superseded by another. The "why" survives the change.
6. **The brief is computed when asked for, from recorded facts only** (as task summaries are): a person or agent taking
   over a project gets its history, current state, obligations and gaps (things only one person holds, decisions with
   no reason, owners who left) in one read (phase 3). **Departures** (an account disabled or removed from a project)
   list what that person owned or held, notify the managers and keep a handover open until each item has a new holder
   or is accepted as is (phase 4).

Built: phase 1 (recording and reading), and phases 2 to 5 in one pull request: derivation and backfill, the brief and
the Knowledge pages, departures and handover with due reminders, and syncing a repository's decision records
(`sync_decisions`), which decision 3 had left for later; importing from meeting, Jira or Confluence tools is still to
come.

## Consequences

- Agents are told to read the project's memory before planning and can record the decisions they make while working.
- Bus-factor risks become visible instead of being found on someone's last day.
- People must still record what central cannot see (systems, commitments, access). The brief's gaps show what is missing.
- Plain word search only; semantic search and cross-project knowledge are out of scope until the data shows a need.
