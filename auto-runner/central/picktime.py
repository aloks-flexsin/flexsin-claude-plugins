"""When will a waiting task probably be picked (central task #34, J3)? Estimates only, made from what the service knows:
the order a runner takes work in (`tasks.candidates`, the same rules as `tasks.take_next`), each person's runners as
their last beats left them, and how long that person's recent tasks took.

    labels(db, project, moment) -> {task number: {"text": "Estimate: ...", "time": {...} or None}}

Per person, the watching runner with the earliest estimate decides: an idle runner makes the first task "Next"; a busy
one ("building #12") makes it "after #12 (~M min)"; a runner held by Claude's usage limit makes it "after HH:MM (usage
limit)", and one whose weekly window is full "after Day HH:MM (weekly limit)". Each later task is "after #N (~M min)",
N the task just ahead and M the sum of that person's median task time (the median `duration_s` of their last
RECENT done tasks, else DEFAULT_MINUTES) for each task ahead. A person with no watching runner gets "paused", "runner
silent" or "no runner watching" from their runners' states. A pool task (unassigned, or its person's runner is not
active) goes to the watching runner with the earliest estimate, after that runner's own tasks, in take_next's order.
A task waiting on an unfinished task, held by a live claim, or not in a state a runner takes gets no label.
Times are UTC here; the pages show them in the viewer's zone (`<time data-clock>`).
"""
import datetime
import json

from . import runners, sessions, tasks

RECENT = 10
DEFAULT_MINUTES = 30
PREFIX = "Estimate: "


def _clock(epoch, moment):
    t = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
    day = t.date() != moment.astimezone(datetime.timezone.utc).date()
    return {"text": t.strftime("%a %H:%M" if day else "%H:%M"), "iso": sessions.iso(t), "day": day}


def median_minutes(db, project, account_id):
    """The median duration of the person's last RECENT done tasks with a recorded duration, in minutes."""
    rows = db.query("SELECT facts FROM project_task WHERE project_id = ? AND assignee_id = ? AND status = 'done'"
                    " ORDER BY COALESCE(merged_at, updated_at) DESC", (project["id"], account_id))
    found = []
    for r in rows:
        try:
            d = json.loads(r["facts"] or "{}").get("duration_s")
        except (TypeError, ValueError, AttributeError):
            d = None
        if isinstance(d, (int, float)) and not isinstance(d, bool) and d > 0:
            found.append(d / 60)
        if len(found) >= RECENT:
            break
    if not found:
        return DEFAULT_MINUTES
    found.sort()
    mid = len(found) // 2
    return found[mid] if len(found) % 2 else (found[mid - 1] + found[mid]) / 2


def runner_state(row, moment):
    """-> (kind, detail): "silent", "stopped", "paused", "limited" (detail: reset epoch), "weekly" (detail: reset
    epoch), "busy" (detail: task number) or "idle"."""
    if runners.silent(row, moment):
        return "silent", None
    state = (row["state"] or "").lower()
    if row["control"] == "stop" or state.startswith("stopped"):
        return "stopped", None
    limited = row.get("limited_until")
    if limited and limited > moment.timestamp():
        return "limited", limited
    week = runners.stored_usage(row).get("seven_day") or {}
    if (week.get("utilization") or 0) >= 1 and (week.get("resets_at") or 0) > moment.timestamp():
        return "weekly", week["resets_at"]
    if row["control"] == "pause" or state.startswith("paused"):
        return "paused", None
    if row["task_number"] and state.startswith(("building", "planning")):
        return "busy", row["task_number"]
    return "idle", None


class Lane:
    """One person's best watching runner and the queue estimated on it."""

    def __init__(self, kind, detail, minutes, moment):
        self.kind, self.detail, self.minutes, self.moment = kind, detail, minutes, moment
        self.last = detail if kind == "busy" else None       # the task the next one waits behind
        self.ahead = 1 if kind == "busy" else 0              # tasks ahead of the next one
        self.wait_min = 0.0
        if kind in ("limited", "weekly"):
            self.wait_min = max(0.0, (detail - moment.timestamp()) / 60)

    def start_minutes(self):
        """Minutes until this lane takes its next task (to pick the earliest lane)."""
        return self.wait_min + self.ahead * self.minutes

    def place(self, number):
        """-> the label of the next task on this lane, and puts it there."""
        if self.last is None and self.kind == "idle":
            label = {"text": PREFIX + "Next", "time": None}
        elif self.last is None:
            what = "usage limit" if self.kind == "limited" else "weekly limit"
            t = _clock(self.detail, self.moment)
            label = {"text": "%safter %s (%s)" % (PREFIX, t["text"], what), "time": t,
                     "before": PREFIX + "after ", "after": " (%s)" % what}
        else:
            label = {"text": "%safter T-%d (~%d min)" % (PREFIX, self.last, round(self.start_minutes())), "time": None}
        self.last, self.ahead = number, self.ahead + 1
        return label


RANK = {"idle": 0, "busy": 0, "limited": 1, "weekly": 1}
QUIET = (("paused", "paused"), ("silent", "runner silent"))
QUIET_TEXTS = ("paused", "runner silent", "no runner watching")   # labels that predict nothing, only say why


def quiet(label):
    """The reason of a label that predicts nothing ("paused", "runner silent", "no runner watching"), else None."""
    text = (label or {}).get("text") or ""
    reason = text[len(PREFIX):] if text.startswith(PREFIX) else ""
    return reason if reason in QUIET_TEXTS else None


def _lane(db, project, account_id, rows, moment):
    """The person's lane -> Lane, or a label text when none of their runners is watching."""
    mine = [r for r in rows if r["account_id"] == account_id]
    states = [runner_state(r, moment) for r in mine]
    minutes = median_minutes(db, project, account_id)
    watching = [Lane(k, d, minutes, moment) for k, d in states if k in RANK]
    if watching:
        return min(watching, key=lambda lane: lane.start_minutes())
    kinds = {k for k, _ in states}
    for kind, text in QUIET:
        if kind in kinds:
            return PREFIX + text
    return PREFIX + "no runner watching"


def _key(row):
    """take_next's order (tasks._order) for one row."""
    return (tasks.TAKE_ORDER.index(row["status"]), row["priority"] is None, row["priority"] or 0,
            row["rank"] is None, row["rank"] or 0, row["number"])


def labels(db, project, moment):
    """{task number: {"text", "time"}} for the project's tasks a runner can still take (see the module docstring)."""
    from . import accounts
    runner_rows = runners.for_project(db, project["id"])
    open_rows = db.query("SELECT DISTINCT assignee_id FROM project_task WHERE project_id = ? AND status IN (%s)"
                         " AND assignee_id IS NOT NULL" % ", ".join("?" * len(tasks.TAKE_ORDER)),
                         (project["id"],) + tasks.TAKE_ORDER)
    people = {r["assignee_id"] for r in open_rows} | {r["account_id"] for r in runner_rows}
    out, quiet, lanes, pool = {}, {}, {}, {}
    for account_id in sorted(people):
        account = accounts.get(db, account_id)
        if account is None:
            continue
        lane = _lane(db, project, account_id, runner_rows, moment)
        for row, reason in tasks.candidates(db, project, account, None, moment):
            if reason is not None:
                if isinstance(lane, Lane):
                    pool.setdefault(row["number"], (row, []))[1].append(account_id)
            elif isinstance(lane, Lane):
                out[row["number"]] = lane.place(row["number"])
            else:
                quiet[row["number"]] = {"text": lane, "time": None}
        if isinstance(lane, Lane):
            lanes[account_id] = lane
    for row, takers in sorted(pool.values(), key=lambda p: _key(p[0])):
        if row["number"] not in out:
            best = min(takers, key=lambda a: (lanes[a].start_minutes(), a))
            out[row["number"]] = lanes[best].place(row["number"])
    for number, label in quiet.items():
        out.setdefault(number, label)
    for row in db.query("SELECT * FROM project_task WHERE project_id = ? AND assignee_id IS NULL AND status IN (%s)"
                        % ", ".join("?" * len(tasks.TAKE_ORDER)), (project["id"],) + tasks.TAKE_ORDER):
        if not tasks.claim_live(row, moment) and not _waits(db, project, row):   # no watching runner can take it now
            out.setdefault(row["number"], {"text": PREFIX + "no runner watching", "time": None})
    return out


def _waits(db, project, row):
    deps = tasks.depends_of(row)
    if not deps:
        return False
    done = {r["number"] for r in db.query("SELECT number FROM project_task WHERE project_id = ? AND status = 'done'",
                                          (project["id"],))}
    return any(d not in done for d in deps)
