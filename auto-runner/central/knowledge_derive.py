"""Project memory that fills itself (decision record 0013, phase 2): central turns rows it already keeps into knowledge
entries, inside the transaction of the action that made the row, through `knowledge.derive` (never commits, never
fails the action, the same row twice gives one entry).

| When | Entry | source_ref |
| --- | --- | --- |
| a plan is approved, sent back or rejected (`tasks.decide`, the plan gate included) | decision, `decided_in` T-n | `plan:<n>:<decided_at>` |
| a blocker is answered (`deliveries.record_decision`) | decision, `about` the blocker | `blocker:<id>:<version>` |
| a deploy fails or is rolled back (`supervisor.deploy_record`) | open incident, `about` T-n when given | `deploy:<sha>:<phase>` |
| a run stops with an error (`notifications.run_stopped`) | open incident, `about` T-n | `run:<run id>` |

`backfill(db, project=None)` replays the rows of the past through the same functions (`python -m central
knowledge-backfill`); it commits once per project and is safe to run again.
"""
import hashlib
import json
import logging

from . import knowledge

PLAN_WORDS = {"approved": "approved", "changes_requested": "sent back", "rejected": "rejected"}
DEPLOY_WORDS = {"failed": "failed", "rolled_back": "rolled back"}
MAX_EXCERPT = 600
MAX_OUTPUT = 500


def _intent(plan):
    """The plan's `## Intent` section (else its start), cut for the entry's text."""
    text = plan or ""
    at = text.find("## Intent")
    if at >= 0:
        rest = text[at + len("## Intent"):]
        end = rest.find("\n## ")
        text = rest[:end] if end >= 0 else rest
    return text.strip()[:MAX_EXCERPT]


def plan_decision(db, project, row, account, status, comment, at, moment, by_gate=False):
    """A plan decision (row is the task before the decision; `at` its decided_at) -> the entry, or None."""
    words = PLAN_WORDS.get(status)
    if words is None:
        return None
    who = "the plan gate" if by_gate else (account.get("email") if account else None) or "NOT_RECORDED"
    title = "Plan %s%s: T-%d %s" % (words, " by the plan gate" if by_gate else "", row["number"], row["title"])
    body = "Decided by %s.\n\nWhat the plan set out to do:\n%s" % (who, _intent(row.get("plan")) or "NOT_RECORDED")
    attrs = {"choice": "plan %s" % words, "reason": comment or ""}
    return knowledge.derive(db, project, "decision", title, moment, "plan:%d:%s" % (row["number"], at), body=body,
                            attrs=attrs, links=[("decided_in", "task:%d" % row["number"])])


def blocker_answer(db, project, blocker, version, account, role, option, text, moment):
    """A blocker answered by a person -> the entry, or None."""
    question = (blocker.get("question") or "").strip() or "a blocker without a question"
    title = "Blocker answered: %s" % question
    body = "Question: %s\n\nAnswer: %s%s\n\nAnswered by %s (%s)." % (
        question, option or "", (" " + text) if text and option else (text or ""),
        account["email"] if account else "NOT_RECORDED", role or "NOT_RECORDED")
    attrs = {"context": question, "choice": option or "", "reason": text or ""}
    return knowledge.derive(db, project, "decision", title, moment,
                            "blocker:%s:%d" % (blocker["blocker_id"], version), body=body, attrs=attrs,
                            links=[("about", "blocker:%s" % blocker["blocker_id"])])


def deploy_failed(db, project, phase, sha, reasons, output, task, at, moment):
    """A deploy that failed or was rolled back -> an open incident, or None for any other phase."""
    words = DEPLOY_WORDS.get(phase)
    if words is None or not sha:
        return None
    cause = "; ".join(r for r in (reasons or []) if isinstance(r, str))
    tail = (output or "")[-MAX_OUTPUT:]
    title = "Deploy %s: %s%s" % (words, sha[:12], (" (T-%d)" % task) if task else "")
    body = "The deploy of %s %s.%s" % (sha, words, ("\n\nLast output:\n" + tail) if tail else "")
    attrs = {"happened_at": at, "impact": "the deploy of %s %s" % (sha[:12], words), "cause": cause}
    links = [("about", "task:%d" % task)] if isinstance(task, int) and not isinstance(task, bool) else []
    return knowledge.derive(db, project, "incident", title, moment, "deploy:%s:%s" % (sha[:64], phase), body=body,
                            attrs=attrs, links=links)


def run_incident(db, project, event, at, moment):
    """A run_end that stopped with an error (as notifications.run_stopped tells someone) -> an open incident, or None."""
    from . import notifications, ui
    detail = event.get("detail") if isinstance(event.get("detail"), dict) else {}
    exit_code, reason = detail.get("exit"), detail.get("reason")
    run = event.get("run")
    if exit_code in (0, None) or reason in notifications.QUIET_REASONS or not isinstance(run, str) or not run:
        return None
    task = detail.get("task") if isinstance(detail.get("task"), int) and not isinstance(detail.get("task"), bool) else None
    why = ui.reason_text(reason) or "exit %s" % exit_code
    title = "Run stopped%s: %s" % ((" on T-%d" % task) if task else "", why)
    body = "Run %s stopped with exit %s%s." % (run, exit_code, (" (%s)" % reason) if reason else "")
    step = ui.next_step(reason)
    if step:
        body += "\n\nNext step: %s" % step
    attrs = {"happened_at": at, "impact": "the run stopped before it finished", "cause": why}
    return knowledge.derive(db, project, "incident", title, moment, "run:%s" % run[:150], body=body, attrs=attrs,
                            links=[("about", "task:%d" % task)] if task else [])


# ---------- the past ----------

def _count(counts, key, entry):
    if entry is not None and entry.get("created"):
        counts[key] += 1


def backfill(db, moment, project=None):
    """Replay decided plans, answered blockers, failed deploys and stopped runs of one project (or every project)
    through the functions above and commit -> {"plans", "blockers", "deploys", "runs"}: entries made now."""
    from . import accounts, projects as projects_mod
    counts = {"plans": 0, "blockers": 0, "deploys": 0, "runs": 0}
    targets = [project] if project is not None else db.query("SELECT * FROM project ORDER BY slug")
    for p in targets:
        for row in db.query("SELECT * FROM project_task WHERE project_id = ? AND decided_at IS NOT NULL ORDER BY number",
                            (p["id"],)):
            status = row["status"] if row["status"] in PLAN_WORDS else "approved"
            who = accounts.get(db, row["decided_by"]) if row["decided_by"] else None
            by_gate = bool(who and who["role"] == accounts.SUPERVISOR)
            _count(counts, "plans", plan_decision(db, p, row, who, status, row["decision_comment"], row["decided_at"],
                                                  moment, by_gate=by_gate))
        for row in db.query("SELECT c.version, c.option_label, c.text, c.account_id, b.blocker_id, b.question"
                            " FROM decision c JOIN blocker b ON b.id = c.blocker_ref WHERE b.project_id = ?"
                            " ORDER BY c.created_at, c.version", (p["id"],)):
            who = accounts.get(db, row["account_id"]) if row["account_id"] else None
            role = projects_mod.effective_role(db, p, who) if who else None
            _count(counts, "blockers", blocker_answer(db, p, row, row["version"], who, role, row["option_label"],
                                                      row["text"], moment))
        for row in db.query("SELECT action, detail, at FROM audit WHERE project_id = ? AND action IN"
                            " ('supervisor.deploy.failed', 'supervisor.deploy.rolled_back') ORDER BY at, id", (p["id"],)):
            d = _json(row["detail"])
            _count(counts, "deploys", deploy_failed(db, p, row["action"].rsplit(".", 1)[1], d.get("sha"), d.get("reasons"),
                                                    d.get("output"), d.get("task"), row["at"], moment))
        for row in db.query("SELECT body, received_at FROM event WHERE project_id = ? AND type = 'run_end'"
                            " ORDER BY received_at, id", (p["id"],)):
            _count(counts, "runs", run_incident(db, p, _json(row["body"]), row["received_at"], moment))
        db.commit()
    return counts


def _json(text):
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# ---------- what an agent decided ----------

MAX_DECISIONS = 20


def agent_decisions(value):
    """The `decisions` a session sends with post_plan or finish_task -> [{title, reason}], or KnowledgeError. Checked
    before the task changes, so a bad list refuses the call instead of losing the decisions."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_DECISIONS:
        raise knowledge.KnowledgeError("decisions is a list of at most %d {title, reason}" % MAX_DECISIONS)
    out = []
    for d in value:
        if not isinstance(d, dict) or set(d) - {"title", "reason"} or not isinstance(d.get("title"), str) \
                or not d["title"].strip() or not isinstance(d.get("reason", ""), str):
            raise knowledge.KnowledgeError("each decision is {title, reason}: what was chosen and why")
        out.append({"title": d["title"].strip(), "reason": (d.get("reason") or "").strip()})
    return out


def record_agent_decisions(db, project, account, role, number, decisions, moment):
    """Store checked decisions as recorded entries `decided_in` T-n (the same title twice for a task is one entry)
    -> ["K-<n>", ...]. Each commits on its own; one that is refused (a secret in an access item cannot happen here: they
    are decisions) is skipped, so the task's report stands."""
    refs = []
    for d in decisions:
        key = hashlib.sha256(d["title"].lower().encode("utf-8")).hexdigest()[:16]
        try:
            row = knowledge.record(db, project, account, "decision", d["title"], moment,
                                   attrs={"reason": d["reason"]} if d["reason"] else None,
                                   links=[("decided_in", "task:%d" % number)], role=role,
                                   source_ref="agent:%d:%s" % (number, key), via="mcp")
        except knowledge.KnowledgeError as exc:
            logging.getLogger(__name__).warning("decision %r on T-%d skipped: %s", d["title"], number, exc)
            continue
        refs.append("K-%d" % row["number"])
    return refs
