"""Project pages and the `project_access(min_role)` guard (the rules are in projects.py).

- `/projects` lists the projects the signed-in person may see; admins and Delivery Managers also get a form to create
  one, which needs the project's repository URL (see projects.normalize_repo_url) and, for a Delivery Manager, one of
  their departments (org.py). Admins and the project's Delivery Managers move it between departments with
  `POST /projects/<slug>/department` (audited `project.department`).
- `/projects/<slug>` opens the project's board (the design's project page replaced the Overview). Settings: `/projects/<slug>/settings/members` (any member; owners and admins add, re-role and remove
  members), `/settings/repository` (the repository URL; owners and admins change it with `POST /projects/<slug>/repo`,
  audited as `project.repo_url`, and "Share runner frictions with the auto-runner project", on by default, switched by
  owners and admins with `POST /projects/<slug>/share-frictions`, audited as `project.share_frictions`) and `/settings/tokens` (machine tokens, below; `/projects/<slug>/tokens` redirects).
- `POST /projects/<slug>/delete` (site admins; the slug typed by hand, then a confirm step) deletes a project for good.
- The guard answers 404 to anyone signed out, to non-members and to members below `min_role`: never 403.
- Project creation and every membership change (and refusal) write an audit row with the project's id.
- **Workspaces** (decision record 0016): a project belongs to one workspace (`POST /projects` takes `workspace`, a
  workspace slug; blank is the creator's only workspace, else the default one). Inviting someone to a project adds them
  as a member of its workspace when they are not one yet (audited `workspace.member.add`), and is refused in a personal
  workspace, which takes no one else. Anyone outside the project's workspace gets 404 from the guard below.
- `/projects/<slug>/tokens` (managers, owners and admins) creates, revokes and rotates API tokens (see tokens.py);
  a new token appears once, on the page that answers its creation or rotation, and is never in an audit row.
- `GET /api/v1/project` (a project token with any scope) answers the token's project: slug, name and repo_url, so the
  plugin's init and join can check they are pointed at the right repository.
"""
import functools

from flask import Blueprint, abort, g, jsonify, make_response, redirect, render_template, request, url_for

from . import accounts, audit, auth, frictions, identities, invites, org, projects, sessions, tokens, ui, workspaces
from . import mailer
from .db import get_db

bp = Blueprint("projects", __name__)

DELETE_DETAIL = ("Its tasks, plans, blockers, runs, screenshots, timesheet and machine tokens are removed for every member. "
                 "People's accounts and the git repository are not affected. This cannot be undone.")


def _at():
    return sessions.iso(auth.now())


def project_access(min_role):
    """Decorate a view taking `slug`: 404 unless the signed-in account has at least `min_role` on that project
    (admins always do). Sets `g.project` and `g.project_role` ('admin' or the member role)."""
    if min_role not in projects.RANK:
        raise ValueError("unknown project role: %r" % (min_role,))

    def decorate(view):
        @functools.wraps(view)
        def wrapped(*args, **kwargs):
            db = get_db()
            project = projects.get_by_slug(db, kwargs.get("slug"))
            role = projects.effective_role(db, project, g.get("account"))
            if not projects.allows(role, min_role):
                abort(404)
            g.project, g.project_role = project, role
            return view(*args, **kwargs)
        return wrapped
    return decorate


def _list_page(error=None, status=200, form=None):
    from . import shell                                   # shell imports pages that import this module
    db, moment = get_db(), auth.now()
    names = workspaces.labels(db, g.account)
    rows = [dict(p, nav=shell.project_nav(db, p, g.account, projects.effective_role(db, p, g.account), moment),
                 workspace=names.get(workspaces.workspace_id_of(p)))
            for p in projects.visible_to(db, g.account)]
    rows.sort(key=lambda p: -(p["nav"]["approval"] + p["nav"]["blockers"]))      # those needing you first; stable
    q = (request.args.get("q") or "").strip()[:200]
    if q:
        rows = [p for p in rows if q.lower() in (p["name"] + " " + p["slug"] + " " + (p["repo_url"] or "")).lower()]
    can_create = projects.creates_projects(db, g.account)
    is_admin = g.account["role"] == projects.ADMIN
    managed = org.managed_departments(db, g.account)
    depts = [d for d in org.departments(db) if is_admin or d["id"] in managed] if can_create else []
    choices = workspaces.creation_choices(db, g.account) if can_create else []
    default_ws = workspaces.default_for_creation(db, g.account)
    if choices and default_ws not in {w["id"] for w in choices}:
        default_ws = choices[0]["id"]
    managed_ws = [w for w in workspaces.workspaces_of(db, g.account) if w["role"] in workspaces.ADMIN_ROLES] \
        if not is_admin else []
    page = render_template("projects.html", projects=rows, q=q, is_admin=is_admin, can_create=can_create,
                           departments=depts, error=error, form=form or {}, workspace_choices=choices,
                           managed_workspaces=managed_ws,
                           default_workspace=default_ws,
                           department_required=bool(managed) and not is_admin and not workspaces.managed_ids(db, g.account))
    return page, status


@bp.get("/projects")
@auth.login_required
def projects_page():
    return _list_page()


@bp.post("/projects")
def project_create():
    account = g.get("account")
    db = get_db()
    if account is None or not projects.creates_projects(db, account):
        abort(404)
    slug, name = request.form.get("slug", ""), request.form.get("name", "")
    repo_url = request.form.get("repo_url", "")
    department_id = request.form.get("department_id") or None
    workspace_slug = (request.form.get("workspace") or "").strip().lower()
    try:
        if workspace_slug:
            chosen = workspaces.get_by_slug(db, workspace_slug)
            workspace_id = chosen["id"] if chosen else None
        else:
            workspace_id = workspaces.default_for_creation(db, account)
        if workspace_id is None or not projects.can_create(db, account, department_id, workspace_id):
            raise projects.ProjectError("choose one of your departments and workspaces" if department_id or workspace_id is None
                                        else "choose a workspace you manage, or one of your departments")
        project = projects.create(db, slug, name, _at(), repo_url, department_id, workspace_id, by=g.account)
    except projects.ProjectError as exc:
        # The refused URL is not shown again: it may hold a credential someone pasted by mistake.
        return _list_page(error=str(exc), status=400, form={"slug": slug.strip()[:64], "name": name.strip()[:200]})
    audit.record(db, "project.create", _at(), account_id=account["id"], project_id=project["id"],
                 detail={"slug": project["slug"], "name": project["name"], "repo_url": project["repo_url"],
                         "department_id": department_id, "workspace_id": workspace_id})
    db.commit()
    return redirect(url_for("tasks.tasks_page", slug=project["slug"]))


def _members_page(error=None, status=200, form_email="", invite=None):
    """`invite`: {'email', 'link', 'new'} to show a just-made link once (never in a URL or a redirect)."""
    db = get_db()
    seen, links = accounts.last_active(db), invites.open_links(db, auth.now())
    titles = org.names_by_account(db)
    rows = [dict(m, last_active=seen.get(m["account_id"]), link_expires=links.get(m["account_id"]),
                 designation=titles.get(m["account_id"]))
            for m in projects.members(db, g.project["id"])]
    page = render_template("project_members.html", project=g.project, members=[m for m in rows if not m["pending"]],
                           pending=[m for m in rows if m["pending"]],
                           can_manage=projects.allows(g.project_role, "owner"), roles=projects.MEMBER_ROLES,
                           sees_roles=org.sees_roles(g.account), can_tokens=projects.allows(g.project_role, "manager"), invite=invite,
                           team=identities.team_view(db, g.project["id"]),
                           my_role=g.project_role, error=error, form_email=form_email,
                           lifetime_hours=int(invites.LIFETIME.total_seconds() // 3600))
    return page, status


def _record(db, action, detail):
    audit.record(db, action, _at(), account_id=g.account["id"], project_id=g.project["id"], detail=detail)
    db.commit()


@bp.get("/projects/<slug>")
@project_access("viewer")
def overview_page(slug):
    """The project's address opens its board (the design's project page replaced the Overview)."""
    return redirect(url_for("tasks.tasks_page", slug=g.project["slug"]))


@bp.get("/projects/<slug>/settings/members")
@project_access("viewer")
def members_page(slug):
    return _members_page()


def _department_choices(db):
    """The departments the signed-in person may move this project into (admins: all; a Delivery Manager: theirs),
    or [] when they may not move it."""
    account = g.account
    if account["role"] == projects.ADMIN:
        return org.departments(db)
    if org.in_managed_department(db, g.project, account):
        managed = org.managed_departments(db, account)
        return [d for d in org.departments(db) if d["id"] in managed]
    return []


def _repository_page(error=None, status=200):
    db = get_db()
    return render_template("project_repository.html", project=g.project, error=error,
                           shares_frictions=frictions.shares(g.project), autonomy=projects.autonomy(g.project),
                           can_manage=projects.allows(g.project_role, "owner"),
                           can_delete=g.account["role"] == projects.ADMIN, delete_detail=DELETE_DETAIL,
                           departments=_department_choices(db),
                           department=org.department(db, g.project.get("department_id"))), status


@bp.post("/projects/<slug>/department")
@project_access("owner")
def department_set(slug):
    """Move the project into another department: admins (any, or none) and its Delivery Managers (one of theirs)."""
    db = get_db()
    choices = {d["id"] for d in _department_choices(db)}
    wanted = request.form.get("department_id") or None
    if not choices or (wanted is None and g.account["role"] != projects.ADMIN) or (wanted and wanted not in choices):
        abort(404)
    before = org.set_project_department(db, g.project["id"], wanted)
    _record(db, "project.department", {"from": before, "to": wanted})
    return redirect(url_for("projects.repository_page", slug=slug))


@bp.get("/projects/<slug>/settings/repository")
@project_access("viewer")
def repository_page(slug):
    return _repository_page()


@bp.post("/projects/<slug>/repo")
@project_access("owner")
def repo_url_set(slug):
    db = get_db()
    try:
        before = projects.set_repo_url(db, g.project["id"], request.form.get("repo_url", ""), by=g.account)
    except projects.ProjectError as exc:
        # Neither the refused value nor any part of it goes in the audit row: it may hold a credential.
        _record(db, "project.repo_url.refused", {"reason": str(exc)})
        return _repository_page(error=str(exc), status=400)
    after = projects.get_by_slug(db, slug)["repo_url"]
    _record(db, "project.repo_url", {"from": before, "to": after})
    return redirect(url_for("projects.repository_page", slug=slug))


@bp.post("/projects/<slug>/share-frictions")
@project_access("owner")
def share_frictions_set(slug):
    value = request.form.get("share", "")
    if value not in ("0", "1"):
        return _repository_page(error='share is "1" (on) or "0" (off)', status=400)
    db = get_db()
    before = frictions.set_sharing(db, g.project["id"], value == "1")
    _record(db, "project.share_frictions", {"from": before, "to": value == "1"})
    return redirect(url_for("projects.repository_page", slug=slug))


@bp.post("/projects/<slug>/autonomy")
@project_access("owner")
def autonomy_set(slug):
    """Owners and admins switch the project between "auto" (the supervisor decides plans and merges) and "manual" (a
    person does, as before). Audited as `project.autonomy`."""
    value = request.form.get("autonomy", "")
    db = get_db()
    try:
        before = projects.set_autonomy(db, g.project["id"], value)
    except projects.ProjectError as exc:
        return _repository_page(error=str(exc), status=400)
    _record(db, "project.autonomy", {"from": before, "to": value})
    return redirect(url_for("projects.repository_page", slug=slug))


@bp.post("/projects/<slug>/delete")
@project_access("owner")
def project_delete(slug):
    """Delete the project for everyone, for good (projects.delete): site admins only, 404 for anyone else. The form
    carries the project's slug typed by hand, then asks once more. Audited as `project.delete`."""
    if g.account["role"] != projects.ADMIN:
        abort(404)
    if request.form.get("typed_slug", "").strip() != g.project["slug"]:
        return _repository_page(error="Type the project's slug, %s, to delete it." % g.project["slug"], status=400)
    if not ui.confirmed():
        return ui.confirm_page("Delete %s?" % g.project["name"], DELETE_DETAIL, "Delete project",
                               url_for("projects.repository_page", slug=slug))
    db = get_db()
    detail = {"project_id": g.project["id"], "slug": g.project["slug"], "name": g.project["name"],
              "repo_url": g.project["repo_url"],
              "members": [m["email"] for m in projects.members(db, g.project["id"])]}
    if not projects.delete(db, g.project["id"]):
        abort(404)                                        # someone else just deleted it
    # No project_id: the row it would point to is gone, so the detail says which project it was.
    audit.record(db, "project.delete", _at(), account_id=g.account["id"], detail=detail)
    db.commit()
    return redirect(url_for("projects.projects_page"))


@bp.get("/api/v1/project")
@tokens.bearer_token(None)
def api_project():
    project, account = g.token_project, g.get("token_account")
    return jsonify(slug=project["slug"], name=project["name"], repo_url=project.get("repo_url"),
                   account=account["email"] if account else None)


@bp.post("/projects/<slug>/members")
@project_access("owner")
def member_add(slug):
    """Invite by email: an existing account is added; an email with no account gets one without a password, the
    membership and a one-time link (shown once on this page) to set a password. Owners and admins only. Roles stay
    internal (org.py): only admins choose one; a Project or Delivery Manager adds people as developers."""
    db = get_db()
    email = request.form.get("email", "")
    sees_roles = org.sees_roles(g.account)
    role = request.form.get("role", "viewer") if sees_roles else "developer"
    created = None
    try:
        if role not in projects.MEMBER_ROLES:
            raise projects.ProjectError("role must be one of %s" % ", ".join(projects.MEMBER_ROLES))
        projects.check_open_to_members(db, g.project["id"], email)
        if accounts.find_by_email(db, email) is None:
            created = invites.create_account(db, email, now=_at(), join_default=False)   # the project's workspace is theirs
        added = projects.add_member(db, g.project["id"], email, role, _at(), by=g.account)
    except (projects.ProjectError, accounts.AccountError) as exc:
        _record(db, "member.add.refused", {"email": email.strip().lower()[:320], "role": role[:16],
                                           "reason": str(exc)})
        return _members_page(error=str(exc), status=400, form_email=email.strip()[:320])
    if created is not None:
        _record(db, "account.create", {"target_id": created["id"], "email": created["email"], "role": created["role"],
                                       "via": "invite"})
    _record(db, "member.add", {"target_id": added["id"], "email": added["email"], "role": role})
    if added.get("workspace_added"):
        _record(db, "workspace.member.add", {"target_id": added["id"], "email": added["email"], "role": "member",
                                             "workspace_id": workspaces.workspace_id_of(g.project), "via": "project"})
    target = accounts.get(db, added["id"])
    if invites.has_password(target) or not workspaces.may_issue_link(db, g.account, target,
                                                                     workspaces.workspace_id_of(g.project)):
        return redirect(url_for("projects.members_page", slug=slug))
    raw = invites.issue(db, added["id"], "invite", g.account["id"], auth.now())
    _record(db, "invite.create", {"target_id": added["id"], "email": added["email"]})
    return _members_page(invite={"email": added["email"], "link": invites.link(raw), "new": created is not None,
                                 "mailed": mailer.send_invite(added["email"], raw), "role": role if sees_roles else None})


@bp.post("/projects/<slug>/members/<account_id>/invite")
@project_access("owner")
def member_reinvite(slug, account_id):
    """A new link for a member who has not set a password yet; the old link stops working."""
    db = get_db()
    target = _member_or_404(db, account_id)
    if not target["pending"]:
        return _members_page(error="%s has already set a password; an admin can send a reset link." % target["email"],
                             status=400)
    if not workspaces.may_issue_link(db, g.account, accounts.get(db, account_id), workspaces.workspace_id_of(g.project)):
        return _members_page(error="%s also belongs to another workspace; the platform admin sends their link." % target["email"],
                             status=400)
    raw = invites.issue(db, account_id, "invite", g.account["id"], auth.now())
    _record(db, "invite.create", {"target_id": account_id, "email": target["email"]})
    return _members_page(invite={"email": target["email"], "link": invites.link(raw), "new": False,
                                 "mailed": mailer.send_invite(target["email"], raw)})


@bp.post("/projects/<slug>/members/<account_id>/cancel")
@project_access("owner")
def member_cancel_invite(slug, account_id):
    """Take back an invite nobody used yet: its links stop working and the person leaves the project. The account stays
    (no password, no link), so inviting the same email again works."""
    db = get_db()
    target = _member_or_404(db, account_id)
    if not target["pending"]:
        return _members_page(error="%s has already joined; remove them instead." % target["email"], status=400)
    if not ui.confirmed():
        return ui.confirm_page("Cancel the invite for %s?" % target["email"],
                               "The link they were sent stops working and they leave %s. You can invite them again later."
                               % g.project["name"], "Cancel invite", url_for("projects.members_page", slug=slug))
    invites.cancel(db, account_id, auth.now())
    try:
        projects.remove_member(db, g.project["id"], account_id)
    except projects.ProjectError as exc:
        db.rollback()
        return _members_page(error=str(exc), status=400)
    _record(db, "invite.cancel", {"target_id": account_id, "email": target["email"]})
    return redirect(url_for("projects.members_page", slug=slug))


def _member_or_404(db, account_id):
    found = [m for m in projects.members(db, g.project["id"]) if m["account_id"] == account_id]
    if not found:
        abort(404)
    return found[0]


@bp.post("/projects/<slug>/members/<account_id>/role")
@project_access("owner")
def member_role(slug, account_id):
    """Change a member's role: admins only, since only they see roles (org.py); 404 for anyone else."""
    if not org.sees_roles(g.account):
        abort(404)
    db = get_db()
    target = _member_or_404(db, account_id)
    role = request.form.get("role", "")
    try:
        projects.set_member_role(db, g.project["id"], account_id, role)
    except projects.ProjectError as exc:
        _record(db, "member.role.refused", {"target_id": account_id, "email": target["email"], "role": role[:16],
                                            "reason": str(exc)})
        return _members_page(error=str(exc), status=400)
    _record(db, "member.role", {"target_id": account_id, "email": target["email"], "from": target["role"], "to": role})
    return redirect(url_for("projects.members_page", slug=slug))


@bp.post("/projects/<slug>/members/<account_id>/remove")
@project_access("owner")
def member_remove(slug, account_id):
    db = get_db()
    target = _member_or_404(db, account_id)
    if not ui.confirmed():
        who = ui.display_name(target["email"])
        return ui.confirm_page("Remove %s from %s?" % (who, g.project["name"]),
                               "Their runners stop working on this project at their next step, and tasks they are building go "
                               "back to approved for someone else. Their account and other projects are not affected.",
                               "Remove", url_for("projects.members_page", slug=slug))
    try:
        projects.remove_member(db, g.project["id"], account_id)
    except projects.ProjectError as exc:
        _record(db, "member.remove.refused", {"target_id": account_id, "email": target["email"], "reason": str(exc)})
        return _members_page(error=str(exc), status=400)
    _record(db, "member.remove", {"target_id": account_id, "email": target["email"], "role": target["role"]})
    from . import knowledge_handover           # what only they held here waits for a new holder (record 0013)
    knowledge_handover.departure(db, account_id, auth.now(), g.project["id"], cause="removed")
    if account_id == g.account["id"] and g.project_role != projects.ADMIN:
        return redirect(url_for("projects.projects_page"))
    return redirect(url_for("projects.members_page", slug=slug))


def _tokens_page(new_token=None, error=None, status=200):
    page = render_template("project_tokens.html", project=g.project, tokens=tokens.for_project(get_db(), g.project["id"]),
                           scopes=tokens.SCOPES, new_token=new_token, error=error)
    response = make_response(page, status)
    # The page may carry a token shown only this once: never keep it in a cache.
    response.headers["Cache-Control"] = "no-store"
    return response


def _token_detail(row):
    return {"token_id": row["id"], "prefix": row["prefix"], "scopes": row["scopes"]}


@bp.get("/projects/<slug>/settings/tokens")
@project_access("manager")
def tokens_page(slug):
    return _tokens_page()


@bp.get("/projects/<slug>/tokens")
@project_access("manager")
def tokens_page_old(slug):
    return redirect(url_for("projects.tokens_page", slug=slug), code=301)


@bp.post("/projects/<slug>/settings/tokens")
@project_access("manager")
def token_create(slug):
    db = get_db()
    scopes = request.form.getlist("scope")
    try:
        raw, row = tokens.create(db, g.project["id"], scopes, g.account["id"], _at())
    except tokens.TokenError as exc:
        _record(db, "token.create.refused", {"scopes": " ".join(s[:16] for s in scopes[:4]), "reason": str(exc)})
        return _tokens_page(error=str(exc), status=400)
    _record(db, "token.create", _token_detail(row))
    return _tokens_page(new_token=raw, status=201)


def _token_or_404(db, token_id):
    row = tokens.get(db, g.project["id"], token_id)
    if row is None:
        abort(404)
    return row


@bp.post("/projects/<slug>/tokens/<token_id>/revoke")
@project_access("manager")
def token_revoke(slug, token_id):
    db = get_db()
    row = _token_or_404(db, token_id)
    if not ui.confirmed():
        return ui.confirm_page("Revoke the machine token %s…?" % row["prefix"],
                               "Every runner using it is refused from its next call. This cannot be undone; make a new token "
                               "if it is still needed.", "Revoke token", url_for("projects.tokens_page", slug=slug))
    try:
        tokens.revoke(db, g.project["id"], token_id, _at())
    except tokens.TokenError as exc:
        _record(db, "token.revoke.refused", dict(_token_detail(row), reason=str(exc)))
        return _tokens_page(error=str(exc), status=400)
    _record(db, "token.revoke", _token_detail(row))
    return redirect(url_for("projects.tokens_page", slug=slug))


@bp.post("/projects/<slug>/tokens/<token_id>/rotate")
@project_access("manager")
def token_rotate(slug, token_id):
    db = get_db()
    old = _token_or_404(db, token_id)
    if not ui.confirmed():
        return ui.confirm_page("Replace the machine token %s…?" % old["prefix"],
                               "A new token is shown once; the old one stops working at once, so every runner using it must "
                               "get the new one.", "Replace token", url_for("projects.tokens_page", slug=slug))
    try:
        raw, row = tokens.rotate(db, g.project["id"], token_id, g.account["id"], _at())
    except tokens.TokenError as exc:
        _record(db, "token.rotate.refused", dict(_token_detail(old), reason=str(exc)))
        return _tokens_page(error=str(exc), status=400)
    _record(db, "token.rotate", dict(_token_detail(row), old_token_id=old["id"], old_prefix=old["prefix"]))
    return _tokens_page(new_token=raw, status=201)
