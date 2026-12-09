"""Handover and obligations (decision record 0013, phase 4): what a person held when they leave, and reminders for what
falls due.

- `departure(db, account_id, moment, project_id=None, cause)`: after an account is disabled (every project it holds
  something in) or a member is removed (that project only). Lists in `knowledge_handover` each thing only they held
  there: an active access item or system they own, an open commitment they own, and an unfinished task assigned to
  them. Tells the project's managers once (notification kind `handover`). Commits on its
  own and never fails the caller: the disable or the removal already happened.
- `resolve(db, project, by, role, handover_id, action, moment, to=None, reason=None)`: managers and above give the item
  to another member (an entry's owner changes through knowledge.edit, with history; a task through tasks.release) or
  accept it as it is with a reason. Audited `knowledge.handover`; the notification is resolved with the last open item.
- `remind_due(db, project, moment)`: an open commitment due within DUE_SOON_DAYS days or overdue, and an active access
  item past its rotate_on date, notify the entry's owner (else the managers) once a day (kind `due`). The service has
  no scheduler: it runs at each contact with the project, next to runners.notify_silent, and on the Knowledge page.
"""
import datetime
import json
import logging
import secrets

from . import accounts, audit, knowledge, notifications, projects, tasks
from .db import schema_missing

DUE_SOON_DAYS = 7
CAUSES = ("disabled", "removed")
ACTIONS = ("reassign", "accept")
RESOLVE_ROLE = "manager"
HELD = (("access", "active"), ("system", "active"), ("commitment", "open"))
MAX_REASON = 500


class HandoverError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _log():
    return logging.getLogger(__name__)


def _key(project, account_id):
    return "handover:%s:%s" % (project["id"], account_id)


def link(project):
    return "/projects/%s/knowledge#handover" % project["slug"]


# ---------- leaving ----------

def _held(db, project, account_id):
    """[(ref, label)]: what this person owns in the project (active access items and systems, open commitments) and
    the unfinished tasks assigned to them."""
    out = []
    for kind, state in HELD:
        for row in db.query("SELECT number, title FROM knowledge_node WHERE project_id = ? AND kind = ? AND state = ?"
                            " AND owner_id = ? ORDER BY number", (project["id"], kind, state, account_id)):
            out.append(("node:%d" % row["number"], "%s K-%d %s" % (kind, row["number"], row["title"])))
    for row in db.query("SELECT number, title, status FROM project_task WHERE project_id = ? AND assignee_id = ?"
                        " ORDER BY number", (project["id"], account_id)):
        if row["status"] not in tasks.FINISHED:
            out.append(("task:%d" % row["number"], "task T-%d %s" % (row["number"], row["title"])))
    return out


def _projects_of(db, account_id):
    ids = {r["project_id"] for r in db.query("SELECT project_id FROM member WHERE account_id = ?", (account_id,))}
    ids |= {r["project_id"] for r in db.query("SELECT DISTINCT project_id FROM knowledge_node WHERE owner_id = ?",
                                              (account_id,))}
    ids |= {r["project_id"] for r in db.query("SELECT DISTINCT project_id FROM project_task WHERE assignee_id = ?",
                                              (account_id,))}
    return [p for p in (_project(db, i) for i in sorted(ids)) if p is not None]


def _project(db, project_id):
    return db.query_one("SELECT * FROM project WHERE id = ?", (project_id,))


def departure(db, account_id, moment, project_id=None, cause="disabled"):
    """-> {project slug: items added}. Commits; logs and returns {} on any error."""
    try:
        out = _departure(db, account_id, moment, project_id, cause)
    except Exception as exc:                 # noqa: BLE001 - the person has left either way; never undo that
        db.rollback()
        _log().warning("handover for %s skipped%s: %s", account_id,
                       " (run python -m central init-db)" if schema_missing(exc) else "", exc)
        return {}
    db.commit()
    return out


def _departure(db, account_id, moment, project_id, cause):
    if cause not in CAUSES:
        raise HandoverError("cause is disabled or removed")
    person = accounts.get(db, account_id)
    if person is None:
        return {}
    at = knowledge._at(moment)
    targets = [_project(db, project_id)] if project_id else _projects_of(db, account_id)
    out = {}
    for project in targets:
        if project is None:
            continue
        added = 0
        for ref, label in _held(db, project, account_id):
            if db.query_one("SELECT id FROM knowledge_handover WHERE project_id = ? AND account_id = ? AND item_ref = ?"
                            " AND state = 'open'", (project["id"], account_id, ref)):
                continue
            db.execute("DELETE FROM knowledge_handover WHERE project_id = ? AND account_id = ? AND item_ref = ?",
                       (project["id"], account_id, ref))       # a resolved row of an earlier leave: open it again
            db.execute("INSERT INTO knowledge_handover (id, project_id, account_id, cause, item_ref, label, state,"
                       " created_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                       (secrets.token_hex(16), project["id"], account_id, cause, ref, label[:300], at))
            added += 1
        if not added:
            continue
        out[project["slug"]] = added
        audit.record(db, "knowledge.handover", at, project_id=project["id"],
                     detail={"action": "opened", "person": person["email"], "cause": cause, "items": added})
        managers = [a for a in notifications.members_with(db, project, RESOLVE_ROLE) if a != account_id]
        words = "was removed from the project" if cause == "removed" else "can no longer sign in"
        notifications.notify(db, managers, project, "handover",
                             "%s %s and held %d thing%s only they knew: give each to someone or accept it."
                             % (person["email"], words, added, "s" if added != 1 else ""),
                             link(project), _key(project, account_id), moment)
    return out


# ---------- resolving ----------

def open_items(db, project):
    return db.query("SELECT h.*, a.email FROM knowledge_handover h JOIN account a ON a.id = h.account_id"
                    " WHERE h.project_id = ? AND h.state = 'open' ORDER BY h.created_at, a.email, h.item_ref",
                    (project["id"],))


def resolve(db, project, by, role, handover_id, action, moment, to=None, reason=None, via=None):
    """-> the updated row, or HandoverError. Commits."""
    if not projects.allows(role, RESOLVE_ROLE):
        raise HandoverError("only managers and above hand over what someone left", 403)
    row = db.query_one("SELECT * FROM knowledge_handover WHERE id = ? AND project_id = ?", (handover_id, project["id"]))
    if row is None:
        raise HandoverError("no such handover item in %s" % project["slug"], 404)
    if row["state"] != "open":
        raise HandoverError("that item was already handed over (%s)" % row["state"], 409)
    if action not in ACTIONS:
        raise HandoverError("action is reassign or accept")
    reason = (reason or "").strip()[:MAX_REASON]
    at = knowledge._at(moment)
    if action == "accept":
        if not reason:
            raise HandoverError("say why it can stay as it is (reason)")
        resolution, state = reason, "accepted"
    else:
        if to is None or to["id"] == row["account_id"]:
            raise HandoverError("choose the member who takes it over")
        if projects.effective_role(db, project, to) is None or to.get("disabled"):
            raise HandoverError("%s is not an active member of %s" % (to["email"], project["slug"]))
        kind, key = row["item_ref"].split(":", 1)
        current = knowledge.node(db, project, int(key)) if kind == "node" else None
        if kind == "node" and current is not None and current["owner_id"] != to["id"]:
            try:
                knowledge.edit(db, project, by, role, int(key), moment, reason or "handover from a person who left",
                               owner=to, via=via or "handover")
            except knowledge.KnowledgeError as exc:
                raise HandoverError(str(exc), exc.status)
        else:
            task = tasks.get(db, project["id"], int(key))
            if task is not None and task["status"] not in tasks.FINISHED:
                if not projects.allows(projects.effective_role(db, project, to), "developer"):
                    raise HandoverError("a task goes to a developer or above")
                tasks.release(db, project, task, to, moment)
        resolution, state = "given to %s%s" % (to["email"], ("; " + reason) if reason else ""), "reassigned"
    db.execute("UPDATE knowledge_handover SET state = ?, resolution = ?, resolved_by = ?, resolved_at = ? WHERE id = ?",
               (state, resolution[:MAX_REASON], by["id"], at, row["id"]))
    detail = {"action": action, "ref": row["item_ref"], "to": to["email"] if to else None}
    if via:
        detail["via"] = via
    audit.record(db, "knowledge.handover", at, account_id=by["id"], project_id=project["id"], detail=detail)
    if not db.query_one("SELECT id FROM knowledge_handover WHERE project_id = ? AND account_id = ? AND state = 'open'",
                        (project["id"], row["account_id"])):
        notifications.resolve(db, _key(project, row["account_id"]), moment)
    db.commit()
    return db.query_one("SELECT * FROM knowledge_handover WHERE id = ?", (row["id"],))


# ---------- what falls due ----------

def remind_due(db, project, moment):
    """-> account ids notified. Commits when it added any; never raises."""
    try:
        done = _remind_due(db, project, moment)
    except Exception as exc:                 # noqa: BLE001 - a reminder never breaks the page or beat it rides on
        db.rollback()
        if not schema_missing(exc):
            _log().warning("due reminders for %s skipped: %s", project.get("slug"), exc)
        return []
    if done:
        db.commit()
    return done


def _remind_due(db, project, moment):
    today = knowledge._at(moment)[:10]
    soon = (moment + datetime.timedelta(days=DUE_SOON_DAYS)).strftime("%Y-%m-%d")
    managers = notifications.members_with(db, project, RESOLVE_ROLE)
    active = set(notifications.members_with(db, project, "viewer"))
    done = []
    for row in db.query("SELECT number, kind, title, attrs, owner_id FROM knowledge_node WHERE project_id = ? AND"
                        " ((kind = 'commitment' AND state = 'open') OR (kind = 'access' AND state = 'active'))",
                        (project["id"],)):
        fields = json.loads(row["attrs"] or "{}")
        if row["kind"] == "commitment":
            due = fields.get("due_on")
            if not due or due > soon:
                continue
            text = ("Overdue since %s: %s" if due < today else "Due %s: %s") % (due, row["title"])
        else:
            due = fields.get("rotate_on")
            if not due or due > today:
                continue
            text = "Rotate access %s (rotation was due %s)" % (row["title"], due)
        who = [row["owner_id"]] if row["owner_id"] in active else managers
        done += notifications.notify(db, who, project, "due", text, "/projects/%s/knowledge/%d" % (
            project["slug"], row["number"]), "due:%s:%d:%s" % (project["id"], row["number"], today), moment)
    return done
