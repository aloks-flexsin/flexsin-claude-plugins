"""Blocker pages: what the runner is waiting for, and the form where a person answers it.

- `/projects/<slug>/blockers` (any member) lists the project's blockers, waiting ones first.
- `/projects/<slug>/blockers/<blocker_id>` (any member) shows the question, the options with their trade-offs, the
  recommendation, the decisions so far and their delivery state. The content is what the runner sent in the
  `raised` event (already redacted at ingest); a blocker raised by an older runner shows only its id.
- `POST .../answer` (owners, managers and admins) records the answer with `deliveries.record_decision`, which queues
  its delivery to the runner and writes the audit row. Only a blocker that is still waiting (OPEN or ESCALATED) can
  be answered, like `autoblock.py answer`; an option must be one of the blocker's own labels.
"""
import json

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import auth, deliveries, persontime, projects, sessions
from .access import project_access
from .db import get_db

bp = Blueprint("blockers", __name__)

ANSWERABLE = ("OPEN", "ESCALATED")
MAX_TEXT = 5000
_DESCRIBE = {"OPEN": "waiting for an answer", "ESCALATED": "escalated, waiting for an answer",
             "PENDING_DELIVERY": "answered, waiting for the runner to pick it up", "RESUMED": "the runner resumed the item"}


def _content(row):
    """-> the blocker content the runner sent (a dict, empty when it sent none)."""
    try:
        body = json.loads(row["body"])
    except (TypeError, ValueError):
        return {}
    content = body.get("detail", {}).get("blocker") if isinstance(body, dict) else None
    return content if isinstance(content, dict) else {}


def _options(content):
    out = []
    for o in content.get("options") or []:
        if isinstance(o, dict) and isinstance(o.get("label"), str) and o["label"].strip():
            out.append({"label": o["label"], "tradeoffs": o.get("tradeoffs") if isinstance(o.get("tradeoffs"), str) else ""})
    return out


def _texts(value):
    return [v for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


_ROW = ("SELECT b.*, t.item AS task FROM blocker b LEFT JOIN task t ON t.id = b.task_id"
        " WHERE b.project_id = ?")


def _row(db, blocker_id):
    row = db.query_one(_ROW + " AND b.blocker_id = ?", (g.project["id"], blocker_id))
    if row is None:
        abort(404)
    return row


def _decisions(db, row):
    rows = db.query("SELECT c.version, c.option_label, c.text, c.created_at, a.email, d.delivery_id, d.status AS delivery"
                    " FROM decision c LEFT JOIN account a ON a.id = c.account_id"
                    " LEFT JOIN delivery d ON d.decision_id = c.id WHERE c.blocker_ref = ? ORDER BY c.version",
                    (row["id"],))
    return [dict(r) for r in rows]


def _raised_in(db, row):
    """The run that raised the blocker (who, which task and branch), from the `raised` event's run id, or None."""
    try:
        run_id = json.loads(row["body"]).get("run")
    except (TypeError, ValueError, AttributeError):
        return None
    if not isinstance(run_id, str):
        return None
    from . import runs
    return next((r for r in runs.summarise(runs.project_events(db, g.project["id"]), auth.now()) if r["run"] == run_id), None)


def describe(status):
    return _DESCRIBE.get(status, status.replace("_", " ").lower())


@bp.get("/projects/<slug>/blockers")
@project_access("viewer")
def blockers_page(slug):
    rows = get_db().query(_ROW + " ORDER BY b.created_at DESC, b.blocker_id", (g.project["id"],))
    items = [dict(r, describe=describe(r["status"]), waiting=r["status"] in ANSWERABLE) for r in rows]
    items.sort(key=lambda r: not r["waiting"])            # stable: waiting first, newest first within each group
    return render_template("blockers.html", project=g.project, blockers=items, now=sessions.iso(auth.now()))


def _detail_page(blocker_id, error=None, status=200, form=None):
    db = get_db()
    row = _row(db, blocker_id)
    content = _content(row)
    options = _options(content)
    rec = (content.get("recommendation") or "").strip() if isinstance(content.get("recommendation"), str) else ""
    for o in options:
        o["recommended"] = bool(rec) and (o["label"] == rec or rec.lower().startswith(o["label"].lower()))
    page = render_template(
        "blocker.html", project=g.project, blocker=row, content=content, options=options, run=_raised_in(db, row),
        recommended=next((o["label"] for o in options if o["recommended"]), None),
        assumptions=_texts(content.get("assumptions")), evidence=_texts(content.get("evidence")),
        decisions=_decisions(db, row), describe=describe(row["status"]),
        can_answer=projects.allows(g.project_role, deliveries.DECIDER_ROLE) and row["status"] in ANSWERABLE,
        error=error, form=form or {})
    return page, status


@bp.get("/projects/<slug>/blockers/<blocker_id>")
@project_access("viewer")
def blocker_page(slug, blocker_id):
    db = get_db()
    row = _row(db, blocker_id)
    if row["status"] in ANSWERABLE and projects.allows(g.project_role, deliveries.DECIDER_ROLE):
        persontime.opened(db, g.project, g.account, "blocker", persontime.blocker_ref(blocker_id),
                          persontime.blocker_task(blocker_id, _task_number(row)), auth.now())
    return _detail_page(blocker_id)


def _task_number(row):
    """The central task number the raised event names (`detail.task`), or None."""
    try:
        body = json.loads(row["body"])
    except (TypeError, ValueError):
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("task") if isinstance(detail, dict) else None


@bp.post("/projects/<slug>/blockers/<blocker_id>/answer")
@project_access(deliveries.DECIDER_ROLE)
def blocker_answer(slug, blocker_id):
    db = get_db()
    row = _row(db, blocker_id)
    option = request.form.get("option", "").strip()
    text = request.form.get("text", "").strip()
    form = {"option": option, "text": text[:MAX_TEXT]}
    if row["status"] not in ANSWERABLE:
        return _detail_page(blocker_id, "This blocker is %s and cannot be answered again." % describe(row["status"]),
                            409, form)
    if option and option not in [o["label"] for o in _options(_content(row))]:
        return _detail_page(blocker_id, "Choose one of the listed options.", 400, form)
    if not option and not text:
        return _detail_page(blocker_id, "Choose an option or write an answer.", 400, form)
    if len(text) > MAX_TEXT:
        return _detail_page(blocker_id, "The answer is longer than %d characters." % MAX_TEXT, 400, form)
    try:
        deliveries.record_decision(db, g.project, blocker_id, g.account, option or None, text or None,
                                    now=auth.now())
    except deliveries.DecisionRefused:
        abort(404)
    except deliveries.DecisionError as exc:
        return _detail_page(blocker_id, str(exc), 400, form)
    persontime.decided(db, g.project, g.account, persontime.blocker_ref(blocker_id), "blocker.answer", auth.now())
    db.commit()
    return redirect(url_for("blockers.blocker_page", slug=slug, blocker_id=blocker_id))
