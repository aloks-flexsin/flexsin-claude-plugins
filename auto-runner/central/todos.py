"""My to-dos (central task T-41): each person's private to-dos for work outside central's projects (a meeting with a
prospect, a demo to the CEO, R&D, a project not on central yet).

Private: every query is scoped by the signed-in account; anyone else (an admin and the supervisor included) gets 404.
One exception, for adding only: a site admin can add a to-do to any enabled person's list (`add_for`; the quick-add
line's "For" choice, or MCP `add_todo` with `for`). Its notes say who added it, the audit row is `todo.add_for`, and the
admin still cannot open, change or list that person's to-dos.
Statuses: todo, doing (In progress), waiting, done and dropped. The board shows To do, In progress and Waiting in
`pos` order and Done for the last ARCHIVE_DAYS; older done and every dropped to-do are under Archive.
Due dates are the owner's local date (`due_on`) and optional time (`due_time`); `tz_offset` (minutes east of UTC, sent
by the page's script, else the person's last one) says what "today" is for that to-do.
Repeating to-dos (daily, weekly, monthly): when one is done, the next is added, due one period after its due date (or
after today when it had none), with the checklist unticked and no outputs.

Pages (signed in; every form posts the CSRF token; the script's JSON moves send it in X-CSRF-Token):
- `GET /todos` (board; `?view=list` with `sort`, `priority`, `label`, `project`, `due` today|week|overdue and `q`),
  `POST /todos` (quick add, `todoparse`; an admin may send `for`, another person's account id), `GET /todos/archive`.
- `GET|POST /todos/<n>`: the to-do page and its edit form; `POST /todos/<n>/move` (form `dir` up|down|left|right, or
  JSON `{status, position}`), `/done`, `/reopen`, `/drop` (a reason), `/delete` (confirmed).
- Checklist: `POST /todos/<n>/checks`, `/checks/<id>/toggle|up|down|delete`.
- Outputs: `POST /todos/<n>/files` (todofiles rules), `GET /todos/<n>/files/<id>`, `POST .../files/<id>/delete`
  (confirmed); `POST /todos/<n>/links`, `POST .../links/<id>/delete`.
- `POST /todos/<n>/send`: makes a central task in a project the person runs tasks in, and links it.
"""
import calendar
import datetime
import json
import re
import secrets

from flask import Blueprint, Response, abort, g, jsonify, make_response, redirect, render_template, request, url_for

from . import accounts, attachments, audit, auth, projects, sessions, tasks, todofiles, todoparse, ui
from .db import get_db

bp = Blueprint("todos", __name__)

STATUSES = ("todo", "doing", "waiting", "done", "dropped")
OPEN = ("todo", "doing", "waiting")
BOARD = (("todo", "To do"), ("doing", "In progress"), ("waiting", "Waiting"), ("done", "Done"))
NAMES = dict(BOARD, dropped="Dropped")
REPEATS = ("daily", "weekly", "monthly")           # the next one is added when this one is done
SCHEDULE = "days"                                   # on chosen weekdays (`repeat_days`), done or not (T-42)
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
ARCHIVE_DAYS = 30
MAX_TITLE, MAX_NOTES, MAX_LABEL, MAX_LABELS = 200, 20000, 30, 10
MAX_PROJECT, MAX_REASON, MAX_CHECK, MAX_CHECKS = 100, 500, 300, 100
LABEL = re.compile(r"^[\w-]{1,%d}$" % MAX_LABEL, re.UNICODE)
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SORTS = ("priority", "due", "updated")
DAY_LIMIT = 9 * 60                                  # minutes planned in one day before the day is flagged (T-43)
MAX_EST = 999 * 60
MAX_PARTS = 30
HOURS = re.compile(r"^(?:(\d+(?:\.\d+)?)\s*(?:h(?:rs?)?(?:\s*(\d+)\s*m(?:in)?)?)?|(\d+)\s*m(?:in)?)$", re.I)


class TodoError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---------- fields ----------

def _text(value, limit, what, required=False):
    value = (value or "").strip() if isinstance(value, str) else ("" if value is None else str(value))
    if required and not value:
        raise TodoError("%s is empty" % what)
    if len(value) > limit:
        raise TodoError("%s is longer than %d characters" % (what, limit))
    return value


def clean_priority(value):
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise TodoError("the priority is 1, 2, 3 or 4")
    if isinstance(value, bool) or not 1 <= number <= 4:
        raise TodoError("the priority is 1, 2, 3 or 4")
    return number


def clean_labels(value):
    """A list (or a comma-separated text) of labels -> lower-case labels, no repeats."""
    if isinstance(value, str):
        value = [v for v in re.split(r"[,\s]+", value) if v]
    out = []
    for label in value or []:
        label = str(label).strip().lstrip("#").lower()
        if not LABEL.match(label):
            raise TodoError("a label is 1 to %d letters, digits, _ or -" % MAX_LABEL)
        if label not in out:
            out.append(label)
    if len(out) > MAX_LABELS:
        raise TodoError("a to-do has at most %d labels" % MAX_LABELS)
    return out


def clean_due(due_on, due_time):
    due_on, due_time = (due_on or "").strip() or None, (due_time or "").strip() or None
    if due_on:
        try:
            if not DATE.match(due_on):
                raise ValueError
            datetime.date.fromisoformat(due_on)
        except ValueError:
            raise TodoError("the due date is yyyy-mm-dd")
    if due_time and not TIME.match(due_time):
        raise TodoError("the due time is hh:mm (24 hours)")
    if due_time and not due_on:
        raise TodoError("a due time needs a due date")
    return due_on, due_time


def clean_repeats(value):
    value = (value or "").strip() or None
    if value is not None and value not in REPEATS + (SCHEDULE,):
        raise TodoError("repeats is days, daily, weekly or monthly")
    return value


def clean_days(value):
    """Chosen weekdays -> seven 0/1 characters, Monday first: from such a text, or a list of day indexes (0 is Monday)
    or names ("mon"). At least one day."""
    if isinstance(value, str) and re.fullmatch(r"[01]{7}", value):
        mask = value
    elif isinstance(value, (list, tuple)):
        days = set()
        for v in value:
            v = str(v).strip().lower()[:3]
            if v.isdigit() and 0 <= int(v) <= 6:
                days.add(int(v))
            elif v.capitalize() in DAY_NAMES:
                days.add(DAY_NAMES.index(v.capitalize()))
            else:
                raise TodoError("the chosen days are Mon to Sun")
        mask = "".join("1" if i in days else "0" for i in range(7))
    else:
        raise TodoError("the chosen days are seven 0/1 characters, Monday first")
    if "1" not in mask:
        raise TodoError("choose at least one day")
    return mask


def next_day(mask, start):
    """The first chosen day on or after `start`."""
    for i in range(7):
        day = start + datetime.timedelta(days=i)
        if mask[day.weekday()] == "1":
            return day
    return start


def repeat_label(row):
    """"every day", "weekdays", "weekends", "Mon Wed Fri" for a schedule; "daily", "weekly", "monthly" after done."""
    if row.get("repeats") != SCHEDULE:
        return row.get("repeats") or ""
    mask = row.get("repeat_days") or ""
    return {"1111111": "every day", "1111100": "weekdays", "0000011": "weekends"}.get(
        mask, " ".join(d for d, on in zip(DAY_NAMES, mask) if on == "1"))


def clean_offset(value, default=0):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if -14 * 60 <= number <= 14 * 60 else default


def parse_hours(value):
    """An estimate as typed -> whole minutes, or None when empty: `2`, `1.5`, `2h`, `1h30m`, `90m`, `90 min`.
    0 to 999 hours."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise TodoError("the estimate is hours, like 1.5, 2h or 1h30m")
    if isinstance(value, (int, float)):
        minutes = round(value * 60)
    else:
        m = HOURS.match(value.strip().replace(",", "."))
        if not m:
            raise TodoError("the estimate is hours, like 1.5, 2h or 1h30m")
        if m.group(3):
            minutes = int(m.group(3))
        else:
            minutes = round(float(m.group(1)) * 60) + int(m.group(2) or 0)
    if not 0 <= minutes <= MAX_EST:
        raise TodoError("the estimate is 0 to 999 hours")
    return minutes or None


def hours_text(minutes):
    """120 -> "2 h", 90 -> "1 h 30 min", 45 -> "45 min"."""
    if not minutes:
        return ""
    h, m = divmod(int(minutes), 60)
    if not h:
        return "%d min" % m
    return "%d h" % h + (" %d min" % m if m else "")


def _shade(row, moment):
    """The card's colour class (T-43): To do by priority (p1 darkest .. p0 none), Waiting by days waited (w0 under
    a day, w1 one to three, w2 more), Done by how fast it was done, from added to done (g0 the same day, the
    brightest green; g1 one to three days; g2 more, the most muted), In progress by status alone."""
    def days_between(start, end):
        try:
            a = datetime.datetime.fromisoformat((start or "").replace("Z", "+00:00"))
            b = end if isinstance(end, datetime.datetime) else datetime.datetime.fromisoformat((end or "").replace("Z", "+00:00"))
            return (b - a).total_seconds() / 86400
        except ValueError:
            return 0
    if row["status"] == "todo":
        return "p%d" % (row["priority"] or 0)
    if row["status"] == "waiting":
        days = days_between(row["updated_at"], moment)
        return "w0" if days < 1 else ("w1" if days <= 3 else "w2")
    if row["status"] == "done":
        days = days_between(row["created_at"], row["done_at"] or row["updated_at"])
        return "g0" if days < 1 else ("g1" if days <= 3 else "g2")
    return ""


def load(rows, moment, offset=0):
    """Hours planned (T-43) -> {"total", "unscheduled", "days": [{"date", "label", "minutes", "over"}] for today and the
    next 6 days, "today": that first day}. Open to-dos with an estimate count on their due day; overdue ones, and In
    progress ones without a due date, count on today; other undated ones are "unscheduled" (in the total only)."""
    today = local_now(offset, moment).date()
    days = {today + datetime.timedelta(days=i): 0 for i in range(7)}
    total = unscheduled = 0
    for r in rows:
        if r["status"] not in OPEN or not r.get("est_minutes"):
            continue
        total += r["est_minutes"]
        if r["due_on"]:
            try:
                day = max(datetime.date.fromisoformat(r["due_on"]), today)
            except ValueError:
                day = today
        elif r["status"] == "doing":
            day = today
        else:
            unscheduled += r["est_minutes"]
            continue
        if day in days:
            days[day] += r["est_minutes"]
    out = [{"date": d.isoformat(), "label": "Today" if d == today else "%s %d" % (d.strftime("%a"), d.day),
            "minutes": m, "text": hours_text(m) or "0 h", "over": m > DAY_LIMIT} for d, m in sorted(days.items())]
    return {"total": total, "total_text": hours_text(total) or "0 h", "unscheduled": unscheduled,
            "unscheduled_text": hours_text(unscheduled), "days": out, "today": out[0],
            "limit_text": hours_text(DAY_LIMIT)}


def _shape(row):
    if row is None:
        return None
    row = dict(row)
    try:
        labels = json.loads(row.get("labels") or "[]")
    except ValueError:
        labels = []
    row["labels"] = [x for x in labels if isinstance(x, str)] if isinstance(labels, list) else []
    row["repeat_label"] = repeat_label(row)
    row["est_text"] = hours_text(row.get("est_minutes"))
    row["est_input"] = ("%g" % round(row["est_minutes"] / 60, 2)) if row.get("est_minutes") else ""
    return row


def local_now(row_or_offset, moment):
    offset = row_or_offset if isinstance(row_or_offset, int) else (row_or_offset.get("tz_offset") or 0)
    return moment.astimezone(datetime.timezone.utc) + datetime.timedelta(minutes=offset)


def due_state(row, moment):
    """"overdue", "today", "week" (within the next 6 days) or None, from the to-do's own local today."""
    if not row.get("due_on") or row["status"] not in OPEN:
        return None
    now = local_now(row, moment)
    today = now.date().isoformat()
    if row["due_on"] < today or (row["due_on"] == today and row.get("due_time") and row["due_time"] < now.strftime("%H:%M")):
        return "overdue"
    if row["due_on"] == today:
        return "today"
    if row["due_on"] <= (now.date() + datetime.timedelta(days=6)).isoformat():
        return "week"
    return None


def due_text(row, moment):
    """The due date in words, from the to-do's own local today: "Today 15:00", "Tomorrow", "Fri 4 Dec 15:00",
    "29 Nov" (a past or far date), with the year when it is not this year."""
    if not row.get("due_on"):
        return ""
    try:
        day = datetime.date.fromisoformat(row["due_on"])
    except ValueError:
        return row["due_on"]
    today = local_now(row, moment).date()
    if day == today:
        text = "Today"
    elif day == today + datetime.timedelta(days=1):
        text = "Tomorrow"
    elif day == today - datetime.timedelta(days=1):
        text = "Yesterday"
    elif today < day <= today + datetime.timedelta(days=6):
        text = "%s %d %s" % (day.strftime("%a"), day.day, day.strftime("%b"))
    else:
        text = "%d %s" % (day.day, day.strftime("%b")) + (" %d" % day.year if day.year != today.year else "")
    return text + (" " + row["due_time"] if row.get("due_time") else "")


def size_text(size):
    if size < 1024:
        return "%d bytes" % size
    if size < 1024 * 1024:
        return "%d KB" % round(size / 1024)
    return "%.1f MB" % (size / 1048576)


# ---------- store ----------

def _at(moment):
    return sessions.iso(moment)


def get(db, account, number):
    """The account's to-do `number`, or None (for anyone else's)."""
    return _shape(db.query_one("SELECT * FROM todo WHERE account_id = ? AND number = ?", (account["id"], number)))


def _column(db, account, status, without=None):
    return [r["id"] for r in db.query("SELECT id FROM todo WHERE account_id = ? AND status = ? ORDER BY pos, number",
                                      (account["id"], status)) if r["id"] != without]


def _renumber(db, ids):
    for i, todo_id in enumerate(ids):
        db.execute("UPDATE todo SET pos = ? WHERE id = ?", (i, todo_id))


def last_offset(db, account):
    row = db.query_one("SELECT tz_offset FROM todo WHERE account_id = ? ORDER BY updated_at DESC, number DESC",
                       (account["id"],))
    return row["tz_offset"] if row else 0


def resolve_project(db, account, name):
    """A typed project -> (project id or None, its name): a central project the person can see, by slug or name (case
    and spaces ignored), else the name as typed."""
    name = _text(name, MAX_PROJECT, "the project")
    if not name:
        return None, None
    key = re.sub(r"\s+", "", name).lower()
    for p in projects.visible_to(db, account):
        if key in (p["slug"].lower(), re.sub(r"\s+", "", p["name"]).lower()):
            return p["id"], p["name"]
    return None, name


def create(db, account, title, moment, notes="", priority=None, labels=(), due_on=None, due_time=None, tz_offset=0,
           project=None, repeats=None, status="todo", commit=True, repeat_days=None, est=None):
    """Add a to-do at the top of its column and commit -> its row. `repeat_days` (chosen weekdays) makes it repeat on
    those days; without a due date it is due on the first of them."""
    title = _text(title, MAX_TITLE, "the title", required=True)
    notes = _text(notes, MAX_NOTES, "the notes")
    priority, labels = clean_priority(priority), clean_labels(list(labels or []))
    repeats = clean_repeats(repeats)
    if repeat_days is not None or repeats == SCHEDULE:
        repeats, repeat_days = SCHEDULE, clean_days(repeat_days)
        if not due_on:
            due_on = next_day(repeat_days, local_now(clean_offset(tz_offset), moment).date()).isoformat()
    due_on, due_time = clean_due(due_on, due_time)
    est_minutes = parse_hours(est)
    if status not in OPEN:
        raise TodoError("a new to-do is to do, in progress or waiting")
    project_id, project_name = resolve_project(db, account, project) if project else (None, None)
    number = db.query_one("SELECT COALESCE(MAX(number), 0) + 1 AS n FROM todo WHERE account_id = ?", (account["id"],))["n"]
    todo_id, at = secrets.token_hex(16), _at(moment)
    db.execute("UPDATE todo SET pos = pos + 1 WHERE account_id = ? AND status = ?", (account["id"], status))
    db.execute("INSERT INTO todo (id, account_id, number, title, notes, status, priority, pos, due_on, due_time, tz_offset,"
               " labels, project_name, project_id, repeats, repeat_days, est_minutes, created_at, updated_at)"
               " VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (todo_id, account["id"], number, title, notes, status, priority, due_on, due_time,
                clean_offset(tz_offset), json.dumps(labels), project_name, project_id, repeats, repeat_days,
                est_minutes, at, at))
    if commit:
        db.commit()
    return get(db, account, number)


def quick_add(db, account, text, moment, tz_offset=None):
    """The quick-add line -> the new to-do (todoparse; `@name` is a project the person sees, else a plain name)."""
    offset = clean_offset(tz_offset, last_offset(db, account))
    got = todoparse.parse(text, local_now(offset, moment).date())
    return create(db, account, got["title"], moment, priority=got["priority"], labels=got["labels"],
                  due_on=got["due_on"], due_time=got["due_time"], tz_offset=offset, project=got["project"],
                  repeat_days=got.get("repeat_days"), est=got.get("est"))


def create_slot(db, account, text, moment, tz_offset=None, day=None, start=None, end=None, cfg=None):
    """The Now page's add (decision record 0014): a time slot and a note -> the new to-do. The slot is `start`/`end`
    (hh:mm, from dragging on the day), else read from the note (`3-4pm`, `15:00 45m`; todoparse); it is on `day` (the
    day shown, default today) unless the note names a date. A note with no time is due that day without one. Tokens
    typed in the note (`@project`, `!1`, `#label`) are kept; autofill guesses the rest (`cfg`: the app's settings, which
    pick rules, groq or compare; default the running app's), and every guess is kept beside the to-do
    (autofill.record)."""
    from . import autofill
    offset = clean_offset(tz_offset, last_offset(db, account))
    today = local_now(offset, moment).date()
    got = todoparse.parse(text, today)
    if start:
        _, start = clean_due(today.isoformat(), start)
        got["due_time"], got["est"] = start, None
        if end:
            _, end = clean_due(today.isoformat(), end)
            length = (int(end[:2]) * 60 + int(end[3:]) - int(start[:2]) * 60 - int(start[3:])) % (24 * 60)
            got["est"] = "%dm" % length if length else None
    if day and not todoparse.parse(text, today, only=("date",))["due_on"]:     # a date typed in the note wins
        got["due_on"] = clean_due(day, None)[0]
    got["due_on"] = got["due_on"] or (today.isoformat() if not got.get("repeat_days") else None)
    title, notes = got["title"], ""
    if len(title) > MAX_TITLE:
        title, notes = title[:MAX_TITLE - 1].rsplit(" ", 1)[0] + "…", title
    if cfg is None:
        from flask import current_app, has_app_context
        cfg = current_app.config if has_app_context() else {}
    number = db.query_one("SELECT COALESCE(MAX(number), 0) + 1 AS n FROM todo WHERE account_id = ?", (account["id"],))["n"]
    guess, guesses = autofill.choose(db, account, title, number, cfg)
    applied = [f for f in autofill.FIELDS if not got[f]]
    row = create(db, account, title, moment, notes=notes,
                 priority=got["priority"] or guess["priority"], labels=got["labels"] or guess["labels"],
                 due_on=got["due_on"], due_time=got["due_time"], tz_offset=offset,
                 project=got["project"] or guess["project"], repeat_days=got.get("repeat_days"), est=got.get("est"))
    autofill.record(db, row, guesses, applied, _at(moment))
    return row


def adds_for_others(account):
    """May `account` add to-dos to other people's lists? Enabled site admins only."""
    return bool(account) and account["role"] == projects.ADMIN and accounts.is_enabled(account)


def people(db, account):
    """Whom an admin can add a to-do for: every other enabled person (agents keep no to-dos), by name."""
    rows = [a for a in accounts.list_all(db) if a["id"] != account["id"] and accounts.is_enabled(a) and not accounts.is_agent(a)]
    return sorted(rows, key=lambda a: (a["name"] or a["email"]).lower())


def added_by_note(by):
    return "Added by %s." % (by["name"] or by["email"])


def add_for(db, by, owner, moment, text=None, **fields):
    """A site admin adds a to-do to `owner`'s list, from a quick-add line (`text`, read with the owner's own offset and
    projects) or from `create`'s fields (`title` and the rest). Its notes start with who added it; audited
    `todo.add_for`. Commits -> the new row (the owner's). For oneself it is a plain add."""
    if owner is not None and owner["id"] == by["id"]:
        return quick_add(db, by, text, moment) if text is not None else create(db, by, fields.pop("title", None), moment, **fields)
    if not adds_for_others(by):
        raise TodoError("only a site admin adds a to-do for someone else", 403)
    if owner is None or not accounts.is_enabled(owner) or accounts.is_agent(owner):
        raise TodoError("no such person to add a to-do for")
    if text is not None:
        got = todoparse.parse(text, local_now(last_offset(db, owner), moment).date())
        fields = dict(priority=got["priority"], labels=got["labels"], due_on=got["due_on"], due_time=got["due_time"],
                      project=got["project"], repeat_days=got.get("repeat_days"), est=got.get("est"), title=got["title"])
    fields.setdefault("tz_offset", last_offset(db, owner))
    notes = fields.pop("notes", "") or ""
    fields["notes"] = added_by_note(by) + ("\n\n" + notes if notes else "")
    row = create(db, owner, fields.pop("title", None), moment, commit=False, **fields)
    audit.record(db, "todo.add_for", _at(moment), account_id=by["id"],
                 detail={"target_id": owner["id"], "email": owner["email"], "number": row["number"]})
    db.commit()
    return row


def update(db, account, number, fields, moment):
    """Change the to-do's title, notes, priority, labels, due, project and repeats from `fields` (only the keys given)
    and commit -> the row."""
    row = _need(db, account, number)
    sets = {}
    if "title" in fields:
        sets["title"] = _text(fields["title"], MAX_TITLE, "the title", required=True)
    if "notes" in fields:
        sets["notes"] = _text(fields["notes"], MAX_NOTES, "the notes")
    if "est" in fields:
        sets["est_minutes"] = parse_hours(fields["est"])
    if "priority" in fields:
        sets["priority"] = clean_priority(fields["priority"])
    if "labels" in fields:
        sets["labels"] = json.dumps(clean_labels(fields["labels"]))
    if "due_on" in fields or "due_time" in fields:
        sets["due_on"], sets["due_time"] = clean_due(fields.get("due_on", row["due_on"]), fields.get("due_time", row["due_time"]))
    if "tz_offset" in fields:
        sets["tz_offset"] = clean_offset(fields["tz_offset"], row["tz_offset"])
    if "project" in fields:
        sets["project_id"], sets["project_name"] = resolve_project(db, account, fields["project"])
    if "repeats" in fields:
        sets["repeats"] = clean_repeats(fields["repeats"])
        sets["repeat_days"] = clean_days(fields.get("repeat_days")) if sets["repeats"] == SCHEDULE else None
        if sets["repeats"] == SCHEDULE and not sets.get("due_on", row["due_on"]):
            offset = sets.get("tz_offset", row["tz_offset"])
            sets["due_on"] = next_day(sets["repeat_days"], local_now(offset, moment).date()).isoformat()
    if sets:
        sets["updated_at"] = _at(moment)
        db.execute("UPDATE todo SET %s WHERE id = ?" % ", ".join("%s = ?" % k for k in sets), tuple(sets.values()) + (row["id"],))
        db.commit()
        changed = [f for f, col in (("project", "project_name"), ("priority", "priority")) if col in sets and sets[col] != row[col]]
        if "labels" in sets and json.loads(sets["labels"]) != row["labels"]:
            changed.append("labels")
        if changed:
            from . import autofill
            autofill.mark_corrected(db, row["id"], changed, sets["updated_at"])
    return get(db, account, number)


def _need(db, account, number):
    row = get(db, account, number)
    if row is None:
        raise TodoError("no such to-do", 404)
    return row


def add_period(due, repeats):
    if repeats == "daily":
        return due + datetime.timedelta(days=1)
    if repeats == "weekly":
        return due + datetime.timedelta(days=7)
    year, month = (due.year + 1, 1) if due.month == 12 else (due.year, due.month + 1)
    return datetime.date(year, month, min(due.day, calendar.monthrange(year, month)[1]))


def _repeat(db, account, row, moment):
    """Add the next to-do of one that repeats after it is done (once) -> its number or None."""
    if row["repeats"] not in REPEATS or row["repeat_next"]:
        return None
    base = datetime.date.fromisoformat(row["due_on"]) if row["due_on"] else local_now(row, moment).date()
    return _copy(db, account, row, add_period(base, row["repeats"]), moment)


def _copy(db, account, row, due, moment):
    """The next to-do of a repeating one, due on `due`: same title, notes, priority, labels, project, time and
    schedule; the checklist unticked; no outputs. Links it from `row` (repeat_next) -> its number. The caller commits."""
    nxt = create(db, account, row["title"], moment, notes=row["notes"], priority=row["priority"], labels=row["labels"],
                 due_on=due.isoformat(), due_time=row["due_time"], tz_offset=row["tz_offset"], repeats=row["repeats"],
                 repeat_days=row.get("repeat_days") if row["repeats"] == SCHEDULE else None, commit=False,
                 est=(row.get("est_minutes") or 0) / 60 or None)
    db.execute("UPDATE todo SET project_id = ?, project_name = ? WHERE id = ?", (row["project_id"], row["project_name"], nxt["id"]))
    for i, check in enumerate(checks(db, row["id"])):
        db.execute("INSERT INTO todo_check (id, todo_id, text, done, pos) VALUES (?, ?, ?, 0, ?)",
                   (secrets.token_hex(16), nxt["id"], check["text"], i))
    db.execute("UPDATE todo SET repeat_next = ? WHERE id = ?", (nxt["number"], row["id"]))
    return nxt["number"]


def split(db, account, number, per_day, start, skip_weekends, moment):
    """Split a long to-do over days (T-43) -> the part numbers in order. `per_day` is hours as typed; `start` a
    yyyy-mm-dd date (default: its due date, else today). The to-do becomes part 1 (keeps its checklist and outputs);
    parts 2..N are new to-dos with its fields, each due on the next day (Saturday and Sunday skipped when asked); the
    last has the remainder. Refused for a done or dropped, repeating or already split to-do, without an estimate, when
    one day already holds it, or over MAX_PARTS parts."""
    row = _need(db, account, number)
    if row["status"] not in OPEN:
        raise TodoError("only an open to-do can be split")
    if row["repeats"]:
        raise TodoError("a repeating to-do cannot be split")
    if row.get("parts"):
        raise TodoError("this to-do is already split")
    est = row.get("est_minutes") or 0
    if not est:
        raise TodoError("give the to-do an estimate first")
    per = parse_hours(per_day)
    if not per or per > 24 * 60:
        raise TodoError("hours per day is more than 0 and at most 24")
    count = -(-est // per)
    if count < 2:
        raise TodoError("%s fits in one day of %s" % (hours_text(est), hours_text(per)))
    if count > MAX_PARTS:
        raise TodoError("that makes %d parts; the most is %d" % (count, MAX_PARTS))
    first = (start or "").strip() or row["due_on"] or local_now(row, moment).date().isoformat()
    try:
        day = datetime.date.fromisoformat(first)
    except ValueError:
        raise TodoError("the start date is yyyy-mm-dd")
    dates = []
    while len(dates) < count:
        if not (skip_weekends and day.weekday() >= 5):
            dates.append(day)
        day += datetime.timedelta(days=1)
    sizes = [per] * (count - 1) + [est - per * (count - 1)]
    at = _at(moment)
    db.execute("UPDATE todo SET est_minutes = ?, due_on = ?, part = 1, parts = ?, split_of = ?, updated_at = ? WHERE id = ?",
               (sizes[0], dates[0].isoformat(), count, row["number"], at, row["id"]))
    numbers = [row["number"]]
    for i in range(1, count):
        part = create(db, account, row["title"], moment, notes=row["notes"], priority=row["priority"],
                      labels=row["labels"], due_on=dates[i].isoformat(), due_time=row["due_time"],
                      tz_offset=row["tz_offset"], est=sizes[i] / 60, commit=False)
        db.execute("UPDATE todo SET project_id = ?, project_name = ?, part = ?, parts = ?, split_of = ? WHERE id = ?",
                   (row["project_id"], row["project_name"], i + 1, count, row["number"], part["id"]))
        numbers.append(part["number"])
    ids = _column(db, account, "todo")                    # the parts in order, after part 1
    for n in reversed(numbers[1:]):
        pid = get(db, account, n)["id"]
        ids.remove(pid)
        ids.insert(ids.index(row["id"]) + 1 if row["status"] == "todo" else 0, pid)
    _renumber(db, ids)
    db.commit()
    return numbers


def run_schedules(db, account, moment):
    """Bring the person's scheduled to-dos up to today (central task T-42) -> how many changed. Central has no
    scheduler, so this runs when the person opens a page. For the latest to-do of each schedule (`repeats` 'days',
    no `repeat_next`): when its own local today is a chosen day and it is due before today, a done or dropped one gets
    a new to-do due today, and an open one is moved to today (never a second copy). Missed days are not back-filled."""
    heads = db.query("SELECT * FROM todo WHERE account_id = ? AND repeats = ? AND repeat_next IS NULL",
                     (account["id"], SCHEDULE))
    changed = 0
    for row in heads:
        row = _shape(row)
        mask = row.get("repeat_days") or ""
        today = local_now(row, moment).date()
        if len(mask) != 7 or mask[today.weekday()] != "1" or (row["due_on"] or "") >= today.isoformat():
            continue
        if row["status"] in OPEN:
            db.execute("UPDATE todo SET due_on = ?, updated_at = ? WHERE id = ?", (today.isoformat(), _at(moment), row["id"]))
        else:
            _copy(db, account, row, today, moment)
        changed += 1
    if changed:
        db.commit()
    return changed


def set_status(db, account, number, status, moment, position=0, reason=None):
    """Move the to-do to `status` (at `position` in an open column) and commit -> the row. Done sets done_at and makes
    a repeating to-do's next one; dropped needs a reason; back to an open column clears done_at and the reason."""
    row = _need(db, account, number)
    if status not in STATUSES:
        raise TodoError("the status is one of %s" % ", ".join(STATUSES))
    at = _at(moment)
    if status == "dropped":
        reason = _text(reason, MAX_REASON, "the reason", required=True)
    if status in OPEN:
        ids = _column(db, account, status, without=row["id"])
        if not isinstance(position, int) or isinstance(position, bool) or not 0 <= position <= len(ids):
            raise TodoError("the position is 0 to %d" % len(ids))
        ids.insert(position, row["id"])
        db.execute("UPDATE todo SET status = ?, done_at = NULL, drop_reason = NULL, updated_at = ? WHERE id = ?",
                   (status, at, row["id"]))
        _renumber(db, ids)
    else:
        done_at = row["done_at"] if row["status"] == status and row["done_at"] else at
        db.execute("UPDATE todo SET status = ?, done_at = ?, drop_reason = ?, pos = 0, updated_at = ? WHERE id = ?",
                   (status, done_at, reason if status == "dropped" else None, at, row["id"]))
    if row["status"] in OPEN and row["status"] != status:
        _renumber(db, _column(db, account, row["status"]))
    if status == "done" and row["status"] != "done":
        _repeat(db, account, get(db, account, number), moment)
    from . import mytime                                # the person's timesheet (T-56); it imports this module
    if status == "done":
        mytime.todo_done(db, get(db, account, number))
    elif row["status"] == "done":
        mytime.todo_undone(db, row)
    db.commit()
    return get(db, account, number)


def step(db, account, number, direction, moment):
    """The no-script move buttons: up/down within an open column, left/right to the column beside (top of it)."""
    row = _need(db, account, number)
    order = [k for k, _ in BOARD]
    if direction in ("up", "down"):
        if row["status"] not in OPEN:
            return row
        ids = _column(db, account, row["status"])
        i = ids.index(row["id"])
        j = max(0, i - 1) if direction == "up" else min(len(ids) - 1, i + 1)
        return set_status(db, account, number, row["status"], moment, position=j)
    if direction in ("left", "right"):
        here = order.index(row["status"]) if row["status"] in order else len(order) - 1
        there = max(0, here - 1) if direction == "left" else min(len(order) - 1, here + 1)
        return set_status(db, account, number, order[there], moment, position=0)
    raise TodoError("the direction is up, down, left or right")


def delete(db, account, number):
    row = _need(db, account, number)
    db.execute("DELETE FROM todo_file WHERE todo_id = ?", (row["id"],))
    db.execute("DELETE FROM todo_link WHERE todo_id = ?", (row["id"],))
    db.execute("DELETE FROM todo_check WHERE todo_id = ?", (row["id"],))
    db.execute("DELETE FROM todo WHERE id = ?", (row["id"],))
    if row["status"] in OPEN:
        _renumber(db, _column(db, account, row["status"]))
    db.commit()
    return row


# ---------- lists ----------

def _counts(db, account):
    """{todo id: {"checks", "checked", "files", "links"}} for the account's to-dos."""
    out = {}
    for r in db.query("SELECT c.todo_id, COUNT(*) AS n, SUM(c.done) AS d FROM todo_check c JOIN todo t ON t.id = c.todo_id"
                      " WHERE t.account_id = ? GROUP BY c.todo_id", (account["id"],)):
        out.setdefault(r["todo_id"], {}).update(checks=r["n"], checked=int(r["d"] or 0))
    for table, key in (("todo_file", "files"), ("todo_link", "links")):
        for r in db.query("SELECT x.todo_id, COUNT(*) AS n FROM %s x JOIN todo t ON t.id = x.todo_id WHERE t.account_id = ?"
                          " GROUP BY x.todo_id" % table, (account["id"],)):
            out.setdefault(r["todo_id"], {})[key] = r["n"]
    return out


def all_of(db, account, moment):
    """Every to-do of the account, shaped, with `due` (due_state), `archived` and counts."""
    counts = _counts(db, account)
    cut = _at(moment - datetime.timedelta(days=ARCHIVE_DAYS))
    rows = []
    for r in db.query("SELECT * FROM todo WHERE account_id = ? ORDER BY pos, number", (account["id"],)):
        r = _shape(r)
        r.update({"checks": 0, "checked": 0, "files": 0, "links": 0}, **counts.get(r["id"], {}))
        r["due"], r["due_text"] = due_state(r, moment), due_text(r, moment)
        r["archived"] = r["status"] == "dropped" or (r["status"] == "done" and (r["done_at"] or "") < cut)
        r["shade"] = _shade(r, moment)
        rows.append(r)
    return rows


def board(rows):
    """[{"key", "label", "rows"}] for the four columns (Done newest first, archive left out)."""
    out = []
    for key, label in BOARD:
        col = [r for r in rows if r["status"] == key and not r["archived"]]
        if key == "done":
            col.sort(key=lambda r: r["done_at"] or "", reverse=True)
        out.append({"key": key, "label": label, "rows": col})
    return out


def filtered(rows, args):
    """The list view: open and recent done to-dos matching the filters, sorted."""
    out = [r for r in rows if not r["archived"]]
    if args.get("priority"):
        out = [r for r in out if str(r["priority"] or "") == args["priority"]]
    if args.get("label"):
        out = [r for r in out if args["label"].lower().lstrip("#") in r["labels"]]
    if args.get("project"):
        key = args["project"].lower()
        out = [r for r in out if (r["project_name"] or "").lower() == key]
    due = args.get("due")
    if due == "today":
        out = [r for r in out if r["due"] in ("today", "overdue")]
    elif due == "week":
        out = [r for r in out if r["due"] in ("today", "overdue", "week")]
    elif due == "overdue":
        out = [r for r in out if r["due"] == "overdue"]
    q = (args.get("q") or "").strip().lower()
    if q:
        out = [r for r in out if q in r["title"].lower() or q in (r["notes"] or "").lower()]
    sort = args.get("sort") if args.get("sort") in SORTS else "priority"
    if sort == "priority":
        out.sort(key=lambda r: (r["status"] == "done", r["priority"] is None, r["priority"] or 0, r["due_on"] or "9999", r["number"]))
    elif sort == "due":
        out.sort(key=lambda r: (r["status"] == "done", r["due_on"] is None, r["due_on"] or "", r["due_time"] or "", r["number"]))
    else:
        out.sort(key=lambda r: r["updated_at"], reverse=True)
    return out


def due_items(db, account, moment):
    """The account's open to-dos due today or overdue, overdue first."""
    rows = db.query("SELECT * FROM todo WHERE account_id = ? AND due_on IS NOT NULL AND status IN ('todo', 'doing', 'waiting')",
                    (account["id"],))
    out = []
    for r in rows:
        r = _shape(r)
        r["due"], r["due_text"] = due_state(r, moment), due_text(r, moment)
        if r["due"] in ("overdue", "today"):
            out.append(r)
    out.sort(key=lambda r: (r["due"] != "overdue", r["due_on"], r["due_time"] or "", r["priority"] or 9))
    return out


def due_count(db, account, moment):
    return len(due_items(db, account, moment))


# ---------- checklist ----------

def checks(db, todo_id):
    return db.query("SELECT * FROM todo_check WHERE todo_id = ? ORDER BY pos, id", (todo_id,))


def add_check(db, account, number, text, moment):
    row = _need(db, account, number)
    text = _text(text, MAX_CHECK, "the checklist item", required=True)
    have = checks(db, row["id"])
    if len(have) >= MAX_CHECKS:
        raise TodoError("a to-do has at most %d checklist items" % MAX_CHECKS)
    db.execute("INSERT INTO todo_check (id, todo_id, text, done, pos) VALUES (?, ?, ?, 0, ?)",
               (secrets.token_hex(16), row["id"], text, len(have)))
    db.execute("UPDATE todo SET updated_at = ? WHERE id = ?", (_at(moment), row["id"]))
    db.commit()


def change_check(db, account, number, check_id, action, moment):
    """toggle, up, down or delete one checklist item."""
    row = _need(db, account, number)
    have = checks(db, row["id"])
    ids = [c["id"] for c in have]
    if check_id not in ids:
        raise TodoError("no such checklist item", 404)
    if action == "toggle":
        db.execute("UPDATE todo_check SET done = 1 - done WHERE id = ?", (check_id,))
    elif action == "delete":
        db.execute("DELETE FROM todo_check WHERE id = ?", (check_id,))
        ids.remove(check_id)
    elif action in ("up", "down"):
        i = ids.index(check_id)
        j = max(0, i - 1) if action == "up" else min(len(ids) - 1, i + 1)
        ids.insert(j, ids.pop(i))
    else:
        raise TodoError("unknown checklist action")
    for i, c in enumerate(ids):
        db.execute("UPDATE todo_check SET pos = ? WHERE id = ?", (i, c))
    db.execute("UPDATE todo SET updated_at = ? WHERE id = ?", (_at(moment), row["id"]))
    db.commit()


# ---------- outputs ----------

def files_of(db, todo_id):
    return db.query("SELECT id, todo_id, filename, content_type, size, created_at FROM todo_file WHERE todo_id = ?"
                    " ORDER BY created_at, id", (todo_id,))


def links_of(db, todo_id):
    return [dict(r, host=todofiles.host(r["url"])) for r in
            db.query("SELECT * FROM todo_link WHERE todo_id = ? ORDER BY created_at, id", (todo_id,))]


def used_bytes(db, account):
    return int(db.query_one("SELECT COALESCE(SUM(size), 0) AS n FROM todo_file WHERE account_id = ?", (account["id"],))["n"])


def add_file(db, account, number, filename, data, moment):
    """Keep one output file and commit -> (its row, None) or (None, why it was refused)."""
    row = _need(db, account, number)
    name = attachments.clean_name(filename) if filename else "file"
    data = bytes(data or b"")
    if not data:
        return None, "%s is empty" % name
    if len(data) > todofiles.MAX_SIZE:
        return None, "%s is larger than %s; add a link to it instead" % (name, todofiles.LIMIT_TEXT)
    content_type, why = todofiles.kind(name, data)
    if content_type is None:
        return None, why
    count = db.query_one("SELECT COUNT(*) AS n FROM todo_file WHERE todo_id = ?", (row["id"],))["n"]
    if count >= todofiles.MAX_PER_TODO:
        return None, "this to-do already has %d files, the most it can have" % todofiles.MAX_PER_TODO
    if used_bytes(db, account) + len(data) > todofiles.MAX_PER_PERSON:
        return None, "%s would take your files over %s; delete some or add a link" % (name, todofiles.PERSON_TEXT)
    file_id = "%02d%s" % (count, secrets.token_hex(15))
    db.execute("INSERT INTO todo_file (id, todo_id, account_id, filename, content_type, size, data, created_at)"
               " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
               (file_id, row["id"], account["id"], name, content_type, len(data), data, _at(moment)))
    db.execute("UPDATE todo SET updated_at = ? WHERE id = ?", (_at(moment), row["id"]))
    db.commit()
    return {"id": file_id, "filename": name, "content_type": content_type, "size": len(data)}, None


def get_file(db, account, number, file_id):
    row = get(db, account, number)
    if row is None:
        return None
    got = db.query_one("SELECT * FROM todo_file WHERE id = ? AND todo_id = ?", (file_id, row["id"]))
    if got is not None:
        got["data"] = bytes(got["data"])
    return got


def delete_file(db, account, number, file_id):
    if get_file(db, account, number, file_id) is None:
        raise TodoError("no such file", 404)
    db.execute("DELETE FROM todo_file WHERE id = ?", (file_id,))
    db.commit()


def add_link(db, account, number, url, title, moment):
    row = _need(db, account, number)
    clean = todofiles.clean_url(url)
    if clean is None:
        raise TodoError("a link starts with http:// or https:// and has a host")
    title = _text(title, MAX_TITLE, "the link's title") or None
    if db.query_one("SELECT COUNT(*) AS n FROM todo_link WHERE todo_id = ?", (row["id"],))["n"] >= todofiles.MAX_LINKS:
        raise TodoError("a to-do has at most %d links" % todofiles.MAX_LINKS)
    db.execute("INSERT INTO todo_link (id, todo_id, url, title, created_at) VALUES (?, ?, ?, ?, ?)",
               (secrets.token_hex(16), row["id"], clean, title, _at(moment)))
    db.execute("UPDATE todo SET updated_at = ? WHERE id = ?", (_at(moment), row["id"]))
    db.commit()


def delete_link(db, account, number, link_id):
    row = _need(db, account, number)
    if db.execute("DELETE FROM todo_link WHERE id = ? AND todo_id = ?", (link_id, row["id"])).rowcount != 1:
        raise TodoError("no such link", 404)
    db.commit()


# ---------- send to a project ----------

def send_targets(db, account):
    """Projects where the person's runner may take tasks (a developer or above), by name."""
    return sorted((p for p in projects.visible_to(db, account) if tasks._can_run(db, p, account)),
                  key=lambda p: p["name"].lower())


def send(db, account, number, slug, moment):
    """Make a central task from the to-do (title, notes as the description) in project `slug`, assigned to the person,
    and keep the link -> (project, task row)."""
    row = _need(db, account, number)
    if row["task_number"]:
        raise TodoError("this to-do is already task T-%d" % row["task_number"], 409)
    project = next((p for p in send_targets(db, account) if p["slug"] == slug), None)
    if project is None:
        raise TodoError("you can send a to-do only to a project where you are a developer or above", 403)
    try:
        task = tasks.create(db, project, account, account, row["title"], row["notes"], moment)
    except tasks.TaskError as exc:
        raise TodoError(str(exc), getattr(exc, "status", 400))
    db.execute("UPDATE todo SET project_id = ?, project_name = ?, task_number = ?, updated_at = ? WHERE id = ?",
               (project["id"], project["name"], task["number"], _at(moment), row["id"]))
    db.commit()
    return project, task


def project_slug(db, project_id):
    row = db.query_one("SELECT slug FROM project WHERE id = ?", (project_id,)) if project_id else None
    return row["slug"] if row else None


# ---------- pages ----------

def _fail(exc, back):
    """A refused change: JSON for the script (`{error}` with its status), else the page it came from with the message."""
    if request.is_json or _panel_mode():
        response = jsonify(error=str(exc))
        response.status_code = exc.status
        return response
    if exc.status == 404:
        abort(404)
    return redirect(back + ("&" if "?" in back else "?") + "error=" + _quote(str(exc)))


def _quote(text):
    import urllib.parse
    return urllib.parse.quote(text[:300])


def _back(default):
    return ui.safe_next(request.form.get("next")) or default


def _panel_mode():
    """The board's script sends `X-Todo-Panel: 1` (an action) or `fields` (a field saved as you leave it) to get JSON
    back instead of a redirect (central task T-44)."""
    return request.headers.get("X-Todo-Panel") in ("1", "fields")


def _page_context(number):
    """What the to-do page and the side panel show for to-do `number`, or None for anyone else's."""
    db, moment = get_db(), auth.now()
    row = get(db, g.account, number)
    if row is None:
        return None
    row["due"], row["due_text"] = due_state(row, moment), due_text(row, moment)
    items = checks(db, row["id"])
    return dict(t=row, checks=items, checked=sum(1 for c in items if c["done"]),
                files=files_of(db, row["id"]), links=links_of(db, row["id"]), names=NAMES,
                repeats=REPEATS, day_names=DAY_NAMES, limits=todofiles,
                used=used_bytes(db, g.account), targets=send_targets(db, g.account),
                task_slug=project_slug(db, row["project_id"]) if row["task_number"] else None,
                visible=projects.visible_to(db, g.account), inline=todofiles.INLINE, size_text=size_text,
                hours_text=hours_text, day_limit=DAY_LIMIT, max_parts=MAX_PARTS)


def _reply(number, back, closed=False, go=None, error=None):
    """After a change: a redirect for a plain form, else JSON for the board's script with the board's columns, the
    hours strip and the to-do's panel (each rendered by the board's own templates), `closed` when the to-do is gone,
    `go` to leave for another page, and `error` for a change that was partly refused."""
    if not _panel_mode():
        if error:
            return redirect(back + ("&" if "?" in back else "?") + "error=" + _quote(error))
        return redirect(back)
    db, moment = get_db(), auth.now()
    rows = all_of(db, g.account, moment)
    out = {"ok": not error, "number": number, "closed": closed,
           "columns": render_template("_todo_columns.html", columns=board(rows)),
           "load": render_template("_todo_load.html", load=load(rows, moment, last_offset(db, g.account))
                                   if any(not r["archived"] for r in rows) else None)}
    if go:
        out["go"] = go
    if error:
        out["error"] = error
    if not closed:
        context = _page_context(number)
        if context is not None:
            out["panel"] = render_template("_todo_panel.html", **context)
    return jsonify(out)


@bp.get("/todos")
@auth.login_required
def todos_page():
    db, moment = get_db(), auth.now()
    run_schedules(db, g.account, moment)
    rows = all_of(db, g.account, moment)
    view = "list" if request.args.get("view") == "list" else "board"
    args = {k: (request.args.get(k) or "").strip()[:100] for k in ("priority", "label", "project", "due", "q", "sort")}
    labels = sorted({x for r in rows if not r["archived"] for x in r["labels"]})
    project_names = sorted({r["project_name"] for r in rows if r["project_name"] and not r["archived"]}, key=str.lower)
    return render_template("todos.html", view=view, columns=board(rows), rows=filtered(rows, args), args=args,
                           labels=labels, project_names=project_names, error=request.args.get("error"),
                           archived=sum(1 for r in rows if r["archived"]), names=NAMES,
                           any_todos=any(not r["archived"] for r in rows),
                           load=load(rows, moment, last_offset(db, g.account)),
                           people=people(db, g.account) if adds_for_others(g.account) else [],
                           added_for=(request.args.get("added_for") or "")[:200])


@bp.post("/todos")
@auth.login_required
def todo_add():
    db, owner_id = get_db(), request.form.get("for") or ""
    back = url_for("todos.todos_page", view=request.form.get("view") or None)
    try:
        if owner_id and owner_id != g.account["id"]:
            owner = accounts.get(db, owner_id)
            add_for(db, g.account, owner, auth.now(), text=request.form.get("text", ""))
            return redirect(url_for("todos.todos_page", added_for=owner["name"] or owner["email"]))
        quick_add(db, g.account, request.form.get("text", ""), auth.now(), request.form.get("tz_offset"))
    except TodoError as exc:
        return _fail(exc, back)
    return redirect(_back(url_for("todos.todos_page")))


@bp.get("/todos/archive")
@auth.login_required
def todos_archive():
    rows = [r for r in all_of(get_db(), g.account, auth.now()) if r["archived"]]
    rows.sort(key=lambda r: r["done_at"] or r["updated_at"], reverse=True)
    return render_template("todos_archive.html", rows=rows, names=NAMES)


@bp.get("/todos/<int:number>")
@auth.login_required
def todo_page(number):
    context = _page_context(number)
    if context is None:
        abort(404)
    return render_template("todo.html", error=request.args.get("error"), **context)


@bp.get("/todos/<int:number>/panel")
@auth.login_required
def todo_panel(number):
    """The to-do's content alone, for the board's side panel (T-44)."""
    context = _page_context(number)
    if context is None:
        abort(404)
    response = make_response(render_template("_todo_panel.html", **context))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/todos/<int:number>/status")
@auth.login_required
def todo_status(number):
    """Move the to-do to another column (top of it), from the status menu on its page or panel (T-44)."""
    status = request.form.get("status", "")
    try:
        if status not in [k for k, _ in BOARD]:
            raise TodoError("the status is todo, doing, waiting or done")
        set_status(get_db(), g.account, number, status, auth.now())
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    return _reply(number, url_for("todos.todo_page", number=number))


@bp.post("/todos/<int:number>")
@auth.login_required
def todo_edit(number):
    fields = {k: request.form.get(k, "") for k in ("title", "notes", "priority", "labels", "due_on", "due_time",
                                                   "project", "repeats", "tz_offset", "est") if k in request.form}
    if "repeats" in fields:
        fields["repeat_days"] = request.form.getlist("days")
    try:
        update(get_db(), g.account, number, fields, auth.now())
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    return _reply(number, url_for("todos.todo_page", number=number))


@bp.post("/todos/<int:number>/split")
@auth.login_required
def todo_split(number):
    try:
        split(get_db(), g.account, number, request.form.get("per_day", "8"), request.form.get("start", ""),
              request.form.get("skip_weekends") == "1", auth.now())
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    return _reply(number, url_for("todos.todos_page"))


@bp.post("/todos/<int:number>/move")
@auth.login_required
def todo_move(number):
    db, moment = get_db(), auth.now()
    try:
        if request.is_json:
            body = request.get_json(silent=True)
            body = body if isinstance(body, dict) else {}
            status = body.get("status")
            if status not in [k for k, _ in BOARD]:
                raise TodoError("the status is todo, doing, waiting or done")
            set_status(db, g.account, number, status, moment, position=body.get("position", 0))
            return jsonify(ok=True, columns={k: [r["number"] for r in col] for k, col in
                                             ((c["key"], c["rows"]) for c in board(all_of(db, g.account, moment)))})
        step(db, g.account, number, request.form.get("dir", ""), moment)
    except TodoError as exc:
        return _fail(exc, _back(url_for("todos.todos_page")))
    return _reply(number, _back(url_for("todos.todos_page")))


def _status_route(number, status, reason=None):
    try:
        set_status(get_db(), g.account, number, status, auth.now(), reason=reason)
    except TodoError as exc:
        return _fail(exc, _back(url_for("todos.todo_page", number=number)))
    return _reply(number, _back(url_for("todos.todo_page", number=number)))


@bp.post("/todos/<int:number>/done")
@auth.login_required
def todo_done(number):
    return _status_route(number, "done")


@bp.post("/todos/<int:number>/reopen")
@auth.login_required
def todo_reopen(number):
    return _status_route(number, "todo")


@bp.post("/todos/<int:number>/drop")
@auth.login_required
def todo_drop(number):
    return _status_route(number, "dropped", request.form.get("reason", ""))


@bp.post("/todos/<int:number>/delete")
@auth.login_required
def todo_delete(number):
    db = get_db()
    row = get(db, g.account, number)
    if row is None:
        abort(404)
    back = url_for("todos.todo_page", number=number)
    if not ui.confirmed():
        return ui.confirm_page("Delete this to-do?", "%s, with its checklist, files and links. This cannot be undone."
                               % row["title"], "Delete to-do", back)
    delete(db, g.account, number)
    return _reply(number, url_for("todos.todos_page"), closed=True)


@bp.post("/todos/<int:number>/checks")
@auth.login_required
def todo_check_add(number):
    try:
        add_check(get_db(), g.account, number, request.form.get("text", ""), auth.now())
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    return _reply(number, url_for("todos.todo_page", number=number) + "#checklist")


@bp.post("/todos/<int:number>/checks/<check_id>/<action>")
@auth.login_required
def todo_check_change(number, check_id, action):
    if action not in ("toggle", "up", "down", "delete"):
        abort(404)
    try:
        change_check(get_db(), g.account, number, check_id, action, auth.now())
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    return _reply(number, url_for("todos.todo_page", number=number) + "#checklist")


@bp.post("/todos/<int:number>/files")
@auth.login_required
def todo_file_add(number):
    db, moment = get_db(), auth.now()
    if get(db, g.account, number) is None:
        abort(404)
    problems = []
    for f in request.files.getlist("files"):
        if not f or not f.filename:
            continue
        _, why = add_file(db, g.account, number, f.filename, f.read(todofiles.MAX_SIZE + 1), moment)
        if why:
            problems.append(why)
    back = url_for("todos.todo_page", number=number)
    if problems and not _panel_mode():
        return redirect(back + "?error=" + _quote("; ".join(problems)) + "#outputs")
    return _reply(number, back + "#outputs", error="; ".join(problems) or None)


@bp.get("/todos/<int:number>/files/<file_id>")
@auth.login_required
def todo_file(number, file_id):
    row = get_file(get_db(), g.account, number, file_id)
    if row is None:
        abort(404)
    response = Response(row["data"], content_type=row["content_type"])
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Disposition"] = todofiles.disposition(row["content_type"].split(";")[0], row["filename"])
    response.headers["Cache-Control"] = "private"
    return response


@bp.post("/todos/<int:number>/files/<file_id>/delete")
@auth.login_required
def todo_file_delete(number, file_id):
    db = get_db()
    row = get_file(db, g.account, number, file_id)
    if row is None:
        abort(404)
    back = url_for("todos.todo_page", number=number) + "#outputs"
    if not ui.confirmed():
        return ui.confirm_page("Delete %s?" % row["filename"], "The file is removed from this to-do.", "Delete file", back)
    delete_file(db, g.account, number, file_id)
    return _reply(number, back)


@bp.post("/todos/<int:number>/links")
@auth.login_required
def todo_link_add(number):
    try:
        add_link(get_db(), g.account, number, request.form.get("url", ""), request.form.get("title", ""), auth.now())
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    return _reply(number, url_for("todos.todo_page", number=number) + "#outputs")


@bp.post("/todos/<int:number>/links/<link_id>/delete")
@auth.login_required
def todo_link_delete(number, link_id):
    try:
        delete_link(get_db(), g.account, number, link_id)
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    return _reply(number, url_for("todos.todo_page", number=number) + "#outputs")


@bp.post("/todos/<int:number>/send")
@auth.login_required
def todo_send(number):
    try:
        project, task = send(get_db(), g.account, number, request.form.get("project", ""), auth.now())
    except TodoError as exc:
        return _fail(exc, url_for("todos.todo_page", number=number))
    go = url_for("tasks.task_page", slug=project["slug"], number=task["number"])
    return _reply(number, go, go=go)
