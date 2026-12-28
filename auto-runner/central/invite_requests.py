"""Invite requests: a visitor asks a platform admin for an invite (decision record 0016, section 4).

Public, no sign-in:
- `GET /request-invite` (endpoint `invite_requests.page`) shows the form (`templates/_request_invite_form.html`, a partial
  the marketing page includes too). `POST /request-invite` (`invite_requests.submit`) takes a name, an email, an optional
  company and note, and a honeypot field called `website` that real people never see. It redirects (always, so the back
  button is safe) to `GET /request-invite/thanks` (`invite_requests.thanks`), which says the same generic thank-you every
  time. **A request never creates an account.**
- **The visitor cannot learn anything from the answer.** An email that already has an account, one that already has a
  pending request, a full queue (PENDING_CAP rows) and a filled honeypot all get the same thank-you and store nothing.
  The only visible differences are the ones a visitor causes on their own: a field that is empty, too long or not an
  email address is sent back with its error (format and length only, never existence), and more than RATE_LIMIT posts a
  minute from one address answer 429 with `Retry-After`.
- The request is stored with the email normalised (`accounts.normalize_email`), the name, company and note with control
  characters removed. **No IP address is stored.** One pending row per email is kept by code (a partial unique index is
  not portable): a repeat while one is pending changes nothing. Audited `invite_request.create` with the row id only.
- Before `python -m central init-db` made the table, reads answer "nothing" (`pending_count` 0, an empty list) and the
  public POST answers 503 with a plain "not open yet" page; nothing is stored.

Platform admins only (`admin._require_admin`: 404 to anyone else, an anonymous visitor included, like every admin page):
- `GET /admin/invite-requests` lists pending requests first (oldest first) and the decided history below (filter
  `?status=pending|approved|declined`, search `?q=`); the pending count is on the Admin menu.
- `POST /admin/invite-requests/<id>/approve` (`workspace`: the slug of an enabled team workspace, default `default`, or
  `personal`; `role`: `member` or `admin`) and `POST .../decline` (`note`, optional). Both are audited
  (`invite_request.approve` and `.decline`) and share one function with the MCP tools `list_invite_requests` and
  `decide_invite_request` (mcp_admin.py), so the web and MCP behave the same.
- **Approving an email with no account** creates it with no password (`invites.create_account`), adds it to the chosen
  workspace (or gives it a personal workspace of its own) and makes the one-time link (`invites.issue`, kind `invite`). The
  link is shown once to the admin and never stored or audited (decision 0008: the service sends no email).
- **Approving an email that already has an account** only marks the request approved and adds the membership (or, for
  `personal`, a personal workspace if they have none). It never makes a link and never resets a password.
"""
import datetime
import hashlib
import hmac
import secrets
import unicodedata

from flask import (Blueprint, abort, current_app, g, make_response, redirect, render_template, request, url_for)

from . import accounts, admin, audit, auth, ingest, invites, org, ratelimit, sessions, ui, workspaces
from . import mailer
from .db import get_db

bp = Blueprint("invite_requests", __name__)

STATUSES = ("pending", "approved", "declined")
PERSONAL = "personal"                       # the `workspace` choice that makes a personal workspace
ROLES = ("member", "admin")                 # the workspace role an approval gives (a personal workspace's person is owner)
MAX_NAME = accounts.MAX_NAME
MAX_COMPANY = 200
MAX_NOTE = 1000
MAX_DECISION_NOTE = 500
PENDING_CAP = 200
RATE_LIMIT = 5
RATE_WINDOW = datetime.timedelta(minutes=1)
RATE_SCOPE = "invite-request"
HISTORY = 100                               # decided requests shown on the admin page
BIDI = {chr(c) for c in list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A))}


class RequestError(ValueError):
    """The request cannot be decided as asked (already decided, no such workspace, bad role)."""


# ---------- cleaning and validating what a visitor typed ----------

def clean_text(value, multiline=False):
    """Text from a form: control characters, line and paragraph separators and bidi overrides removed; surrounding
    space trimmed; inner runs of spaces collapsed (a note keeps its line breaks, at most one empty line in a row)."""
    text = value if isinstance(value, str) else ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for ch in text:
        if ch == "\n":
            out.append(ch if multiline else " ")
        elif ch == "\t":
            out.append(" ")
        elif ch in BIDI or unicodedata.category(ch) in ("Cc", "Zl", "Zp"):
            continue
        else:
            out.append(ch)
    lines = [" ".join(line.split()) for line in "".join(out).split("\n")]
    if not multiline:
        return " ".join(l for l in lines if l)
    kept, blank = [], False
    for line in lines:
        if line:
            kept.append(line)
            blank = False
        elif kept and not blank:
            kept.append("")
            blank = True
    return "\n".join(kept).strip()


def validate(form):
    """-> (fields, errors): the cleaned name, email (normalised), company and note, and {field: message} for the ones that
    cannot be used. Messages are about format and length only."""
    errors, fields = {}, {}
    name = clean_text(form.get("name"))
    if not name:
        errors["name"] = "Please tell us your name."
    elif len(name) > MAX_NAME:
        errors["name"] = "The name is longer than %d characters." % MAX_NAME
    fields["name"] = name
    raw_email = (form.get("email") or "").strip() if isinstance(form.get("email"), str) else ""
    try:
        fields["email"] = accounts.normalize_email(clean_text(raw_email))
    except accounts.AccountError:
        fields["email"] = clean_text(raw_email)[:accounts.MAX_EMAIL]
        errors["email"] = "Please enter a valid email address."
    company = clean_text(form.get("company"))
    if len(company) > MAX_COMPANY:
        errors["company"] = "The company is longer than %d characters." % MAX_COMPANY
    fields["company"] = company
    note = clean_text(form.get("note"), multiline=True)
    if len(note) > MAX_NOTE:
        errors["note"] = "The note is longer than %d characters." % MAX_NOTE
    fields["note"] = note
    return fields, errors


# ---------- reading, with the table possibly missing (code deployed before init-db) ----------

def ready(db):
    """True when `invite_request` exists (init-db has run)."""
    return org._guarded(db, lambda: db.query("SELECT id FROM invite_request WHERE 1 = 0") is not None, False)


def pending_count(db):
    """The number of pending requests (the admin menu's badge); 0 before init-db."""
    return org._guarded(db, lambda: db.query_one(
        "SELECT COUNT(*) AS n FROM invite_request WHERE status = 'pending'")["n"], 0)


def get(db, request_id):
    if not request_id:
        return None
    return org._guarded(db, lambda: db.query_one("SELECT * FROM invite_request WHERE id = ?", (request_id,)), None)


def _matches(row, q):
    return not q or any(q in (row[k] or "").lower() for k in ("email", "name", "company"))


def listing(db, status=None, q=""):
    """-> (pending, decided): pending requests oldest first, then the newest HISTORY decided ones, each filtered by
    `status` (None or "all": every one) and `q` (words in the email, name or company). ([], []) before init-db."""
    q = (q or "").strip().lower()

    def read():
        waiting = db.query("SELECT * FROM invite_request WHERE status = 'pending' ORDER BY created_at, id")
        done = db.query("SELECT * FROM invite_request WHERE status <> 'pending' ORDER BY decided_at DESC, created_at DESC, id"
                        " LIMIT %d" % (HISTORY * 5))
        return waiting, done
    waiting, done = org._guarded(db, read, ([], []))
    if status in STATUSES:
        waiting, done = [r for r in waiting if r["status"] == status], [r for r in done if r["status"] == status]
    return [r for r in waiting if _matches(r, q)], [r for r in done if _matches(r, q)][:HISTORY]


# ---------- the public request ----------

def store(db, fields, moment):
    """Store the request unless an account or a pending request has the email or the queue is full -> True when a row was
    stored. The caller shows the same answer either way. Commits."""
    email = fields["email"]
    if accounts.find_by_email(db, email) is not None:
        return False
    at, request_id = sessions.iso(moment), secrets.token_hex(16)
    # One statement does both checks and the insert (one pending row per email, and the cap), so a concurrent post cannot
    # slip between them on SQLite; on Postgres' default isolation a narrow race remains (there is no portable unique index
    # to back it, see schema.sql), which at worst leaves two pending rows for one email: deciding one decides them both.
    made = db.execute(
        "INSERT INTO invite_request (id, email, name, company, note, status, created_at)"
        " SELECT CAST(? AS VARCHAR(64)), CAST(? AS VARCHAR(320)), CAST(? AS VARCHAR(100)), CAST(? AS VARCHAR(200)),"
        " CAST(? AS VARCHAR(1000)), 'pending', CAST(? AS VARCHAR(32))"
        " WHERE NOT EXISTS (SELECT 1 FROM invite_request WHERE email = ? AND status = 'pending')"
        " AND (SELECT COUNT(*) FROM invite_request WHERE status = 'pending') < ?",
        (request_id, email, fields["name"], fields["company"] or None, fields["note"] or None, at, email, PENDING_CAP))
    if made.rowcount != 1:
        db.rollback()
        return False
    audit.record(db, "invite_request.create", at, detail={"id": request_id})
    db.commit()
    return True


# ---------- the admin's decision (the pages and the MCP tools both call these) ----------

def _decide_row(db, request_id):
    row = get(db, request_id)
    if row is None:
        raise RequestError("no such invite request")
    if row["status"] != "pending":
        raise RequestError("this request was already %s" % row["status"])
    return row


def _own_personal(db, account_id):
    return db.query_one("SELECT w.* FROM workspace_member m JOIN workspace w ON w.id = m.workspace_id"
                        " WHERE m.account_id = ? AND w.kind = 'personal' ORDER BY w.id", (account_id,))


def approve(db, request_id, by, workspace, role, moment, via="web"):
    """Approve a pending request and commit -> {"account", "created", "workspace", "added", "link"}: `link` is the raw
    one-time token and only when the account was made now (the caller shows it once; it is never stored or audited);
    `added` is whether a membership or a personal workspace was made now. Raises RequestError.

    An email with no account gets one, with no password. An email that has an account only gets the membership: no link
    of any kind is made for it, so its password is never touched (decision 0016: never a reset)."""
    row = _decide_row(db, request_id)
    if role not in ROLES:
        raise RequestError("role must be one of %s" % ", ".join(ROLES))
    if not workspaces.ready(db):
        raise RequestError("workspaces need a database update: a person runs python -m central init-db")
    choice = (workspace or workspaces.DEFAULT_SLUG).strip().lower()
    team = None
    if choice != PERSONAL:
        team = workspaces.get_by_slug(db, choice)
        if team is None or team["kind"] != "team" or team["disabled"]:
            raise RequestError("choose an enabled team workspace, or a personal account")
    at = sessions.iso(moment)
    account = accounts.find_by_email(db, row["email"])
    if account is not None and account["role"] in (accounts.AGENT, accounts.SUPERVISOR):
        raise RequestError("that email belongs to an agent or the supervisor account, which takes no invite")
    try:
        label = accounts.clean_name(row["name"])
    except accounts.AccountError:
        label = None
    created = account is None
    if created:
        try:
            account = invites.create_account(db, row["email"], now=at, join_default=False)
        except accounts.AccountError as exc:
            raise RequestError(str(exc))
        if label:
            accounts.set_name(db, account["id"], label)
        audit.record(db, "account.create", at, account_id=by["id"],
                     detail={"target_id": account["id"], "email": account["email"], "role": account["role"],
                             "via": "invite_request", "request_id": row["id"]})
    try:
        if team is None:
            target = _own_personal(db, account["id"])
            added = target is None
            if added:
                target = workspaces.create_personal(db, account, label, by["id"], at)
                audit.record(db, "workspace.create", at, account_id=by["id"],
                             detail={"workspace_id": target["id"], "slug": target["slug"], "kind": "personal",
                                     "owner_id": account["id"], "request_id": row["id"]})
        else:
            target = team
            added = workspaces.ensure_member(db, team["id"], account, at, role)
            if added:
                audit.record(db, "workspace.member.add", at, account_id=by["id"],
                             detail={"workspace_id": team["id"], "target_id": account["id"], "email": account["email"],
                                     "role": role, "request_id": row["id"]})
    except workspaces.WorkspaceError as exc:
        db.rollback()
        raise RequestError(str(exc))
    raw = None
    if created:
        raw = invites.issue(db, account["id"], "invite", by["id"], moment)
        audit.record(db, "invite.create", at, account_id=by["id"], detail={"target_id": account["id"], "email": account["email"]})
    done = db.execute("UPDATE invite_request SET status = 'approved', decided_by = ?, decided_at = ?, account_id = ?,"
                      " workspace_id = ? WHERE id = ? AND status = 'pending'", (by["id"], at, account["id"], target["id"], row["id"]))
    if done.rowcount != 1:
        db.rollback()
        raise RequestError("this request was just decided by someone else")
    audit.record(db, "invite_request.approve", at, account_id=by["id"],
                 detail={"id": row["id"], "target_id": account["id"], "workspace_id": target["id"],
                         "role": "owner" if team is None else role, "new_account": created, "via": via})
    db.commit()
    return {"account": accounts.get(db, account["id"]), "created": created, "workspace": target, "added": added, "link": raw}


def clean_decision_note(note):
    text = clean_text(note, multiline=True)
    if len(text) > MAX_DECISION_NOTE:
        raise RequestError("the note is longer than %d characters" % MAX_DECISION_NOTE)
    return text


def decline(db, request_id, by, note, moment, via="web"):
    """Decline a pending request, with an optional note, and commit -> the row. Raises RequestError. The visitor is not
    told anything: no email is sent."""
    row = _decide_row(db, request_id)
    text = clean_decision_note(note)
    at = sessions.iso(moment)
    done = db.execute("UPDATE invite_request SET status = 'declined', decided_by = ?, decided_at = ?, decision_note = ?"
                      " WHERE id = ? AND status = 'pending'", (by["id"], at, text or None, row["id"]))
    if done.rowcount != 1:
        db.rollback()
        raise RequestError("this request was just decided by someone else")
    audit.record(db, "invite_request.decline", at, account_id=by["id"], detail={"id": row["id"], "via": via})
    db.commit()
    return get(db, row["id"])


# ---------- the public pages ----------

def _address_key():
    """The limiter's key for the caller: a keyed digest of the address, so no IP address is written to `rate_hit` (or kept in
    memory). It still counts per address across instances, since every instance has the same SECRET_KEY."""
    address = (request.remote_addr or "unknown").encode("utf-8")
    return hmac.new(current_app.config["SECRET_KEY"].encode("utf-8"), b"invite-request:" + address, hashlib.sha256).hexdigest()[:32]


def _limiter():
    return current_app.extensions.setdefault("invite_request_rate_limiter", ingest.RateLimiter(RATE_LIMIT, RATE_WINDOW))


def _form_page(status=200, form=None, errors=None, error=None, thanks=False):
    page = render_template("request_invite.html", invite_form=form or {}, invite_errors=errors or {}, invite_error=error,
                           invite_thanks=thanks)
    response = make_response(page, status)
    response.headers["Cache-Control"] = "no-store"
    if thanks:
        response.headers["X-Robots-Tag"] = "noindex"
    return response


@bp.get("/request-invite")
def page():
    return _form_page()


@bp.get("/request-invite/thanks")
def thanks():
    return _form_page(thanks=True)


@bp.post("/request-invite")
def submit():
    db, moment = get_db(), auth.now()
    allowed, wait = ratelimit.allow(db, RATE_SCOPE, _address_key(), RATE_LIMIT, moment, _limiter())
    if not allowed:
        response = _form_page(429, form=validate(request.form)[0], error="Too many requests from this address. Please wait a minute "
                                                           "and try again.")
        response.headers["Retry-After"] = str(wait)
        return response
    if clean_text(request.form.get("website")):                       # the honeypot: a bot filled it; look the same
        return redirect(url_for("invite_requests.thanks"), 303)
    fields, errors = validate(request.form)
    if errors:
        return _form_page(400, form=fields, errors=errors)
    if not ready(db):
        return _form_page(503, form=fields, error="Requests are not open yet. Please try again later.")
    store(db, fields, moment)
    return redirect(url_for("invite_requests.thanks"), 303)


# ---------- the admin pages ----------

def _admin_page(status=200, result=None, error=None):
    db = get_db()
    state = request.args.get("status", "")
    q = (request.args.get("q") or "").strip()[:accounts.MAX_EMAIL]
    waiting, done = listing(db, state if state in STATUSES else None, q)
    choices = [w for w in workspaces.list_all(db) if w["kind"] == "team" and not w["disabled"]]
    return render_template("admin_invite_requests.html", pending=waiting, decided=done, state=state, q=q,
                           ready=ready(db), choices=choices, roles=ROLES, default_slug=workspaces.DEFAULT_SLUG,
                           result=result, error=error, total=pending_count(db),
                           lifetime_hours=int(invites.LIFETIME.total_seconds() // 3600)), status


@bp.get("/admin/invite-requests")
def admin_page():
    admin._require_admin()
    return _admin_page()


@bp.post("/admin/invite-requests/<request_id>/approve")
def approve_post(request_id):
    admin._require_admin()
    db = get_db()
    workspace, role = request.form.get("workspace", workspaces.DEFAULT_SLUG), request.form.get("role", "member")
    try:
        done = approve(db, request_id, g.account, workspace, role, auth.now())
    except RequestError as exc:
        return _admin_page(status=404 if get(db, request_id) is None else 400, error=str(exc))
    link = invites.link(done["link"]) if done["link"] else None
    mailed = mailer.send_invite(done["account"]["email"], done["link"]) if link else mailer.OFF
    return _admin_page(result={"email": done["account"]["email"], "created": done["created"], "added": done["added"],
                               "workspace": done["workspace"], "link": link, "mailed": mailed})


@bp.post("/admin/invite-requests/<request_id>/decline")
def decline_post(request_id):
    admin._require_admin()
    db = get_db()
    if not ui.confirmed() and get(db, request_id) is not None:
        return ui.confirm_page("Decline this invite request?",
                               "The request is kept as declined and the person is not told: no email is sent. They may ask again.",
                               "Decline", url_for("invite_requests.admin_page"))
    try:
        decline(db, request_id, g.account, request.form.get("note"), auth.now())
    except RequestError as exc:
        return _admin_page(status=404 if get(db, request_id) is None else 400, error=str(exc))
    return redirect(url_for("invite_requests.admin_page"))
