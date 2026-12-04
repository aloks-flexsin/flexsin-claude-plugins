"""Person time for the timesheet: how long a person spent on a decision the work waited for, measured, never typed in.

- `opened(...)`: when a person who can decide opens a plan waiting for approval (the task page while the task is in
  plan_review) or a blocker waiting for an answer, a row opens for them (once: opening the page again keeps the first
  time).
- `decided(...)`: when the decision is made on the page, the decider's open row closes with `seconds` = decision time
  minus the time they first opened it, at most CAP (so a tab left open over lunch counts CAP, not the lunch). Everyone
  else's open row for the same item closes uncounted (`seconds` NULL).
- A decision made without opening the page first (an MCP tool, the API) records nothing: there is no start to measure
  from. That is the limit of this measure: it counts reading and deciding on the page, not thinking done elsewhere.
- Until `python -m central init-db` adds the `person_time` table, both are skipped (`_guarded`): the page and the
  decision work as before and nothing is measured; `available` tells the timesheet so it can say so.
"""
import datetime
import logging
import re
import secrets

from . import sessions
from .db import schema_missing

CAP = datetime.timedelta(minutes=60)
_TASK_IN_ID = re.compile(r"^T(\d+)-")


def task_ref(number):
    return "task:%d" % number


def blocker_ref(blocker_id):
    return "blocker:%s" % blocker_id


def blocker_task(blocker_id, task=None):
    """The central task number a blocker belongs to: the raised event's `task` when given, else the `T<n>-` prefix an
    MCP session gives its blocker ids, else None."""
    if isinstance(task, int) and not isinstance(task, bool):
        return task
    m = _TASK_IN_ID.match(blocker_id or "")
    return int(m.group(1)) if m else None


def _guarded(db, fn, *args):
    """Run `fn(db, *args)` inside a savepoint. When the `person_time` table is not in the database yet (code deployed
    before `python -m central init-db`), roll back only these writes, log it and return None, so the page or the
    decision that caused them still works. Any other error is raised as before."""
    db.execute("SAVEPOINT person_time")
    try:
        out = fn(db, *args)
    except Exception as exc:
        db.execute("ROLLBACK TO SAVEPOINT person_time")
        db.execute("RELEASE SAVEPOINT person_time")
        if not schema_missing(exc):
            raise
        logging.getLogger(__name__).warning("person time skipped: run python -m central init-db (%s)", exc)
        return None
    db.execute("RELEASE SAVEPOINT person_time")
    return out


def available(db):
    """True when the database has the `person_time` table."""
    return _guarded(db, lambda d: d.columns("person_time") and True) is True


def opened(db, project, account, kind, ref, task_number, moment):
    """Open a row for `account` on `ref` unless one is already open (skipped before init-db). Commits."""
    if _guarded(db, _open, project, account, kind, ref, task_number, moment):
        db.commit()


def _open(db, project, account, kind, ref, task_number, moment):
    if db.query_one("SELECT id FROM person_time WHERE project_id = ? AND account_id = ? AND ref = ? AND done_at IS NULL",
                    (project["id"], account["id"], ref)):
        return False
    db.execute("INSERT INTO person_time (id, project_id, task_number, account_id, kind, ref, opened_at)"
               " VALUES (?, ?, ?, ?, ?, ?, ?)",
               (secrets.token_hex(16), project["id"], task_number, account["id"], kind, ref, sessions.iso(moment)))
    return True


def decided(db, project, account, ref, action, moment):
    """Close the open rows on `ref`: the decider's with its seconds (at most CAP), the others uncounted (skipped before
    init-db). Does not commit (the decision's own commit carries it). -> the seconds counted, or None."""
    return _guarded(db, _close, project, account, ref, action, moment)


def _close(db, project, account, ref, action, moment):
    at = sessions.iso(moment)
    counted = None
    for row in db.query("SELECT id, account_id, opened_at FROM person_time WHERE project_id = ? AND ref = ?"
                        " AND done_at IS NULL", (project["id"], ref)):
        seconds = None
        if row["account_id"] == account["id"]:
            try:
                spent = moment - sessions.parse_iso(row["opened_at"])
            except (TypeError, ValueError):
                spent = datetime.timedelta(0)
            seconds = counted = int(max(datetime.timedelta(0), min(CAP, spent)).total_seconds())
        db.execute("UPDATE person_time SET done_at = ?, action = ?, seconds = ? WHERE id = ?",
                   (at, action if seconds is not None else None, seconds, row["id"]))
    return counted
