"""Runner presence (decision record 0009): each watching runner says where it is, and hears whether to pause or stop.

A runner sends `POST /api/v1/runners/beat?project=<slug>` with a personal token each step and when idle:
`{"label": ..., "state": ..., "task": N or null, "spend_usd": today's spend}`, and from plugin 0.26 (central task #34)
also `usage` ({window: {"utilization": 0-1, "resets_at": epoch}}, the newest Claude usage the runner saw), `usage_at`
(when it saw it), `limited_until` (epoch while a usage limit holds, else null) and `stop_at_percent` (the project's
`usage_limit.stop_at_percent`). A beat without those keys leaves the stored values as they are. The first beat for a label creates the
runner, owned by the token's account; a label belongs to one person in a project, so another person's token gets 403
until the label's person or a manager or above gives it to them (`hand_over`, "Give runner" on the Runs page).
The reply carries `control`: null (carry on), "pause" (wait without claiming), "stop" (end cleanly) or "wake" (the
Supervisor asks it to look for work now; said once, then cleared). A runner whose
last beat is older than SILENT_AFTER is shown as silent. People set `control` from the pages (Pause, Resume and Stop, at the end of this
file); the task API does not change.
"""
import datetime
import json
import math
import re
import secrets

from flask import Blueprint, abort, g, jsonify, redirect, request, url_for

from . import audit, auth, sessions, tokens, ui
from .access import project_access
from .db import get_db

bp = Blueprint("runners", __name__)

SILENT_AFTER = datetime.timedelta(hours=2)
CONTROLS = ("pause", "stop", "wake")
MAX_LABEL, MAX_STATE = 200, 100


class RunnerError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _at(moment):
    return sessions.iso(moment)


def _text(value, limit, what):
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        raise RunnerError("%s is required" % what)
    if len(text) > limit:
        raise RunnerError("%s is longer than %d characters" % (what, limit))
    return text


def _task(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise RunnerError("task must be a task number or null")
    return value


def _spend(value):
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise RunnerError("spend_usd must be a number of dollars, 0 or more")
    return round(float(value), 4)


MAX_WINDOWS, MAX_WINDOW_NAME = 8, 32


def _usage(value):
    """{window: {"utilization": 0..1, "resets_at": epoch int}} -> the JSON text to store; None stays None."""
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > MAX_WINDOWS:
        raise RunnerError("usage must be an object of at most %d windows" % MAX_WINDOWS)
    clean = {}
    for name, w in value.items():
        if not isinstance(name, str) or not name or len(name) > MAX_WINDOW_NAME or not isinstance(w, dict):
            raise RunnerError("each usage window must be a name and an object")
        u, r = w.get("utilization"), w.get("resets_at")
        if isinstance(u, bool) or not isinstance(u, (int, float)) or not math.isfinite(u) or not 0 <= u <= 1:
            raise RunnerError("a window's utilization must be a number from 0 to 1")
        if isinstance(r, bool) or not isinstance(r, int) or r < 0:
            raise RunnerError("a window's resets_at must be a whole number of seconds since 1970")
        clean[name] = {"utilization": float(u), "resets_at": r}
    return json.dumps(clean, sort_keys=True)


def _epoch(value, what):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RunnerError("%s must be a whole number of seconds since 1970, or null" % what)
    return value


def _usage_at(value):
    if value is None:
        return None
    try:
        t = datetime.datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) and len(value) <= 40 else None
    except ValueError:
        t = None
    if t is None:
        raise RunnerError("usage_at must be an ISO time, or null")
    return sessions.iso(t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc))


def _percent(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
        raise RunnerError("stop_at_percent must be a whole number from 1 to 100, or null")
    return value


USAGE_FIELDS = {"usage": _usage, "usage_at": _usage_at,
                "limited_until": lambda v: _epoch(v, "limited_until"), "stop_at_percent": _percent}


def usage_fields(body):
    """The usage keys a beat body carries, checked -> {column: value}. Keys left out are not in the result."""
    return {k: check(body[k]) for k, check in USAGE_FIELDS.items() if k in body}


_SELECT = ("SELECT r.*, a.email AS account_email, c.role AS control_role FROM runner r"
           " JOIN account a ON a.id = r.account_id LEFT JOIN account c ON c.id = r.control_by")


def get(db, project_id, label):
    return db.query_one(_SELECT + " WHERE r.project_id = ? AND r.label = ?", (project_id, label))


def for_project(db, project_id):
    """The project's runners, most recent beat first."""
    return db.query(_SELECT + " WHERE r.project_id = ? ORDER BY r.beat_at DESC, r.label", (project_id,))


def silent(row, moment):
    """True when the runner has not beaten for SILENT_AFTER."""
    beat = sessions.parse_iso(row["beat_at"]) if row["beat_at"] else None
    return beat is None or moment - beat >= SILENT_AFTER


def watcher_active(db, project_id, account_id, moment):
    """True when `account_id` has a runner in the project that beat within SILENT_AFTER and is not asked to stop: its
    person is watching for work, so the task pool leaves that person's tasks to them."""
    rows = db.query("SELECT beat_at, control FROM runner WHERE project_id = ? AND account_id = ?", (project_id, account_id))
    return any(not silent(r, moment) and r["control"] != "stop" for r in rows)


def can_hand_over(db, project, row, account):
    """Who may give a runner label to another person: its person, a manager or above in the project (admins included)
    and the supervisor."""
    from . import projects
    if account is None:
        return False
    if row["account_id"] == account["id"] or account["role"] == "supervisor":
        return True
    return projects.allows(projects.effective_role(db, project, account), "manager")


def hand_over(db, project, row, to, by, moment):
    """Give the runner label `row` to account `to` (a developer or above in the project): its next beat with `to`'s
    token is accepted, and the previous person's token gets 403. Writes `runner.reassign`; the caller commits.
    -> True when the owner changed."""
    from . import projects
    if not can_hand_over(db, project, row, by):
        raise RunnerError("only the runner's person or a manager or above gives a runner to someone else", 403)
    if to is None or not projects.allows(projects.effective_role(db, project, to), "developer"):
        raise RunnerError("choose a member who is a developer or above", 400)
    if row["account_id"] == to["id"]:
        return False
    db.execute("UPDATE runner SET account_id = ?, control = NULL, control_by = NULL, control_at = NULL WHERE id = ?",
               (to["id"], row["id"]))
    audit.record(db, "runner.reassign", _at(moment), account_id=by["id"], project_id=project["id"],
                 detail={"label": row["label"], "from": row["account_email"], "to": to["email"]})
    return True


def beat(db, project, account, label, state, task, spend, moment, usage=None):
    """Record one beat and commit -> (row, created, was_silent). 403 when the label is another person's runner.
    `usage` is `usage_fields(body)`: the usage columns this beat sets (central task #34)."""
    label, state = _text(label, MAX_LABEL, "the label"), _text(state, MAX_STATE, "the state")
    task, spend, at = _task(task), _spend(spend), _at(moment)
    usage = usage or {}
    row = get(db, project["id"], label)
    if row is None:
        try:
            db.execute("INSERT INTO runner (id, project_id, account_id, label, state, task_number, spend_usd, beat_at,"
                       " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (secrets.token_hex(16), project["id"], account["id"], label, state, task, spend, at, at))
        except Exception:                                    # another beat created it first: treat as an update
            db.rollback()
            row = get(db, project["id"], label)
            if row is None:
                raise
        else:
            _set_usage(db, project["id"], label, usage)
            db.commit()
            return get(db, project["id"], label), True, False
    if row["account_id"] != account["id"]:
        raise RunnerError("runner %r belongs to another person in this project; choose another label, or ask its person "
                          "or a manager to give it to you (Give runner on the Runs page)" % label, 403)
    was_silent = silent(row, moment)
    db.execute("UPDATE runner SET state = ?, task_number = ?, spend_usd = ?, beat_at = ? WHERE id = ?",
               (state, task, spend, at, row["id"]))
    _set_usage(db, project["id"], label, usage)
    from . import notifications
    notifications.resolve(db, silent_key(project, row), at)          # it beats again: no longer silent
    db.commit()
    return get(db, project["id"], label), False, was_silent


def _set_usage(db, project_id, label, usage):
    if usage:
        cols = sorted(usage)
        db.execute("UPDATE runner SET %s WHERE project_id = ? AND label = ?" % ", ".join("%s = ?" % c for c in cols),
                   tuple(usage[c] for c in cols) + (project_id, label))


def stored_usage(row):
    """The runner's stored usage -> {window: {"utilization", "resets_at"}} ({} when none or unreadable)."""
    try:
        data = json.loads(row.get("usage") or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def silent_key(project, row):
    return "runner:%s:%s:silent" % (project["id"], row["id"])


def notify_silent(db, project, moment):
    """Tell each runner's person once when it went silent (no beat for SILENT_AFTER) without a clean stop: its last
    state is not "stopped" and nobody asked it to stop. -> account ids notified. Commits when it added any (central
    task #31; called at each contact with the project, since the service has no scheduler)."""
    from . import notifications
    done = []
    try:
        for row in for_project(db, project["id"]):
            if not silent(row, moment) or row["state"] == "stopped" or row["control"] == "stop":
                continue
            text = "Runner silent: %s has sent nothing since %s" % (ui.runner_label(row["label"]), ui.when_abs(row["beat_at"]))
            done += notifications.notify(db, [row["account_id"]], project, "runner_silent", text,
                                         "/projects/%s/runs#runners" % project["slug"], silent_key(project, row), _at(moment))
        if done:
            db.commit()
    except Exception:                                     # noqa: BLE001 - noticing a silence never breaks the request
        db.rollback()
        return []
    return done


def public(row, moment):
    """The runner as the API shows it."""
    return {"label": row["label"], "person": row["account_email"], "state": row["state"], "task": row["task_number"],
            "spend_usd": row["spend_usd"], "beat_at": row["beat_at"], "silent": silent(row, moment),
            "control": row["control"] if row["control"] in CONTROLS else None,
            "usage": stored_usage(row) or None, "usage_at": row.get("usage_at"),
            "limited_until": row.get("limited_until"), "stop_at_percent": row.get("stop_at_percent")}


# ---------- API (personal tokens) ----------

@bp.post("/api/v1/runners/beat")
@tokens.bearer_token("ingest")
def api_beat():
    account = g.get("token_account")
    if account is None:
        tokens._fail(403, "runner presence needs a personal token: sign this computer in with /auto-runner:central")
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    db, moment = get_db(), auth.now()
    try:
        row, created, was_silent = beat(db, g.token_project, account, body.get("label"), body.get("state"),
                                        body.get("task"), body.get("spend_usd"), moment, usage_fields(body))
    except RunnerError as e:
        response = jsonify(error=str(e))
        response.status_code = e.status
        return response
    if created or was_silent:                                # audit arrivals, not every beat
        audit.record(db, "runner.start" if created else "runner.back", _at(moment), account_id=account["id"],
                     project_id=g.token_project["id"], detail={"label": row["label"], "state": row["state"]})
        db.commit()
    out = public(row, moment)
    notify_silent(db, g.token_project, moment)              # this beat is a contact: are its siblings silent?
    if row["control"] == "wake":                             # a wake is said once
        db.execute("UPDATE runner SET control = NULL WHERE id = ? AND control = 'wake'", (row["id"],))
        db.commit()
    return jsonify(runner=out, control=out["control"])


# ---------- on the pages: state in words, and Pause / Resume / Stop ----------
#
# The board, Runs and My work list runners. Each runner's person and admins (the account role, not a project role) get
# Pause, Resume and Stop; everyone else sees the runner without buttons and gets 404 if they post. Each action asks
# first (`data-confirm` dialog, or `ui.confirm_page` without JavaScript), sets `control` (what the next beat returns)
# and writes an audit row `runner.pause`, `runner.resume` or `runner.stop`.

ACTIONS = {"pause": "pause", "resume": None, "stop": "stop", "wake": "wake"}   # wake: the Supervisor's API only
_STATE = re.compile(r"^(watching|planning|building|paused)\b(?:\s*#(\d+))?", re.I)
ASK = {
    "pause": ("Pause %s?", "It finishes the step it is on, then waits without taking new work until someone resumes it.",
              "Pause runner"),
    "resume": ("Resume %s?", "It takes work again at its next step. A runner that has already ended must be started "
               "again on its computer.", "Resume runner"),
    "stop": ("Stop %s?", "It finishes the step it is on and ends. Someone has to start it again on its computer.",
             "Stop runner"),
}
WORDS = {"watching": "Watching for work", "planning": "Planning", "building": "Building", "paused": "Paused",
         "silent": "Silent: no beat for 2 hours or more"}


def by_id(db, project_id, runner_id):
    return db.query_one(_SELECT + " WHERE r.project_id = ? AND r.id = ?", (project_id, runner_id))


def can_control(row, account):
    """The runner's own person, admins and the supervisor account."""
    return account is not None and (row["account_id"] == account["id"] or account["role"] in ("admin", "supervisor"))


def words(row, moment):
    """-> (key, task, text): the runner's state for a status chip and in a sentence. Silence wins over the last state."""
    m = _STATE.match(row["state"] or "")
    key = m.group(1).lower() if m else "other"
    task = int(m.group(2)) if m and m.group(2) else row["task_number"]
    if silent(row, moment):
        key = "silent"
    text = WORDS.get(key, (row["state"] or "").capitalize())
    if task and key in ("planning", "building"):
        text += " task T-%d" % task
    return key, task, text


WINDOW_NAMES = {"five_hour": "5-hour", "seven_day": "weekly"}
WARN_AT = 90          # percent: amber from here when the runner sent no stop_at_percent


def _clock(epoch, moment, weekday):
    """'15:40' (UTC, with the ISO time for the page to show in the viewer's zone); the weekday is added for a reset that
    is not today, or always when `weekday`."""
    t = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
    show_day = weekday or t.date() != moment.astimezone(datetime.timezone.utc).date()
    return {"text": t.strftime("%a %H:%M" if show_day else "%H:%M"), "iso": sessions.iso(t), "day": show_day}


def usage_view(row, moment):
    """The runner's usage for the pages -> None when it never sent any, else {"windows": [{name, percent, reset}],
    "text", "level" ("ok", "warn" or "full"), "usage_at", "paused" (the resume time while `limited_until` is ahead)}."""
    usage = stored_usage(row)
    limited = row.get("limited_until")
    paused = None
    if limited and limited > moment.timestamp():
        paused = _clock(limited, moment, False)
    if not usage and paused is None:
        return None
    warn = row.get("stop_at_percent") or WARN_AT
    order = sorted(usage, key=lambda k: (list(WINDOW_NAMES).index(k) if k in WINDOW_NAMES else 99, k))
    windows, top = [], 0
    for key in order:
        w = usage[key]
        percent = int(round(float(w.get("utilization") or 0) * 100))
        top = max(top, percent)
        windows.append({"name": WINDOW_NAMES.get(key, key.replace("_", " ")), "percent": percent,
                        "reset": _clock(int(w.get("resets_at") or 0), moment, key == "seven_day")})
    text = " · ".join("%s %d%% (resets %s)" % (w["name"], w["percent"], w["reset"]["text"]) for w in windows)
    level = "full" if top >= 100 or paused else "warn" if top >= warn else "ok"
    return {"windows": windows, "text": text, "level": level, "usage_at": row.get("usage_at"), "paused": paused}


def view(row, moment, account, project):
    """One runner as the pages show it."""
    key, task, text = words(row, moment)
    control = row["control"] if row["control"] in CONTROLS else None
    note = None
    if control == "pause" and paused_by_supervisor(row):
        note = "Paused by the Supervisor"
    elif control == "pause":
        note = "Paused by a person" if key == "paused" else "Asked to pause: it waits after the step it is on"
    elif control == "stop":
        note = "Asked to stop: it ends after the step it is on"
    return {"id": row["id"], "label": row["label"], "person": row["account_email"], "key": key, "task": task,
            "text": text, "state": row["state"], "spend_usd": row["spend_usd"], "beat_at": row["beat_at"],
            "control": control, "note": note, "can_control": can_control(row, account), "project": project,
            "usage": usage_view(row, moment)}


def views(db, project, account, moment, only_controllable=False):
    """The project's runners as the pages show them; `hand_over` lists who each runner can be given to (developers and
    above other than its person) when `account` may give it (can_hand_over), else []."""
    from . import projects
    members = None
    out = []
    for r in for_project(db, project["id"]):
        v = view(r, moment, account, project)
        v["hand_over"] = []
        if can_hand_over(db, project, r, account):
            if members is None:
                members = [m for m in projects.members(db, project["id"])
                           if projects.allows(m["role"], "developer") and not m["disabled"]]
            v["hand_over"] = [{"id": m["account_id"], "email": m["email"]} for m in members if m["account_id"] != r["account_id"]]
        out.append(v)
    return [v for v in out if v["can_control"]] if only_controllable else out


def set_control(db, row, action, account, moment, source=None):
    """Pause, resume or stop -> True when `control` changed (the caller audits and commits). `source` "supervise" marks
    a control set by the Supervise stage (decision record 0012, Phase 8), so it may undo it; a person's leaves it null."""
    value = ACTIONS[action]
    if (row["control"] or None) == value:
        return False
    db.execute("UPDATE runner SET control = ?, control_by = ?, control_at = ?, control_source = ? WHERE id = ?",
               (value, account["id"], _at(moment), source, row["id"]))
    return True


def paused_by_supervisor(row):
    """True when the runner's control was set by a supervisor account or by the Supervise stage."""
    return row.get("control_role") == "supervisor" or row.get("control_source") == "supervise"


@bp.post("/projects/<slug>/runners/<runner_id>/hand-over")
@project_access("viewer")
def hand_over_runner(slug, runner_id):
    """Give a runner label to another member (`account` form field): its person or a manager or above; 404 otherwise."""
    from . import accounts
    db, moment = get_db(), auth.now()
    row = by_id(db, g.project["id"], runner_id)
    if row is None or not can_hand_over(db, g.project, row, g.account):
        abort(404)
    back = ui.safe_next(request.form.get("next")) or url_for("runs.runs_page", slug=slug)
    to = accounts.get(db, (request.form.get("account") or "").strip())
    if not ui.confirmed():
        return ui.confirm_page("Give %s to %s?" % (ui.runner_label(row["label"]), to["email"] if to else "another member"),
                               "Its next beat must come with that person's sign-in; the current person's computer gets "
                               "refused under this label.", "Give runner", back)
    try:
        hand_over(db, g.project, row, to, g.account, moment)
    except RunnerError as e:
        abort(e.status if e.status in (400, 403) else 400)
    db.commit()
    return redirect(back)


@bp.post("/projects/<slug>/runners/<runner_id>/<action>")
@project_access("viewer")
def control_runner(slug, runner_id, action):
    if action not in ASK:
        abort(404)
    db, moment = get_db(), auth.now()
    row = by_id(db, g.project["id"], runner_id)
    if row is None or not can_control(row, g.account):
        abort(404)
    back = ui.safe_next(request.form.get("next")) or url_for("runs.runs_page", slug=slug)
    if not ui.confirmed():
        question, detail, label = ASK[action]
        return ui.confirm_page(question % ui.runner_label(row["label"]), detail, label, back)
    if set_control(db, row, action, g.account, moment):
        audit.record(db, "runner." + action, _at(moment), account_id=g.account["id"], project_id=g.project["id"],
                     detail={"label": row["label"], "owner": row["account_email"], "state": row["state"]})
    db.commit()
    return redirect(back)
