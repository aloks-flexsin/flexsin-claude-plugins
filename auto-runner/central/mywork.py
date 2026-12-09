"""My work (`/my`): one page across every project the signed-in person can see (all projects for an admin).

- **Waiting for you:** plans in `plan_review` this person may decide (theirs, or a project where they are a manager,
  owner or admin), each with Approve on the card when the plan is short (INLINE_ITEMS items or fewer), and waiting
  blockers in projects where they answer them.
- **Tasks due:** their unfinished tasks due today or overdue (taskplan.py), at the top.
- **In progress:** their own unfinished tasks first, then every other task a runner is on, each once, with build
  progress and a warning when its runner went quiet.
- **Your runners:** the runners this person may pause, resume or stop (their own; every runner for an admin).
- **Recently done:** the last finished tasks, with their pull requests.
`?project=<slug>` narrows the page to one project. Built from the same rows as the project pages; nothing is stored.
"""
from flask import Blueprint, g, render_template, request

from . import auth, blockers, projects, runners, runs, tasks
from .db import get_db

bp = Blueprint("mywork", __name__)

RECENT = 8
INLINE_ITEMS = 2           # a plan this short is approved from its card; longer ones are read first


def collect(db, account, moment, only=None):
    """-> {approve, blockers, waiting, progress, done, projects}. `waiting` merges plans and blockers, oldest first;
    `progress` is mine first, then the team's live work; `only` is a project slug or None."""
    from . import taskplan
    offset = taskplan.viewer_offset(db, account)
    out = {"approve": [], "blockers": [], "mine": [], "team": [], "done": [], "projects": [], "runners": [], "due": []}
    for p in projects.visible_to(db, account):
        out["projects"].append(p)
        if only and p["slug"] != only:
            continue
        role = projects.effective_role(db, p, account)
        out["runners"] += runners.views(db, p, account, moment, only_controllable=True)
        task_runs = None
        for t in tasks.for_project(db, p["id"]):
            t = taskplan.shaped(t, moment, offset)
            t = dict(t, project=p, describe=tasks.DESCRIBE.get(t["status"], t["status"]), live=tasks.claim_live(t, moment),
                     items_count=len(runs.item_ids(t["items"])))
            t["quiet"] = bool(t["claim_id"]) and not t["live"] and t["status"] in tasks.RUNNER_SIDE
            if t["status"] == "building" or t["live"]:
                if task_runs is None:
                    task_runs = runs.summarise(runs.project_events(db, p["id"]), moment)
                t["progress"] = runs.task_progress([r for r in task_runs if r["task"] == t["number"]], t["items"])
            else:
                t["progress"] = None
            if t["status"] == "plan_review" and (t["assignee_id"] == account["id"] or projects.allows(role, tasks.APPROVER_ROLE)):
                out["approve"].append(t)
            elif t["assignee_id"] == account["id"] and t["status"] not in tasks.FINISHED:
                out["mine"].append(t)
            elif t["live"] and t["status"] in tasks.RUNNER_SIDE:
                out["team"].append(t)
            if t["assignee_id"] == account["id"] and t["due"] in ("overdue", "today"):
                out["due"].append(t)
            if t["status"] in ("done", "done_elsewhere"):
                out["done"].append(t)
        if projects.allows(role, "manager"):
            for b in db.query(blockers._ROW + " AND b.status IN (%s) ORDER BY b.created_at"
                              % ", ".join("?" * len(blockers.ANSWERABLE)), (p["id"],) + blockers.ANSWERABLE):
                out["blockers"].append(dict(b, project=p))
    out["waiting"] = sorted([{"kind": "plan", "task": t, "at": t["updated_at"]} for t in out["approve"]]
                            + [{"kind": "blocker", "blocker": b, "at": b["created_at"]} for b in out["blockers"]],
                            key=lambda w: w["at"] or "")
    order = {"building": 0, "planning": 1, "changes_requested": 2, "approved": 3, "queued": 3, "open": 4}
    out["mine"] = sorted(out["mine"], key=lambda t: (order.get(t["status"], 9), -t["number"]))
    out["due"].sort(key=lambda t: (t["due_on"], t["priority"] is None, t["priority"] or 0, t["number"]))
    out["progress"] = out["mine"] + out["team"]
    out["done"] = sorted(out["done"], key=lambda t: t["updated_at"], reverse=True)[:RECENT]
    return out


@bp.get("/my")
@auth.login_required
def my_page():
    only = (request.args.get("project") or "").strip() or None
    from . import knowledge_handover
    for p in projects.visible_to(get_db(), g.account):     # opening My work is a contact with each project (task #31)
        runners.notify_silent(get_db(), p, auth.now())
        knowledge_handover.remind_due(get_db(), p, auth.now())   # and for what falls due (decision record 0013)
    data = collect(get_db(), g.account, auth.now(), only)
    if only and not any(p["slug"] == only for p in data["projects"]):
        only = None                                     # an unknown or hidden project shows like "All"
        data = collect(get_db(), g.account, auth.now())
    items = _todo_items()
    from . import mcp_sessions
    live = mcp_sessions.live(get_db(), auth.now(), g.account["id"])
    return render_template("my_work.html", account=g.account, only=only, inline_items=INLINE_ITEMS, live_sessions=live,
                           todo_items=items, todo_today=_todo_today() if items is not None else None, task_today=_task_today(), **data)


def _task_today():
    """Today's planned hours of the person's own project tasks (taskplan.loads), or None."""
    from . import taskplan
    db = get_db()
    mine = taskplan.loads(db, g.account, auth.now(), taskplan.viewer_offset(db, g.account)).get(g.account["id"])
    return mine["today"] if mine else None


def _todo_today():
    """Today's planned to-do hours (T-43), or None before init-db."""
    from . import db as _db, todos
    try:
        db, moment = get_db(), auth.now()
        return todos.load(todos.all_of(db, g.account, moment), moment, todos.last_offset(db, g.account))["today"]
    except Exception as exc:                            # noqa: BLE001 - only a missing table is forgiven
        if not _db.schema_missing(exc):
            raise
        get_db().rollback()
        return None


def _todo_items():
    """The person's to-dos due today or overdue (central task T-41); none before init-db made the table."""
    from . import db as _db, todos
    try:
        todos.run_schedules(get_db(), g.account, auth.now())
        return todos.due_items(get_db(), g.account, auth.now())
    except Exception as exc:                            # noqa: BLE001 - only a missing table is forgiven
        if not _db.schema_missing(exc):
            raise
        get_db().rollback()
        return []
