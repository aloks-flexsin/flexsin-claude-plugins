"""MCP tools for project memory (decision record 0013, knowledge.py): a person's Claude records and reads what a project
knows (decisions and why, systems, client commitments, incidents, and who holds which access and where it is kept), so
it stays when people leave.

Read (any member): `search_knowledge`, `get_knowledge`. Write (a token with full access; developers and above, and for
changes the entry's creator or owner, or managers and above): `record_knowledge`, `edit_knowledge`, `link_knowledge`,
`supersede_knowledge`. Each change writes knowledge.py's audit row, marked `via: mcp`, and the token's `mcp.<tool>` row.
"""
from . import accounts, knowledge
from .mcp import ToolError, _audit, _compact, _visible_project, tool

PROJECT = {"type": "string", "description": "the project's slug, from list_projects"}
NUMBER = {"type": "integer", "minimum": 1, "description": "the entry's number (K-<n>)"}
FIELDS_HELP = "; ".join("%s: %s" % (k, ", ".join(v["attrs"]) or "none") for k, v in knowledge.KINDS.items())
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
       "limit": {"type": "integer", "minimum": 1, "maximum": 200}},
      ["project"])
def t_search_knowledge(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    owner = _member(ctx, project, args.get("owner")) if args.get("owner") else None
    rows = _call(knowledge.search, ctx.db, project, args.get("query"), args.get("kind"), args.get("state"),
                 bool(args.get("include_superseded")), owner, args.get("limit") or knowledge.SEARCH_LIMIT)
    return {"project": project["slug"], "entries": [_shown(r) for r in rows]}


@tool("get_knowledge", "One memory entry of a project in full: its text and fields, owner, what it relates to (tasks, "
      "people, blockers, other entries) and its earlier versions with who changed them and why.",
      {"project": PROJECT, "number": NUMBER}, ["project", "number"])
def t_get_knowledge(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    return _compact(_call(knowledge.get, ctx.db, project, args["number"]))


@tool("record_knowledge", "Record something a project must not forget, so it outlives the people who know it: a "
      "decision (with its reason), a system, a client commitment, an incident, an access item, or a note. For access, "
      "record who holds it and WHERE the secret is kept (vault and entry); never the secret itself (it is refused). "
      "Use when the person asks, or when work you did made a decision worth keeping.",
      {"project": PROJECT, "kind": {"type": "string", "enum": list(knowledge.KINDS)},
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
