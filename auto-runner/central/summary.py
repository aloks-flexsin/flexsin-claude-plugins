"""A finished task's summary views (central task #35, Y4 to Y6): Developer, Project, Product and Client, each made only
from recorded facts: the task row, its `facts` (sent by the runner with its reports: autopr.task_facts and the cost),
its audit rows and the Supervisor's merge and deploy rows. Every sentence is a recorded fact or a fixed template; a
fact nobody recorded reads NOT_RECORDED.

- `phases(rows, deploys)`: where the time went, from the audit rows in order (see PHASES).
- `views(db, project, row, moment)`: {"developer", "project", "product", "client"}.
- `client_markdown(client)`: the Client view as plain markdown (the copied summary and `client-summary.md`).

The Client view is built from an allow-list (`client_view`), never from the internal dict, and every sentence in it
passes `clean_for_client`, which drops anything that looks like a file path, a link, an email address, a branch name
or an amount of money.
"""
import datetime
import json
import re

from . import sessions, tasks

NOT_RECORDED = "not recorded"
NOT_DEPLOYED = "not deployed"

# phase key -> label, in order. Each starts at the audit action named and ends where the next one starts:
#   queued            task.create -> the first task.claim (or task.take)
#   planning          a claim that leads to a plan, and each task.plan.changes -> the next task.plan.post
#   review            each task.plan.post -> the next task.plan.approve or task.plan.changes
#   waiting_to_build  task.plan.approve -> the next claim
#   building          that claim -> task.report with result done
#   merge             that report -> task.done
#   deploy            task.done -> the first supervisor.deploy.done after it (else open: "not deployed")
# Any gap (a stopped run, a claim that lapsed) counts in the phase before it.
PHASES = (("queued", "Waiting to be picked"), ("planning", "Planning"), ("review", "Waiting for approval"),
          ("waiting_to_build", "Waiting to build"), ("building", "Building"), ("merge", "Waiting for merge"),
          ("deploy", "Waiting for deploy"))
LABELS = dict(PHASES)
TASK_ACTIONS = ("task.create", "task.claim", "task.take", "task.plan.post", "task.plan.approve", "task.plan.changes",
                "task.plan.reject", "task.report", "task.done", "supervisor.plan.approve", "supervisor.plan.changes",
                "supervisor.merge.done")
USER_FACING = ("feature", "fix", "breaking")


def _t(at):
    try:
        return sessions.parse_iso(at)
    except (TypeError, ValueError):
        return None


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def audit_for(db, project_id):
    """{task number: [row, ...]} of the project's task audit rows (TASK_ACTIONS), oldest first, `detail` decoded and
    the account's email as `email`; and the project's `supervisor.deploy.done` rows."""
    marks = ", ".join("?" * len(TASK_ACTIONS))
    found = db.query("SELECT a.action, a.at, a.id, a.detail, c.email FROM audit a LEFT JOIN account c ON c.id = a.account_id"
                     " WHERE a.project_id = ? AND a.action IN (%s) ORDER BY a.at, a.id" % marks,
                     (project_id,) + TASK_ACTIONS)
    by_task = {}
    for r in found:
        try:
            detail = json.loads(r["detail"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(detail, dict) and isinstance(detail.get("number"), int):
            by_task.setdefault(detail["number"], []).append(dict(r, detail=detail))
    deploys = db.query("SELECT at FROM audit WHERE project_id = ? AND action = 'supervisor.deploy.done' ORDER BY at, id",
                       (project_id,))
    return by_task, [r["at"] for r in deploys]


def phases(rows, deploys):
    """Where a task's time went -> {"phases": [{key, label, seconds, open}], "total": seconds or None, "deployed": bool,
    "deployed_at", "merged_at"}. `rows` are the task's audit rows oldest first, `deploys` the times of the project's
    `supervisor.deploy.done` rows."""
    spent = {k: 0.0 for k, _ in PHASES}
    seen = set()
    phase, since, first, merged_at, deployed_at = None, None, None, None, None
    for r in rows:
        at = _t(r["at"])
        if at is None:
            continue
        action, detail = r["action"], r["detail"]
        nxt = phase
        if action == "task.create" and phase is None:
            nxt = "queued"
        elif action in ("task.claim", "task.take"):
            nxt = {"queued": "planning", "waiting_to_build": "building", None: "planning"}.get(phase, phase)
        elif action == "task.plan.post":
            nxt = "review"
        elif action in ("task.plan.changes", "supervisor.plan.changes"):
            nxt = "planning"
        elif action in ("task.plan.approve", "supervisor.plan.approve"):
            nxt = "waiting_to_build"
        elif action == "task.report" and detail.get("result") == "done":
            nxt = "merge"
        elif action == "task.done" and merged_at is None:
            nxt, merged_at = "deploy", at
        if nxt != phase:
            if phase is not None and since is not None:
                spent[phase] += (at - since).total_seconds()
            if first is None:
                first = at
            phase, since = nxt, at
            seen.add(nxt)
    if phase == "deploy" and merged_at is not None:
        deployed_at = next((_t(d) for d in deploys if _t(d) and _t(d) >= merged_at), None)
        if deployed_at is not None:
            spent["deploy"] += (deployed_at - since).total_seconds()
    end = deployed_at or merged_at
    out = []
    for key, label in PHASES:
        if key not in seen:
            continue
        is_open = key == "deploy" and deployed_at is None
        out.append({"key": key, "label": label, "seconds": None if is_open else round(spent[key]), "open": is_open})
    total = round((end - first).total_seconds()) if first is not None and end is not None else None
    return {"phases": out, "total": total, "deployed": deployed_at is not None,
            "deployed_at": sessions.iso(deployed_at) if deployed_at else None,
            "merged_at": sessions.iso(merged_at) if merged_at else None}


def span(seconds):
    """'3 h 20 min', '12 min', '45 s'."""
    if seconds is None:
        return NOT_RECORDED
    seconds = int(seconds)
    if seconds < 60:
        return "%d s" % seconds
    minutes = round(seconds / 60)
    if minutes < 60:
        return "%d min" % minutes
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return "%d h %d min" % (hours, minutes) if minutes else "%d h" % hours
    return "%d days %d h" % divmod(hours, 24)


# ---------- the views ----------

def _item_tests(facts):
    """{item: "pass" | "fail"} from the run's test results (any failing result fails the item)."""
    out = {}
    for t in facts.get("tests") or []:
        if not isinstance(t, dict) or not t.get("item"):
            continue
        ok = t.get("result") == "pass"
        out[t["item"]] = "pass" if ok and out.get(t["item"]) != "fail" else "fail"
    return out


def _items(facts):
    return [i for i in facts.get("items") or [] if isinstance(i, dict) and i.get("id")]


def _merge_evidence(db, project, number):
    from . import supervisor
    done = [d for p, d in supervisor.merge_marks(db, project["id"], number) if p == "done"]
    evidence = (done[-1].get("evidence") if done else None) or {}
    return [("%s: %s" % (k, v)) for k, v in sorted(evidence.items()) if isinstance(v, (str, int, float, bool))][:20]


def views(db, project, row, moment, audit=None, client_shows_cost=None):
    """The four views of a task -> {"developer", "project", "product", "client", "time"}."""
    facts = tasks.facts_of(row)
    by_task, deploys = audit if audit is not None else audit_for(db, project["id"])
    rows = by_task.get(row["number"], [])
    time = phases(rows, deploys)
    items = _items(facts)
    results = _item_tests(facts)
    flagged = [f for f in facts.get("files") or [] if isinstance(f, dict) and f.get("flags")]
    approvers = [r["email"] for r in rows if r["action"] in ("task.plan.approve", "supervisor.plan.approve") and r["email"]]
    mergers = [r["email"] for r in rows if r["action"] in ("task.done", "supervisor.merge.done") and r["email"]]
    developer = {
        "pr_url": row["pr_url"] or None, "ci": _merge_evidence(db, project, row["number"]),
        "commits": facts.get("commits"), "flagged": flagged,
        "tests": [{"id": i["id"], "title": i.get("title", ""), "added": i.get("tests_added"),
                   "result": results.get(i["id"])} for i in items],
        "blocker_answers": facts.get("blocker_answers"), "verify": [{"id": i["id"], "acceptance": i.get("acceptance") or ""}
                                                                    for i in items],
        "follow_ups": facts.get("follow_ups"), "suite": facts.get("suite"),
    }
    plan_rounds = sum(1 for r in rows if r["action"] in ("task.plan.changes", "supervisor.plan.changes"))
    retries = sum(1 for r in rows if r["action"] == "task.report" and r["detail"].get("result") != "done")
    project_view = {
        "time": time, "attempts": facts.get("attempts"), "retries": retries, "plan_rounds": plan_rounds,
        "cost_usd": facts.get("cost_usd"), "duration_s": facts.get("duration_s"),
        "window_points": facts.get("window_points"), "size": facts.get("size"),
        "test_seconds": facts.get("test_seconds"),
        "approved_by": approvers[-1] if approvers else None, "merged_by": mergers[-1] if mergers else None,
    }
    status = client_status(facts, time)
    product = {
        "intent": facts.get("problem") or None, "out_of_scope": facts.get("out_of_scope") or None,
        "changes": [{"id": i["id"], "kind": i.get("kind"), "sentence": i.get("change")} for i in items
                    if i.get("kind") in USER_FACING and i.get("change")],
        "acceptance": [{"id": i["id"], "title": i.get("title", ""),
                        "result": "pass" if i.get("state") == "done" and results.get(i["id"]) != "fail" else "fail"}
                       for i in items],
        "evidence": facts.get("browser_evidence"), "screenshots": _screenshots(db, project, row),
        "decisions": facts.get("blocker_answers"), "release": facts.get("release") or None,
        "live": time["deployed"], "limitations": facts.get("set_aside"), "follow_ups": facts.get("follow_ups"),
        "status": status,
    }
    shows_cost = project.get("client_shows_cost") if client_shows_cost is None else client_shows_cost
    return {"developer": developer, "project": project_view, "product": product, "time": time,
            "client": client_view(row, facts, time, status, bool(shows_cost))}


def _screenshots(db, project, row):
    from . import attachments
    try:
        return [a["filename"] for a in attachments.for_task(db, project["id"], row["number"])]
    except Exception:                                         # noqa: BLE001 - screenshots are optional here
        return []


def client_status(facts, time):
    """The first that applies: an item set aside -> "waiting for you"; a deploy after the merge -> "live"; otherwise
    "in testing"."""
    if facts.get("set_aside"):
        return "waiting for you"
    if time["deployed"]:
        return "live"
    return "in testing"


# ---------- the client view: an allow-list, cleaned ----------

_LEAKS = re.compile(r"(\$|@|https?://|www\.|/|\\|\b[\w-]+\.(py|js|ts|tsx|jsx|json|md|sql|html|css|yml|yaml|toml|txt|sh)\b"
                    r"|\b(feat|fix|chore|hot-fix|refactor|docs|test)/)", re.I)


def clean_for_client(text):
    """The sentence, or None when it holds anything that looks internal (a path, a link, an email address, a branch
    name, an amount of money)."""
    text = " ".join(str(text or "").split())
    if not text or _LEAKS.search(text):
        return None
    return text[:500]


def client_view(row, facts, time, status, shows_cost=False):
    """What a client sees, from an allow-list only: the title, the user-facing change sentences, the evidence captions,
    the status, the delivery date and what the client needs to do; duration and cost only when the project allows."""
    sentences = [s for s in (clean_for_client(i.get("change")) for i in _items(facts) if i.get("kind") in USER_FACING) if s]
    captions = [c for c in (clean_for_client(e.get("caption")) for e in facts.get("browser_evidence") or []
                            if isinstance(e, dict)) if c]
    actions = []
    for s in facts.get("set_aside") or []:
        if isinstance(s, dict):
            actions.append(clean_for_client(s.get("detail")) or "A question for you is waiting; your contact will ask it.")
    delivered = time.get("deployed_at") or time.get("merged_at")
    out = {"title": clean_for_client(row["title"]) or "Task %d" % row["number"], "changes": sentences,
           "checked": captions, "status": status, "delivered": delivered[:10] if delivered else None, "actions": actions}
    if shows_cost:
        cost = facts.get("cost_usd")
        out["cost"] = "$%.2f" % cost if _number(cost) else NOT_RECORDED
        out["duration"] = span(time.get("total"))
    return out


def client_markdown(client):
    """The Client view as plain markdown."""
    lines = ["# %s" % client["title"], "", "Status: %s" % client["status"]]
    if client.get("delivered"):
        lines.append("Delivered: %s" % client["delivered"])
    if "duration" in client:
        lines.append("Time taken: %s" % client["duration"])
        lines.append("Cost: %s" % client["cost"])
    lines += ["", "## What changed"]
    lines += ["- %s" % s for s in client["changes"]] or ["- %s" % NOT_RECORDED]
    if client["checked"]:
        lines += ["", "## Checked in the browser"] + ["- %s" % c for c in client["checked"]]
    if client["actions"]:
        lines += ["", "## What we need from you"] + ["- %s" % a for a in client["actions"]]
    return "\n".join(lines) + "\n"


# ---------- the project report (Y8) ----------

def _median(values):
    values = sorted(v for v in values if _number(v))
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


WEEKS = 12


def report(db, project, moment):
    """The project's rollups from stored rows only -> {"weeks", "cycle", "phases", "sizes", "rework", "blockers"}."""
    done = db.query("SELECT * FROM project_task WHERE project_id = ? AND status = 'done' ORDER BY number", (project["id"],))
    audit = audit_for(db, project["id"])
    by_task, deploys = audit
    this_monday = (moment.astimezone(datetime.timezone.utc) - datetime.timedelta(days=moment.weekday())).date()
    weeks = [{"start": this_monday - datetime.timedelta(weeks=n), "count": 0} for n in range(WEEKS - 1, -1, -1)]
    totals, per_phase, sizes, rework = [], {k: [] for k, _ in PHASES}, {}, 0
    for row in done:
        finished = _t(row["merged_at"] or row["updated_at"])
        if finished is not None:
            monday = (finished - datetime.timedelta(days=finished.weekday())).date()
            for w in weeks:
                if w["start"] == monday:
                    w["count"] += 1
        rows = by_task.get(row["number"], [])
        time = phases(rows, deploys)
        if time["total"] is not None:
            totals.append(time["total"])
        for p in time["phases"]:
            if p["seconds"] is not None:
                per_phase[p["key"]].append(p["seconds"])
        facts = tasks.facts_of(row)
        size = facts.get("size") or "unsized"
        s = sizes.setdefault(size, {"size": size, "count": 0, "cost": [], "duration": []})
        s["count"] += 1
        s["cost"].append(facts.get("cost_usd"))
        s["duration"].append(facts.get("duration_s"))
        if any(r["action"] in ("task.plan.changes", "supervisor.plan.changes") or
               (r["action"] == "task.report" and r["detail"].get("result") != "done") for r in rows):
            rework += 1
    answered = db.query("SELECT created_at, updated_at FROM blocker WHERE project_id = ? AND status NOT IN ('OPEN', "
                        "'ESCALATED')", (project["id"],))
    waits = [(_t(b["updated_at"]) - _t(b["created_at"])).total_seconds() for b in answered
             if _t(b["updated_at"]) and _t(b["created_at"])]
    order = {"S": 0, "M": 1, "L": 2}
    return {
        "weeks": [{"start": w["start"].isoformat(), "count": w["count"]} for w in weeks],
        "done": len(done), "cycle": _median(totals),
        "phases": [{"key": k, "label": label, "median": _median(per_phase[k])} for k, label in PHASES],
        "sizes": [{"size": s["size"], "count": s["count"], "cost": _median(s["cost"]), "duration": _median(s["duration"])}
                  for s in sorted(sizes.values(), key=lambda s: order.get(s["size"], 9))],
        "rework": (rework / len(done)) if done else None, "rework_count": rework,
        "blockers": _median(waits), "blockers_count": len(waits),
    }
