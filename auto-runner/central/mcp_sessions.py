"""Live sessions: what each Claude connected over MCP is doing (central task T-58, design 1, slice 1; MCP only).

On `initialize` the endpoint issues an `Mcp-Session-Id` header (MCP Streamable HTTP) and keeps an `mcp_session` row
for it: the person, the token, the client's name and version, when it started, its last call and last tool, the
number of calls, and the central task it works on (from `claim_next` and `take_task`, and from any work tool that names
a project and a task number). Every later request carrying the header updates the row (one UPDATE a request); `DELETE
/mcp` with it ends the session. A header that is not this token's session is ignored: the endpoint stays stateless
and never answers 404 for it, so a client that keeps an old id still works.

The state is never reported by Claude; it is read from central's own data when shown (zero tokens, nothing added to
prompts):

- `needs_you`: its task waits for a person (a plan in `plan_review`, or a blocker it raised still open);
- `finished`: its task is done with a pull request not recorded as merged;
- `working`: its task is claimed and being planned or built, and the session called within QUIET;
- `idle`: connected (a call within QUIET), with no task in hand;
- `stale`: quiet for QUIET or ended, unless it still needs you or finished; anything quiet for KEEP is stale.

Shown on My work (a "Live sessions" lane, the person's own sessions only), on Admin > Live sessions (site admins, every
member's) and through the MCP tool `my_sessions`. Sorted needs you, finished, working, idle; stale hidden.

Until `python -m central init-db` adds the table, everything here is skipped (`_guarded`): no header is issued, nothing
is written and the views say so.
"""
import datetime
import logging
import secrets

from flask import Blueprint, abort, g, render_template

from . import accounts, auth, blockers, projects, sessions, workspaces
from .db import get_db, schema_missing
from .mcp import ToolError, _compact, tool

bp = Blueprint("mcp_sessions", __name__)
log = logging.getLogger(__name__)

HEADER = "Mcp-Session-Id"
QUIET = datetime.timedelta(minutes=30)
KEEP = datetime.timedelta(hours=24)
STATES = ("needs_you", "finished", "working", "idle", "stale")
ORDER = {s: i for i, s in enumerate(STATES)}
WORDS = {"needs_you": "needs you", "finished": "finished, not reviewed", "working": "working", "idle": "connected, idle",
         "stale": "stale"}
TASK_TOOLS = ("claim_next", "take_task", "renew_claim", "post_plan", "raise_blocker", "finish_task", "release_claim",
              "record_merge")
MAX_CLIENT = 100
MAX_ID = 64
LIMIT = 200


def _guarded(db, fn, *args):
    """Run `fn(db, *args)` in a savepoint; before init-db (no `mcp_session` table) roll it back and return None."""
    db.execute("SAVEPOINT mcp_session")
    try:
        out = fn(db, *args)
    except Exception as exc:
        db.execute("ROLLBACK TO SAVEPOINT mcp_session")
        db.execute("RELEASE SAVEPOINT mcp_session")
        if not schema_missing(exc):
            raise
        log.warning("live sessions skipped: run python -m central init-db (%s)", exc)
        return None
    db.execute("RELEASE SAVEPOINT mcp_session")
    return out


def available(db):
    return _guarded(db, lambda d: d.columns("mcp_session") and True) is True


def _clean(value, limit):
    return "".join(ch for ch in str(value or "") if ch.isprintable()).strip()[:limit] or None


# ---------- tracking (called by mcp.py) ----------

def start(ctx, client_info):
    """`initialize`: make a session row -> its id (the endpoint sends it as the header), or None before init-db."""
    info = client_info if isinstance(client_info, dict) else {}
    sid, at = secrets.token_urlsafe(24), sessions.iso(ctx.moment)

    def insert(db):
        db.execute("INSERT INTO mcp_session (id, account_id, token_id, client_name, client_version, started_at, last_at,"
                   " calls) VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                   (sid, ctx.account["id"], ctx.token["id"], _clean(info.get("name"), MAX_CLIENT),
                    _clean(info.get("version"), MAX_CLIENT), at, at))
        return sid
    out = _guarded(ctx.db, insert)
    ctx.db.commit()
    return out


def known(ctx, header):
    """The request's session id when it is one of this token's sessions, else None."""
    sid = (header or "").strip()
    if not sid or len(sid) > MAX_ID:
        return None
    row = _guarded(ctx.db, lambda db: db.query_one("SELECT id FROM mcp_session WHERE id = ? AND token_id = ?",
                                                   (sid, ctx.token["id"])))
    return row["id"] if row else None


def note_call(ctx, name, args, result):
    """Remember the tool, and the task it works on, for the request's single update (seen)."""
    ctx.session_tool = name
    if name not in TASK_TOOLS or not isinstance(result, dict):
        return
    task = result.get("task") if name == "claim_next" else None
    number = task.get("number") if isinstance(task, dict) else (result.get("number") or args.get("number"))
    slug = result.get("project") or args.get("project")
    if isinstance(number, int) and isinstance(slug, str):
        project = projects.get_by_slug(ctx.db, slug)
        if project is not None:
            ctx.session_task = (project["id"], number)


def seen(ctx):
    """One update a request: last call, calls, last tool and task."""
    if not ctx.session_id:
        return
    task = getattr(ctx, "session_task", None)
    _guarded(ctx.db, lambda db: db.execute(
        "UPDATE mcp_session SET last_at = ?, calls = calls + 1, last_tool = COALESCE(?, last_tool),"
        " project_id = COALESCE(?, project_id), task_number = COALESCE(?, task_number) WHERE id = ?",
        (sessions.iso(ctx.moment), getattr(ctx, "session_tool", None), task and task[0], task and task[1],
         ctx.session_id)))
    ctx.db.commit()


def end(db, token, header, moment):
    """`DELETE /mcp`: end the token's session -> True when there was one."""
    sid = (header or "").strip()[:MAX_ID]
    cur = _guarded(db, lambda d: d.execute("UPDATE mcp_session SET ended_at = ? WHERE id = ? AND token_id = ? AND"
                                           " ended_at IS NULL", (sessions.iso(moment), sid, token["id"])))
    db.commit()
    return bool(cur and cur.rowcount == 1)


# ---------- the views ----------

def _state(db, row, moment):
    quiet = moment - sessions.parse_iso(row["last_at"])
    task = None
    if row["project_id"] and row["task_number"]:
        task = db.query_one("SELECT number, title, status, pr_url, merged_at FROM project_task WHERE project_id = ? AND"
                            " number = ?", (row["project_id"], row["task_number"]))
    if quiet > KEEP:
        return "stale", task
    if task is not None:
        if task["status"] == "plan_review":
            return "needs_you", task
        if db.query_one("SELECT 1 AS one FROM blocker WHERE project_id = ? AND blocker_id LIKE ? AND status IN (%s)"
                        % ", ".join("?" * len(blockers.ANSWERABLE)),
                        (row["project_id"], "T%d-%%" % task["number"]) + tuple(blockers.ANSWERABLE)):
            return "needs_you", task
        if task["status"] == "done" and task["pr_url"] and not task["merged_at"]:
            return "finished", task
    if row["ended_at"] or quiet > QUIET:
        return "stale", task
    if task is not None and task["status"] in ("planning", "changes_requested", "approved", "building"):
        return "working", task
    return "idle", task


def _rows(db, account_id, moment):
    since = sessions.iso(moment - KEEP)
    sql = ("SELECT s.*, a.email, a.name AS person_name, p.slug AS project_slug, t.name AS token_name FROM mcp_session s"
           " JOIN account a ON a.id = s.account_id LEFT JOIN project p ON p.id = s.project_id"
           " LEFT JOIN mcp_token t ON t.id = s.token_id WHERE s.last_at >= ?")
    params = (since,)
    if account_id is not None:
        sql, params = sql + " AND s.account_id = ?", params + (account_id,)
    return db.query(sql + " ORDER BY s.last_at DESC LIMIT %d" % LIMIT, params)


def live(db, moment, account_id=None, include_stale=False):
    """The sessions of one person (or everyone: account_id None), stale hidden, sorted needs you -> finished ->
    working -> idle, then the latest call first -> [view], or None before init-db."""
    def build(d):
        out = []
        me = accounts.get(d, account_id) if account_id is not None else None
        for row in _rows(d, account_id, moment):
            if me is not None and row["project_id"] and not workspaces.has_access(
                    d, d.query_one("SELECT * FROM project WHERE id = ?", (row["project_id"],)), me):
                row = dict(row, project_id=None, task_number=None, project_slug=None)   # left or disabled workspace
            state, task = _state(d, row, moment)
            if state == "stale" and not include_stale:
                continue
            out.append({"id": row["id"], "state": state, "words": WORDS[state], "email": row["email"],
                        "person": row["person_name"] or row["email"], "client": row["client_name"],
                        "client_version": row["client_version"], "token": row["token_name"],
                        "started_at": row["started_at"], "last_at": row["last_at"], "last_tool": row["last_tool"],
                        "calls": row["calls"], "ended": bool(row["ended_at"]), "project": row["project_slug"],
                        "task": task and {"number": task["number"], "title": task["title"], "status": task["status"],
                                          "pr_url": task["pr_url"]}})
        out.sort(key=lambda s: s["last_at"], reverse=True)
        out.sort(key=lambda s: ORDER[s["state"]])
        return out
    return _guarded(db, build)


@bp.get("/admin/sessions")
def admin_page():
    account = g.get("account")
    if account is None or account["role"] != projects.ADMIN or not accounts.is_enabled(account):
        abort(404)
    rows = live(get_db(), auth.now())
    return render_template("live_sessions.html", sessions=rows, ready=rows is not None)


@tool("my_sessions", "The person's Claude sessions connected to central right now and what each is doing: needs you (a "
      "plan or blocker waits for a person), finished (a pull request not yet merged), working on a task, or idle. Site "
      "admins may ask for everyone's.",
      {"everyone": {"type": "boolean", "description": "site admins: every member's sessions"},
       "include_stale": {"type": "boolean", "description": "also sessions quiet for 30 minutes or ended (last 24 hours)"}})
def t_my_sessions(ctx, args):
    everyone = args.get("everyone") is True
    if everyone and ctx.account["role"] != projects.ADMIN:
        raise ToolError("only site admins see everyone's sessions")
    rows = live(ctx.db, ctx.moment, None if everyone else ctx.account["id"], args.get("include_stale") is True)
    if rows is None:
        raise ToolError("live sessions are not ready yet: an administrator runs python -m central init-db")
    return {"sessions": [_compact(dict(r, this=r["id"] == ctx.session_id or None, id=None)) for r in rows]}
