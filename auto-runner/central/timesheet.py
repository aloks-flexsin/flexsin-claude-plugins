"""The timesheet: the hours and tokens of every task delivered in a date range, kept with no one typing anything in.

Each row is a task whose last report with result done (`task.report` in the audit; else its merge time) falls in the
range, dates in UTC. Its columns, all recorded:

- **Claude hours**: the task's `duration_s` fact, summed over its runs: the unattended runner's `claude -p` time, or for
  an MCP session the time from its claim to its plan post and to its finish (the plugin's `usage` hook).
- **Person hours**: the `person_time` rows of the task (persontime.py): reading and deciding its plan and its blockers.
- **Tokens**: input, output, cache read and cache write, summed over its runs (the CLI's own counts for the runner; the
  session transcript for an MCP session, best effort). "not recorded" when no run sent any.
- **Cost** (internal only, unless the project shows cost to clients): `cost_usd`, the CLI's own estimate.

Until `python -m central init-db` adds `person_time`, person hours read 0 and the page says they are not measured yet.
Person time on tasks that ended without delivery (closed or rejected) and on blockers tied to no task is listed
under "Other person time" by when the decision was made. Time on a task still open waits until the task is delivered.

Pages (managers and above; the client copy is made by them and sent by them):
- `GET /projects/<slug>/timesheet?from=YYYY-MM-DD&to=YYYY-MM-DD`: the internal sheet (default: this month so far).
- `GET /projects/<slug>/timesheet.csv` (`?copy=client` for the client's columns): the same rows as CSV.
- `GET /projects/<slug>/timesheet/client`: a page to print or save as PDF: client-safe titles, hours, and tokens or cost
  only when the project's owner turned them on (`client_shows_tokens`, `client_shows_cost`).
"""
import csv
import datetime
import io
import json

from flask import Blueprint, abort, g, make_response, render_template, request

from . import auth, persontime, sessions, summary, tasks
from .access import project_access
from .db import get_db

bp = Blueprint("timesheet", __name__)

ROLE = "manager"
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
MAX_DAYS = 366
UNDELIVERED = ("closed", "rejected", "done_elsewhere")


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def hours(seconds):
    """Seconds -> hours as text with two decimals ("1.25"); "" for None."""
    return "" if seconds is None else "%.2f" % (seconds / 3600.0)


def default_range(moment):
    today = moment.date()
    return today.replace(day=1), today


def parse_range(start, end, moment):
    """The ?from and ?to dates -> (from, to) as dates, to inclusive; ValueError for a bad or too long range."""
    first, last = default_range(moment)
    first = datetime.date.fromisoformat(start) if start else first
    last = datetime.date.fromisoformat(end) if end else last
    if last < first:
        raise ValueError("the end date is before the start date")
    if (last - first).days >= MAX_DAYS:
        raise ValueError("a timesheet covers at most %d days" % MAX_DAYS)
    return first, last


def delivered_at(rows, row):
    """The time of the task's last done report (from its audit rows), else its merge time, else None."""
    done = [r["at"] for r in rows if r["action"] == "task.report" and r["detail"].get("result") == "done"]
    return done[-1] if done else row.get("merged_at")


def _tokens(facts):
    counts = {k: int(facts[k]) for k in TOKEN_KEYS if _number(facts.get(k))}
    if not counts:
        return None
    counts["total"] = sum(counts.values())
    return counts


def _date(at):
    try:
        return sessions.parse_iso(at).date()
    except (TypeError, ValueError):
        return None


def sheet(db, project, first, last):
    """-> {"rows": [...], "totals": {...}, "other": [...], "other_seconds": int, "from", "to"}."""
    by_task, _ = summary.audit_for(db, project["id"])
    measured = persontime.available(db)          # False until init-db adds person_time: person time reads 0
    person = {}
    for r in [] if not measured else db.query("SELECT task_number, SUM(seconds) AS s FROM person_time WHERE project_id = ? AND seconds IS NOT NULL"
                      " AND task_number IS NOT NULL GROUP BY task_number", (project["id"],)):
        person[r["task_number"]] = int(r["s"] or 0)
    rows = []
    for t in db.query("SELECT * FROM project_task WHERE project_id = ? AND status = 'done' ORDER BY number",
                      (project["id"],)):
        at = delivered_at(by_task.get(t["number"], []), t)
        day = _date(at)
        if day is None or not first <= day <= last:
            continue
        facts = tasks.facts_of(t)
        claude = float(facts["duration_s"]) if _number(facts.get("duration_s")) else None
        mine = person.get(t["number"], 0)
        rows.append({"date": day.isoformat(), "number": t["number"], "title": t["title"],
                     "client_title": summary.clean_for_client(t["title"]) or "Task %d" % t["number"],
                     "claude_s": claude, "person_s": mine, "total_s": (claude or 0) + mine,
                     "tokens": _tokens(facts),
                     "cost_usd": float(facts["cost_usd"]) if _number(facts.get("cost_usd")) else None})
    rows.sort(key=lambda r: (r["date"], r["number"]))
    other = _other(db, project, first, last) if measured else []
    totals = {"claude_s": sum(r["claude_s"] or 0 for r in rows), "person_s": sum(r["person_s"] for r in rows),
              "tokens": sum((r["tokens"] or {}).get("total", 0) for r in rows),
              "tokens_recorded": sum(1 for r in rows if r["tokens"]),
              "cost_usd": round(sum(r["cost_usd"] or 0 for r in rows), 4), "tasks": len(rows)}
    totals["other_s"] = sum(o["seconds"] for o in other)
    totals["total_s"] = totals["claude_s"] + totals["person_s"] + totals["other_s"]
    return {"rows": rows, "totals": totals, "other": other, "from": first.isoformat(), "to": last.isoformat(),
            "person_measured": measured}


def _other(db, project, first, last):
    """Person time decided in the range on tasks that ended without delivery and on blockers tied to no task."""
    found = db.query("SELECT p.task_number, p.kind, p.action, p.done_at, p.seconds, t.status, t.title"
                     " FROM person_time p LEFT JOIN project_task t ON t.project_id = p.project_id"
                     " AND t.number = p.task_number WHERE p.project_id = ? AND p.seconds IS NOT NULL"
                     " ORDER BY p.done_at", (project["id"],))
    out = []
    for r in found:
        day = _date(r["done_at"])
        if day is None or not first <= day <= last:
            continue
        if r["task_number"] is not None and r["status"] not in UNDELIVERED:
            continue
        out.append({"date": day.isoformat(), "number": r["task_number"], "title": r["title"], "kind": r["kind"],
                    "action": r["action"], "seconds": int(r["seconds"])})
    return out


# ---------- pages ----------

def _range():
    try:
        return parse_range(request.args.get("from"), request.args.get("to"), auth.now())
    except ValueError:
        abort(400, description="Give dates as YYYY-MM-DD, the end on or after the start, at most %d days." % MAX_DAYS)


def client_columns(project):
    return {"tokens": bool(project.get("client_shows_tokens")), "cost": bool(project.get("client_shows_cost"))}


@bp.get("/projects/<slug>/timesheet")
@project_access(ROLE)
def timesheet_page(slug):
    first, last = _range()
    return render_template("timesheet.html", project=g.project, s=sheet(get_db(), g.project, first, last),
                           hours=hours, client=client_columns(g.project))


@bp.get("/projects/<slug>/timesheet/client")
@project_access(ROLE)
def timesheet_client(slug):
    first, last = _range()
    response = make_response(render_template("timesheet_client.html", project=g.project, hours=hours,
                                             s=sheet(get_db(), g.project, first, last), show=client_columns(g.project)))
    response.headers["Cache-Control"] = "no-store"
    return response


def _cell(value):
    """A CSV cell that a spreadsheet will not read as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def csv_text(s, project, copy="internal"):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    show = client_columns(project) if copy == "client" else {"tokens": True, "cost": True}
    head = ["Date delivered", "Task", "Title", "Claude hours", "Person hours", "Total hours"]
    if show["tokens"]:
        head += (["Tokens"] if copy == "client" else
                 ["Input tokens", "Output tokens", "Cache read tokens", "Cache write tokens", "Tokens"])
    if show["cost"]:
        head += ["Cost (USD)"]
    w.writerow(head)
    for r in s["rows"]:
        title = r["client_title"] if copy == "client" else r["title"]
        line = [r["date"], "#%d" % r["number"], title, hours(r["claude_s"]), hours(r["person_s"]), hours(r["total_s"])]
        if show["tokens"]:
            t = r["tokens"] or {}
            line += ([t.get("total", "")] if copy == "client" else
                     [t.get(k, "") for k in TOKEN_KEYS] + [t.get("total", "")])
        if show["cost"]:
            line += ["" if r["cost_usd"] is None else "%.2f" % r["cost_usd"]]
        w.writerow([_cell(v) for v in line])
    if s["totals"]["other_s"]:
        w.writerow(["", "", "Other person time (decisions on work not delivered)", "", hours(s["totals"]["other_s"]),
                    hours(s["totals"]["other_s"])])
    t = s["totals"]
    total = ["", "", "Total", hours(t["claude_s"]), hours(t["person_s"] + t["other_s"]), hours(t["total_s"])]
    if show["tokens"]:
        total += ([t["tokens"]] if copy == "client" else ["", "", "", "", t["tokens"]])
    if show["cost"]:
        total += ["%.2f" % t["cost_usd"]]
    w.writerow(total)
    return out.getvalue()


@bp.get("/projects/<slug>/timesheet.csv")
@project_access(ROLE)
def timesheet_csv(slug):
    first, last = _range()
    copy = "client" if request.args.get("copy") == "client" else "internal"
    text = csv_text(sheet(get_db(), g.project, first, last), g.project, copy)
    response = make_response(text)
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = 'attachment; filename="%s-timesheet-%s-%s%s.csv"' % (
        g.project["slug"], first.isoformat(), last.isoformat(), "-client" if copy == "client" else "")
    response.headers["Cache-Control"] = "no-store"
    return response


def as_json(s):
    """The sheet for the MCP tool (seconds as hours with two decimals)."""
    rows = [{"date": r["date"], "number": r["number"], "title": r["title"], "claude_hours": hours(r["claude_s"]) or None,
             "person_hours": hours(r["person_s"]), "total_hours": hours(r["total_s"]), "tokens": r["tokens"],
             "cost_usd": r["cost_usd"]} for r in s["rows"]]
    t = s["totals"]
    return json.loads(json.dumps({
        "from": s["from"], "to": s["to"], "tasks": rows,
        "other_person_hours": hours(t["other_s"]),
        "totals": {"tasks": t["tasks"], "claude_hours": hours(t["claude_s"]),
                   "person_hours": hours(t["person_s"] + t["other_s"]), "total_hours": hours(t["total_s"]),
                   "tokens": t["tokens"], "tasks_with_tokens": t["tokens_recorded"], "cost_usd": t["cost_usd"]}}))
