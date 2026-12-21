"""MCP tools for project memory (decision record 0013, knowledge.py): a person's Claude records and reads what a project
knows (decisions and why, systems, client commitments, incidents, and who holds which access and where it is kept), so
it stays when people leave.

Read (any member): `project_brief`, `search_knowledge`, `get_knowledge`. Write (a token with full access; developers and above, and for
changes the entry's creator or owner, or managers and above): `record_knowledge`, `edit_knowledge`, `link_knowledge`,
`supersede_knowledge`, `sync_decisions` (a repository's decision records); managers and above: `resolve_handover`
(read: `list_handover`). The intake stage (decision record 0015, requirements.py): `record_requirements`,
`propose_baseline`, `propose_backlog` (developers and above), `decide_baseline` (managers and above), and to read
`list_requirements`, `requirement_coverage`. Each change writes knowledge.py's audit row, marked `via: mcp`, and the token's `mcp.<tool>` row.
"""
from . import accounts, knowledge, knowledge_brief, knowledge_handover, projects, requirements, tasks
from .mcp import ToolError, _audit, _compact, _visible_project, tool

PROJECT = {"type": "string", "description": "the project's slug, from list_projects"}
NUMBER = {"type": "integer", "minimum": 1, "description": "the entry's number (K-<n>)"}
FIELDS_HELP = "; ".join("%s: %s" % (k, ", ".join(knowledge.KINDS[k]["attrs"]) or "none") for k in knowledge.RECORDABLE)
STATES_HELP = "; ".join("%s: %s" % (k, ", ".join(v["states"])) for k, v in knowledge.KINDS.items())


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except knowledge.KnowledgeError as exc:
        raise ToolError(str(exc))


def _member(ctx, project, email):
    """'' -> None (clear); an email -> the account (knowledge checks membership)."""
    email = (email or "").strip()
    if not email:
        return None
    who = accounts.find_by_email(ctx.db, email)
    if who is None:
        raise ToolError("no account %s" % email)
    return who


def _shown(row):
    return _compact(knowledge.view(row))


@tool("search_knowledge", "Search a project's memory: decisions and why they were made, systems, client commitments, "
      "incidents, and who holds which access (and where it is kept, never the secret). Read this before planning work "
      "on a project you did not build. Newest change first; superseded entries are left out unless asked for.",
      {"project": PROJECT, "query": {"type": "string", "description": "words that must all appear"},
       "kind": {"type": "string", "enum": list(knowledge.KINDS)},
       "state": {"type": "string", "description": "for example open (commitments, incidents); " + STATES_HELP},
       "owner": {"type": "string", "description": "a member's email: only what they own or hold"},
       "include_superseded": {"type": "boolean"},
       "finding": {"type": "string", "enum": list(knowledge.FINDINGS),
                   "description": "only requirements with this audit finding"},
       "limit": {"type": "integer", "minimum": 1, "maximum": 200}},
      ["project"])
def t_search_knowledge(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    owner = _member(ctx, project, args.get("owner")) if args.get("owner") else None
    rows = _call(knowledge.search, ctx.db, project, args.get("query"), args.get("kind"), args.get("state"),
                 bool(args.get("include_superseded")), owner, args.get("limit") or knowledge.SEARCH_LIMIT,
                 finding=args.get("finding"))
    return {"project": project["slug"], "entries": [_shown(r) for r in rows]}


@tool("get_knowledge", "One memory entry of a project in full: its text and fields, owner, what it relates to (tasks, "
      "people, blockers, other entries) and its earlier versions with who changed them and why.",
      {"project": PROJECT, "number": NUMBER}, ["project", "number"])
def t_get_knowledge(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    return _compact(_call(knowledge.get, ctx.db, project, args["number"]))


@tool("project_brief", "Read this first when you take over or start work on a project: what it is, its current state "
      "(open tasks, blockers waiting, last deploy), open client commitments (overdue first), decisions of the last 90 "
      "days and why, systems and access (who holds what, where it is kept), incidents, notes (title and a short "
      "snippet; read one in full with get_knowledge), and gaps (things only one "
      "person holds, owners who left, decisions without a reason, an open handover). Only recorded facts.",
      {"project": PROJECT, "format": {"type": "string", "enum": ["json", "markdown"],
                                      "description": "markdown for one text to read (default json)"}},
      ["project"])
def t_project_brief(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    b = knowledge_brief.brief(ctx.db, project, ctx.moment)
    if args.get("format") == "markdown":
        return {"project": project["slug"], "markdown": knowledge_brief.markdown(b)}
    return b


@tool("record_knowledge", "Record something a project must not forget, so it outlives the people who know it: a "
      "decision (with its reason), a system, a client commitment, an incident, an access item, or a note. For access, "
      "record who holds it and WHERE the secret is kept (vault and entry); never the secret itself (it is refused). "
      "Use when the person asks, or when work you did made a decision worth keeping.",
      {"project": PROJECT, "kind": {"type": "string", "enum": list(knowledge.RECORDABLE)},
       "title": {"type": "string", "description": "one line"},
       "body": {"type": "string", "description": "the full text: context, why, what was considered"},
       "fields": {"type": "object", "description": "the kind's fields, text values (dates yyyy-mm-dd): " + FIELDS_HELP},
       "owner": {"type": "string", "description": "the member responsible (for access: who holds it); an email"},
       "state": {"type": "string", "description": "leave out for the first state: " + STATES_HELP},
       "about": {"type": "array", "items": {"type": "string"},
                 "description": "what it is about: T-<n> tasks, K-<n> entries, blocker:<id>, members' emails"}},
      ["project", "kind", "title"], level="write")
def t_record_knowledge(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    about = args.get("about") or []
    if not all(isinstance(a, str) for a in about):
        raise ToolError("about is a list of refs")
    row = _call(knowledge.record, ctx.db, project, ctx.account, args["kind"], args["title"], ctx.moment,
                body=args.get("body") or "", attrs=args.get("fields"), owner=_member(ctx, project, args.get("owner")),
                state=args.get("state"), links=[("about", a) for a in about], role=role, via="mcp")
    _audit(ctx, "record_knowledge", project=project, number=row["number"])
    return _shown(row)


@tool("edit_knowledge", "Change a project memory entry: its title, text, fields, state (for example a commitment met, "
      "an incident resolved, access revoked) or owner. Say why: the earlier version is kept with the reason.",
      {"project": PROJECT, "number": NUMBER, "reason": {"type": "string", "description": "why it changes"},
       "title": {"type": "string"}, "body": {"type": "string"},
       "fields": {"type": "object", "description": "fields to set; an empty value removes one: " + FIELDS_HELP},
       "state": {"type": "string", "description": STATES_HELP},
       "owner": {"type": "string", "description": "a member's email; empty: nobody"}},
      ["project", "number", "reason"], level="write")
def t_edit_knowledge(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    extra = {"owner": _member(ctx, project, args["owner"])} if "owner" in args else {}
    row = _call(knowledge.edit, ctx.db, project, ctx.account, role, args["number"], ctx.moment, args["reason"],
                title=args.get("title"), body=args.get("body"), attrs=args.get("fields"), state=args.get("state"),
                via="mcp", **extra)
    _audit(ctx, "edit_knowledge", project=project, number=row["number"])
    return _shown(row)


@tool("link_knowledge", "Relate a project memory entry to something else of the project: a task (T-<n>), another entry "
      "(K-<n>), a blocker (blocker:<id>) or a member (email). One end must be an entry.",
      {"project": PROJECT, "from": {"type": "string"}, "rel": {"type": "string", "enum": list(knowledge.RELS)},
       "to": {"type": "string"}},
      ["project", "from", "rel", "to"], level="write")
def t_link_knowledge(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    out = _call(knowledge.link, ctx.db, project, ctx.account, role, args["from"], args["rel"], args["to"], ctx.moment,
                via="mcp")
    _audit(ctx, "link_knowledge", project=project, **{k: out[k] for k in ("from", "rel", "to")})
    return out


@tool("supersede_knowledge", "Mark a project memory entry as no longer holding, replaced by another entry (record the "
      "new one first). Nothing is deleted: the old entry stays readable with the reason.",
      {"project": PROJECT, "number": NUMBER, "by": {"type": "integer", "minimum": 1, "description": "the replacing entry's number"},
       "reason": {"type": "string"}},
      ["project", "number", "by", "reason"], level="write")
def t_supersede_knowledge(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    row = _call(knowledge.supersede, ctx.db, project, ctx.account, role, args["number"], args["by"], ctx.moment,
                args["reason"], via="mcp")
    _audit(ctx, "supersede_knowledge", project=project, number=row["number"], by=args["by"])
    return _shown(row)


# ---------- handover (phase 4) and a repository's decision records ----------

def _handover_view(h):
    return {"id": h["id"], "person": h["email"], "cause": h["cause"], "item": h["item_ref"], "label": h["label"],
            "since": h["created_at"]}


@tool("list_handover", "What people who left a project (account disabled, or removed from it) still hold there and "
      "nobody took over yet: access items, systems, open commitments and unfinished tasks. Managers resolve each with "
      "resolve_handover.", {"project": PROJECT}, ["project"])
def t_list_handover(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    return {"project": project["slug"], "items": [_handover_view(h)
                                                 for h in knowledge_handover.open_items(ctx.db, project)]}


@tool("resolve_handover", "Hand over one thing a person who left held (managers and above): give it to another member "
      "(action reassign, with to) or keep it as it is (action accept, with a reason). An entry's owner changes with "
      "its history kept; a task is reassigned.",
      {"project": PROJECT, "id": {"type": "string", "description": "the item's id, from list_handover"},
       "action": {"type": "string", "enum": list(knowledge_handover.ACTIONS)},
       "to": {"type": "string", "description": "for reassign: the member's email"},
       "reason": {"type": "string", "description": "why (required to accept)"}},
      ["project", "id", "action"], level="write")
def t_resolve_handover(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    to = _member(ctx, project, args.get("to")) if args.get("to") else None
    try:
        row = knowledge_handover.resolve(ctx.db, project, ctx.account, role, args["id"], args["action"], ctx.moment,
                                         to=to, reason=args.get("reason"), via="mcp")
    except knowledge_handover.HandoverError as exc:
        raise ToolError(str(exc))
    _audit(ctx, "resolve_handover", project=project, item=row["item_ref"], action=args["action"])
    return {"project": project["slug"], "id": row["id"], "item": row["item_ref"], "state": row["state"],
            "resolution": row["resolution"]}


@tool("sync_decisions", "Send the repository's decision records (for example docs/decisions/*.md) to the project's "
      "memory: each is one decision entry, found again by its path. A changed record updates its entry and keeps the "
      "earlier version; one that did not change is left alone. Call after decision records change.",
      {"project": PROJECT, "records": {"type": "array", "maxItems": knowledge.MAX_SYNC,
                                       "description": "[{path, title, status, body}]: the file's path in the "
                                                      "repository, its title, its status line (e.g. Accepted) and its "
                                                      "text; at most 200"}},
      ["project", "records"], level="write")
def t_sync_decisions(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    out = _call(knowledge.sync_records, ctx.db, project, ctx.account, role, args["records"], ctx.moment)
    _audit(ctx, "sync_decisions", project=project, added=out["added"], changed=out["changed"])
    return dict(out, project=project["slug"])


# ---------- the intake stage: requirements, baselines, coverage and the backlog (decision record 0015) ----------

def _requirements_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (knowledge.KnowledgeError, tasks.TaskError) as exc:
        raise ToolError(str(exc))


REQUIREMENT_ROW = ("{ref (FR-001, NFR-001, BR-001), title, body, type (functional, non_functional, business_rule), "
                   "source (document and section), acceptance, finding (covered, partial, missing, contradiction, "
                   "assumption), state (draft, confirmed, open, dropped), blockers (ids of the blockers that ask about it)}")


@tool("record_requirements", "Record a project's requirements in bulk, after the intake's audit (the intake prompt): "
      "each with its ID, type, source, acceptance and the audit's finding. All or nothing: one invalid row records "
      "none. A known ref is updated (its earlier version kept, reason 'intake re-run'); changing a confirmed "
      "requirement the approved baseline includes opens the next baseline version (a change request).",
      {"project": PROJECT, "rows": {"type": "array", "maxItems": requirements.MAX_ROWS,
                                    "description": "at most 200 rows: " + REQUIREMENT_ROW}},
      ["project", "rows"], level="write")
def t_record_requirements(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    out = _requirements_call(requirements.record_requirements, ctx.db, project, ctx.account, role, args["rows"],
                             ctx.moment, via="mcp")
    _audit(ctx, "record_requirements", project=project, added=out["added"], changed=out["changed"])
    return dict(out, project=project["slug"])


@tool("list_requirements", "A project's requirements register: every requirement with its ref, type, source, finding, "
      "state and the approved baseline version that includes it, in ref order, and the baselines. Filter by the "
      "audit's finding.",
      {"project": PROJECT, "finding": {"type": "string", "enum": list(knowledge.FINDINGS)}}, ["project"])
def t_list_requirements(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    rows = _requirements_call(requirements.register, ctx.db, project, args.get("finding"))
    return {"project": project["slug"], "requirements": [_compact(r) for r in rows],
            "baselines": [_compact(requirements.baseline_view(b)) for b in requirements.baseline_rows(ctx.db, project)]}


@tool("propose_baseline", "Propose the requirements baseline: the confirmed requirements the work is built against "
      "(leave refs out for every confirmed one). In auto mode it is approved at once and replaces the approved one; in "
      "manual mode it waits for a manager (decide_baseline). An open draft is updated, not doubled.",
      {"project": PROJECT, "refs": {"type": "array", "items": {"type": "string"},
                                    "description": "confirmed requirement refs; leave out for every confirmed one"},
       "summary": {"type": "string", "description": "what this baseline covers, one or two lines"}},
      ["project"], level="write")
def t_propose_baseline(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    row = _requirements_call(requirements.propose_baseline, ctx.db, project, ctx.account, role, ctx.moment,
                             refs=args.get("refs"), summary=args.get("summary") or "", via="mcp")
    view = requirements.baseline_view(row)
    _audit(ctx, "propose_baseline", project=project, version=view["version"], state=view["state"])
    return dict(_compact(view), project=project["slug"], mode=projects.autonomy(project))


@tool("decide_baseline", "Approve a draft requirements baseline (managers and above). Call it only when the person "
      "explicitly says to approve this version. The approved baseline before it becomes replaced; nothing is deleted.",
      {"project": PROJECT, "version": {"type": "integer", "minimum": 1}}, ["project", "version"], level="write")
def t_decide_baseline(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    row = _requirements_call(requirements.decide_baseline, ctx.db, project, ctx.account, role, args["version"],
                             ctx.moment, via="mcp")
    view = requirements.baseline_view(row)
    _audit(ctx, "decide_baseline", project=project, version=view["version"])
    return dict(_compact(view), project=project["slug"])


@tool("requirement_coverage", "Which requirements of the approved baseline are built: each with the tasks that trace "
      "to it and its status (uncovered, planned, building, built; built means a linked task is done). Uncovered first.",
      {"project": PROJECT}, ["project"])
def t_requirement_coverage(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    return dict(requirements.coverage(ctx.db, project), project=project["slug"])


@tool("propose_backlog", "Turn the approved requirements baseline into tasks. Call with dry_run true (the default) "
      "and show the person the list; create them with dry_run false only after their yes. Each task traces to "
      "confirmed requirements; `after` names earlier tasks of this list by position (1, 2, ...), `depends_on` existing "
      "task numbers. Pool tasks unless an assignee is named (Project Managers and above). All or nothing.",
      {"project": PROJECT,
       "tasks": {"type": "array", "maxItems": requirements.MAX_BACKLOG,
                 "description": "at most 50: [{title, description, priority (1 most urgent), after: [positions], "
                                "depends_on: [task numbers], traces: [FR-001, ...], assignee (email)}]"},
       "dry_run": {"type": "boolean", "description": "true (default): only show what would be created"},
       "key": {"type": "string", "description": "any text unique to this backlog; the same key again creates nothing"}},
      ["project", "tasks"], level="write")
def t_propose_backlog(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    dry_run = args.get("dry_run") is not False
    out = _requirements_call(requirements.propose_backlog, ctx.db, project, ctx.account, role, args["tasks"],
                             ctx.moment, dry_run=dry_run, key=args.get("key"), via="mcp")
    if dry_run:
        out["next"] = "show the person this list; call again with dry_run false only after their yes"
    else:
        _audit(ctx, "propose_backlog", project=project, created=out["created"])
        out["next"] = "the tasks are on the board; requirement_coverage shows them under their requirements"
    return dict(out, project=project["slug"])
