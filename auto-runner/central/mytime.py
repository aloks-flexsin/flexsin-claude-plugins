"""My timesheet (central task T-56): every person's own record of the work they finished, kept with no one typing it in.

A row of `time_entry` is written when a person's to-do is done, and when a project task is done (reported done, merged or
done elsewhere) for its assignee; a pool task marked done elsewhere counts for the person who marked it. The row holds
its own copy of the title and the project's name, so it outlives a deleted to-do or project. Reopening (or dropping) a
done to-do takes its row away. Work that was finished with no row yet (before this existed, or before init-db) is added
when the person opens the sheet (`catch_up`).

Minutes: the estimate, else (a task) Claude's recorded time, else none; the person may correct them (`set_hours`).
Private, as to-dos are: every query is scoped by the signed-in account. Days are the viewer's local days.

Until `python -m central init-db` adds the table the hooks are skipped (`persontime._guarded`) and the page says so.

- `GET /timesheet?from=YYYY-MM-DD&to=YYYY-MM-DD` (default this month so far), `GET /timesheet.csv` (same range);
  `POST /timesheet/<id>/hours` (form `hours`).
"""
import csv
import datetime
import io
import secrets

from flask import Blueprint, abort, g, make_response, redirect, render_template, request, url_for

from . import auth, projects, sessions, summary, taskplan, tasks, timesheet, todos, ui
from .db import get_db
from .persontime import _guarded

bp = Blueprint("mytime", __name__)

BASIS = {"estimate": "estimate", "claude": "Claude's time", "set": "set by you"}


# ---------- recording ----------

def todo_done(db, row):
    """The to-do `row` is done: record it for its owner. Does not commit; skipped before init-db."""
    _guarded(db, _add_todo, row)


def todo_undone(db, row):
    """The to-do is open again, or dropped: it no longer counts. Does not commit; skipped before init-db."""
    _guarded(db, lambda d: d.execute("DELETE FROM time_entry WHERE account_id = ? AND kind = 'todo' AND source_id = ?",
                                     (row["account_id"], row["id"])))


def task_done(db, project, task_id, by, moment):
    """The task is done: record it for its assignee, else for account id `by` (None: no one). Does not commit."""
    row = db.query_one("SELECT * FROM project_task WHERE id = ?", (task_id,))
    account_id = row["assignee_id"] or by
    if account_id:
        _guarded(db, _add_task, project, row, account_id, sessions.iso(moment))


def _add_todo(db, row):
    _add(db, row["account_id"], "todo", row, row["project_id"], row["project_name"], row["done_at"] or row["updated_at"],
         row.get("est_minutes"), "estimate")


def _add_task(db, project, row, account_id, at):
    minutes, basis = taskplan.of(row)["est_minutes"], "estimate"
    if not minutes:
        spent = tasks.facts_of(row).get("duration_s")
        if timesheet._number(spent) and spent > 0:
            minutes, basis = max(1, round(spent / 60)), "claude"
    _add(db, account_id, "task", row, project["id"], project["name"], at, minutes, basis)


def _add(db, account_id, kind, row, project_id, project_name, at, minutes, basis):
    db.execute("INSERT INTO time_entry (id, account_id, kind, source_id, number, title, project_id, project_name, done_at,"
               " minutes, basis) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (account_id, kind, source_id) DO NOTHING",
               (secrets.token_hex(16), account_id, kind, row["id"], row["number"], row["title"], project_id, project_name,
                at, minutes or None, basis if minutes else None))


def catch_up(db, account):
    """Add the account's finished work that has no row yet, dated when it was finished. Commits when it added any."""
    me = account["id"]
    missing = (" AND NOT EXISTS (SELECT 1 FROM time_entry e WHERE e.account_id = ? AND e.kind = '%s'"
               " AND e.source_id = t.id)")
    done = db.query("SELECT t.* FROM todo t WHERE t.account_id = ? AND t.status = 'done'" + missing % "todo", (me, me))
    for row in done:
        _add_todo(db, row)
    found = db.query("SELECT t.* FROM project_task t WHERE t.status IN ('done', 'done_elsewhere') AND (t.assignee_id = ?"
                     " OR (t.assignee_id IS NULL AND t.status = 'done_elsewhere' AND t.decided_by = ?))"
                     + missing % "task", (me, me, me))
    audits = {}
    for row in found:
        pid = row["project_id"]
        if pid not in audits:
            audits[pid] = (db.query_one("SELECT * FROM project WHERE id = ?", (pid,)), summary.audit_for(db, pid)[0])
        project, by_task = audits[pid]
        at = row["decided_at"] if row["status"] == "done_elsewhere" else timesheet.delivered_at(
            by_task.get(row["number"], []), row)
        _add_task(db, project, row, me, at or row["updated_at"])
    if done or found:
        db.commit()


# ---------- reading ----------

def available(db):
    """True when the database has the `time_entry` table."""
    return _guarded(db, lambda d: d.columns("time_entry") and True) is True


def sheet(db, account, first, last, offset):
    """The account's finished work from `first` to `last` (its local days) -> {"days": [{date, label, rows, minutes}]
    newest first, "total": minutes, "count", "without": rows with no hours, "projects": [(name, minutes)]}."""
    slugs = {p["id"]: p["slug"] for p in projects.visible_to(db, account)}
    days, per = {}, {}
    total = count = without = 0
    # text times compare as dates; a day's slack on each side covers any offset
    pad = datetime.timedelta(days=1)
    for r in db.query("SELECT * FROM time_entry WHERE account_id = ? AND done_at >= ? AND done_at < ? ORDER BY done_at DESC, id",
                      (account["id"], (first - pad).isoformat(), (last + 2 * pad).isoformat())):
        day = todos.local_now(offset, sessions.parse_iso(r["done_at"])).date()
        if not first <= day <= last:
            continue
        minutes = r["minutes"] or 0
        d = days.setdefault(day, {"date": day.isoformat(), "label": day.strftime("%a ") + "%d " % day.day
                                  + day.strftime("%b %Y"), "rows": [], "minutes": 0})
        d["rows"].append(dict(r, slug=slugs.get(r["project_id"]), date=d["date"], basis_text=BASIS.get(r["basis"], ""),
                              hours_input="%g" % round(minutes / 60, 2) if minutes else ""))
        d["minutes"] += minutes
        name = r["project_name"] or "No project"
        per[name] = per.get(name, 0) + minutes
        total, count, without = total + minutes, count + 1, without + (not minutes)
    return {"days": [days[k] for k in sorted(days, reverse=True)], "total": total, "count": count, "without": without,
            "projects": sorted(per.items(), key=lambda x: (-x[1], x[0])), "from": first.isoformat(), "to": last.isoformat()}


def entry(db, account, entry_id):
    return db.query_one("SELECT * FROM time_entry WHERE id = ? AND account_id = ?", (entry_id, account["id"]))


def set_hours(db, account, entry_id, value):
    """Correct an entry's hours ("1.5", "1h30m"; empty or 0 for none) and commit. Raise TodoError; 404 for no such entry."""
    row = entry(db, account, entry_id)
    if row is None:
        raise todos.TodoError("no such timesheet entry", 404)
    try:
        minutes = todos.parse_hours(value)
    except todos.TodoError:
        raise todos.TodoError("the hours are like 1.5, 2h or 1h30m, up to 999")
    if minutes != row["minutes"]:
        db.execute("UPDATE time_entry SET minutes = ?, basis = ? WHERE id = ?",
                   (minutes, "set" if minutes else None, row["id"]))
        db.commit()


# ---------- pages ----------

def _range(db):
    offset = taskplan.viewer_offset(db, g.account)
    try:
        first, last = timesheet.parse_range(request.args.get("from"), request.args.get("to"),
                                            todos.local_now(offset, auth.now()))
    except ValueError:
        abort(400, description="Give dates as YYYY-MM-DD, the end on or after the start, at most %d days."
              % timesheet.MAX_DAYS)
    return first, last, offset


@bp.get("/timesheet")
@auth.login_required
def page():
    db = get_db()
    first, last, offset = _range(db)
    if not available(db):
        return render_template("my_timesheet.html", s=None)
    catch_up(db, g.account)
    return render_template("my_timesheet.html", s=sheet(db, g.account, first, last, offset),
                           hours_text=todos.hours_text, error=request.args.get("error"))


@bp.post("/timesheet/<entry_id>/hours")
@auth.login_required
def hours_post(entry_id):
    back = ui.safe_next(request.form.get("next")) or url_for("mytime.page")
    try:
        set_hours(get_db(), g.account, entry_id, request.form.get("hours"))
    except todos.TodoError as exc:
        return todos._fail(exc, back)
    return redirect(back)


def csv_text(s):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["Date", "Kind", "Number", "Title", "Project", "Hours", "Hours from"])
    for d in reversed(s["days"]):
        for r in reversed(d["rows"]):
            w.writerow([timesheet._cell(v) for v in (
                r["date"], "To-do" if r["kind"] == "todo" else "Task", r["number"], r["title"], r["project_name"],
                timesheet.hours(r["minutes"] * 60 if r["minutes"] else None), r["basis_text"])])
    w.writerow(["", "", "", "Total", "", timesheet.hours(s["total"] * 60), ""])
    return out.getvalue()


@bp.get("/timesheet.csv")
@auth.login_required
def page_csv():
    db = get_db()
    first, last, offset = _range(db)
    catch_up(db, g.account)
    response = make_response(csv_text(sheet(db, g.account, first, last, offset)))
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = 'attachment; filename="my-timesheet-%s-%s.csv"' % (first, last)
    response.headers["Cache-Control"] = "no-store"
    return response


def as_json(s):
    """The sheet for the MCP tool."""
    def hours(minutes):
        return round(minutes / 60, 2) if minutes else None
    return {"from": s["from"], "to": s["to"], "total_hours": round(s["total"] / 60, 2), "finished": s["count"],
            "without_hours": s["without"],
            "projects": [{"project": n, "hours": round(m / 60, 2)} for n, m in s["projects"]],
            "days": [{"date": d["date"], "hours": round(d["minutes"] / 60, 2), "entries": [
                {"id": r["id"], "kind": r["kind"], "number": r["number"], "title": r["title"],
                 "project": r["project_name"], "hours": hours(r["minutes"]), "hours_from": r["basis"]}
                for r in d["rows"]]} for d in s["days"]]}
