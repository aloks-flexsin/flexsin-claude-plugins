"""Planning fields of central tasks (central task T-55), as My to-dos have them: due date, labels, estimated hours and
the priority, with the filters, the quick-add line and each person's daily load built on them.

The rules for each value are `todos`' own, so a label or an estimate means the same in both places. A task's due date is
a plain date; "today" is the viewer's (`viewer_offset`). Nothing here changes which task a runner takes next.

Columns `project_task.due_on`, `labels` (JSON list) and `est_minutes` came after the table: until `init-db` adds them the
pages read them as empty.
"""
import json

from flask import has_request_context, request

from . import projects, tasks, todoparse, todos
from .db import schema_missing

SORTS = ("priority", "due", "updated")
QUICK_TOKENS = ("priority", "label", "date", "estimate")
MAX_QUICK = 400
# In work: an undated task here counts on today in the load, like a to-do In progress.
WORKING = ("planning", "changes_requested", "plan_review", "approved", "queued", "building")


def clean(values):
    """{priority, due_on, labels, est} (only the keys given) -> {column: value}, `labels` still a list. Raise TaskError."""
    out = {}
    try:
        if "priority" in values:
            out["priority"] = tasks.parse_priority(values["priority"])
        if "due_on" in values:
            due = values["due_on"]
            if due is not None and not isinstance(due, str):
                raise tasks.TaskError("the due date is yyyy-mm-dd")
            out["due_on"] = todos.clean_due(due, None)[0]
        if "labels" in values:
            labels = values["labels"]
            if labels is not None and not isinstance(labels, (str, list)):
                raise tasks.TaskError("labels is a list of labels")
            out["labels"] = todos.clean_labels(labels)
        if "est" in values:
            out["est_minutes"] = todos.parse_hours(values["est"])
    except todos.TodoError as exc:
        raise tasks.TaskError(str(exc).replace("a to-do has", "a task has"))
    return out


def stored(column, value):
    """The value as the database keeps it."""
    return (json.dumps(value) if value else None) if column == "labels" else value


def of(row):
    """A task row's planning fields -> {priority, due_on, labels (list), est_minutes}."""
    try:
        labels = json.loads(row.get("labels") or "[]")
    except (TypeError, ValueError):
        labels = []
    return {"priority": row["priority"], "due_on": row.get("due_on"), "est_minutes": row.get("est_minutes"),
            "labels": [x for x in labels if isinstance(x, str)] if isinstance(labels, list) else []}


def viewer_offset(db, account):
    """Minutes east of UTC for the person looking: the browser's (app.js's `tz_offset` cookie), else their last to-do's."""
    offset = todos.clean_offset(request.cookies.get("tz_offset"), None) if has_request_context() else None
    if offset is not None:
        return offset
    try:
        return todos.last_offset(db, account)
    except Exception as exc:                            # noqa: BLE001 - only a missing to-do table is forgiven
        if not schema_missing(exc):
            raise
        db.rollback()
        return 0


def shaped(row, moment, offset):
    """The row with its planning fields ready to show: labels, due (overdue, today, week), due_text, est_text, est_input."""
    plan = of(row)
    day = {"due_on": plan["due_on"], "due_time": None, "tz_offset": offset,
           "status": "done" if row["status"] in tasks.FINISHED else "todo"}
    est = plan["est_minutes"]
    return dict(row, **plan, due=todos.due_state(day, moment), due_text=todos.due_text(day, moment),
                est_text=todos.hours_text(est), est_input=("%g" % round(est / 60, 2)) if est else "")


def choices(rows):
    """The filter menus' values, from shaped rows."""
    return {"labels": sorted({x for r in rows for x in r["labels"]}),
            "priorities": sorted({r["priority"] for r in rows if r["priority"] is not None})}


GROUPS = ("assignee", "priority", "label")
MAX_WHO = 10
NOBODY = "none"                                             # `who=none`: the pool (no assignee)


def filters(args):
    """The filters of a request's query -> {q, priority, label, due, sort, who, group}, unknown values empty. `who` is
    a list of assignee emails (`?who=` repeated; `none` for the pool); `group` splits the board into lanes."""
    def arg(name, size):
        return (args.get(name) or "").strip()[:size]
    due, sort, group = arg("due", 10), arg("sort", 10), arg("group", 10)
    getlist = getattr(args, "getlist", lambda name: [args[name]] if args.get(name) else [])
    who = []
    for w in getlist("who"):
        w = (w or "").strip().lower()[:254]
        if w and w not in who and len(who) < MAX_WHO:
            who.append(w)
    return {"q": arg("q", tasks.MAX_TITLE), "priority": arg("priority", 10), "label": arg("label", 31).lower().lstrip("#"),
            "due": due if due in ("today", "week", "overdue") else "", "sort": sort if sort in SORTS else "",
            "who": who, "group": group if group in GROUPS else ""}


DUE_IN = {"overdue": ("overdue",), "today": ("overdue", "today"), "week": ("overdue", "today", "week")}


def filtered(rows, f):
    """Shaped rows that match the filters (`q` in the title or the description)."""
    q = f["q"].lower()
    return [r for r in rows
            if (not q or q in r["title"].lower() or q in (r["description"] or "").lower())
            and (not f["priority"] or str(r["priority"]) == f["priority"])
            and (not f["label"] or f["label"] in r["labels"])
            and (not f["due"] or r["due"] in DUE_IN[f["due"]])
            and (not f.get("who") or (r["assignee_email"] or NOBODY).lower() in f["who"])]


def lanes(columns, group, name_of):
    """The board split into lanes by `group` (assignee, priority or label): [{key, label, total, cells: [{key, rows}]}],
    one cell per column, in a fixed order: people by name with the pool last, P1 first with no priority last, labels A to
    Z with no label last. A task with several labels shows in each of its labels' lanes. `name_of(email)` names a person."""
    def keys(r):
        if group == "assignee":
            return [(r["assignee_email"] or "").lower()]
        if group == "priority":
            return [str(r["priority"]) if r["priority"] is not None else ""]
        return list(r["labels"]) or [""]
    found = {k: {} for k in ("1", "2", "3", "4", "")} if group == "priority" else {}   # every lane a card can be dragged to
    for c in columns:
        for r in c["rows"]:
            for k in keys(r):
                found.setdefault(k, {})
                found[k].setdefault(c["key"], []).append(r)
    def label(k):
        if group == "assignee":
            return name_of(k) if k else "Unassigned"
        if group == "priority":
            return "P" + k if k else "No priority"
        return "#" + k if k else "No label"
    def order(k):
        if group == "assignee":
            return (k == "", label(k).lower())
        if group == "priority":
            return (k == "", int(k) if k else 0)
        return (k == "", k)
    out = []
    for k in sorted(found, key=order):
        cells = [{"key": c["key"], "rows": found[k].get(c["key"], [])} for c in columns]
        out.append({"key": k or NOBODY, "label": label(k), "total": len({r["number"] for cell in cells for r in cell["rows"]}),
                    "cells": cells})
    return out


def ordered(rows, sort):
    """Shaped rows by `sort`; any other value leaves them as they are."""
    if sort == "priority":
        return sorted(rows, key=lambda r: (r["priority"] is None, r["priority"] or 0, r["due_on"] or "9999", r["number"]))
    if sort == "due":
        return sorted(rows, key=lambda r: (r["due_on"] or "9999", r["priority"] is None, r["priority"] or 0, r["number"]))
    if sort == "updated":
        return sorted(rows, key=lambda r: r["updated_at"], reverse=True)
    return list(rows)


def quick(text, moment, offset):
    """A quick-add line -> (title, {priority, due_on, labels, est}). A time, `@name` and `every ...` stay in the title."""
    got = todoparse.parse((text or "")[:MAX_QUICK], todos.local_now(offset, moment).date(), only=QUICK_TOKENS)
    return got["title"], {k: got[k] for k in ("priority", "due_on", "labels", "est")}


def _load_rows(rows):
    return [dict(of(r), status="doing" if r["status"] in WORKING else "todo") for r in rows]


def loads(db, account, moment, offset):
    """Each assignee's planned hours over every project `account` may see -> {account id: todos.load(...)}; people with
    no estimated open task are left out. Private to-dos never count."""
    by_person = {}
    for p in projects.visible_to(db, account):
        for r in db.query("SELECT * FROM project_task WHERE project_id = ? AND assignee_id IS NOT NULL", (p["id"],)):
            if r["status"] not in tasks.FINISHED and r.get("est_minutes"):
                by_person.setdefault(r["assignee_id"], []).append(r)
    return {who: todos.load(_load_rows(rows), moment, offset) for who, rows in by_person.items()}


def workload(db, project, account, moment, offset):
    """The members of `project` with planned hours, busiest today first -> [{email, load, over (a day above the limit)}]."""
    found = loads(db, account, moment, offset)
    out = [{"email": m["email"], "load": found[m["account_id"]], "over": any(d["over"] for d in found[m["account_id"]]["days"])}
           for m in projects.members(db, project["id"]) if m["account_id"] in found]
    return sorted(out, key=lambda w: (-w["load"]["today"]["minutes"], -w["load"]["total"], w["email"]))
