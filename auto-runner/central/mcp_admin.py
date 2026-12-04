"""MCP tools for administration (central task T-54): a project's members and settings (its owners, and site admins),
site accounts and frictions (site admins), and the person's own name. Each wraps the function the page calls and
asks for the role the page asks for, so a person gets through MCP what they get in the browser and no more; each
change also writes the page's own audit row, marked `via: mcp`.

Read (any member): `list_members`. Project owners and admins: `add_member`, `reinvite_member`, `cancel_invite`,
`set_member_role`, `remove_member`, `set_project_repo`, `set_project_autonomy`, `set_share_frictions`,
`set_client_options`. Site admins: `create_project`, `list_accounts`, `watcher_retirement`, `create_account`,
`set_account_role`, `set_account_disabled`, `set_account_name`, `account_link`, `revoke_account_tokens`, `list_frictions`,
`mute_friction`, `unmute_friction`. Everyone: `set_my_name`.

An invite or reset link (a person's way to set a password) comes back once, exactly as the page shows it. Passwords,
project machine tokens, client links and uploads stay on the web.
"""
from . import accounts, audit, frictions, invites, mcp, personal, projects, retirement, sessions
from .mcp import PRECHECKS, ToolError, _audit, _compact, _visible_project, tool
from .mcp_work import _need_role


def _at(ctx):
    return sessions.iso(ctx.moment)


def _rec(ctx, project, action, **detail):
    audit.record(ctx.db, action, _at(ctx), account_id=ctx.account["id"], project_id=project["id"] if project else None,
                 detail=dict(detail, via="mcp"))
    ctx.db.commit()


def _need_admin(ctx):
    if ctx.account["role"] != projects.ADMIN:
        raise ToolError("only site admins can do this")


def _account(ctx, email):
    found = accounts.find_by_email(ctx.db, (email or "").strip().lower())
    if found is None:
        raise ToolError("no account %r" % email)
    return found


def _member(ctx, project, email):
    found = [m for m in projects.members(ctx.db, project["id"]) if m["email"].lower() == (email or "").strip().lower()]
    if not found:
        raise ToolError("%s is not a member of %s" % (email, project["slug"]))
    return found[0]


def _wrap(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (projects.ProjectError, accounts.AccountError, frictions.FrictionError) as exc:
        raise ToolError(str(exc))


def _link(raw, kind):
    return {"link": invites.link(raw), "kind": kind, "note": "shown once; give it to the person"}


# ---------- project members and settings ----------

@tool("list_members", "A project's members with their roles, and whether an invite is still waiting.",
      {"project": {"type": "string"}}, ["project"])
def t_list_members(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    return {"project": project["slug"], "your_role": role, "members": [
        _compact({"email": m["email"], "name": m.get("name"), "role": m["role"], "invite_pending": bool(m["pending"]),
                  "disabled": bool(m.get("disabled"))}) for m in projects.members(ctx.db, project["id"])]}


@tool("add_member", "Add a person to a project by email with a role (viewer, developer, manager or owner). An email with "
      "no account gets one. Project owners and admins. A new person's one-time set-password link comes back once.",
      {"project": {"type": "string"}, "email": {"type": "string"},
       "role": {"type": "string", "enum": list(projects.MEMBER_ROLES), "description": "default viewer"}},
      ["project", "email"], level="write")
def t_add_member(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "manage members")
    email, member_role = args["email"], args.get("role", "viewer")
    created = None
    try:
        if accounts.find_by_email(ctx.db, email) is None:
            created = invites.create_account(ctx.db, email, now=_at(ctx))
        added = projects.add_member(ctx.db, project["id"], email, member_role, _at(ctx))
    except (projects.ProjectError, accounts.AccountError) as exc:
        raise ToolError(str(exc))
    if created is not None:
        _rec(ctx, project, "account.create", target_id=created["id"], email=created["email"], role=created["role"])
    _rec(ctx, project, "member.add", target_id=added["id"], email=added["email"], role=member_role)
    out = {"project": project["slug"], "email": added["email"], "role": member_role, "new_account": created is not None}
    if not invites.has_password(accounts.get(ctx.db, added["id"])):
        raw = invites.issue(ctx.db, added["id"], "invite", ctx.account["id"], ctx.moment)
        _rec(ctx, project, "invite.create", target_id=added["id"], email=added["email"])
        out["invite"] = _link(raw, "invite")
    _audit(ctx, "add_member", project=project, email=added["email"])
    return out


@tool("reinvite_member", "A new set-password link for a member who has not set a password yet (the old link stops "
      "working). Project owners and admins.", {"project": {"type": "string"}, "email": {"type": "string"}},
      ["project", "email"], level="write")
def t_reinvite_member(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "manage members")
    target = _member(ctx, project, args["email"])
    if not target["pending"]:
        raise ToolError("%s has already set a password; an admin can make a reset link (account_link)" % target["email"])
    raw = invites.issue(ctx.db, target["account_id"], "invite", ctx.account["id"], ctx.moment)
    _rec(ctx, project, "invite.create", target_id=target["account_id"], email=target["email"])
    _audit(ctx, "reinvite_member", project=project, email=target["email"])
    return {"project": project["slug"], "email": target["email"], "invite": _link(raw, "invite")}


@tool("cancel_invite", "Take back an invite nobody used yet: its link stops working and the person leaves the project. "
      "Project owners and admins.", {"project": {"type": "string"}, "email": {"type": "string"}}, ["project", "email"],
      level="write")
def t_cancel_invite(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "manage members")
    target = _member(ctx, project, args["email"])
    if not target["pending"]:
        raise ToolError("%s has already joined; remove them instead" % target["email"])
    invites.cancel(ctx.db, target["account_id"], ctx.moment)
    try:
        projects.remove_member(ctx.db, project["id"], target["account_id"])
    except projects.ProjectError as exc:
        ctx.db.rollback()
        raise ToolError(str(exc))
    _rec(ctx, project, "invite.cancel", target_id=target["account_id"], email=target["email"])
    _audit(ctx, "cancel_invite", project=project, email=target["email"])
    return {"project": project["slug"], "email": target["email"], "cancelled": True}


@tool("set_member_role", "Change a member's role in a project (viewer, developer, manager, owner). Project owners and "
      "admins.", {"project": {"type": "string"}, "email": {"type": "string"},
                  "role": {"type": "string", "enum": list(projects.MEMBER_ROLES)}}, ["project", "email", "role"],
      level="write")
def t_set_member_role(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "manage members")
    target = _member(ctx, project, args["email"])
    _wrap(projects.set_member_role, ctx.db, project["id"], target["account_id"], args["role"])
    _rec(ctx, project, "member.role", target_id=target["account_id"], email=target["email"], to=args["role"],
         **{"from": target["role"]})
    _audit(ctx, "set_member_role", project=project, email=target["email"])
    return {"project": project["slug"], "email": target["email"], "role": args["role"]}


@tool("remove_member", "Remove a member from a project: their runners stop on it and tasks they are building go back for "
      "someone else. Their account stays. Project owners and admins. Confirm with the person first.",
      {"project": {"type": "string"}, "email": {"type": "string"}}, ["project", "email"], level="write")
def t_remove_member(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "manage members")
    target = _member(ctx, project, args["email"])
    _wrap(projects.remove_member, ctx.db, project["id"], target["account_id"])
    _rec(ctx, project, "member.remove", target_id=target["account_id"], email=target["email"], role=target["role"])
    _audit(ctx, "remove_member", project=project, email=target["email"])
    return {"project": project["slug"], "email": target["email"], "removed": True}


@tool("set_project_repo", "Set a project's repository address (https://host/owner/repo, ssh://host/owner/repo or "
      "git@host:owner/repo; never with a password or token). Project owners and admins.",
      {"project": {"type": "string"}, "repo_url": {"type": "string"}}, ["project", "repo_url"], level="write")
def t_set_project_repo(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "change the repository")
    before = _wrap(projects.set_repo_url, ctx.db, project["id"], args["repo_url"])
    after = projects.get_by_slug(ctx.db, project["slug"])["repo_url"]
    _rec(ctx, project, "project.repo_url", **{"from": before, "to": after})
    _audit(ctx, "set_project_repo", project=project)
    return {"project": project["slug"], "repo_url": after}


@tool("set_project_autonomy", "Switch a project between auto (the supervisor decides plans and merges green pull "
      "requests) and manual (a person does). Project owners and admins.",
      {"project": {"type": "string"}, "autonomy": {"type": "string", "enum": ["auto", "manual"]}},
      ["project", "autonomy"], level="write")
def t_set_project_autonomy(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "switch the project's mode")
    before = _wrap(projects.set_autonomy, ctx.db, project["id"], args["autonomy"])
    _rec(ctx, project, "project.autonomy", **{"from": before, "to": args["autonomy"]})
    _audit(ctx, "set_project_autonomy", project=project)
    return {"project": project["slug"], "autonomy": args["autonomy"], "was": before}


@tool("set_share_frictions", "Switch on or off whether the project shares runner frictions with the site's reflection. "
      "Project owners and admins.", {"project": {"type": "string"}, "share": {"type": "boolean"}}, ["project", "share"],
      level="write")
def t_set_share_frictions(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "change this")
    before = frictions.set_sharing(ctx.db, project["id"], args["share"])
    _rec(ctx, project, "project.share_frictions", **{"from": before, "to": args["share"]})
    _audit(ctx, "set_share_frictions", project=project)
    return {"project": project["slug"], "share": args["share"]}


@tool("set_client_options", "Whether a finished task's client view shows its cost, whether the client timesheet shows "
      "tokens, and whether client links can be made for the project. Project owners and admins.",
      {"project": {"type": "string"}, "client_shows_cost": {"type": "boolean"},
                                                     "client_shows_tokens": {"type": "boolean"},
                                                     "client_links": {"type": "boolean"}}, ["project"], level="write")
def t_set_client_options(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "change this")
    changed = {}
    for column in ("client_shows_cost", "client_shows_tokens", "client_links"):
        if column in args:
            before = bool(project.get(column))
            ctx.db.execute("UPDATE project SET %s = ? WHERE id = ?" % column, (int(args[column]), project["id"]))
            _rec(ctx, project, "project." + column, **{"from": before, "to": args[column]})
            changed[column] = args[column]
    if not changed:
        raise ToolError("give client_shows_cost, client_shows_tokens or client_links")
    ctx.db.commit()
    _audit(ctx, "set_client_options", project=project)
    return {"project": project["slug"], **changed}


# ---------- site admin ----------

@tool("create_project", "Create a project (site admins): a slug, a name and optionally its repository address.",
      {"slug": {"type": "string"}, "name": {"type": "string"}, "repo_url": {"type": "string"}}, ["slug", "name"],
      level="write")
def t_create_project(ctx, args):
    _need_admin(ctx)
    project = _wrap(projects.create, ctx.db, args["slug"], args["name"], _at(ctx), args.get("repo_url", ""))
    _rec(ctx, project, "project.create", slug=project["slug"], name=project["name"], repo_url=project["repo_url"])
    _audit(ctx, "create_project", project=project)
    return {"slug": project["slug"], "name": project["name"], "repo_url": project["repo_url"]}


@tool("list_accounts", "Every account on the service (site admins): email, name, role, whether disabled or still waiting "
      "to set a password.", {"q": {"type": "string", "description": "words in the email or name"}})
def t_list_accounts(ctx, args):
    _need_admin(ctx)
    q = (args.get("q") or "").strip().lower()
    seen = accounts.last_active(ctx.db)
    rows = [a for a in accounts.list_all(ctx.db) if not q or q in a["email"].lower() or q in (a["name"] or "").lower()]
    return {"total": len(rows), "accounts": [
        _compact({"email": a["email"], "name": a["name"], "role": a["role"], "disabled": bool(a["disabled"]),
                  "invite_pending": not invites.has_password(a) and a["role"] != accounts.AGENT,
                  "last_active": seen.get(a["id"])}) for a in rows[:200]]}


@tool("list_agents", "Every agent account (site admins): handle email, name, owner, projects, active MCP tokens and "
      "whether it is disabled. Agents never sign in; they work on tasks given to them.", {})
def t_list_agents(ctx, args):
    _need_admin(ctx)
    counts = accounts.project_counts(ctx.db)
    out = []
    for a in accounts.agents(ctx.db):
        active = [t for t in mcp.tokens_of(ctx.db, a["id"]) if mcp.state_of(t, ctx.moment) == "active"]
        out.append(_compact({"email": a["email"], "name": a["name"], "owner": a["owner_email"],
                             "projects": counts.get(a["id"], 0), "active_tokens": len(active),
                             "disabled": bool(a["disabled"])}))
    return {"total": len(out), "agents": out}


@tool("create_agent", "Create an agent account (site admins): an account for a Claude that works on its own, with no "
      "password. Its email is <handle>@agents.invalid; add it to a project as a viewer or developer with add_member, "
      "then give it tasks. Its MCP token is made on Admin > Agents (shown only there).",
      {"handle": {"type": "string", "description": "1-32 lower-case letters, digits and dashes, e.g. builder-1"},
       "name": {"type": "string"},
       "owner_email": {"type": "string", "description": "the person who answers for it; default you"}},
      ["handle"], level="write")
def t_create_agent(ctx, args):
    _need_admin(ctx)
    owner = accounts.find_by_email(ctx.db, args["owner_email"]) if args.get("owner_email") else ctx.account
    agent = _wrap(accounts.create_agent, ctx.db, args["handle"], args.get("name"), owner, _at(ctx))
    _rec(ctx, None, "account.create", target_id=agent["id"], email=agent["email"], role=accounts.AGENT,
         owner=owner["email"])
    _audit(ctx, "create_agent", email=agent["email"])
    return {"email": agent["email"], "name": agent["name"], "owner": owner["email"],
            "next": "add it to a project as a developer (add_member), make its MCP token on Admin > Agents, then "
                    "assign it tasks"}


@tool("watcher_retirement", "Whether the watcher can be removed (site admins): every active developer, when they first and "
      "last worked through MCP, their last watcher beat, and what keeps each one from being ready.", {})
def t_watcher_retirement(ctx, args):
    _need_admin(ctx)
    return retirement.readiness(ctx.db, ctx.moment)


@tool("create_account", "Create an account (site admins) with a role (user or admin); its one-time set-password link comes "
      "back once.", {"email": {"type": "string"}, "role": {"type": "string", "enum": list(accounts.INVITE_ROLES),
                                                          "description": "default user"}}, ["email"], level="write")
def t_create_account(ctx, args):
    _need_admin(ctx)
    created = _wrap(invites.create_account, ctx.db, args["email"], role=args.get("role", "user"), now=_at(ctx))
    _rec(ctx, None, "account.create", target_id=created["id"], email=created["email"], role=created["role"])
    raw = invites.issue(ctx.db, created["id"], "invite", ctx.account["id"], ctx.moment)
    _rec(ctx, None, "invite.create", target_id=created["id"], email=created["email"])
    _audit(ctx, "create_account", email=created["email"])
    return {"email": created["email"], "role": created["role"], "invite": _link(raw, "invite")}


@tool("set_account_role", "Change an account's site role (site admins).",
      {"email": {"type": "string"}, "role": {"type": "string", "enum": list(accounts.ROLES)}}, ["email", "role"],
      level="write")
def t_set_account_role(ctx, args):
    _need_admin(ctx)
    target = _account(ctx, args["email"])
    _wrap(accounts.set_role, ctx.db, target["id"], args["role"])
    _rec(ctx, None, "account.role", target_id=target["id"], email=target["email"], to=args["role"], **{"from": target["role"]})
    _audit(ctx, "set_account_role", email=target["email"])
    return {"email": target["email"], "role": args["role"]}


@tool("set_account_disabled", "Disable or enable an account (site admins). A disabled account is signed out everywhere "
      "and its tokens stop working. Confirm with the person before disabling.",
      {"email": {"type": "string"}, "disabled": {"type": "boolean"}}, ["email", "disabled"], level="write")
def t_set_account_disabled(ctx, args):
    _need_admin(ctx)
    target = _account(ctx, args["email"])
    _wrap(accounts.set_disabled, ctx.db, target["id"], args["disabled"])
    _rec(ctx, None, "account.disable" if args["disabled"] else "account.enable", target_id=target["id"], email=target["email"])
    _audit(ctx, "set_account_disabled", email=target["email"])
    return {"email": target["email"], "disabled": args["disabled"]}


@tool("set_account_name", "Set an account's display name (site admins; people set their own with set_my_name).",
      {"email": {"type": "string"}, "name": {"type": "string"}}, ["email", "name"], level="write")
def t_set_account_name(ctx, args):
    _need_admin(ctx)
    target = _account(ctx, args["email"])
    name = _wrap(accounts.set_name, ctx.db, target["id"], args["name"])
    _rec(ctx, None, "account.name", target_id=target["id"], email=target["email"], name=name)
    _audit(ctx, "set_account_name", email=target["email"])
    return {"email": target["email"], "name": name}


@tool("account_link", "A one-time link for another account (site admins): a password reset for someone with a password "
      "(it takes their current password away and signs them out), an invite for someone without. It comes back once.",
      {"email": {"type": "string"}}, ["email"], level="write")
def t_account_link(ctx, args):
    _need_admin(ctx)
    target = _account(ctx, args["email"])
    if target["id"] == ctx.account["id"]:
        raise ToolError("change your own password in the browser, on the Account page")
    if accounts.is_agent(target):
        raise ToolError("an agent account has no password, so it gets no link; make its token on Admin > Agents")
    kind = "reset" if invites.has_password(target) else "invite"
    raw = invites.issue(ctx.db, target["id"], kind, ctx.account["id"], ctx.moment)
    _rec(ctx, None, "account.password_reset" if kind == "reset" else "invite.create", target_id=target["id"], email=target["email"])
    _audit(ctx, "account_link", email=target["email"])
    return {"email": target["email"], "link": _link(raw, kind)}


@tool("revoke_account_tokens", "Revoke every token of an account (site admins): its computers' sign-ins and its MCP "
      "tokens, for example for a lost laptop or someone leaving.", {"email": {"type": "string"}}, ["email"], level="write")
def t_revoke_account_tokens(ctx, args):
    _need_admin(ctx)
    target = _account(ctx, args["email"])
    count = personal.revoke_all(ctx.db, target["id"], ctx.moment) + mcp.revoke_all(ctx.db, target["id"], ctx.moment)
    _rec(ctx, None, "personal_token.revoke_all", target_id=target["id"], email=target["email"], count=count)
    _audit(ctx, "revoke_account_tokens", email=target["email"])
    return {"email": target["email"], "revoked": count}


@tool("list_frictions", "Runner frictions across projects (site admins): what keeps going wrong, how often, and whether "
      "it is muted.", {"kind": {"type": "string"}, "state": {"type": "string", "enum": ["watching", "muted", "drafted"]}})
def t_list_frictions(ctx, args):
    _need_admin(ctx)
    rows = frictions.overview(ctx.db, args.get("kind"), args.get("state"))
    return {"total": len(rows), "frictions": [
        _compact({"signature": r["signature"], "kind": r["kind"], "state": r["state"], "count": r["count"],
                  "projects": r["projects"], "last_seen": r["last_seen"], "reason": r.get("reason")}) for r in rows[:100]]}


@tool("mute_friction", "Mute a friction signature with a reason (site admins): it is still counted but no task is drafted "
      "for it.", {"signature": {"type": "string"}, "reason": {"type": "string"}}, ["signature", "reason"], level="write")
def t_mute_friction(ctx, args):
    _need_admin(ctx)
    row = frictions.get(ctx.db, args["signature"][:120])
    if row is None:
        raise ToolError("no friction %r" % args["signature"])
    before = _wrap(frictions.mute, ctx.db, row["signature"], ctx.account["id"], _at(ctx), args["reason"])
    _rec(ctx, None, "friction.mute", signature=row["signature"], reason=args["reason"].strip(), **{"from": before})
    _audit(ctx, "mute_friction")
    return {"signature": row["signature"], "state": "muted"}


@tool("unmute_friction", "Unmute a friction signature (site admins): only later occurrences count toward drafting a task.",
      {"signature": {"type": "string"}}, ["signature"], level="write")
def t_unmute_friction(ctx, args):
    _need_admin(ctx)
    row = frictions.get(ctx.db, args["signature"][:120])
    if row is None:
        raise ToolError("no friction %r" % args["signature"])
    reason = _wrap(frictions.unmute, ctx.db, row["signature"], ctx.account["id"], _at(ctx))
    _rec(ctx, None, "friction.unmute", signature=row["signature"], reason_was=reason)
    _audit(ctx, "unmute_friction")
    return {"signature": row["signature"], "state": "watching"}


# ---------- the person's own ----------

@tool("set_my_name", "Set the person's own display name.", {"name": {"type": "string"}}, ["name"], level="write")
def t_set_my_name(ctx, args):
    name = _wrap(accounts.set_name, ctx.db, ctx.account["id"], args["name"])
    _rec(ctx, None, "account.name", name=name)
    _audit(ctx, "set_my_name")
    return {"name": name}


# ---------- checks before a confirmation is asked for (MCP pivot, phase 2) ----------

def _pre_remove(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, "owner", "manage members")
    _member(ctx, project, args["email"])


def _pre_account(ctx, args):
    _need_admin(ctx)
    _account(ctx, args["email"])


PRECHECKS.update(remove_member=_pre_remove, set_account_disabled=_pre_account, revoke_account_tokens=_pre_account)
