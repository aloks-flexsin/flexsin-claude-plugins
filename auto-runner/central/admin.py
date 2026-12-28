"""Account administration (admins only) and changing your own password (everyone signed in).

- `/admin/org` (Organisation): departments with their Delivery Managers, and the designations people see instead of
  roles (org.py). Each account on `/admin/accounts` gets its designation there too. Audited `department.save`,
  `department.managers`, `designation.save`, `account.designation`.

- `POST /admin/accounts/personal` (name, email) makes a **personal account** (decision record 0016): an account with no
  password, a personal workspace of its own that the person owns alone, and a one-time link shown once (never stored in
  the clear or audited). Only here: there is no self-service path. Audited `account.create` (via personal),
  `workspace.create` and `invite.create`.
- Admin pages answer 404 to anyone who is not a signed-in, enabled admin, so they do not reveal themselves.
- A password change or reset ends every session of that account (the person signs in again).
- The last enabled admin cannot be disabled or demoted (enforced in accounts.py).
- Every action writes an audit row; the password is never in it. CSRF is checked for every POST in auth.py.
"""
from flask import Blueprint, abort, current_app, g, redirect, render_template, request, url_for

from . import (accounts, audit, auth, identities, invites, notifications, org, passwords, personal, push, retirement,
               sessions, ui, workspaces)
from . import mailer
from .db import get_db

bp = Blueprint("admin", __name__)


def _at():
    return sessions.iso(auth.now())


def _require_admin():
    account = g.get("account")
    if account is None or account["role"] != "admin" or not accounts.is_enabled(account):
        abort(404)


def _target(db, account_id):
    account = accounts.get(db, account_id)
    if account is None:
        abort(404)
    return account


def _workspace_names(db):
    """-> {account id: [names of the workspaces it belongs to]} for the accounts list; empty before init-db."""
    found = workspaces._read(db, lambda: db.query("SELECT m.account_id, w.name FROM workspace_member m"
                                                   " JOIN workspace w ON w.id = m.workspace_id ORDER BY w.name"))
    out = {}
    for r in ([] if found is workspaces._MISSING else found):
        out.setdefault(r["account_id"], []).append(r["name"])
    return out


def _list_page(error=None, status=200, form_email="", link=None):
    """`link`: {'email', 'link', 'kind'} to show a just-made one-time link once."""
    db = get_db()
    seen, counts = accounts.last_active(db), accounts.project_counts(db)
    q = (request.args.get("q") or "").strip().lower()[:accounts.MAX_EMAIL]
    titles = org.names_by_account(db)
    in_workspaces = _workspace_names(db)
    rows = [dict(a, pending=not invites.has_password(a), last_active=seen.get(a["id"]), projects=counts.get(a["id"], 0),
                 designation=titles.get(a["id"]), workspaces=in_workspaces.get(a["id"], []))
            for a in accounts.list_all(db)]
    total = len(rows)
    if q:
        rows = [a for a in rows if q in a["email"].lower() or q in (a["name"] or "").lower()]
    page = render_template("admin_accounts.html", accounts=rows, total=total, q=q, roles=accounts.ROLES, invite_roles=accounts.INVITE_ROLES,
                           designations=org.designations(db), error=error,
                           form_email=form_email, link=link, lifetime_hours=int(invites.LIFETIME.total_seconds() // 3600))
    return page, status


def _refused(db, action, target, reason):
    audit.record(db, action + ".refused", _at(), account_id=g.account["id"],
                 detail={"target_id": target["id"], "email": target["email"], "reason": reason})
    db.commit()
    return _list_page(error=reason, status=400)


@bp.get("/admin/accounts")
def accounts_page():
    _require_admin()
    return _list_page()


@bp.post("/admin/accounts")
def account_add():
    _require_admin()
    db = get_db()
    email = request.form.get("email", "")
    role = request.form.get("role", "user")
    try:
        created = invites.create_account(db, email, role=role, now=_at())
    except accounts.AccountError as exc:
        return _list_page(error=str(exc), status=400, form_email=email.strip()[:accounts.MAX_EMAIL])
    audit.record(db, "account.create", _at(), account_id=g.account["id"],
                 detail={"target_id": created["id"], "email": created["email"], "role": created["role"], "via": "invite"})
    raw = invites.issue(db, created["id"], "invite", g.account["id"], auth.now())
    audit.record(db, "invite.create", _at(), account_id=g.account["id"],
                 detail={"target_id": created["id"], "email": created["email"]})
    db.commit()
    return _list_page(link={"email": created["email"], "link": invites.link(raw), "kind": "invite",
                            "mailed": mailer.send_invite(created["email"], raw)})


@bp.post("/admin/accounts/personal")
def account_personal():
    """A personal account: the person, no password (a one-time link instead) and a personal workspace they own alone."""
    _require_admin()
    db = get_db()
    email, name = request.form.get("email", ""), request.form.get("name", "")
    try:
        if not workspaces.ready(db):
            raise accounts.AccountError("workspaces need a database update: a person runs python -m central init-db")
        label = accounts.clean_name(name)
        created = invites.create_account(db, email, now=_at(), join_default=False)
        if label:
            accounts.set_name(db, created["id"], label)
        workspace = workspaces.create_personal(db, created, label, g.account["id"], _at())
    except (accounts.AccountError, workspaces.WorkspaceError) as exc:
        return _list_page(error=str(exc), status=400, form_email=email.strip()[:accounts.MAX_EMAIL])
    audit.record(db, "account.create", _at(), account_id=g.account["id"],
                 detail={"target_id": created["id"], "email": created["email"], "role": created["role"],
                         "kind": "personal", "workspace_id": workspace["id"]})
    audit.record(db, "workspace.create", _at(), account_id=g.account["id"],
                 detail={"workspace_id": workspace["id"], "slug": workspace["slug"], "kind": "personal",
                         "owner_id": created["id"]})
    raw = invites.issue(db, created["id"], "invite", g.account["id"], auth.now())
    audit.record(db, "invite.create", _at(), account_id=g.account["id"],
                 detail={"target_id": created["id"], "email": created["email"]})
    db.commit()
    return _list_page(link={"email": created["email"], "link": invites.link(raw), "kind": "invite",
                            "mailed": mailer.send_invite(created["email"], raw)})


@bp.post("/admin/accounts/<account_id>/disabled")
def account_disabled(account_id):
    _require_admin()
    db = get_db()
    target = _target(db, account_id)
    disable = request.form.get("disabled") == "1"
    if disable and not ui.confirmed():
        return ui.confirm_page("Disable %s?" % target["email"],
                               "They are signed out everywhere, their tokens stop working and their runners stop at their next "
                               "step. You can enable the account again later.", "Disable", url_for("admin.accounts_page"))
    action = "account.disable" if disable else "account.enable"
    try:
        accounts.set_disabled(db, target["id"], disable)
    except accounts.AccountError as exc:
        return _refused(db, action, target, str(exc))
    audit.record(db, action, _at(), account_id=g.account["id"],
                 detail={"target_id": target["id"], "email": target["email"]})
    db.commit()
    if disable:                     # what only they held waits for a new holder (decision record 0013)
        from . import knowledge_handover
        knowledge_handover.departure(db, target["id"], auth.now(), cause="disabled")
    return redirect(url_for("admin.accounts_page"))


@bp.post("/admin/accounts/<account_id>/role")
def account_role(account_id):
    _require_admin()
    db = get_db()
    target = _target(db, account_id)
    role = request.form.get("role", "")
    try:
        accounts.set_role(db, target["id"], role)
    except accounts.AccountError as exc:
        return _refused(db, "account.role", target, str(exc))
    audit.record(db, "account.role", _at(), account_id=g.account["id"],
                 detail={"target_id": target["id"], "email": target["email"], "from": target["role"], "to": role})
    db.commit()
    return redirect(url_for("admin.accounts_page"))


@bp.post("/admin/accounts/<account_id>/designation")
def account_designation(account_id):
    _require_admin()
    db = get_db()
    target = _target(db, account_id)
    wanted = request.form.get("designation_id") or None
    try:
        before = org.set_designation(db, target["id"], wanted)
    except org.OrgError as exc:
        return _refused(db, "account.designation", target, str(exc))
    after = org.designation_of(db, target["id"])
    audit.record(db, "account.designation", _at(), account_id=g.account["id"],
                 detail={"target_id": target["id"], "email": target["email"], "from": before, "to": after})
    db.commit()
    return redirect(url_for("admin.accounts_page"))


# ---------- organisation: departments, Delivery Managers, designations ----------

def _org_page(error=None, status=200):
    db = get_db()
    managers = [a for a in accounts.list_all(db) if a["role"] == accounts.DELIVERY_MANAGER and not a["disabled"]]
    counts = {r["department_id"]: r["n"] for r in org._guarded(db, lambda: db.query(
        "SELECT department_id, COUNT(*) AS n FROM project WHERE department_id IS NOT NULL GROUP BY department_id"), [])}
    titles = org.names_by_account(db)
    used = {}
    for name in titles.values():
        used[name] = used.get(name, 0) + 1
    return render_template("admin_org.html", departments=org.departments(db), designations=org.designations(db),
                           managers=managers, project_counts=counts, used=used, error=error), status


@bp.get("/admin/org")
def org_page():
    _require_admin()
    return _org_page()


def _org_refused(db, action, reason):
    audit.record(db, action + ".refused", _at(), account_id=g.account["id"], detail={"reason": reason})
    db.commit()
    return _org_page(error=reason, status=400)


@bp.post("/admin/org/departments")
def department_save():
    """Create a department, or rename one (`department_id`)."""
    _require_admin()
    db = get_db()
    try:
        row = org.save_department(db, request.form.get("name", ""), _at(), request.form.get("department_id") or None)
    except org.OrgError as exc:
        return _org_refused(db, "department.save", str(exc))
    audit.record(db, "department.save", _at(), account_id=g.account["id"], detail={"id": row["id"], "name": row["name"]})
    db.commit()
    return redirect(url_for("admin.org_page"))


@bp.post("/admin/org/departments/<department_id>/managers")
def department_managers(department_id):
    """Set exactly the ticked Delivery Managers of a department."""
    _require_admin()
    db = get_db()
    try:
        added, removed = org.set_managers(db, department_id, request.form.getlist("account_id"), _at())
    except org.OrgError as exc:
        return _org_refused(db, "department.managers", str(exc))
    audit.record(db, "department.managers", _at(), account_id=g.account["id"],
                 detail={"department_id": department_id, "added": added, "removed": removed})
    db.commit()
    return redirect(url_for("admin.org_page"))


@bp.post("/admin/org/designations")
def designation_save():
    """Create a designation, or rename one (`designation_id`)."""
    _require_admin()
    db = get_db()
    try:
        row = org.save_designation(db, request.form.get("name", ""), _at(), request.form.get("designation_id") or None)
    except org.OrgError as exc:
        return _org_refused(db, "designation.save", str(exc))
    audit.record(db, "designation.save", _at(), account_id=g.account["id"], detail={"id": row["id"], "name": row["name"]})
    db.commit()
    return redirect(url_for("admin.org_page"))


@bp.post("/admin/accounts/<account_id>/password")
def account_reset_password(account_id):
    _require_admin()
    db = get_db()
    target = _target(db, account_id)
    if target["id"] == g.account["id"]:
        return _refused(db, "account.password_reset", target, "use the Account page to change your own password")
    if accounts.is_agent(target):
        return _refused(db, "account.password_reset", target, "an agent has no password; make its token on Agents")
    kind = "reset" if invites.has_password(target) else "invite"
    raw = invites.issue(db, target["id"], kind, g.account["id"], auth.now())
    audit.record(db, "account.password_reset" if kind == "reset" else "invite.create", _at(), account_id=g.account["id"],
                 detail={"target_id": target["id"], "email": target["email"]})
    db.commit()
    return _list_page(link={"email": target["email"], "link": invites.link(raw), "kind": kind,
                            "mailed": mailer.send_invite(target["email"], raw) if kind == "invite" else mailer.OFF})


@bp.post("/admin/accounts/<account_id>/tokens/revoke")
def account_tokens_revoke(account_id):
    """Revoke every personal token of an account (for example a lost laptop or someone leaving)."""
    _require_admin()
    db = get_db()
    target = _target(db, account_id)
    if not ui.confirmed():
        return ui.confirm_page("Revoke every token of %s?" % target["email"],
                               "Each computer they signed in from stops working at once; they sign in again from Claude to "
                               "get a new one.", "Revoke tokens", url_for("admin.accounts_page"))
    from . import mcp
    count = personal.revoke_all(db, target["id"], auth.now()) + mcp.revoke_all(db, target["id"], auth.now())
    audit.record(db, "personal_token.revoke_all", _at(), account_id=g.account["id"],
                 detail={"target_id": target["id"], "email": target["email"], "count": count})
    db.commit()
    return redirect(url_for("admin.accounts_page"))


@bp.get("/admin/notifications")
def notifications_log():
    """Admins only: the newest notifications across people, with how each was delivered. `?account=` (an account id
    or email) and `?kind=` narrow it; an unknown account or kind lists nothing rather than everything."""
    _require_admin()
    db = get_db()
    everyone = accounts.list_all(db)
    wanted = (request.args.get("account") or "").strip()[:accounts.MAX_EMAIL]
    kind = (request.args.get("kind") or "").strip()[:20]
    account_id = None
    if wanted:
        found = accounts.get(db, wanted) or accounts.find_by_email(db, wanted)
        account_id = found["id"] if found else "-"
    rows = [dict(r, delivery=notifications.delivery(r))
            for r in notifications.recent(db, account_id=account_id, kind=kind or None)]
    return render_template("admin_notifications.html", rows=rows, people=everyone, kinds=notifications.KINDS,
                           account_id=account_id, kind=kind)


def _agents_page(error=None, status=200, form=None):
    from . import mcp
    db = get_db()
    moment, counts, seen = auth.now(), accounts.project_counts(db), _mcp_last_used(db)
    rows = [dict(a, projects=counts.get(a["id"], 0), last_used=seen.get(a["id"]),
                 tokens=sum(1 for t in mcp.tokens_of(db, a["id"]) if mcp.state_of(t, moment) == "active"))
            for a in accounts.agents(db)]
    return render_template("admin_agents.html", agents=rows, error=error, form=form or {}, access=mcp.ACCESS_WORDS,
                           expiry=mcp.EXPIRY_DAYS, default_days=mcp.DEFAULT_DAYS), status


def _mcp_last_used(db):
    rows = db.query("SELECT account_id, MAX(last_used_at) AS at FROM mcp_token WHERE last_used_at IS NOT NULL"
                    " GROUP BY account_id")
    return {r["account_id"]: r["at"] for r in rows}


@bp.get("/admin/agents")
def agents_page():
    """Admins only: agent accounts (MCP pivot, phase 4). An agent has no password and never signs in; it works on the
    tasks it is given through MCP tokens made here, in projects where it is a viewer or developer."""
    _require_admin()
    return _agents_page()


@bp.post("/admin/agents")
def agent_add():
    _require_admin()
    db = get_db()
    form = {k: (request.form.get(k) or "").strip() for k in ("handle", "name", "owner")}
    owner = accounts.find_by_email(db, form["owner"]) if form["owner"] else g.account
    try:
        agent = accounts.create_agent(db, form["handle"], form["name"], owner, _at())
    except accounts.AccountError as exc:
        return _agents_page(str(exc), 400, form)
    audit.record(db, "account.create", _at(), account_id=g.account["id"],
                 detail={"target_id": agent["id"], "email": agent["email"], "role": accounts.AGENT,
                         "owner": owner["email"]})
    db.commit()
    return redirect(url_for("admin.agents_page"))


@bp.post("/admin/agents/<account_id>/token")
def agent_token(account_id):
    """Make an MCP token for an agent and show it once, with the commands to give it to the agent's Claude."""
    _require_admin()
    from . import mcp
    db = get_db()
    agent = _target(db, account_id)
    if not accounts.is_agent(agent):
        abort(404)
    try:
        days = int(request.form.get("days", mcp.DEFAULT_DAYS))
    except ValueError:
        days = 0
    try:
        raw, row = mcp.create_token(db, agent, request.form.get("name") or "hosted", request.form.get("access", "full"),
                                    days, auth.now())
    except mcp.McpError as exc:
        return _agents_page(str(exc), 400)
    audit.record(db, "agent.token.create", _at(), account_id=g.account["id"],
                 detail={"target_id": agent["id"], "email": agent["email"], "token": row["prefix"]})
    db.commit()
    return mcp.token_made_page(row, raw, agent=agent)


@bp.get("/admin/autofill")
def autofill_page():
    """Admins only: which guesser the Now page uses (CENTRAL_AUTOFILL) and how each one did (decision record 0014)."""
    _require_admin()
    from . import autofill, config
    settings = config.autofill(current_app.config)
    return render_template("admin_autofill.html", settings=dict(settings, key=bool(settings["key"])),
                           stats=autofill.report(get_db(), auth.now()), fields=autofill.FIELDS,
                           settle=autofill.SETTLE_HOURS)


@bp.get("/admin/retirement")
def retirement_page():
    """Admins only: whether every active developer has worked through MCP for two weeks (the gate for removing the
    watcher, the service installers, computer sign-in and runner tokens; MCP pivot, phase 3)."""
    _require_admin()
    return render_template("admin_retirement.html", r=retirement.readiness(get_db(), auth.now()))


def _account_page(error=None, status=200, name_error=None, saved=None):
    return render_template("account.html", error=error, name_error=name_error, saved=saved,
                           push=push.account_state(get_db(), g.account),
                           identities=identities.of_account(get_db(), g.account["id"]),
                           designation=org.designation_of(get_db(), g.account["id"])), status


@bp.get("/account")
@auth.login_required
def account_page():
    return _account_page(saved=request.args.get("saved"))


@bp.get("/account/password")
@auth.login_required
def own_password():
    return redirect(url_for("admin.account_page") + "#password")


@bp.post("/account/name")
@auth.login_required
def own_name_post():
    db = get_db()
    try:
        name = accounts.set_name(db, g.account["id"], request.form.get("name"))
    except accounts.AccountError as exc:
        return _account_page(name_error=str(exc), status=400)
    audit.record(db, "account.name", _at(), account_id=g.account["id"], detail={"name": name})
    db.commit()
    return redirect(url_for("admin.account_page", saved="name"))


@bp.post("/admin/accounts/<account_id>/name")
def account_name(account_id):
    """Admins only: set someone's display name (people set their own on Account)."""
    _require_admin()
    db = get_db()
    target = _target(db, account_id)
    try:
        name = accounts.set_name(db, target["id"], request.form.get("name"))
    except accounts.AccountError as exc:
        return _list_page(error=str(exc), status=400)
    audit.record(db, "account.name", _at(), account_id=g.account["id"],
                 detail={"target_id": target["id"], "email": target["email"], "name": name})
    db.commit()
    return redirect(url_for("admin.accounts_page"))


@bp.post("/account/password")
@auth.login_required
def own_password_post():
    db = get_db()
    me = g.account
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    if not passwords.verify_password(current, me["password_hash"]):
        error, reason = "The current password is not correct.", "wrong_current_password"
    elif new != request.form.get("confirm_password", ""):
        error, reason = "The new passwords do not match.", "mismatch"
    else:
        try:
            accounts.set_password(db, me["id"], new)
            error = reason = None
        except passwords.PasswordError as exc:
            error, reason = str(exc), "policy"
    if error:
        audit.record(db, "account.password_change.refused", _at(), account_id=me["id"],
                     detail={"email": me["email"], "reason": reason})
        db.commit()
        return _account_page(error=error, status=400)
    audit.record(db, "account.password_change", _at(), account_id=me["id"], detail={"email": me["email"]})
    db.commit()
    g.clear_session_cookie = True
    return redirect(url_for("auth.signin"))
