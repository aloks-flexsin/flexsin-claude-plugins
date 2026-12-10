"""Now (`/now`, the home page; decision record 0014): a live day calendar of the person's own to-dos that answers "what
do I do right now?". A person adds a time slot and a note; autofill guesses the project, priority and labels.

- **Now / Next:** the to-do whose slot holds the present minute (the most urgent when several do), with Done, and the
  next one to start; or "Free until 15:00".
- **The day:** to-dos with a time on the day, laid out by start and length (an estimate, else SHORT minutes), those that
  overlap side by side; a line marks the present minute. `static/app.js` draws it as a timeline (and lets the person drag
  across it to pick a slot); without the script it is a list in time order.
- **No time yet:** the day's open to-dos without a time (and, on today, overdue ones).
- Chips show each to-do's project, priority and labels; a field autofill filled below autofill.LOW shows `?`, and the
  chip's menu changes it (todos.update, which marks the guess corrected).

Pages (signed in, own to-dos only): `GET /now` (`?day=yyyy-mm-dd`), `POST /now/slots` (`text`, optional `day`,
`start`, `end` hh:mm, `tz_offset`), `POST /now/todos/<n>/chip` (`field` project|priority|labels and `value`),
`POST /now/todos/<n>/done`. Each post goes back to the day it came from.
"""
import datetime

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import auth, autofill, projects, todos
from .db import get_db

bp = Blueprint("now", __name__)

SHORT = 30                         # minutes shown for a to-do with a time but no estimate
DAY_START, DAY_END = 7, 21         # hours always shown; the day widens for slots outside them
UNRANKED = 9                       # sorts a to-do without a priority after every priority


def _minutes(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def clock(minutes):
    minutes = min(max(int(minutes), 0), 24 * 60)
    return "%02d:%02d" % divmod(minutes, 60) if minutes < 24 * 60 else "24:00"


def layout(items):
    """Give each timed item `col` and `cols` so overlapping ones sit side by side: items are taken by start, each in the
    first column free at its start; a group of items that overlap one another shares one column count."""
    out = sorted(items, key=lambda i: (i["start"], -i["end"], i["number"]))
    group, ends = [], []
    for item in out:
        if group and item["start"] >= max(ends):
            for g_item in group:
                g_item["cols"] = len(ends)
            group, ends = [], []
        for col, end in enumerate(ends):
            if end <= item["start"]:
                ends[col] = item["end"]
                item["col"] = col
                break
        else:
            ends.append(item["end"])
            item["col"] = len(ends) - 1
        group.append(item)
    for g_item in group:
        g_item["cols"] = len(ends)
    return out


def day_view(rows, day, now_local, guesses=None):
    """The page's content for `day` (a date) from the person's shaped to-dos (todos.all_of) -> {"timed", "untimed",
    "current", "next", "free_until", "start", "end", "hours", "is_today", "now_min"}. `now_local` is the person's local
    datetime; `guesses` is autofill.shown_for's map."""
    guesses = guesses or {}
    iso, is_today = day.isoformat(), day == now_local.date()
    now_min = now_local.hour * 60 + now_local.minute
    timed, untimed = [], []
    for r in rows:
        if r["archived"] or r["status"] == "dropped":
            continue
        info = guesses.get(r["id"])
        r = dict(r, unsure={f: autofill.unsure(info, f) for f in autofill.FIELDS})
        if r["due_on"] == iso and r["due_time"]:
            start = _minutes(r["due_time"])
            end = min(start + (r["est_minutes"] or SHORT), 24 * 60)
            timed.append(dict(r, start=start, end=end, start_text=clock(start), end_text=clock(end),
                              no_length=not r["est_minutes"], done=r["status"] == "done"))
        elif r["status"] in todos.OPEN and (r["due_on"] == iso or (is_today and r["due"] == "overdue" and not r["due_time"])):
            untimed.append(r)
    timed = layout(timed)
    untimed.sort(key=lambda r: (r["priority"] or UNRANKED, r["due_on"] or "", r["number"]))
    start_h = min([DAY_START] + [t["start"] // 60 for t in timed])
    end_h = max([DAY_END] + [-(-t["end"] // 60) for t in timed])
    current = nxt = free_until = None
    if is_today:
        live = [t for t in timed if not t["done"] and t["start"] <= now_min < t["end"]]
        live.sort(key=lambda t: (t["priority"] or UNRANKED, t["start"]))
        current = live[0] if live else None
        later = [t for t in timed if not t["done"] and t["start"] > now_min]
        nxt = later[0] if later else None
        if current is None and nxt is not None:
            free_until = nxt["start_text"]
    return {"timed": timed, "untimed": untimed, "current": current, "next": nxt, "free_until": free_until,
            "start": start_h * 60, "end": end_h * 60, "hours": [clock(h * 60) for h in range(start_h, end_h)],
            "is_today": is_today, "now_min": now_min, "day": iso}


def _offset(db):
    return todos.clean_offset(request.cookies.get("tz_offset"), todos.last_offset(db, g.account))


def _day(value, today):
    try:
        return datetime.date.fromisoformat((value or "").strip()) if value else today
    except ValueError:
        return today


def _back(day):
    return url_for("now.now_page", day=day) if day else url_for("now.now_page")


def _choices(db, rows):
    """The chip menus' options: the person's projects (central ones and names on their to-dos) and labels."""
    names = {p["name"].lower(): p["name"] for p in projects.visible_to(db, g.account)}
    for r in rows:
        if r["project_name"]:
            names.setdefault(r["project_name"].lower(), r["project_name"])
    labels = sorted({x for r in rows if not r["archived"] for x in r["labels"]})
    return sorted(names.values(), key=str.lower), labels


@bp.get("/now")
@auth.login_required
def now_page():
    db, moment = get_db(), auth.now()
    todos.run_schedules(db, g.account, moment)
    offset = _offset(db)
    now_local = todos.local_now(offset, moment)
    day = _day(request.args.get("day"), now_local.date())
    rows = todos.all_of(db, g.account, moment)
    view = day_view(rows, day, now_local, autofill.shown_for(db, g.account["id"]))
    project_names, labels = _choices(db, rows)
    return render_template("now.html", v=view, day=day, today=now_local.date(), project_names=project_names,
                           labels=labels, prev_day=(day - datetime.timedelta(days=1)).isoformat(),
                           next_day=(day + datetime.timedelta(days=1)).isoformat(),
                           day_label=day.strftime("%A %d %B").replace(" 0", " "), error=request.args.get("error"))


@bp.post("/now/slots")
@auth.login_required
def slot_add():
    db, day = get_db(), (request.form.get("day") or "").strip() or None
    try:
        todos.create_slot(db, g.account, request.form.get("text", ""), auth.now(), request.form.get("tz_offset"),
                          day=day, start=(request.form.get("start") or "").strip() or None,
                          end=(request.form.get("end") or "").strip() or None)
    except todos.TodoError as exc:
        return redirect(url_for("now.now_page", day=day, error=str(exc)[:300]))
    return redirect(_back(day))


@bp.post("/now/todos/<int:number>/chip")
@auth.login_required
def chip_set(number):
    """Change one chip: the project, the priority or the labels."""
    field, day = request.form.get("field", ""), (request.form.get("day") or "").strip() or None
    try:
        if field not in autofill.FIELDS:
            raise todos.TodoError("the field is project, priority or labels")
        todos.update(get_db(), g.account, number, {field: request.form.get("value", "")}, auth.now())
    except todos.TodoError as exc:
        if exc.status == 404:
            abort(404)
        return redirect(url_for("now.now_page", day=day, error=str(exc)[:300]))
    return redirect(_back(day))


@bp.post("/now/todos/<int:number>/done")
@auth.login_required
def done_post(number):
    day = (request.form.get("day") or "").strip() or None
    try:
        todos.set_status(get_db(), g.account, number, "done", auth.now())
    except todos.TodoError as exc:
        if exc.status == 404:
            abort(404)
        return redirect(url_for("now.now_page", day=day, error=str(exc)[:300]))
    return redirect(_back(day))
