"""Pages around a finished task's summary (central task #35): the copied client summary (Y6), the revocable client link
(Y7), the project report (Y8) and the two owner switches they need.

- `GET /projects/<slug>/tasks/<n>/client-summary.md` (viewers): the Client view as text/markdown.
- `POST /projects/<slug>/client-shows-cost`, `/client-shows-tokens` and `/client-links` (owners and admins, `value` "1"
  or "0"): the switches, audited `project.client_shows_cost`, `project.client_shows_tokens` and `project.client_links`.
  Tokens show only on the client timesheet (timesheet.py); cost on the Client view and the client timesheet.
- `POST /projects/<slug>/tasks/<n>/share` (managers and above, a done task, the project's `client_links` on; asks first):
  makes a link, stores only its SHA-256 and shows it once; audited `task.share`. 403 while client links are off.
- `POST /projects/<slug>/tasks/<n>/share/revoke` (managers and above; asks first): every live link of the task stops
  working; audited `task.share.revoke`.
- `GET /share/<token>`: no sign-in, read-only, the Client view only. An unknown or revoked link, or a project with client
  links off, answers 404; more than SHARE_LIMIT requests a minute from one address answer 429.
- `GET /projects/<slug>/report` (viewers): the rollups of `summary.report`.
"""
import datetime
import hashlib
import secrets

from flask import Blueprint, abort, current_app, g, make_response, redirect, render_template, request, url_for

from . import audit, auth, ingest, projects, ratelimit, sessions, summary, tasks, ui, workspaces
from .access import project_access
from .db import get_db

bp = Blueprint("reports", __name__)

SHARE_LIMIT = 30
SHARE_WINDOW = datetime.timedelta(minutes=1)
SHARE_ROLE = "manager"


def _record(db, action, detail):
    audit.record(db, action, sessions.iso(auth.now()), account_id=g.account["id"], project_id=g.project["id"],
                 detail=detail)


def _task(number):
    row = tasks.get(get_db(), g.project["id"], number)
    if row is None:
        abort(404)
    return row


def client_of(db, project, row, moment):
    return summary.views(db, project, row, moment)["client"]


# ---------- Y6: the copied summary and the switches ----------

@bp.get("/projects/<slug>/tasks/<int:number>/client-summary.md")
@project_access("viewer")
def client_summary(slug, number):
    row = _task(number)
    if row["status"] != "done":
        abort(404)
    text = summary.client_markdown(client_of(get_db(), g.project, row, auth.now()))
    response = make_response(text)
    response.headers["Content-Type"] = "text/markdown; charset=utf-8"
    return response


def _switch(column, action):
    value = request.form.get("value", "")
    if value not in ("0", "1"):
        abort(400)
    db = get_db()
    before = bool(g.project.get(column))
    db.execute("UPDATE project SET %s = ? WHERE id = ?" % column, (int(value), g.project["id"]))
    _record(db, action, {"from": before, "to": value == "1"})
    db.commit()
    return redirect(url_for("projects.repository_page", slug=g.project["slug"]))


@bp.post("/projects/<slug>/client-shows-cost")
@project_access("owner")
def client_shows_cost_set(slug):
    return _switch("client_shows_cost", "project.client_shows_cost")


@bp.post("/projects/<slug>/client-shows-tokens")
@project_access("owner")
def client_shows_tokens_set(slug):
    return _switch("client_shows_tokens", "project.client_shows_tokens")


@bp.post("/projects/<slug>/client-links")
@project_access("owner")
def client_links_set(slug):
    return _switch("client_links", "project.client_links")


# ---------- Y7: the client link ----------

def _hash(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def can_share(role):
    return projects.allows(role, SHARE_ROLE)


def live_shares(db, project_id, task_id):
    return db.query("SELECT * FROM task_share WHERE project_id = ? AND task_id = ? AND revoked_at IS NULL",
                    (project_id, task_id))


def share_url(raw):
    base = (current_app.config.get("PUBLIC_URL") or "").strip().rstrip("/")
    path = url_for("reports.shared", token=raw)
    return base + path if base else url_for("reports.shared", token=raw, _external=True)


@bp.post("/projects/<slug>/tasks/<int:number>/share")
@project_access("viewer")
def share_create(slug, number):
    if not can_share(g.project_role):
        abort(404)
    row = _task(number)
    if row["status"] != "done":
        abort(404)
    if not g.project.get("client_links"):
        abort(403, description="Client links are off for this project; an owner turns them on in Settings › Repository.")
    back = url_for("tasks.task_page", slug=slug, number=number, view="client")
    if not ui.confirmed():
        return ui.confirm_page("Make a client link for T-%d?" % number,
                               "Anyone with the link sees this task's Client view, without signing in, until it is revoked.",
                               "Make link", back)
    db, raw = get_db(), secrets.token_urlsafe(32)
    now = sessions.iso(auth.now())
    db.execute("INSERT INTO task_share (id, project_id, task_id, token_hash, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
               (secrets.token_hex(16), g.project["id"], row["id"], _hash(raw), g.account["id"], now))
    _record(db, "task.share", {"number": number})
    db.commit()
    return render_template("share_made.html", project=g.project, task=row, url=share_url(raw), back=back)


@bp.post("/projects/<slug>/tasks/<int:number>/share/revoke")
@project_access("viewer")
def share_revoke(slug, number):
    if not can_share(g.project_role):
        abort(404)
    row = _task(number)
    back = url_for("tasks.task_page", slug=slug, number=number, view="client")
    if not ui.confirmed():
        return ui.confirm_page("Revoke the client links of T-%d?" % number, "Every link made for this task stops working.",
                               "Revoke links", back)
    db = get_db()
    cur = db.execute("UPDATE task_share SET revoked_at = ? WHERE project_id = ? AND task_id = ? AND revoked_at IS NULL",
                     (sessions.iso(auth.now()), g.project["id"], row["id"]))
    _record(db, "task.share.revoke", {"number": number, "links": cur.rowcount})
    db.commit()
    return redirect(back)


def share_limiter():
    return current_app.extensions.setdefault("share_rate_limiter", ingest.RateLimiter(SHARE_LIMIT, SHARE_WINDOW))


@bp.get("/share/<token>")
def shared(token):
    moment = auth.now()
    allowed, wait = ratelimit.allow(get_db(), "share", request.remote_addr or "unknown", SHARE_LIMIT, moment,
                                   share_limiter())
    if not allowed:
        response = make_response("Too many requests; try again in a minute.", 429)
        response.headers["Retry-After"] = str(wait)
        return response
    db = get_db()
    link = db.query_one("SELECT * FROM task_share WHERE token_hash = ? AND revoked_at IS NULL", (_hash(token or ""),))
    project = db.query_one("SELECT * FROM project WHERE id = ?", (link["project_id"],)) if link else None
    row = db.query_one("SELECT * FROM project_task WHERE id = ?", (link["task_id"],)) if link else None
    if not link or not project or not project.get("client_links") or not row or row["status"] != "done":
        abort(404)
    if workspaces.is_disabled(db, project):                 # a disabled workspace's client links stop too (0016)
        abort(404)
    response = make_response(render_template("share.html", client=client_of(db, project, row, moment)))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


# ---------- Y8: the project report ----------

@bp.get("/projects/<slug>/report")
@project_access("viewer")
def report_page(slug):
    return render_template("report.html", project=g.project, r=summary.report(get_db(), g.project, auth.now()),
                           span=summary.span)
