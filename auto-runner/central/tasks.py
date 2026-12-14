"""Central tasks: the single source of what each person's runner should do next (decision record 0007, step 4).

A task belongs to a project and is **assigned to one person**, or to nobody (the project's **pool**). People add tasks
for themselves or for the pool; admins add them for anyone. Every member sees every task of the project.

Life of a task (`status`):
  open --claim--> planning --plan posted--> plan_review --approve--> approved --claim--> building --report done--> done
                      ^                        | request changes             ^                       |
                      +---- changes_requested <+         reject --> rejected  +-- report stopped ----+ (claim released)
A merge the supervisor records (`supervisor.merge.done`) also makes the task `done`.

**Pool.** A runner takes its own person's tasks first, then the pool: unassigned tasks, and other members' tasks whose
person has no active runner (no beat within runners.SILENT_AFTER) or whose claim expired. Taking one from the pool makes
that runner's person the assignee (`task.take` audit row). On the task page a developer or above can **Take it**; the
assignee, a manager or above, and the supervisor (API) can **Release** the claim or **Reassign** the task (to a member or
back to the pool).
A task typed in the terminal (`/auto-runner:auto <task>`, plan approved there) is recorded straight as `queued` (its run has not started; the first heartbeat without a state makes it `building`);
a plan proposed from the terminal (`"approval": "page"`) is recorded as `plan_review`, claimed, and approved on the page.

**Claims.** A runner takes its person's next task with `POST /api/v1/tasks/next` and gets a claim id; only that claim
may post a plan, beat or report. A claim stays alive while its runner sends a heartbeat (or any task call) within
CLAIM_TTL, and while its plan waits for a person (`plan_review`): waiting for a person never expires a claim. A silent
claim expires and the task can be taken again. When a claim is released or the task reassigned, the runner gets 409 on
its next call and stops that task.

**Plan approval.** The plan (`plan`, the plan text; `items`, the queue items) is approved, sent back with a comment, or
rejected on the task page by the assignee or a project manager, owner or admin.

The task API takes personal tokens only (a task is someone's), with the project named as for every call.
"""
import datetime
import json
import math
import re
import secrets

from flask import Blueprint, abort, g, jsonify, make_response, redirect, render_template, request, url_for

from . import accounts, audit, auth, frictions, identities, notifications, org, projects, sessions, tokens, ui
from .access import project_access
from .db import get_db, schema_missing

bp = Blueprint("tasks", __name__)

CLAIM_TTL = datetime.timedelta(hours=2)
STATUSES = ("open", "planning", "plan_review", "changes_requested", "approved", "queued", "building", "done", "done_elsewhere", "closed", "rejected")
FINISHED = ("done", "done_elsewhere", "closed", "rejected")    # nothing more happens to these
RUNNER_SIDE = ("planning", "changes_requested", "approved", "building")   # a silent claim on these expires
TAKE_ORDER = ("approved", "building", "changes_requested", "planning", "open")
APPROVER_ROLE = "manager"            # besides the assignee: managers, owners and admins approve plans
ASSIGNER_ROLE = "owner"              # Project Managers (and a department's Delivery Managers, org.py) and admins add
                                     # tasks for other members
MAX_TITLE, MAX_TEXT, MAX_PLAN = 200, 20000, 200000
DESCRIBE = {"open": "open", "planning": "planning", "plan_review": "plan waiting for approval",
            "changes_requested": "changes requested", "approved": "approved, waiting to be built", "queued": "queued: waits for its run to start",
            "building": "building",
            "done": "done", "done_elsewhere": "done elsewhere", "closed": "closed, not done", "rejected": "rejected"}


class TaskError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _at(moment):
    return sessions.iso(moment)


def _text(value, limit, what, required=False):
    text = (value or "").strip() if isinstance(value, str) else ""
    if required and not text:
        raise TaskError("%s is required" % what)
    if len(text) > limit:
        raise TaskError("%s is longer than %d characters" % (what, limit))
    return text


MAX_TITLE_SHOWN = 70
_EDGE = "#:;,-–—|/\\*_~"                  # stray punctuation at either end (a full stop is kept for the chatter test)
_PAIRS = {"(": ")", "[": "]", "{": "}", "“": "”"}
_CHATTER = re.compile(r"^(I\s|(I'm|I’m|Let me|Now I|Sure|Okay)\b)", re.IGNORECASE)
_GENERIC = {"ui", "ux", "fix", "fixes", "update", "updates", "change", "changes", "task", "issue", "bug", "bugs", "misc",
            "stuff", "todo", "test", "tests", "work", "wip", "improve", "improvements", "feature", "cleanup", "refactor",
            "the", "a", "an", "and", "of", "for", "to"}


def _strip_edges(text, keep_dot=False):
    """Trim spaces, stray punctuation, replacement characters and unbalanced quotes or brackets at both ends."""
    text = " ".join(text.replace("�", " ").split())
    edge = _EDGE if keep_dot else _EDGE + ".!"
    while text:
        before = text
        text = text.strip(" " + _EDGE).rstrip(" " + edge)
        if text[:1] == '"' and text.count('"') % 2:
            text = text[1:]
        if text[-1:] == '"' and text.count('"') % 2:
            text = text[:-1]
        for opener, closer in _PAIRS.items():
            if text[:1] == opener and text.count(opener) > text.count(closer):
                text = text[1:]
            if text[-1:] == closer and text.count(closer) > text.count(opener):
                text = text[:-1]
        if text == before:
            break
    return text


def clean_title(value):
    """The one rule for a task's title, whoever adds it -> (title, warnings); raises TaskError with the reason.
    Trims the edges, capitalises the first letter, refuses over MAX_TITLE_SHOWN characters and agent chatter, and warns
    on a title of fewer than three words or only generic ones."""
    text = " ".join(value.split()) if isinstance(value, str) else ""
    base = _strip_edges(text, keep_dot=True)
    if not base:
        raise TaskError("the title is required")
    if _CHATTER.match(base) or (len(base.split()) >= 6 and base.endswith(".")):
        raise TaskError("the title reads like an agent's chatter; name the task in a few words and put the detail in the description")
    title = _strip_edges(base)
    if not title:
        raise TaskError("the title is required")
    title = title[0].upper() + title[1:]
    if len(title) > MAX_TITLE_SHOWN:
        raise TaskError("the title is longer than %d characters; put the detail in the description" % MAX_TITLE_SHOWN)
    words = title.split()
    warnings = []
    if all(w.strip(".,:;!?()").lower() in _GENERIC for w in words):
        warnings.append("the title uses only generic words; say what changes and where")
    elif len(words) < 3:
        warnings.append("the title is under three words; a few more help people tell tasks apart")
    return title, warnings


def title_warnings(value):
    """The warnings of clean_title for a title it accepts; [] for one it refuses (create and edit say why)."""
    try:
        return clean_title(value)[1]
    except TaskError:
        return []


def claim_live(row, moment):
    """True while the task's claim holds: a plan waiting for a person, or a heartbeat within CLAIM_TTL."""
    if not row["claim_id"]:
        return False
    if row["status"] in ("plan_review", "queued"):
        return True                                        # waiting for a person or for its run to start
    beat = sessions.parse_iso(row["heartbeat_at"]) if row["heartbeat_at"] else None
    return beat is not None and moment - beat < CLAIM_TTL


def get(db, project_id, number):
    return db.query_one("SELECT t.*, a.email AS assignee_email FROM project_task t LEFT JOIN account a ON a.id = t.assignee_id"
                        " WHERE t.project_id = ? AND t.number = ?", (project_id, number))


def for_project(db, project_id):
    return db.query("SELECT t.*, a.email AS assignee_email FROM project_task t LEFT JOIN account a ON a.id = t.assignee_id"
                    " WHERE t.project_id = ? ORDER BY t.number DESC", (project_id,))


def _can_run(db, project, account):
    if account["role"] == accounts.SUPERVISOR:             # a supervisor never runs tasks
        return False
    return projects.allows(projects.effective_role(db, project, account), "developer")


MAX_SOURCE = 500
MAX_DEPENDS = 50


def parse_priority(value):
    """The priority as an integer (lower is more urgent) or None when unset. Accepts an int or a numeric string."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise TaskError("the priority is a whole number")
    try:
        number = int(value.strip() if isinstance(value, str) else value)
    except ValueError:
        raise TaskError("the priority is a whole number")
    if abs(number) > 1000000:
        raise TaskError("the priority is a whole number between -1000000 and 1000000")
    return number


def task_ref(n):
    """How a task is named for people: 31 -> "T-31" (URLs, the API and slugs keep the bare number)."""
    return "T-%d" % n


def parse_task_ref(text):
    """A task number from "T-31", "t-31", "#31", "31" or the int 31 -> int, or None when it is not one."""
    if isinstance(text, bool):
        return None
    if isinstance(text, int):
        return text if text >= 0 else None
    if not isinstance(text, str):
        return None
    body = text.strip()
    if body[:1] == "#":
        body = body[1:]
    elif body[:2].lower() == "t-":
        body = body[2:]
    body = body.strip()
    return int(body) if body.isascii() and body.isdigit() else None


def parse_depends(value):
    """The task numbers a task waits for, as a sorted list without repeats; [] when unset. Accepts a list of ints or a
    string such as "3, 4" (the form)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return []
    if isinstance(value, str):
        parts = [p for p in re.split(r"[\s,;]+", value.strip()) if p]
    elif isinstance(value, list):
        parts = value
    else:
        raise TaskError("depends_on is a list of task numbers")
    numbers = set()
    for part in parts:
        n = parse_task_ref(part)
        if n is None:
            raise TaskError("depends_on is a list of task numbers; %r is not one" % (part,))
        numbers.add(n)
    if len(numbers) > MAX_DEPENDS:
        raise TaskError("a task depends on at most %d others" % MAX_DEPENDS)
    return sorted(numbers)


def duplicate_note(n):
    """The reason a duplicate is closed with."""
    return f"Duplicate of T-{n}"


def parse_link(value, what):
    """A task number from an int or a string such as "3" or "#3" -> int, or None when unset."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    n = parse_task_ref(value)
    if n is None:
        raise TaskError("%s is a task number" % what)
    return n


def check_links(db, project, own, follow_up_of, duplicate_of, depends):
    """Each linked number must be another task of this project (`own` is this task's number); a refusal names it."""
    wanted = [(n, what) for n, what in ((follow_up_of, "follow_up_of"), (duplicate_of, "duplicate_of")) if n is not None]
    wanted += [(n, "depends_on") for n in depends]
    if not wanted:
        return
    known = {r["number"] for r in db.query("SELECT number FROM project_task WHERE project_id = ?", (project["id"],))}
    for n, what in wanted:
        if n == own:
            raise TaskError("a task cannot depend on itself (%s)" % task_ref(n) if what == "depends_on"
                            else "a task cannot be linked to itself (%s: %s)" % (what, task_ref(n)))
        if n not in known:
            raise TaskError("no such task to depend on: %s" % task_ref(n) if what == "depends_on"
                            else "no such task in this project for %s: %s" % (what, task_ref(n)))


def depends_of(row):
    """The task numbers of `row`'s depends_on (stored as JSON text); [] when none or unreadable."""
    try:
        value = json.loads(row["depends_on"]) if row["depends_on"] else []
    except ValueError:
        return []
    return [n for n in value if isinstance(n, int)] if isinstance(value, list) else []


def can_assign(db, project, account):
    """May `account` add a task for another member of `project`? Admins, its Project Managers and the Delivery Managers
    of its department (who act as its Project Manager)."""
    return account["role"] == projects.ADMIN or projects.allows(projects.effective_role(db, project, account), ASSIGNER_ROLE)


def create(db, project, by, assignee, title, description, moment, status="open", plan="", items="", runner=None,
           priority=None, depends_on=None, source=None, as_stage=False, follow_up_of=None, duplicate_of=None,
           due_on=None, labels=None, est=None, commit=True):
    """Add a task and commit (`commit` False: leave the commit, and a rollback, to the caller, as one transaction for
    several tasks; requirements.propose_backlog) -> its row. People add tasks for themselves; Project Managers, the project's Delivery
    Managers and admins (ASSIGNER_ROLE) also for any member who can run runners.
    `priority` (an integer, lower is more urgent) and `depends_on` (task numbers of this project) are optional, and so are
    `due_on`, `labels` and `est` (taskplan.py).
    A supervisor (decision record 0010, 6a) adds tasks for a member who can run runners, and only with `source`: what
    the task traces to (a review, a plan's "Needs a person", a failing check, a person's request). It never invents scope.
    `assignee` None puts the task in the project's pool: the first runner of a developer or above takes it (take_next).
    Anyone who may add tasks (a developer or above, an admin, the supervisor) may add one to the pool."""
    title = clean_title(title)[0]
    description = _text(description, MAX_TEXT, "the description")
    if by["role"] == accounts.SUPERVISOR or as_stage:      # the Supervise stage (decision 0012, Phase 8) adds like it
        source = _text(source, MAX_SOURCE, "what the task comes from (source)", required=True)
        description = ((description + "\n\n") if description else "") + "From: " + source
        if len(description) > MAX_TEXT:
            raise TaskError("the description is longer than %d characters" % MAX_TEXT)
    elif assignee is None:
        if not (_can_run(db, project, by) or by["role"] == projects.ADMIN):
            raise TaskError("only a developer or above adds a task to the pool", 403)
    elif assignee["id"] != by["id"] and not can_assign(db, project, by):
        # A manager or above gives work to an agent directly (MCP pivot, phase 4).
        if not (accounts.is_agent(assignee) and projects.allows(projects.effective_role(db, project, by), APPROVER_ROLE)):
            raise TaskError("only a Project Manager, Delivery Manager or admin adds tasks for someone else "
                            "(a manager or above may for an agent)", 403)
    if assignee is not None and not _can_run(db, project, assignee):
        raise TaskError("%s is not a developer or above in this project, so no runner of theirs can take it" % assignee["email"])
    if assignee is None and runner:
        raise TaskError("a task a runner holds has an assignee")
    priority, depends = parse_priority(priority), parse_depends(depends_on)
    from . import taskplan                                 # it imports this module
    planned = {k: taskplan.stored(k, v) for k, v in
               taskplan.clean({"due_on": due_on, "labels": labels, "est": est}).items() if v}
    follow_up, duplicate = parse_link(follow_up_of, "follow_up_of"), parse_link(duplicate_of, "duplicate_of")
    if duplicate is not None and (status != "open" or runner):
        raise TaskError("only an open task is added as a duplicate")
    at = _at(moment)
    for _ in range(3):                                     # the number is per project; a clash just takes the next one
        number = (db.query_one("SELECT MAX(number) AS n FROM project_task WHERE project_id = ?", (project["id"],))["n"] or 0) + 1
        check_links(db, project, number, follow_up, duplicate, depends)
        claim = secrets.token_urlsafe(16) if runner else None
        note = duplicate_note(duplicate) if duplicate is not None else None
        if not commit:                                     # a clash undoes only this insert, not the caller's work
            db.savepoint("task_number")
        try:
            db.execute("INSERT INTO project_task (id, project_id, number, title, description, assignee_id, created_by, "
                       "status, plan, items, claim_id, claim_runner, heartbeat_at, created_at, updated_at, priority, depends_on, "
                       "follow_up_of, duplicate_of, note) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (secrets.token_hex(16), project["id"], number, title, description,
                        assignee["id"] if assignee else None, by["id"],
                        "closed" if duplicate is not None else status, plan or None, items or None, claim, runner,
                        at if runner else None, at, at,
                        priority, json.dumps(depends) if depends else None, follow_up, duplicate, note))
            if planned:                                    # only when given, so adding works before init-db
                db.execute("UPDATE project_task SET %s WHERE project_id = ? AND number = ?"
                           % ", ".join("%s = ?" % k for k in planned), tuple(planned.values()) + (project["id"], number))
        except Exception as exc:
            if commit:
                db.rollback()
            else:
                db.execute("ROLLBACK TO SAVEPOINT task_number")
                db.execute("RELEASE SAVEPOINT task_number")
            if schema_missing(exc):
                raise
            continue
        if not commit:
            db.execute("RELEASE SAVEPOINT task_number")
        if duplicate is not None:
            audit.record(db, "task.close", at, account_id=by["id"], project_id=project["id"],
                         detail={"number": number, "reason": note, "as": "closed"})
        if commit:
            db.commit()
        return get(db, project["id"], number)
    raise TaskError("could not number the task; try again", 409)


def _order(rows):
    """By status (TAKE_ORDER), then priority (lower first, unset last), rank (unset last) and number."""
    return sorted(rows, key=lambda r: (TAKE_ORDER.index(r["status"]), r["priority"] is None, r["priority"] or 0,
                                       r["rank"] is None, r["rank"] or 0, r["number"]))


def pool_reason(db, project, row, account, moment):
    """Why `account`'s runner may take `row` from the pool -> "unassigned", "no active runner" (its person has no runner
    that beat within runners.SILENT_AFTER), "claim expired" (its runner went quiet), or None when it may not."""
    from . import runners                                   # runners does not import this module; kept local anyway
    if row["assignee_id"] == account["id"]:
        return None
    if row["assignee_id"] is None:
        return "unassigned"
    if accounts.is_agent(accounts.get(db, row["assignee_id"])):   # a task given to an agent waits for that agent
        return None
    if not runners.watcher_active(db, project["id"], row["assignee_id"], moment):
        return "no active runner"
    if row["claim_id"] and not claim_live(row, moment):
        return "claim expired"
    return None


PLAN_STATUSES = ("changes_requested", "planning", "open")


def candidates(db, project, account, runner, moment, plans_only=False):
    """The tasks `account`'s `runner` could claim now, in the order take_next tries them -> [(row, pool reason or None)].
    Read-only (picktime estimates from it too). Own tasks first; then the project's pool (decision: shared task pool):
    unassigned tasks, and other members' tasks whose person has no active runner or whose claim expired (pool_reason);
    only a developer or above takes from the pool. Order within each group: approved (build it), building (resume),
    changes requested, planning, open; within each status by priority (lower first, unset last), then rank (unset last),
    then number. A task is left out while a task it depends on is not done, and while another runner (any runner when
    `runner` is None) holds a live claim on it. `plans_only` (a runner keeping headroom for its person, central task
    #34) lists only tasks to plan."""
    wanted = PLAN_STATUSES if plans_only else TAKE_ORDER
    rows = db.query("SELECT * FROM project_task WHERE project_id = ? AND status IN (%s) ORDER BY number"
                    % ", ".join("?" * len(wanted)), (project["id"],) + wanted)
    own = _order([r for r in rows if r["assignee_id"] == account["id"]])
    pool = []
    if _can_run(db, project, account) and not accounts.is_agent(account):     # agents work only on tasks given to them
        for r in _order([r for r in rows if r["assignee_id"] != account["id"]]):
            reason = pool_reason(db, project, r, account, moment)
            if reason:
                pool.append((r, reason))
    waiting = {n for r in own + [p[0] for p in pool] for n in depends_of(r)}
    unfinished = set()
    if waiting:
        unfinished = {r["number"] for r in db.query("SELECT number, status FROM project_task WHERE project_id = ?",
                                                    (project["id"],)) if r["number"] in waiting and r["status"] not in ("done", "done_elsewhere")}
    out = []
    for row, reason in [(r, None) for r in own] + pool:
        if unfinished and unfinished.intersection(depends_of(row)):
            continue                                       # waits for a task that is not done
        if claim_live(row, moment) and (runner is None or row["claim_runner"] != runner):
            continue                                       # another runner holds it
        out.append((row, reason))
    return out


def take_next(db, project, account, runner, moment, plans_only=False, number=None):
    """Claim the account's next task in this project for `runner` and commit -> (row, claim id) or (None, None): the
    first of `candidates` (their order and rules) that it can claim; with `number`, only that task, by the same rules.
    Taking one from the pool makes the account its assignee and writes a `task.take` audit row (from, to, reason)."""
    at = _at(moment)
    for row, reason in candidates(db, project, account, runner, moment, plans_only):
        if number is not None and row["number"] != number:
            continue
        status = row["status"]
        claim = secrets.token_urlsafe(16)
        new_status = {"open": "planning", "approved": "building"}.get(status, status)
        same_owner = "assignee_id IS NULL" if row["assignee_id"] is None else "assignee_id = ?"
        cur = db.execute("UPDATE project_task SET claim_id = ?, claim_runner = ?, heartbeat_at = ?, status = ?,"
                         " assignee_id = ?,"
                         " note = CASE WHEN ? = 'building' AND ? <> 'building' THEN NULL ELSE note END,"
                         " updated_at = ? WHERE id = ? AND status = ? AND " + same_owner +
                         " AND (claim_id IS NULL OR claim_id = ? OR heartbeat_at IS NULL"
                         " OR heartbeat_at < ? OR claim_runner = ?)",
                         (claim, runner, at, new_status, account["id"], new_status, status, at, row["id"], status)
                         + ((row["assignee_id"],) if row["assignee_id"] is not None else ())
                         + (row["claim_id"] or "", _at(moment - CLAIM_TTL), runner))
        if cur.rowcount == 1:
            if reason:
                previous = accounts.get(db, row["assignee_id"]) if row["assignee_id"] else None
                audit.record(db, "task.take", at, account_id=account["id"], project_id=project["id"],
                             detail={"number": row["number"], "from": previous["email"] if previous else None,
                                     "to": account["email"], "reason": reason, "runner": runner, "via": "runner"})
            db.commit()
            return get(db, project["id"], row["number"]), claim
    db.commit()
    return None, None


def _held(db, project, number, claim, moment):
    row = get(db, project["id"], number)
    if row is None:
        raise TaskError("no such task", 404)
    if not claim or row["claim_id"] != claim or not claim_live(row, moment):
        raise TaskError("this runner no longer holds task %d (released, reassigned or expired): stop working on it" % number, 409)
    return row


MAX_WAIT_NOTE = 300


PHASES = ("starting", "agent", "tests", "checks", "push", "pr", "done")
PHASE_LABELS = (("starting", "Starting"), ("agent", "Agent working"), ("tests", "Tests"), ("checks", "Checks"),
                ("push", "Push"), ("pr", "Pull request"), ("done", "Done"))
PROGRESS_ITEM = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,39}$")
MAX_STEP = 120


def clean_progress(value):
    """The live step a runner sends with its heartbeat (task #37) -> {item, phase, step, step_at} or raise TaskError.
    `phase` is one of PHASES; `step` is a short label (at most MAX_STEP characters, control characters removed and
    secret-looking strings redacted, like events); `item` a queue item id or empty; `step_at` an ISO time or empty."""
    if not isinstance(value, dict):
        raise TaskError("progress must be an object")
    phase = value.get("phase")
    if phase not in PHASES:
        raise TaskError("progress.phase is one of %s" % ", ".join(PHASES))
    item = value.get("item") or ""
    if not isinstance(item, str) or (item and not PROGRESS_ITEM.match(item)):
        raise TaskError("progress.item must be a queue item id")
    step = value.get("step") or ""
    if not isinstance(step, str):
        raise TaskError("progress.step must be text")
    from .ingest import redact_text
    step = redact_text(re.sub(r"[\x00-\x1f\x7f]+", " ", step)).strip()[:MAX_STEP]
    step_at = value.get("step_at") or ""
    if not isinstance(step_at, str) or len(step_at) > 40:
        raise TaskError("progress.step_at must be an ISO time")
    if step_at:
        try:
            parsed = datetime.datetime.fromisoformat(step_at.replace("Z", "+00:00"))
        except ValueError:
            raise TaskError("progress.step_at must be an ISO time") from None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        step_at = sessions.iso(parsed)                    # one format, so the page's times always read it
    return {"item": item, "phase": phase, "step": step, "step_at": step_at}


def progress_of(row):
    """The task's latest live step as stored, or None."""
    try:
        data = json.loads(row["progress"]) if row["progress"] else None
    except (ValueError, TypeError, KeyError, IndexError):
        return None
    if not isinstance(data, dict):
        return None
    return dict(data, at=row["progress_at"])


def beat(db, project, number, claim, moment, state=None, note=None, progress=None):
    """Keep the claim alive. `state` "queued" moves an approved or building task to queued; "building" (or no state on
    a queued task) moves queued to building. `note` (at most MAX_WAIT_NOTE characters) says why a queued task waits; it is
    kept only while the task is queued and cleared when it moves to building. `progress` (task #37): the run's latest
    live step (`clean_progress`); only the latest is kept."""
    row = _held(db, project, number, claim, moment)
    live_step = clean_progress(progress) if progress is not None else None
    if state not in (None, "queued", "building"):
        raise TaskError('state is "queued" or "building"')
    if note is not None and not isinstance(note, str):
        raise TaskError("the note must be text")
    note = (note or "").strip()
    if len(note) > MAX_WAIT_NOTE:
        raise TaskError("the note is at most %d characters" % MAX_WAIT_NOTE)
    status = row["status"]
    if state == "queued" and status in ("approved", "building"):
        status = "queued"
    elif status == "queued" and state in (None, "building"):
        status = "building"
    kept = row["note"]
    if status == "building" and row["status"] == "queued":
        kept = None                                         # it started: the waiting note is stale
    elif status == "queued" and note:
        kept = note
    db.execute("UPDATE project_task SET heartbeat_at = ?, status = ?, note = ?, updated_at = ? WHERE id = ?",
               (_at(moment), status, kept, _at(moment) if status != row["status"] else row["updated_at"], row["id"]))
    if live_step is not None:
        db.execute("UPDATE project_task SET progress = ?, progress_at = ? WHERE id = ?",
                   (json.dumps(live_step, sort_keys=True), _at(moment), row["id"]))
    db.commit()
    return get(db, project["id"], number)


# ---------- what a task cost (central task #34): facts sent with plan posts and reports, merged per task ----------

MAX_FACTS = 64 * 1024
SUMMED = ("cost_usd", "duration_s", "attempts", "window_points", "test_seconds",   # test_seconds: MCP pivot phase 2
          "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")  # the timesheet (timesheet.py)


def clean_facts(value):
    """A report's or plan post's `facts` -> the dict, or None when not sent. 400 when it is not an object or its JSON is
    over MAX_FACTS bytes."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise TaskError("facts must be an object")
    if len(json.dumps(value)) > MAX_FACTS:
        raise TaskError("facts are over %d KB" % (MAX_FACTS // 1024))
    return value


def facts_of(row):
    """The task's stored facts ({} when none or unreadable)."""
    try:
        data = json.loads(row.get("facts") or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def merge_facts(stored, new):
    """`new` merged into `stored`: the SUMMED keys add up (a missing or null side counts as nothing; both null stays
    null), `runs` counts the merges, every other key is replaced by the newest."""
    out = dict(stored)
    for key, value in new.items():
        if key in SUMMED:
            a, b = stored.get(key), value
            if _number(a) or _number(b):
                total = (a if _number(a) else 0) + (b if _number(b) else 0)
                out[key] = round(total, 4) if isinstance(total, float) else total
            else:
                out[key] = None
        elif key != "runs":
            out[key] = value
    out["runs"] = int(stored.get("runs") or 0) + 1
    return out


def size_of(items):
    """S for 1-2 queue items, M for 3-5, L for 6 or more (None for none)."""
    from . import runs as _runs
    n = len(_runs.parse_items(items or ""))
    return None if n == 0 else "S" if n <= 2 else "M" if n <= 5 else "L"


def _store_facts(db, row, facts, extra=None):
    if facts is None and not extra:
        return
    merged = merge_facts(facts_of(row), facts) if facts is not None else facts_of(row)
    merged.update(extra or {})
    text = json.dumps(merged)
    if len(text) > MAX_FACTS:
        raise TaskError("facts are over %d KB" % (MAX_FACTS // 1024))
    db.execute("UPDATE project_task SET facts = ? WHERE id = ?", (text, row["id"]))


def _median(values):
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


SIMILAR_MIN = 3


def similar(db, project, row):
    """-> "Similar tasks took ~X min and ~Y% of a 5-hour window" from the medians over the project's other done tasks
    of the same size, "Not enough done tasks yet" under SIMILAR_MIN, or None when the task has no size."""
    size = facts_of(row).get("size")
    if size not in ("S", "M", "L"):
        return None
    durations, points = [], []
    for r in db.query("SELECT number, facts FROM project_task WHERE project_id = ? AND status = 'done' AND number <> ?",
                      (project["id"], row["number"])):
        f = facts_of(r)
        if f.get("size") != size:
            continue
        if _number(f.get("duration_s")):
            durations.append(f["duration_s"])
        if _number(f.get("window_points")):
            points.append(f["window_points"])
    if len(durations) < SIMILAR_MIN:
        return "Not enough done tasks of size %s yet to compare" % size
    text = "Similar tasks (size %s) took ~%d min" % (size, round(_median(durations) / 60))
    if len(points) >= SIMILAR_MIN:
        text += " and ~%g%% of a 5-hour window" % round(_median(points), 1)
    return text


def cost_view(db, project, row):
    """The task page's cost line -> None when nothing was recorded, else {"text", "similar"}."""
    f = facts_of(row)
    parts = []
    if _number(f.get("cost_usd")):
        parts.append("$%.2f" % f["cost_usd"])
    if _number(f.get("duration_s")):
        parts.append("%d min" % round(f["duration_s"] / 60))
    if _number(f.get("window_points")):
        parts.append("%g points of the 5-hour window" % round(f["window_points"], 1))
    if _number(f.get("attempts")):
        parts.append("%d attempt%s" % (f["attempts"], "" if f["attempts"] == 1 else "s"))
    if f.get("size"):
        parts.append("size %s" % f["size"])
    sim = similar(db, project, row)
    if not parts and not sim:
        return None
    return {"text": " · ".join(parts) if parts else "Not recorded yet", "similar": sim}


def post_plan(db, project, number, claim, plan, items, moment, facts=None):
    row = _held(db, project, number, claim, moment)
    if row["status"] not in ("planning", "changes_requested"):
        raise TaskError("task %d is %s; a plan is posted while planning" % (number, row["status"]), 409)
    plan = _text(plan, MAX_PLAN, "the plan", required=True)
    items = _text(items, MAX_PLAN, "the items", required=True)
    facts = clean_facts(facts)
    size = size_of(items)
    _store_facts(db, row, facts, {"size": size} if size else None)
    db.execute("UPDATE project_task SET plan = ?, items = ?, status = 'plan_review', heartbeat_at = ?, updated_at = ?"
               " WHERE id = ?", (plan, items, _at(moment), _at(moment), row["id"]))
    notifications.resolve(db, notifications.task_key(project, number, "changes"), moment)
    notify_plan(db, project, row, moment)
    db.commit()
    return get(db, project["id"], number)


def notify_plan(db, project, row, moment):
    """A plan waits for approval: tell the assignee and the project's managers and owners. Does not commit."""
    who = [row["assignee_id"]] + notifications.members_with(db, project, APPROVER_ROLE)
    notifications.notify(db, who, project, "plan", notifications.task_text("plan", row),
                         notifications.task_link(project, row["number"]),
                         notifications.task_key(project, row["number"], "plan"), moment)


def notify_assigned(db, project, row, moment):
    """The task was given to `row["assignee_id"]` by someone else. Does not commit."""
    notifications.notify(db, [row["assignee_id"]], project, "assigned", notifications.task_text("assigned", row),
                         notifications.task_link(project, row["number"]),
                         notifications.task_key(project, row["number"], "assigned"), moment)


def report(db, project, number, claim, result, branch, pr_url, note, moment, facts=None):
    row = _held(db, project, number, claim, moment)
    if row["status"] not in ("building", "queued"):
        raise TaskError("task %d is %s; only a task being built is reported" % (number, row["status"]), 409)
    if result not in ("done", "stopped"):
        raise TaskError("result must be done or stopped")
    facts = clean_facts(facts)
    pr_url = pr_url if isinstance(pr_url, str) and pr_url.startswith("https://") else None
    # done ends the claim; stopped releases it too (the task goes back to approved, branch and pull request kept), so a
    # stalled task returns to the pool: its person's next runner, or another member's when theirs is not active, takes it
    db.execute("UPDATE project_task SET status = ?, branch = COALESCE(?, branch), pr_url = COALESCE(?, pr_url), note = ?,"
               " heartbeat_at = NULL, updated_at = ?, claim_id = NULL, claim_runner = NULL"
               " WHERE id = ?", ("done" if result == "done" else "approved", _text(branch, 300, "the branch") or None,
                                 pr_url, _text(note, 2000, "the note") or None, _at(moment), row["id"]))
    _store_facts(db, row, facts)
    if result == "done":
        frictions.task_ended(db, project, row, "done", row["assignee_id"], _at(moment))   # a drafted friction is fixed
        _record_time(db, project, row, None, moment)
    db.commit()
    return get(db, project["id"], number)


def manual(row):
    """True when a person ticked "manual" on the task: the supervisor leaves its plan to a person."""
    return bool(row.get("manual"))


def auto_mode(project, row):
    """The supervisor decides this task: its project is in auto mode and the task is not marked manual."""
    return projects.autonomy(project) == "auto" and not manual(row)


def set_manual(db, row, value):
    """Mark a task manual (True) or not; -> the value before. The caller audits and commits."""
    before = manual(row)
    db.execute("UPDATE project_task SET manual = ? WHERE id = ?", (1 if value else 0, row["id"]))
    return before


def can_decide(db, project, row, account, as_stage=False):
    """The assignee, a manager or above; in auto mode (auto_mode) also the supervisor without a membership, and a
    member acting as the Supervise stage (`as_stage`, decision record 0012 Phase 8)."""
    if (account["role"] == accounts.SUPERVISOR or as_stage) and auto_mode(project, row):
        return True
    if accounts.is_agent(account):                         # an agent never approves a plan, not even its own
        return False
    return row["assignee_id"] == account["id"] or projects.allows(projects.effective_role(db, project, account), APPROVER_ROLE)


def decide(db, project, row, account, decision, comment, moment, as_stage=False):
    if row["status"] != "plan_review":
        raise TaskError("task %d has no plan waiting for approval" % row["number"], 409)
    if not can_decide(db, project, row, account, as_stage):
        raise TaskError("only the assignee or a manager, owner or admin decides on a plan", 403)
    comment = _text(comment, MAX_TEXT, "the comment")
    if decision == "changes" and not comment:
        raise TaskError("say what should change")
    status = {"approve": "approved", "changes": "changes_requested", "reject": "rejected"}.get(decision)
    if status is None:
        raise TaskError("unknown decision")
    at = _at(moment)
    # approved/changes: the runner keeps its claim and gets CLAIM_TTL from now to come back; rejected: the claim ends
    db.execute("UPDATE project_task SET status = ?, decision_comment = ?, decided_by = ?, decided_at = ?, heartbeat_at = ?,"
               " updated_at = ?, claim_id = CASE WHEN ? = 'rejected' THEN NULL ELSE claim_id END WHERE id = ?",
               (status, comment or None, account["id"], at, at, at, status, row["id"]))
    notifications.resolve(db, notifications.task_key(project, row["number"], "plan"), moment)
    if status == "changes_requested":
        notifications.notify(db, [row["assignee_id"]], project, "changes", notifications.task_text("changes", row),
                             notifications.task_link(project, row["number"]),
                             notifications.task_key(project, row["number"], "changes"), moment)
        frictions.record(db, project, "plan_changes", "", at)      # a plan sent back is a friction (record 0011)
    if status == "rejected":
        frictions.task_ended(db, project, row, "rejected", account["id"], at)    # mutes a drafted friction (R9)
    from . import knowledge_derive                    # lazy: knowledge imports what imports this module
    knowledge_derive.plan_decision(db, project, row, account, status, comment, at, moment, by_gate=as_stage)
    db.commit()
    if status == "changes_requested":
        frictions.draft_safely(db, moment)
    return get(db, project["id"], row["number"])


CLOSABLE = ("open", "planning", "changes_requested", "approved", "queued")
MAX_CLOSE_REASON = 500


CLOSE_AS = ("closed", "done_elsewhere")


def _check_close(row, reason, as_, pr_url):
    """The checks of `close` that do not need the account -> (reason, link)."""
    if as_ not in CLOSE_AS:
        raise TaskError('as is "closed" or "done_elsewhere"')
    if row["status"] == "building":
        raise TaskError("task %d is being built: stop its runner first" % row["number"], 409)
    if row["status"] not in CLOSABLE:
        raise TaskError("task %d is already %s" % (row["number"], row["status"].replace("_", " ")), 409)
    reason = (reason or "").strip() if isinstance(reason, str) else ""
    if as_ == "closed" and not reason:
        raise TaskError("say why the task is closed")
    if len(reason) > MAX_CLOSE_REASON:
        raise TaskError("the reason is at most %d characters" % MAX_CLOSE_REASON)
    link = None
    if as_ == "done_elsewhere":
        link = pr_url.strip() if isinstance(pr_url, str) else ""
        if not link.startswith("https://") or len(link) <= len("https://") or len(link) > 500 or " " in link:
            raise TaskError("give the pull request link (https://...) where the work was done")
    return reason, link


def close(db, project, row, account, reason, moment, as_="closed", pr_url=None):
    """End a task that will not be built, with the claim cleared. `as_` "closed" (not done; needs a reason, kept in
    `note`) or "done_elsewhere" (done outside the runner; needs an https pull request link, kept in `pr_url`, and may
    carry a note). -> the reason (or note) text."""
    if not can_decide(db, project, row, account):
        raise TaskError("only the assignee or a manager, owner or admin closes a task", 403)
    reason, link = _check_close(row, reason, as_, pr_url)
    at = _at(moment)
    db.execute("UPDATE project_task SET status = ?, note = ?, pr_url = COALESCE(?, pr_url), claim_id = NULL,"
               " claim_runner = NULL, heartbeat_at = NULL, decided_by = ?, decided_at = ?, updated_at = ? WHERE id = ?",
               (as_, reason or None, link, account["id"], at, at, row["id"]))
    for kind in ("plan", "changes"):
        notifications.resolve(db, notifications.task_key(project, row["number"], kind), moment)
    # a drafted friction: done elsewhere is fixed, closed is muted (R9)
    frictions.task_ended(db, project, row, "done" if as_ == "done_elsewhere" else "rejected", account["id"], at)
    if as_ == "done_elsewhere":
        _record_time(db, project, row, account["id"], moment)
    return reason


def can_manage(db, project, row, account):
    """Release the claim or reassign the task: its assignee, a manager or above (admins included) and the supervisor.
    A pool task (no assignee) is managed by managers and above and the supervisor."""
    if account is None:
        return False
    if account["role"] == accounts.SUPERVISOR:
        return True
    if row["assignee_id"] is not None and row["assignee_id"] == account["id"]:
        return True
    return projects.allows(projects.effective_role(db, project, account), APPROVER_ROLE)


KEEP = object()                                            # edit: a field that was not given stays as it is
LINKS = ("follow_up_of", "duplicate_of", "depends_on")
PLANNING = ("priority", "due_on", "labels", "est")         # edit's planning values (taskplan.py)


def edit(db, project, row, account, title, description, moment, follow_up_of=KEEP, duplicate_of=KEEP, depends_on=KEEP,
         **planning):
    """Change a task's title, description, links and planning values (PLANNING). None leaves title and description alone;
    KEEP leaves a link alone, a planning value not given stays, an empty link or planning value clears it -> {"fields", "from", "to"} of what changed. Allowed by `can_manage`. Setting
    `duplicate_of` also closes the task as "closed" with the reason "Duplicate of T-N" (the change then has a "closed"
    key). Does not commit."""
    if not can_manage(db, project, row, account):
        raise TaskError("only the assignee or a manager, owner or admin edits a task", 403)
    new = {}
    if title is not None:
        new["title"] = clean_title(title)[0]
    if description is not None:
        new["description"] = _text(description, MAX_TEXT, "the description")
    old = {"title": row["title"], "description": row["description"] or "", "follow_up_of": row["follow_up_of"],
           "duplicate_of": row["duplicate_of"], "depends_on": depends_of(row)}
    if follow_up_of is not KEEP:
        new["follow_up_of"] = parse_link(follow_up_of, "follow_up_of")
    if duplicate_of is not KEEP:
        new["duplicate_of"] = parse_link(duplicate_of, "duplicate_of")
    if depends_on is not KEEP:
        new["depends_on"] = parse_depends(depends_on)
    from . import taskplan
    old.update(taskplan.of(row))
    new.update(taskplan.clean(planning))
    changed = [f for f in ("title", "description") + LINKS + ("priority", "due_on", "labels", "est_minutes")
               if f in new and new[f] != old[f]]
    if not changed:
        raise TaskError("nothing to change")
    check_links(db, project, row["number"], new.get("follow_up_of"), new.get("duplicate_of") if "duplicate_of" in changed else None,
                new.get("depends_on", []) if "depends_on" in changed else [])
    sets, values = [], []
    for f in changed:
        sets.append("%s = ?" % f)
        values.append((json.dumps(new[f]) if new[f] else None) if f == "depends_on" else taskplan.stored(f, new[f]))
    change = {"fields": changed, "from": {f: old[f] for f in changed}, "to": {f: new[f] for f in changed}}
    if new.get("duplicate_of") is not None and "duplicate_of" in changed:
        change["closed"] = close(db, project, row, account, duplicate_note(new["duplicate_of"]), moment)
    db.execute("UPDATE project_task SET %s, updated_at = ? WHERE id = ?" % ", ".join(sets),
               tuple(values) + (_at(moment), row["id"]))
    return change


def _audit_edit(db, project, account, number, change, moment, via=None):
    detail = {"number": number, **change}
    closed = detail.pop("closed", None)
    if via:
        detail["via"] = via
    audit.record(db, "task.edit", _at(moment), account_id=account["id"], project_id=project["id"], detail=detail)
    if closed:
        close_detail = {"number": number, "reason": closed, "as": "closed", **({"via": via} if via else {})}
        audit.record(db, "task.close", _at(moment), account_id=account["id"], project_id=project["id"], detail=close_detail)


def can_take(db, project, row, account, moment):
    """"Take it" on the task page: a developer or above takes a task that is not theirs, not finished, and that no
    runner holds right now (a live claim is released by its assignee or a manager first)."""
    return (row["status"] not in FINISHED and row["assignee_id"] != account["id"]
            and not claim_live(row, moment) and _can_run(db, project, account))


def release(db, project, row, assignee, moment, pool=False):
    """End the claim (and, with `assignee`, give the task to someone else; with `pool`, to nobody: back to the pool).
    Work in progress goes back to the step it was at: planning -> open, building -> approved. Branch and pull request
    are kept. Commits."""
    at = _at(moment)
    reassigned = assignee is not None or pool
    status = {"planning": "open", "building": "approved", "queued": "approved"}.get(row["status"], row["status"])
    if reassigned and status in ("plan_review", "changes_requested"):
        status = "open"                                     # a new person plans it afresh
    owner = None if pool else (assignee["id"] if assignee else row["assignee_id"])
    db.execute("UPDATE project_task SET claim_id = NULL, claim_runner = NULL, heartbeat_at = NULL, status = ?,"
               " note = CASE WHEN ? = 'queued' THEN NULL ELSE note END, assignee_id = ?, updated_at = ? WHERE id = ?",
               (status, row["status"], owner, at, row["id"]))
    # a plan or a change request that no longer waits (the task went back to open for a new person) is done
    for kind, waiting in (("plan", "plan_review"), ("changes", "changes_requested")):
        if status != waiting:
            notifications.resolve(db, notifications.task_key(project, row["number"], kind), moment)
    updated = get(db, project["id"], row["number"])
    if assignee is not None:
        notify_assigned(db, project, updated, moment)
    db.commit()
    return updated


def take(db, project, row, account, moment):
    """A person takes the task for themselves from the task page (can_take) -> the updated row; writes `task.take`.
    Commits."""
    if not can_take(db, project, row, account, moment):
        raise TaskError("you cannot take task %d: it is yours, finished, held by a running runner, or you are not a "
                        "developer here" % row["number"], 409)
    reason = "unassigned" if row["assignee_id"] is None else "taken on the task page"
    updated = release(db, project, row, None, moment) if row["claim_id"] else row
    db.execute("UPDATE project_task SET assignee_id = ?, updated_at = ? WHERE id = ?", (account["id"], _at(moment), row["id"]))
    audit.record(db, "task.take", _at(moment), account_id=account["id"], project_id=project["id"],
                 detail={"number": row["number"], "from": updated["assignee_email"], "to": account["email"],
                         "reason": reason, "via": "page"})
    db.commit()
    return get(db, project["id"], row["number"])


def _record_time(db, project, row, by, moment):
    """The task is done: add it to its assignee's timesheet (T-56; a pool task's to account id `by`)."""
    from . import mytime                                # it imports this module
    mytime.task_done(db, project, row["id"], by, moment)


def mark_done(db, project, row, by, moment):
    """The task's pull request is merged (the supervisor's `merge.done`): the task is done and its claim ends. Does not
    commit. A task already done or rejected is left as it is -> True when it changed."""
    if row["status"] in FINISHED:
        return False
    at = _at(moment)
    db.execute("UPDATE project_task SET status = 'done', claim_id = NULL, claim_runner = NULL, heartbeat_at = NULL,"
               " updated_at = ? WHERE id = ?", (at, row["id"]))
    for kind in ("plan", "changes"):
        notifications.resolve(db, notifications.task_key(project, row["number"], kind), moment)
    frictions.task_ended(db, project, row, "done", by, at)        # a drafted friction is fixed
    _record_time(db, project, row, None, moment)
    return True


def public(row, moment, full=False):
    """The task as the API shows it (never the claim id of someone else's claim)."""
    out = {"number": row["number"], "title": row["title"], "status": row["status"], "assignee": row["assignee_email"],
           "runner": row["claim_runner"] if claim_live(row, moment) else None, "branch": row["branch"],
           "pr_url": row["pr_url"], "updated_at": row["updated_at"], "priority": row["priority"],
           "depends_on": depends_of(row), "rank": row["rank"], "manual": manual(row), "progress": progress_of(row),
           "follow_up_of": row["follow_up_of"], "duplicate_of": row["duplicate_of"]}
    from . import taskplan
    out.update(taskplan.of(row))
    if full:
        out.update(description=row["description"] or "", plan=row["plan"] or "", items=row["items"] or "",
                   comment=row["decision_comment"] or "", note=row["note"] or "", facts=facts_of(row))
    return out


# ---------- API (personal tokens) ----------

def _api_account():
    account = g.get("token_account")
    if account is None:
        tokens._fail(403, "the task API needs a personal token: sign this computer in with /auto-runner:central")
    return account


def _api(fn):
    try:
        return fn()
    except TaskError as e:
        response = jsonify(error=str(e))
        response.status_code = e.status
        return response


def _note_identity(db, account, runner, moment):
    """A runner named `<user>/<claude account>-claude-auto-runner` reports who it is; record it for the signed-in person."""
    pair = identities.split_runner(runner)
    if pair:
        identities.record(db, account["id"], pair[0], pair[1], _at(moment), "auto-runner")


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@bp.get("/api/v1/tasks")
@tokens.bearer_token("pull")
def api_list():
    _api_account()
    moment = auth.now()
    return jsonify(tasks=[public(r, moment) for r in for_project(get_db(), g.token_project["id"])])


@bp.get("/api/v1/tasks/<int:number>")
@tokens.bearer_token("pull")
def api_get(number):
    _api_account()
    row = get(get_db(), g.token_project["id"], number)
    if row is None:
        response = jsonify(error="no such task")
        response.status_code = 404
        return response
    from . import attachments                              # attachments imports this module
    task = public(row, auth.now(), full=True)
    task["attachments"] = [{"id": a["id"], "filename": a["filename"], "content_type": a["content_type"],
                            "size": a["size"]} for a in attachments.for_task(get_db(), g.token_project["id"], number)]
    return jsonify(task=task)


@bp.post("/api/v1/tasks/next")
@tokens.bearer_token("pull")
def api_next():
    account, moment = _api_account(), auth.now()
    runner = _text(_body().get("runner"), 200, "the runner") or "a runner"
    db = get_db()
    row, claim = take_next(db, g.token_project, account, runner, moment, plans_only=_body().get("plans_only") is True)
    if row is None:
        return jsonify(task=None)
    _note_identity(db, account, runner, moment)
    audit.record(db, "task.claim", _at(moment), account_id=account["id"], project_id=g.token_project["id"],
                 detail={"number": row["number"], "runner": runner})
    db.commit()
    return jsonify(task=public(row, moment, full=True), claim=claim,
                   action="build" if row["status"] == "building" else "plan")


@bp.post("/api/v1/tasks")
@tokens.bearer_token("ingest")
def api_record():
    """A task planned in the terminal, claimed by this runner. Its plan approved there (the default): recorded as
    `building`. With `"approval": "page"` the plan is proposed instead: stored as `plan_review` (plan and items kept, the
    claim held while it waits) for a person to approve on the task page."""
    account, moment, body = _api_account(), auth.now(), _body()

    def run():
        db = get_db()
        approval = body.get("approval") or "terminal"
        if approval not in ("terminal", "page", "open"):
            raise TaskError('approval is "terminal" (the default), "page" or "open"')
        if approval == "open":                # a task to plan later (decision 0012, /auto-runner:add): yours or the pool
            row = create(db, g.token_project, account, None if body.get("pool") is True else account, body.get("title"),
                         body.get("description"), moment, priority=body.get("priority"),
                         depends_on=body.get("depends_on"), follow_up_of=body.get("follow_up_of"),
                         duplicate_of=body.get("duplicate_of"))
            audit.record(db, "task.create", _at(moment), account_id=account["id"], project_id=g.token_project["id"],
                         detail={"number": row["number"], "via": "terminal", "approval": "open",
                                 "pool": row["assignee_id"] is None})
            db.commit()
            return jsonify(task=public(row, moment, full=True), claim=None, warnings=title_warnings(body.get("title")))
        on_page = approval == "page"
        runner = _text(body.get("runner"), 200, "the runner") or "a runner"
        plan = _text(body.get("plan"), MAX_PLAN, "the plan", required=on_page)
        items = _text(body.get("items"), MAX_PLAN, "the items", required=on_page)
        row = create(db, g.token_project, account, account, body.get("title"), body.get("description"), moment,
                     status="plan_review" if on_page else "queued", plan=plan, items=items, runner=runner,
                     priority=body.get("priority"), depends_on=body.get("depends_on"),
                     follow_up_of=body.get("follow_up_of"), duplicate_of=body.get("duplicate_of"))
        _note_identity(db, account, runner, moment)
        audit.record(db, "task.create", _at(moment), account_id=account["id"], project_id=g.token_project["id"],
                     detail={"number": row["number"], "via": "terminal", "approval": approval})
        if on_page:
            notify_plan(db, g.token_project, row, moment)
        db.commit()
        return jsonify(task=public(row, moment, full=True), claim=row["claim_id"], warnings=title_warnings(body.get("title")))
    return _api(run)


@bp.patch("/api/v1/tasks/<int:number>")
@tokens.bearer_token("pull")
def api_edit(number):
    """`{"title": ..., "description": ...}` (either), links, `priority`, `due_on`, `labels`, `est`: edit as on the task page (can_manage; 403 for others).
    Audited as `task.edit` (via api)."""
    account, body = _api_account(), _body()

    def run():
        db, moment = get_db(), auth.now()
        row = get(db, g.token_project["id"], number)
        if row is None:
            raise TaskError("no such task", 404)
        links = {k: body[k] for k in LINKS + PLANNING if k in body}
        change = edit(db, g.token_project, row, account, body.get("title"), body.get("description"), moment, **links)
        _audit_edit(db, g.token_project, account, number, change, moment, via="api")
        db.commit()
        return jsonify(task=public(get(db, g.token_project["id"], number), moment, full=True),
                       warnings=title_warnings(body.get("title")) if body.get("title") is not None else [])
    return _api(run)


@bp.post("/api/v1/tasks/<int:number>/close")
@tokens.bearer_token("pull")
def api_close(number):
    """`{"as": "closed" | "done_elsewhere", "reason": ..., "pr_url": ...}` as on the task page: `closed` needs a reason,
    `done_elsewhere` an https pull request link (can_decide; 403 for others, 409 for a building or finished task).
    Audited as `task.close` (via api)."""
    account, body = _api_account(), _body()

    def run():
        db, moment = get_db(), auth.now()
        row = get(db, g.token_project["id"], number)
        if row is None:
            raise TaskError("no such task", 404)
        as_ = body.get("as") or "closed"
        reason = close(db, g.token_project, row, account, body.get("reason"), moment, as_=as_, pr_url=body.get("pr_url"))
        audit.record(db, "task.close", _at(moment), account_id=account["id"], project_id=g.token_project["id"],
                     detail={"number": number, "reason": reason, "as": as_, "via": "api"})
        db.commit()
        return jsonify(task=public(get(db, g.token_project["id"], number), moment, full=True))
    return _api(run)


@bp.post("/api/v1/tasks/<int:number>/manual")
@tokens.bearer_token("ingest")
def api_manual(number):
    """`{"manual": true | false}`: mark the task manual (a person decides its plan) or back to the project's mode, as
    on the task page: the assignee, a manager or above, an admin or the supervisor (can_manage); 404 otherwise.
    Audited as `task.manual` (via api)."""
    account, body = _api_account(), _body()

    def run():
        db, moment = get_db(), auth.now()
        row = get(db, g.token_project["id"], number)
        if row is None or not can_manage(db, g.token_project, row, account):
            raise TaskError("no such task", 404)
        if not isinstance(body.get("manual"), bool):
            raise TaskError('manual is true or false')
        before = set_manual(db, row, body["manual"])
        audit.record(db, "task.manual", _at(moment), account_id=account["id"], project_id=g.token_project["id"],
                     detail={"number": number, "manual": body["manual"], "before": before, "via": "api"})
        db.commit()
        return jsonify(task=public(get(db, g.token_project["id"], number), moment, full=True))
    return _api(run)


@bp.post("/api/v1/tasks/<int:number>/plan")
@tokens.bearer_token("ingest")
def api_plan(number):
    account, body = _api_account(), _body()

    def run():
        db, moment = get_db(), auth.now()
        row = post_plan(db, g.token_project, number, body.get("claim"), body.get("plan"), body.get("items"), moment,
                        body.get("facts"))
        _note_identity(db, account, _text(body.get("runner"), 200, "the runner"), moment)
        audit.record(db, "task.plan.post", _at(moment), account_id=account["id"], project_id=g.token_project["id"],
                     detail={"number": number})
        db.commit()
        return jsonify(task=public(row, moment))
    return _api(run)


@bp.post("/api/v1/tasks/<int:number>/heartbeat")
@tokens.bearer_token("ingest")
def api_beat(number):
    _api_account()
    body = _body()
    return _api(lambda: jsonify(task=public(beat(get_db(), g.token_project, number, body.get("claim"), auth.now(),
                                                 body.get("state"), body.get("note"), body.get("progress")), auth.now())))


@bp.post("/api/v1/tasks/<int:number>/report")
@tokens.bearer_token("ingest")
def api_report(number):
    account, b = _api_account(), _body()

    def run():
        db, moment = get_db(), auth.now()
        row = report(db, g.token_project, number, b.get("claim"), b.get("result"), b.get("branch"), b.get("pr_url"),
                     b.get("note"), moment, b.get("facts"))
        audit.record(db, "task.report", _at(moment), account_id=account["id"], project_id=g.token_project["id"],
                     detail={"number": number, "result": row["status"] if row["status"] == "done" else "stopped"})
        db.commit()
        return jsonify(task=public(row, moment))
    return _api(run)


@bp.post("/api/v1/tasks/<int:number>/decide")
@tokens.bearer_token("ingest")
def api_decide(number):
    """A person decides on a waiting plan from the terminal: the same rules as the task page's buttons."""
    account, body = _api_account(), _body()

    def run():
        db, moment = get_db(), auth.now()
        row = get(db, g.token_project["id"], number)
        if row is None:
            raise TaskError("no such task", 404)
        decision = body.get("decision")
        if decision not in ("approve", "changes", "reject"):
            raise TaskError('decision is "approve", "changes" or "reject"')
        row = decide(db, g.token_project, row, account, decision, body.get("comment"), moment)
        audit.record(db, "task.plan.%s" % decision, _at(moment), account_id=account["id"],
                     project_id=g.token_project["id"], detail={"number": number, "via": "api"})
        db.commit()
        return jsonify(task=public(row, moment))
    return _api(run)


# ---------- pages ----------

def _runners(db, project):
    """Members who can run runners (developer and above), for the assignee choice (Project Managers, Delivery Managers,
    admins) and the reassign form."""
    titles = org.names_by_account(db)
    return [dict(m, designation=titles.get(m["account_id"])) for m in projects.members(db, project["id"])
            if projects.allows(m["role"], "developer") and not m["disabled"]]


STATES = (("approval", "Needs approval", ("plan_review",)),
          ("progress", "In progress", ("planning", "changes_requested", "approved", "queued", "building")),
          ("open", "Open", ("open",)),
          ("done", "Done", ("done", "done_elsewhere")),
          ("closed", "Closed", ("closed", "rejected")))


BOARD_COLUMNS = (("open", "Open", ("open",)),
                 ("planning", "Planning", ("planning", "changes_requested")),
                 ("approval", "Needs approval", ("plan_review",)),
                 ("ready", "Ready", ("approved", "queued")),
                 ("building", "Building", ("building",)))
DONE_STATUSES = FINISHED  # finished tasks leave the board for the History panel below it (design)


RECENT_RUNS = 6                     # rows in the board's Runs panel
DONE_CAP = 20                       # rows shown in the board's History panel
COLUMN_CAP = 50                     # cards a board column shows; the rest are a link to the list
BOARD_LIST_STATE = {"open": "open", "planning": "progress", "approval": "approval", "ready": "progress",
                    "building": "progress"}       # a board column's tab in the list view
TASK_VIEW_MAX_AGE = 365 * 24 * 3600


def _can_add(db):
    return _can_run(db, g.project, g.account) or g.account["role"] == projects.ADMIN


def _list_page(error=None, status=200, quick_text=""):
    """The Tasks tab: state tabs with counts, "Mine only", a search of titles and descriptions and the filters
    (taskplan.filters), all plain links (`?state=`, `?mine=1`, `?q=`, `?priority=`, `?label=`, `?due=`, `?sort=`).
    `error` and `quick_text` show a refused quick add again. With no state chosen it opens on the first tab that has tasks."""
    db, moment = get_db(), auth.now()
    from . import taskplan
    offset = taskplan.viewer_offset(db, g.account)
    mine, f = request.args.get("mine") == "1", taskplan.filters(request.args)
    if "group" not in request.args and request.cookies.get("task_group") in taskplan.GROUPS:
        f["group"] = request.cookies.get("task_group")             # the last grouping chosen here
    every = [taskplan.shaped(dict(r, live=claim_live(r, moment)), moment, offset) for r in for_project(db, g.project["id"])]
    rows = [r for r in every if not mine or r["assignee_id"] == g.account["id"]]
    rows = taskplan.ordered(taskplan.filtered(rows, f), f["sort"])
    tabs = [{"key": k, "label": label, "rows": [r for r in rows if r["status"] in statuses]} for k, label, statuses in STATES]
    state = request.args.get("state")
    chosen = request.args.get("view")
    view = chosen
    if view not in ("board", "list"):
        saved = request.cookies.get("task_view")
        view = "list" if state else (saved if saved in ("board", "list") else "board")
    columns = lanes = None
    if view == "board":
        columns = [{"key": k, "label": label,
                    "rows": taskplan.ordered([r for r in rows if r["status"] in statuses], f["sort"] or "updated")}
                   for k, label, statuses in BOARD_COLUMNS]
        for c in columns:
            c["total"] = len(c["rows"])
            c["more"] = max(0, c["total"] - COLUMN_CAP) if not f["group"] else 0
            c["state"] = BOARD_LIST_STATE[c["key"]]
        manager = projects.allows(projects.effective_role(db, g.project, g.account), APPROVER_ROLE) \
            or g.account["role"] == accounts.SUPERVISOR
        for c in columns:                                          # who may drag a card to another priority (can_manage)
            for r in c["rows"]:
                r["can_edit"] = manager or r["assignee_id"] == g.account["id"]
        if f["group"]:
            lanes = taskplan.lanes(columns, f["group"], ui.display_name)
        finished = sorted((r for r in rows if r["status"] in DONE_STATUSES), key=lambda r: r["updated_at"], reverse=True)
        closed_n = sum(1 for r in finished if r["status"] in ("closed", "rejected"))
        done = {"rows": finished[:DONE_CAP], "total": len(finished) - closed_n, "closed": closed_n}
        shown = [r for c in columns for r in c["rows"]]
    else:
        if state not in [t["key"] for t in tabs]:
            state = next((t["key"] for t in tabs if t["rows"]), "approval")
        shown = next(t["rows"] for t in tabs if t["key"] == state)
    waiting = {}                                                # board: why waiting tasks have no estimate -> count
    if any(r["status"] in TAKE_ORDER for r in shown):      # estimates, computed once per page (central task #34)
        from . import picktime
        estimates = picktime.labels(db, g.project, moment)
        for r in shown:
            r["estimate"] = estimates.get(r["number"])
            reason = picktime.quiet(r["estimate"]) if view == "board" else None
            if reason:                                          # on the board one note says it, not every card
                r["estimate"], r["waiting"] = None, reason
                waiting[reason] = waiting.get(reason, 0) + 1
    building = [r for r in shown if r["status"] == "building" or r["live"]]
    if building:
        from . import runs as _runs
        task_runs = _runs.summarise(_runs.project_events(db, g.project["id"]), moment)
        for r in building:
            r["progress"] = _runs.task_progress([x for x in task_runs if x["task"] == r["number"]], r["items"])
    lower = None
    if view == "board":
        from . import shell as _shell          # the board's lower panels: activity or history, runners or runs
        from . import runners as _presence
        _presence.notify_silent(db, g.project, moment)          # opening the board is a contact (task #31)
        from . import knowledge_handover
        knowledge_handover.remind_due(db, g.project, moment)
        lower = _shell.board_lower(db, g.project, g.account, moment)
        lower["done"] = done
        lower["feed"] = "history" if request.args.get("feed") == "history" else "activity"
        lower["side"] = "runs" if request.args.get("side") == "runs" else "runners"
        if lower["side"] == "runs":
            from . import runs as _runs
            lower["runs"] = _runs.summarise(_runs.project_events(db, g.project["id"]), moment)[:RECENT_RUNS]
    response = make_response(render_template("tasks.html", project=g.project, tabs=tabs, state=state, tasks=shown,
                                             mine=mine, f=f, choices=taskplan.choices(every), view=view,
                                             columns=columns, lanes=lanes, people=_people(every, g.account),
                                             card_people=_runners(db, g.project) if columns is not None else [],
                                             waiting=waiting,
                                             lower=lower, error=error, quick_text=quick_text,
                                             workload=taskplan.workload(db, g.project, g.account, moment, offset),
                                             assignees=_runners(db, g.project) if can_assign(db, g.project, g.account) else [],
                                             any_tasks=bool(every), can_add=_can_add(db)), status)
    if "group" in request.args:                                 # remembered like the view; "none" forgets it
        response.set_cookie("task_group", f["group"] or "none", max_age=TASK_VIEW_MAX_AGE, path="/", secure=True,
                            httponly=True, samesite="Lax")
    if chosen in ("board", "list"):
        response.set_cookie("task_view", chosen, max_age=TASK_VIEW_MAX_AGE, path="/", secure=True, httponly=True,
                            samesite="Lax")
    return response


def _people(rows, me):
    """The toolbar's assignee chips: you first, then everyone with a task here by name, then the pool when it has tasks."""
    emails = {(r["assignee_email"] or "").lower() for r in rows}
    mine = (me["email"] or "").lower()
    out = [{"email": mine, "label": "Me"}] if mine in emails else []
    out += sorted(({"email": e, "label": ui.display_name(e)} for e in emails if e and e != mine), key=lambda p: p["label"].lower())
    if "" in emails:
        out.append({"email": "none", "label": "Unassigned"})
    return out


def _new_page(error=None, status=200, form=None):
    db = get_db()
    if error is None and not _can_add(db):
        abort(403)
    is_admin = g.account["role"] == projects.ADMIN
    assigns = can_assign(db, g.project, g.account)
    from . import attachments as _att, taskplan
    loads = taskplan.loads(db, g.account, auth.now(), taskplan.viewer_offset(db, g.account)) if assigns else {}
    return render_template("task_new.html", project=g.project, error=error, form=form or {}, is_admin=is_admin, loads=loads,
                           assignees=_runners(db, g.project) if assigns else [],
                           can_upload=projects.allows(g.project_role, _att.UPLOAD_ROLE),
                           shot_limits={"size": _att.LIMIT_TEXT, "count": _att.MAX_PER_TASK, "bytes": _att.MAX_SIZE}), status


@bp.get("/projects/<slug>/tasks")
@project_access("viewer")
def tasks_page(slug):
    return _list_page()


@bp.get("/projects/<slug>/tasks/new")
@project_access("viewer")
def task_new(slug):
    return _new_page()


def with_done_when(description, done_when):
    """The task's text as stored: "How we know it's done" becomes a "Done when:" section of the description."""
    description, done_when = (description or "").strip(), (done_when or "").strip()
    if not done_when:
        return description
    return (description + "\n\n" if description else "") + "Done when:\n" + done_when


def _form_assignee(db):
    """The form's "For" -> (the account, or None for the pool; the value as posted)."""
    chosen = (request.form.get("assignee") or "").strip()
    if chosen == "pool":
        return None, chosen
    if not chosen or chosen == g.account["id"]:
        return g.account, chosen
    return accounts.get(db, chosen) or abort(404), chosen


def _added(db, row, moment):
    """After a page added a task: its audit row and the assignee's notification. Commits."""
    audit.record(db, "task.create", _at(moment), account_id=g.account["id"], project_id=g.project["id"],
                 detail={"number": row["number"], "assignee": row["assignee_email"]})
    if row["assignee_id"] not in (None, g.account["id"]):
        notify_assigned(db, g.project, row, moment)
    db.commit()


@bp.post("/projects/<slug>/tasks/quick")
@project_access("viewer")
def task_quick_add(slug):
    """Quick add: one line, `Fix the login page fri !1 #bug ~2h` (taskplan.quick); back to the page it was typed on."""
    from . import taskplan, todos
    db, moment = get_db(), auth.now()
    if not _can_add(db):
        abort(403)
    assignee, _ = _form_assignee(db)
    offset = todos.clean_offset(request.form.get("tz_offset"), None)
    title, planned = taskplan.quick(request.form.get("text"), moment,
                                    taskplan.viewer_offset(db, g.account) if offset is None else offset)
    try:
        row = create(db, g.project, g.account, assignee, title, "", moment, **planned)
    except TaskError as e:
        return _list_page(error=str(e)[:1].upper() + str(e)[1:] + ".", status=e.status,
                          quick_text=(request.form.get("text") or "")[:taskplan.MAX_QUICK])
    _added(db, row, moment)
    return redirect(ui.safe_next(request.form.get("next")) or url_for("tasks.tasks_page", slug=slug))


@bp.post("/projects/<slug>/tasks")
@project_access("viewer")
def task_add(slug):
    db, moment = get_db(), auth.now()
    assignee, chosen = _form_assignee(db)
    description = with_done_when(request.form.get("description"), request.form.get("done_when"))
    try:
        row = create(db, g.project, g.account, assignee, request.form.get("title"), description, moment,
                     priority=request.form.get("priority"), depends_on=request.form.get("depends_on"),
                     follow_up_of=request.form.get("follow_up_of"), duplicate_of=request.form.get("duplicate_of"),
                     due_on=request.form.get("due_on"), labels=request.form.get("labels"), est=request.form.get("est"))
    except TaskError as e:
        return _new_page(error=str(e), status=e.status,
                         form={"follow_up_of": (request.form.get("follow_up_of") or "")[:20],
                               "duplicate_of": (request.form.get("duplicate_of") or "")[:20],"title": (request.form.get("title") or "")[:MAX_TITLE],
                               "description": (request.form.get("description") or "")[:MAX_TEXT],
                               "done_when": (request.form.get("done_when") or "")[:MAX_TEXT], "assignee": chosen,
                               "priority": (request.form.get("priority") or "")[:20],
                               "due_on": (request.form.get("due_on") or "")[:10], "est": (request.form.get("est") or "")[:20],
                               "labels": (request.form.get("labels") or "")[:400],
                               "depends_on": (request.form.get("depends_on") or "")[:200]})
    _added(db, row, moment)
    # Screenshots chosen on the form are stored after the task exists, so a refused file never loses the task; the
    # task page names each refused file and why.
    from . import attachments as _att
    files, refused = _att.uploaded_files(), []
    if files and not projects.allows(g.project_role, _att.UPLOAD_ROLE):
        refused = ["%s (viewers do not add screenshots)" % _att.clean_name(f.filename) for f in files]
    elif files:
        refused = _att.store_files(db, g.project, row["number"], g.account, files, moment)
    args = {"refused": _att.sign_refused(g.project["id"], row["number"], refused)} if refused else {}
    warn = title_warnings(request.form.get("title"))
    if warn:
        args["warn"] = warn
    return redirect(url_for("tasks.task_page", slug=slug, number=row["number"], **args))


STEPS = (("open", "Open"), ("planned", "Planned"), ("approval", "Approval"), ("building", "Building"), ("done", "Done"))
STEP_OF = {"open": 0, "planning": 1, "changes_requested": 1, "plan_review": 2, "approved": 3, "queued": 3, "building": 3, "done": 4, "done_elsewhere": 4}


def _activity(db, project, number, task_runs):
    """The task's history, newest first: what people and runners did (audit rows) and each run's start and end."""
    from . import shell
    rows = db.query("SELECT a.*, acc.email, acc.name FROM audit a LEFT JOIN account acc ON acc.id = a.account_id"
                    " WHERE a.project_id = ? AND a.action LIKE 'task.%' ORDER BY a.at DESC, a.id DESC LIMIT 400",
                    (project["id"],))
    out = []
    for r in rows:
        d = r["detail"]
        try:
            d = json.loads(d) if isinstance(d, str) else (d or {})
        except ValueError:
            d = {}
        if d.get("number") != number:
            continue
        s = shell._sentence(r, project["slug"])
        if s:
            out.append({"text": s["text"].replace("task %s" % task_ref(number), "this task"), "at": r["at"],
                        "comment": None})
    for run in task_runs:
        who = run["user"] or "a runner"
        out.append({"text": "Run started by %s%s" % (who, " on " + run["branch_short"] if run["branch_short"] else ""),
                    "at": run["started"], "comment": None})
        if run["ended"]:
            out.append({"text": "Run %s" % ui.reason_text(run["reason"]) if run["state"] == "stopped"
                        else "Run finished (%d item%s done)" % (run["done"], "s" if run["done"] != 1 else ""),
                        "at": run["ended"], "comment": None})
    out.sort(key=lambda e: e["at"] or "", reverse=True)
    return out[:30]


def _closed(db, project, number):
    """Who closed the task and when, from its newest `task.close` audit row; None when there is none."""
    rows = db.query("SELECT a.at, a.detail, acc.email FROM audit a LEFT JOIN account acc ON acc.id = a.account_id"
                    " WHERE a.project_id = ? AND a.action = 'task.close' ORDER BY a.at DESC, a.id DESC LIMIT 50",
                    (project["id"],))
    for r in rows:
        d = r["detail"]
        try:
            d = json.loads(d) if isinstance(d, str) else (d or {})
        except ValueError:
            d = {}
        if d.get("number") == number:
            return {"by": r["email"], "at": r["at"]}
    return None


def links_of(db, project, row):
    """The task's links for its page, each a list of `{number, title}`: what it follows up, duplicates and waits for,
    and (reverse lookup) its follow-ups, duplicates and the tasks that need it."""
    rows = db.query("SELECT number, title, follow_up_of, duplicate_of, depends_on FROM project_task WHERE project_id = ?"
                    " ORDER BY number", (project["id"],))
    by_number = {r["number"]: r for r in rows}
    number = row["number"]

    def pick(numbers):
        return [{"number": n, "title": by_number[n]["title"]} for n in numbers if n in by_number]
    return {"follow_up_of": pick([row["follow_up_of"]] if row["follow_up_of"] else []),
            "duplicate_of": pick([row["duplicate_of"]] if row["duplicate_of"] else []),
            "depends_on": pick(depends_of(row)),
            "follow_ups": pick([r["number"] for r in rows if r["follow_up_of"] == number]),
            "duplicates": pick([r["number"] for r in rows if r["duplicate_of"] == number]),
            "needed_by": pick([r["number"] for r in rows if number in depends_of(r)])}


def _live(db, row, moment):
    """What the live part of a task page shows (templates/_task_live.html): -> (runs, context)."""
    from . import runs as _runs
    task_runs = _runs.for_task(db, g.project["id"], row["number"], moment)
    return task_runs, {"progress": _runs.task_progress(task_runs, row["items"]), "live_step": progress_of(row),
                       "phases": list(PHASES), "phase_labels": PHASE_LABELS}


SUMMARY_VIEWS = (("developer", "Developer"), ("project", "Project"), ("product", "Product"), ("client", "Client"))


def _summary_ctx(db, row, moment):
    """A done task's summary tabs (central task #35): links to `?view=developer|project|product|client`."""
    if row["status"] != "done":
        return {"summary": None}
    from . import reports, summary
    chosen = request.args.get("view")
    chosen = chosen if chosen in dict(SUMMARY_VIEWS) else "developer"
    out = summary.views(db, g.project, row, moment)
    can_share = reports.can_share(g.project_role)
    return {"summary": out, "summary_view": chosen, "summary_views": SUMMARY_VIEWS, "span": summary.span,
            "client_md": summary.client_markdown(out["client"]) if chosen == "client" else "",
            "can_share": can_share, "client_links": bool(g.project.get("client_links")),
            "live_links": len(reports.live_shares(db, g.project["id"], row["id"])) if can_share else 0}


def _estimate(db, project, row, moment):
    if row["status"] not in TAKE_ORDER:
        return None
    from . import picktime
    return picktime.labels(db, project, moment).get(row["number"])


def _detail(number, error=None, status=200, warnings=None):
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    if row is None:
        abort(404)
    from . import runs as _runs, taskplan
    row = taskplan.shaped(row, moment, taskplan.viewer_offset(db, g.account))
    task_runs, live_ctx = _live(db, row, moment)
    progress = live_ctx["progress"]
    states = (progress or {}).get("states", {})
    items = [dict(i, state="done" if i["ticked"] and i["id"] not in states else states.get(i["id"], "queued"),
                  show_state=row["status"] != "done" or i["id"] in states)
             for i in _runs.parse_items(row["items"])]
    closed = _closed(db, g.project, number) if row["status"] in ("closed", "rejected", "done_elsewhere") else None
    if row["status"] == "plan_review":       # with an approved requirements baseline, the approver sees missing traces
        from . import requirements
        warnings = list(warnings or []) + [r.rstrip(".") for r in requirements.plan_reasons(db, g.project, row["items"]) or []]
    live = claim_live(row, moment)
    from . import attachments as _att
    shots = [dict(a, can_delete=_att.can_delete(a, g.account)) for a in _att.for_task(db, g.project["id"], number)]
    page = render_template("task.html", project=g.project, task=row, describe=DESCRIBE.get(row["status"], row["status"]),
                           runs=task_runs, items=items, steps=STEPS, closed=closed, **live_ctx,
                           step=STEP_OF.get(row["status"]), stale_hours=int(_runs.STALE.total_seconds() // 3600),
                           live=live, quiet=bool(row["claim_id"]) and not live and row["status"] in RUNNER_SIDE,
                           can_decide=row["status"] == "plan_review" and can_decide(db, g.project, row, g.account),
                           can_close=row["status"] in CLOSABLE and can_decide(db, g.project, row, g.account),
                           can_manage=row["status"] not in FINISHED and can_manage(db, g.project, row, g.account),
                           can_edit=can_manage(db, g.project, row, g.account),
                           links=links_of(db, g.project, row),
                           can_take=can_take(db, g.project, row, g.account, moment), assignees=_runners(db, g.project),
                           project_auto=projects.autonomy(g.project) == "auto",
                           can_set_manual=can_manage(db, g.project, row, g.account) and row["status"] not in FINISHED,
                           activity=_activity(db, g.project, number, task_runs), error=error, warnings=warnings or [],
                           cost=cost_view(db, g.project, row), estimate=_estimate(db, g.project, row, moment),
                           **_summary_ctx(db, row, moment),
                           ttl_hours=int(CLAIM_TTL.total_seconds() // 3600), shots=shots,
                           can_upload=projects.allows(g.project_role, _att.UPLOAD_ROLE) and row["status"] not in FINISHED,
                           shot_limits={"size": _att.LIMIT_TEXT, "count": _att.MAX_PER_TASK, "bytes": _att.MAX_SIZE})
    return page, status


@bp.get("/projects/<slug>/tasks/<int:number>")
@project_access("viewer")
def task_page(slug, number):
    from . import attachments as _att, persontime
    db = get_db()
    row = get(db, g.project["id"], number)
    if row is not None and row["status"] == "plan_review" and can_decide(db, g.project, row, g.account):
        persontime.opened(db, g.project, g.account, "plan", persontime.task_ref(number), number, auth.now())
    return _detail(number, error=_att.read_refused(g.project["id"], number, request.args.get("refused")),
                   warnings=[w[:200] for w in request.args.getlist("warn")[:3]])


@bp.get("/projects/<slug>/tasks/<int:number>/progress")
@project_access("viewer")
def task_progress(slug, number):
    """The live part of the task page alone (task #37), fetched by the page's script every few seconds while the task is
    being built. `X-Live: off` tells the script to stop polling once the task is no longer building or queued."""
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    if row is None:
        abort(404)
    _, live_ctx = _live(db, row, moment)
    response = make_response(render_template("_task_live.html", project=g.project, task=row, **live_ctx))
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Live"] = "on" if row["status"] in ("building", "queued") else "off"
    return response


@bp.post("/projects/<slug>/tasks/<int:number>/decide")
@project_access("viewer")
def task_decide(slug, number):
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    if row is None:
        abort(404)
    decision = request.form.get("decision", "")
    if decision == "reject" and row["status"] == "plan_review" and not ui.confirmed():
        return ui.confirm_page("Reject task %s %s?" % (task_ref(number), row["title"]),
                               "The task closes and its runner lets it go. To change the plan instead, request changes.",
                               "Reject task", url_for("tasks.task_page", slug=slug, number=number))
    try:
        decide(db, g.project, row, g.account, decision, request.form.get("comment"), moment)
    except TaskError as e:
        return _detail(number, error=str(e), status=e.status)
    audit.record(db, "task.plan.%s" % decision, _at(moment), account_id=g.account["id"], project_id=g.project["id"],
                 detail={"number": number})
    from . import persontime
    persontime.decided(db, g.project, g.account, persontime.task_ref(number), "plan." + decision, moment)
    db.commit()
    return redirect(ui.safe_next(request.form.get("next")) or url_for("tasks.task_page", slug=slug, number=number))


@bp.post("/projects/<slug>/tasks/<int:number>/edit")
@project_access("viewer")
def task_edit(slug, number):
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    board = request.headers.get("X-Task-Board") == "1"         # a card edited on the board (app.js): JSON in and out
    if row is None or not can_manage(db, g.project, row, g.account):
        if board:
            return jsonify(error="you cannot change this task"), 404
        abort(404)
    try:
        links = {k: request.form[k] for k in LINKS + PLANNING if k in request.form}
        change = edit(db, g.project, row, g.account, request.form.get("title"), request.form.get("description"), moment, **links)
    except TaskError as e:
        if board and str(e) == "nothing to change":
            return jsonify(_board_reply(get(db, g.project["id"], number), {}))
        if board:
            return jsonify(error=str(e)), e.status
        return _detail(number, error=str(e), status=e.status)
    _audit_edit(db, g.project, g.account, number, change, moment)
    db.commit()
    if board:
        return jsonify(_board_reply(get(db, g.project["id"], number), change["from"]))
    warn = title_warnings(request.form.get("title")) if request.form.get("title") is not None else []
    return redirect(url_for("tasks.task_page", slug=slug, number=number, **({"warn": warn} if warn else {})))


@bp.post("/projects/<slug>/tasks/<int:number>/close")
@project_access("viewer")
def task_close(slug, number):
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    if row is None:
        abort(404)
    reason, as_, link = request.form.get("reason"), request.form.get("as") or "closed", request.form.get("pr_url")
    try:
        if not ui.confirmed():
            # check first, so a refused close never reaches the confirm step (close raises for anything wrong)
            if not can_decide(db, g.project, row, g.account):
                raise TaskError("only the assignee or a manager, owner or admin closes a task", 403)
            _check_close(row, reason, as_, link)
            if as_ == "done_elsewhere":
                return ui.confirm_page("Mark task %s %s done elsewhere?" % (task_ref(number), row["title"]),
                                       "The task is closed as done, with the pull request link, and no runner will take it.",
                                       "Mark done elsewhere", url_for("tasks.task_page", slug=slug, number=number))
            return ui.confirm_page("Close task %s %s?" % (task_ref(number), row["title"]),
                                   "The task is closed as not done, with your reason, and no runner will take it.",
                                   "Close task", url_for("tasks.task_page", slug=slug, number=number))
        reason = close(db, g.project, row, g.account, reason, moment, as_=as_, pr_url=link)
    except TaskError as e:
        return _detail(number, error=str(e), status=e.status)
    audit.record(db, "task.close", _at(moment), account_id=g.account["id"], project_id=g.project["id"],
                 detail={"number": number, "reason": reason, "as": as_})
    db.commit()
    return redirect(url_for("tasks.task_page", slug=slug, number=number))


BOARD_UNDO = ("title", "priority", "due_on")          # the fields a card's Undo can put back exactly


def _board_reply(row, before):
    """The board's JSON after an edit: the task's card fields and `undo`, the old values of what changed (for Undo)."""
    undo = {f: before[f] for f in BOARD_UNDO if f in before}
    return {"number": row["number"], "title": row["title"], "priority": row["priority"], "due_on": row.get("due_on"),
            "undo": undo}


@bp.post("/projects/<slug>/tasks/<int:number>/release")
@project_access("viewer")
def task_release(slug, number):
    """Release (end the claim) or Reassign (`assignee`: a member's account id, or "pool" for nobody): the assignee, a
    manager or above, or an admin. Anyone else gets 404."""
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    board = request.headers.get("X-Task-Board") == "1"         # the card's assignee picker (app.js): JSON in and out
    if row is None or not can_manage(db, g.project, row, g.account):
        if board:
            return jsonify(error="you cannot change this task"), 404
        abort(404)
    chosen = (request.form.get("assignee") or "").strip()
    pool = chosen == "pool" and row["assignee_id"] is not None
    to = accounts.get(db, chosen) if chosen and chosen != "pool" and chosen != row["assignee_id"] else None
    if not ui.confirmed():
        question = ("Give task %s to %s?" % (task_ref(number), to["email"]) if to else
                    "Put task %s back in the pool?" % task_ref(number) if pool
                    else "Take task %s back from its runner?" % task_ref(number))
        detail = ("The runner working on it stops at its next step. Work goes back one step (planning to open, "
                  "building to approved); branch and pull request are kept"
                  + ("; the next person plans it afresh." if (to or pool) else "."))
        action = "Give it to them" if to else "Put it in the pool" if pool else "Release it"
        if board:                                               # the card asks, then posts again with confirm=1
            return jsonify(confirm=question, detail=detail, action=action), 409
        return ui.confirm_page(question, detail, action, url_for("tasks.task_page", slug=slug, number=number))
    if chosen and chosen != "pool" and chosen != row["assignee_id"] and (to is None or not _can_run(db, g.project, to)):
        if board:
            return jsonify(error="choose a member who is a developer or above"), 400
        return _detail(number, error="choose a member who is a developer or above", status=400)
    release(db, g.project, row, to, moment, pool=pool)
    audit.record(db, "task.reassign" if (to or pool) else "task.release", _at(moment), account_id=g.account["id"],
                 project_id=g.project["id"], detail={"number": number, "runner": row["claim_runner"],
                                                     "from": row["assignee_email"],
                                                     "to": to["email"] if to else None, "pool": pool})
    db.commit()
    if board:
        return jsonify(number=number, assignee=to["email"] if to else None if pool else row["assignee_email"])
    return redirect(url_for("tasks.task_page", slug=slug, number=number))


@bp.post("/projects/<slug>/tasks/<int:number>/manual")
@project_access("viewer")
def task_manual(slug, number):
    """Mark the task manual ("1": a person decides its plan, the supervisor leaves it alone) or back to the project's
    mode ("0"): the assignee, a manager or above, or an admin (can_manage). Audited as `task.manual`."""
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    if row is None or not can_manage(db, g.project, row, g.account):
        abort(404)
    value = request.form.get("manual", "")
    if value not in ("0", "1"):
        return _detail(number, error='manual is "1" (on) or "0" (off)', status=400)
    before = set_manual(db, row, value == "1")
    audit.record(db, "task.manual", _at(moment), account_id=g.account["id"], project_id=g.project["id"],
                 detail={"number": number, "manual": value == "1", "before": before})
    db.commit()
    return redirect(url_for("tasks.task_page", slug=slug, number=number))


@bp.post("/projects/<slug>/tasks/<int:number>/take")
@project_access("viewer")
def task_take(slug, number):
    """Take it: a developer or above makes the task theirs (can_take); their runner takes it next."""
    db, moment = get_db(), auth.now()
    row = get(db, g.project["id"], number)
    if row is None:
        abort(404)
    if not can_take(db, g.project, row, g.account, moment):
        return _detail(number, error="you cannot take this task: it is yours, finished, held by a running runner, or "
                                     "you are not a developer here", status=409)
    if not ui.confirmed():
        return ui.confirm_page("Take task %s %s?" % (task_ref(number), row["title"]),
                               "It becomes yours and your runner takes it at its next look for work. Its branch and "
                               "pull request are kept.", "Take it", url_for("tasks.task_page", slug=slug, number=number))
    take(db, g.project, row, g.account, moment)
    return redirect(url_for("tasks.task_page", slug=slug, number=number))
