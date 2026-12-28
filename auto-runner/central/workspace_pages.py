"""The workspace pages (decision record 0016; the rules and the data are in workspaces.py).

Platform admin only (404 to anyone else, so they do not reveal themselves):
- `/admin/workspaces` lists every workspace with its member and project counts and makes a team workspace
  (`POST /admin/workspaces`, audited `workspace.create`). `POST /admin/workspaces/<slug>/disabled` disables or enables one
  (disabling asks first; audited `workspace.disable` and `workspace.enable`): its members get 404 on its projects until
  it is enabled again, and its data is kept.

An owner or admin of the workspace, and the platform admin (`workspaces.require_admin`; 404 to everyone else):
- `/workspaces/<slug>` shows the workspace's members, its pending invites and its projects, and a form to add a member by
  email. An existing account is added at once; a new email gets an account with no password and a one-time link shown
  once on the page (decision 0008), never stored or audited. `POST .../members` (audited `workspace.member.add`, with
  `account.create` and `invite.create` for a new person).
- `POST .../members/<account_id>/role` changes member <-> admin (the owner role is given and taken only by an owner or
  the platform admin); `POST .../members/<account_id>/remove` takes a person out of the workspace and out of its
  projects (asks first; the last owner or admin cannot go; a person's open handover items are opened per project);
  `POST .../members/<account_id>/invite` makes a new link for a member who has not set a password yet.
- A personal workspace shows its one owner and takes no one else.
- A workspace admin sees nothing outside the workspace: not another workspace's members, accounts or projects.
"""
from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import accounts, audit, auth, invites, sessions, ui, workspaces
from . import mailer
from .db import get_db

bp = Blueprint("workspace_pages", __name__)

SEES_FOREIGN_SITE_ROLES = (accounts.AGENT, accounts.SUPERVISOR)


def _at():
    return sessions.iso(auth.now())


def _require_platform_admin():
    account = g.get("account")
    if account is None or account["role"] != accounts.ADMIN_ROLE or not accounts.is_enabled(account):
        abort(404)


def _record(db, action, detail):
    audit.record(db, action, _at(), account_id=g.account["id"], detail=detail)
    db.commit()


# ---------- the platform admin's list ----------

def _admin_page(error=None, status=200, form=None):
    db = get_db()
    return render_template("admin_workspaces.html", rows=workspaces.list_all(db), ready=workspaces.ready(db),
                           error=error, form=form or {}), status


@bp.get("/admin/workspaces")
def admin_page():
    _require_platform_admin()
    return _admin_page()


@bp.post("/admin/workspaces")
def workspace_create():
    _require_platform_admin()
    db = get_db()
    name, slug = request.form.get("name", ""), request.form.get("slug", "")
    try:
        row = workspaces.create(db, name, slug, "team", g.account["id"], _at())
    except workspaces.WorkspaceError as exc:
        _record(db, "workspace.create.refused", {"slug": slug.strip().lower()[:64], "reason": str(exc)})
        return _admin_page(error=str(exc), status=400, form={"name": name.strip()[:200], "slug": slug.strip()[:64]})
    _record(db, "workspace.create", {"workspace_id": row["id"], "slug": row["slug"], "name": row["name"], "kind": row["kind"]})
    return redirect(url_for("workspace_pages.workspace_page", slug=row["slug"]))


@bp.post("/admin/workspaces/<slug>/disabled")
def workspace_disabled(slug):
    _require_platform_admin()
    db = get_db()
    row = workspaces.get_by_slug(db, slug)
    if row is None:
        abort(404)
    disable = request.form.get("disabled") == "1"
    if disable and not ui.confirmed():
        return ui.confirm_page("Disable the workspace %s?" % row["name"],
                               "Every member loses access to its projects at once (they get 404) and its machine tokens and "
                               "client links stop. Nothing is deleted; enable it again to bring everything back.",
                               "Disable", url_for("workspace_pages.admin_page"))
    try:
        workspaces.set_disabled(db, row["id"], disable)
    except workspaces.WorkspaceError as exc:
        _record(db, "workspace.%s.refused" % ("disable" if disable else "enable"),
                {"workspace_id": row["id"], "reason": str(exc)})
        return _admin_page(error=str(exc), status=400)
    _record(db, "workspace.disable" if disable else "workspace.enable",
            {"workspace_id": row["id"], "slug": row["slug"], "name": row["name"]})
    return redirect(url_for("workspace_pages.admin_page"))


# ---------- one workspace ----------

def _page(error=None, status=200, form_email="", invite=None):
    """`invite`: {'email', 'link', 'new'} to show a just-made link once (never in a URL or a redirect)."""
    db = get_db()
    seen, links = accounts.last_active(db), invites.open_links(db, auth.now())
    rows = [dict(m, last_active=seen.get(m["account_id"]), link_expires=links.get(m["account_id"]))
            for m in workspaces.members(db, g.workspace["id"])]
    page = render_template("workspace.html", ws=g.workspace, members=[m for m in rows if not m["pending"]],
                           pending=[m for m in rows if m["pending"]], projects=workspaces.project_rows(db, g.workspace["id"]),
                           personal=g.workspace["kind"] == "personal", platform=g.workspace_role == workspaces.PLATFORM,
                           can_owner=g.workspace_role in (workspaces.PLATFORM, "owner"), roles=workspaces.ROLES,
                           role_labels=workspaces.ROLE_LABELS, invite=invite, error=error, form_email=form_email,
                           lifetime_hours=int(invites.LIFETIME.total_seconds() // 3600))
    return page, status


@bp.get("/workspaces/<slug>")
@workspaces.require_admin
def workspace_page(slug):
    return _page()


def _member_or_404(db, account_id):
    found = [m for m in workspaces.members(db, g.workspace["id"]) if m["account_id"] == account_id]
    if not found:
        abort(404)
    return found[0]


def _may_give(role):
    """May the signed-in person give (or take away) this workspace role? The owner role only by an owner or the platform
    admin."""
    return role != "owner" or g.workspace_role in (workspaces.PLATFORM, "owner")


@bp.post("/workspaces/<slug>/members")
@workspaces.require_admin
def member_add(slug):
    """Add a person by email: an existing account is added at once; an email with no account gets one without a password
    and a one-time link, shown once on this page."""
    db = get_db()
    email, role = request.form.get("email", ""), request.form.get("role", "member")
    created = None
    try:
        if g.workspace["kind"] == "personal":
            raise workspaces.WorkspaceError("a personal workspace belongs to one person and takes no other members")
        if role not in workspaces.ROLES:
            raise workspaces.WorkspaceError("role must be one of %s" % ", ".join(workspaces.ROLES))
        if not _may_give(role):
            raise workspaces.WorkspaceError("only an owner or the platform admin makes an owner")
        target = accounts.find_by_email(db, email)
        if target is not None and target["role"] in SEES_FOREIGN_SITE_ROLES and g.workspace_role != workspaces.PLATFORM:
            raise workspaces.WorkspaceError("only the platform admin adds an agent or the supervisor account to a workspace")
        if target is None:
            created = target = invites.create_account(db, email, now=_at(), join_default=False)
        workspaces.add_member(db, g.workspace["id"], target, role, _at())
    except (workspaces.WorkspaceError, accounts.AccountError) as exc:
        _record(db, "workspace.member.add.refused", {"workspace_id": g.workspace["id"], "email": email.strip().lower()[:320],
                                                     "role": role[:16], "reason": str(exc)})
        return _page(error=str(exc), status=400, form_email=email.strip()[:320])
    if created is not None:
        _record(db, "account.create", {"target_id": created["id"], "email": created["email"], "role": created["role"],
                                       "via": "workspace", "workspace_id": g.workspace["id"]})
    _record(db, "workspace.member.add", {"workspace_id": g.workspace["id"], "target_id": target["id"],
                                         "email": target["email"], "role": role})
    target_row = accounts.get(db, target["id"])
    if invites.has_password(target_row) or not workspaces.may_issue_link(db, g.account, target_row, g.workspace["id"]):
        return redirect(url_for("workspace_pages.workspace_page", slug=slug))
    raw = invites.issue(db, target["id"], "invite", g.account["id"], auth.now())
    _record(db, "invite.create", {"target_id": target["id"], "email": target["email"]})
    return _page(invite={"email": target["email"], "link": invites.link(raw), "new": created is not None,
                         "mailed": mailer.send_invite(target["email"], raw)})


@bp.post("/workspaces/<slug>/members/<account_id>/invite")
@workspaces.require_admin
def member_reinvite(slug, account_id):
    """A new link for a member who has not set a password yet; the old link stops working."""
    db = get_db()
    target = _member_or_404(db, account_id)
    if not target["pending"] or target["site_role"] == accounts.AGENT:
        return _page(error="%s has already set a password; the platform admin can send a reset link." % target["email"],
                     status=400)
    if not workspaces.may_issue_link(db, g.account, accounts.get(db, account_id), g.workspace["id"]):
        return _page(error="%s also belongs to another workspace; the platform admin sends their link." % target["email"],
                     status=400)
    raw = invites.issue(db, account_id, "invite", g.account["id"], auth.now())
    _record(db, "invite.create", {"target_id": account_id, "email": target["email"]})
    return _page(invite={"email": target["email"], "link": invites.link(raw), "new": False,
                         "mailed": mailer.send_invite(target["email"], raw)})


@bp.post("/workspaces/<slug>/members/<account_id>/role")
@workspaces.require_admin
def member_role(slug, account_id):
    db = get_db()
    target = _member_or_404(db, account_id)
    role = request.form.get("role", "")
    try:
        if role not in workspaces.ROLES:
            raise workspaces.WorkspaceError("role must be one of %s" % ", ".join(workspaces.ROLES))
        if g.workspace["kind"] == "personal":
            raise workspaces.WorkspaceError("the owner of a personal workspace keeps that role")
        if not _may_give(role) or not _may_give(target["role"]):
            raise workspaces.WorkspaceError("only an owner or the platform admin gives or takes away the owner role")
        workspaces.set_member_role(db, g.workspace["id"], account_id, role, by=g.account)
    except workspaces.WorkspaceError as exc:
        _record(db, "workspace.member.role.refused", {"workspace_id": g.workspace["id"], "target_id": account_id,
                                                      "email": target["email"], "role": role[:16], "reason": str(exc)})
        return _page(error=str(exc), status=400)
    _record(db, "workspace.member.role", {"workspace_id": g.workspace["id"], "target_id": account_id,
                                          "email": target["email"], "from": target["role"], "to": role})
    return redirect(url_for("workspace_pages.workspace_page", slug=slug))


@bp.post("/workspaces/<slug>/members/<account_id>/remove")
@workspaces.require_admin
def member_remove(slug, account_id):
    db = get_db()
    target = _member_or_404(db, account_id)
    if not ui.confirmed():
        return ui.confirm_page("Remove %s from %s?" % (ui.display_name(target["email"]), g.workspace["name"]),
                               "They lose access to every project of this workspace at once and leave those projects. Tasks they "
                               "are building go back to approved for someone else. Their account and their other workspaces are "
                               "not affected.", "Remove", url_for("workspace_pages.workspace_page", slug=slug))
    try:
        was, left = workspaces.remove_member(db, g.workspace["id"], account_id, by=g.account)
    except workspaces.WorkspaceError as exc:
        _record(db, "workspace.member.remove.refused", {"workspace_id": g.workspace["id"], "target_id": account_id,
                                                        "email": target["email"], "reason": str(exc)})
        return _page(error=str(exc), status=400)
    _record(db, "workspace.member.remove", {"workspace_id": g.workspace["id"], "target_id": account_id,
                                            "email": target["email"], "role": was, "projects": len(left)})
    from . import knowledge_handover             # what only they held waits for a new holder (record 0013)
    for project_id in left:
        knowledge_handover.departure(db, account_id, auth.now(), project_id, cause="removed")
    if account_id == g.account["id"] and g.workspace_role != workspaces.PLATFORM:
        return redirect(url_for("projects.projects_page"))
    return redirect(url_for("workspace_pages.workspace_page", slug=slug))
