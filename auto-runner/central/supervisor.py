"""Supervisor API (decision record 0010): who the caller is, one project's state (read-only), adding a task that traces
to asked-for work (6a), plan decisions, merge records, and releasing or reassigning a task (the task pool).

Every route takes a personal token. All but `whoami` need an account with the `supervisor` role. `state` (any project,
no membership needed) never shows a claim id and writes nothing.

The `supervisor` account is the platform's own service account (made on the command line, never through a workspace), so
it acts in every project of every workspace by design (decision record 0016); every other caller goes through
`projects.effective_role`, which refuses a project of a workspace the account does not belong to.
"""
import datetime
import json

from flask import Blueprint, jsonify, request

from . import accounts, audit, auth, personal, projects, runners, sessions, tasks, tokens
from .blockers import ANSWERABLE, _content
from .db import get_db

bp = Blueprint("supervisor", __name__)


def _caller(db):
    """-> the token's account (None for a project token, which has none); 401 without a valid token."""
    raw = tokens._bearer()
    if raw and raw.startswith(personal.PREFIX):
        moment = auth.now()
        row, account = personal.lookup(db, raw, moment)
        if row is None:
            tokens._fail(401, "a valid bearer token is required")
        personal.touch(db, row, moment)
        return account
    if raw and tokens.lookup(db, raw) is not None:
        return None
    tokens._fail(401, "a valid bearer token is required")


@bp.get("/api/v1/supervisor/whoami")
def whoami():
    account = _caller(get_db())
    if account is None:
        return jsonify(role=None, email=None)
    return jsonify(role=account["role"], email=account["email"])


STAGE_MIN_ROLE = "developer"      # decision record 0012, Phase 8: a member's own token may act as the Supervise stage


def acts_as_supervisor(db, project, account):
    """True for a supervisor account (back-compat) and for a developer-or-above member of `project` acting as the
    Supervise stage under their own sign-in (decision record 0012, Phase 8)."""
    if account is None or project is None:
        return False
    return account["role"] == accounts.SUPERVISOR or projects.allows(projects.effective_role(db, project, account),
                                                                     STAGE_MIN_ROLE)


def _stage_project(db, refusal):
    """-> (account, project, None) for a caller allowed on `?project=<slug>`, else (account, project, error response).
    401 without a valid token. A supervisor account gets 404 for an unknown project; anyone else gets 403 both for an
    unknown project and for one where they are below developer, so a slug's existence is not revealed."""
    account = _caller(db)
    project = projects.get_by_slug(db, request.args.get("project"))
    if account is not None and account["role"] == accounts.SUPERVISOR and project is None:
        return account, None, _error("no such project", 404)
    if not acts_as_supervisor(db, project, account):
        tokens._fail(403, refusal)
    return account, project, None


def _as(account):
    """Audit detail naming who acted: nothing extra for a supervisor account, `{"as": "supervise stage"}` for a member."""
    return {} if account["role"] == accounts.SUPERVISOR else {"as": "supervise stage"}


PLAN_ROUND_CAP = 2          # a plan is sent back at most this many times, then it goes to a person
POST_MARKS = ("task.plan.post", "task.create")                    # a runner put a (new) plan up for review
DECISIONS = ("approve", "changes", "escalate")


def plan_marks(db, project_id):
    """-> {task number: {"rounds": supervisor.plan.changes rows, "decided": the supervisor's decision on the CURRENT plan
    post ("approve", "changes", "escalate") or None}}, read from the audit rows (no column; a new plan post starts afresh)."""
    names = ["supervisor.plan." + d for d in DECISIONS] + list(POST_MARKS)
    found = db.query("SELECT action, detail FROM audit WHERE project_id = ? AND action IN (%s) ORDER BY at, id"
                     % ",".join("?" * len(names)), (project_id,) + tuple(names))
    out = {}
    for row in found:
        try:
            detail = json.loads(row["detail"] or "{}")
        except (TypeError, ValueError):
            continue
        number = detail.get("number") if isinstance(detail, dict) else None
        if number is None:
            continue
        mark = out.setdefault(number, {"rounds": 0, "decided": None})
        if row["action"] in POST_MARKS:
            mark["decided"] = None
        else:
            decision = row["action"].rsplit(".", 1)[1]
            mark["decided"] = decision
            if decision == "changes":
                mark["rounds"] += 1
    return out


def _task(marks, row, moment):
    mark = marks.get(row["number"], {})
    out = tasks.public(row, moment, full=True)
    out.update(plan_rounds=mark.get("rounds", 0), plan_decided=mark.get("decided"), merged_at=row["merged_at"],
               created_at=row["created_at"])
    return out


def _blocker(row):
    content = _content(row)
    return {"id": row["blocker_id"], "status": row["status"],
            "question": row["question"] or content.get("question") or "", "created_at": row["created_at"]}


@bp.get("/api/v1/supervisor/state")
def state():
    db = get_db()
    account, project, refused = _stage_project(db, "the supervisor state needs a supervisor account or a developer+ member")
    if refused is not None:
        return refused
    moment = auth.now()
    runners.notify_silent(db, project, moment)                # the Supervisor's pass is a contact (task #31)
    from . import knowledge_handover
    knowledge_handover.remind_due(db, project, moment)
    marks = ",".join("?" * len(ANSWERABLE))
    blocked = db.query("SELECT * FROM blocker WHERE project_id = ? AND status IN (%s) ORDER BY created_at, id" % marks,
                       (project["id"],) + tuple(ANSWERABLE))
    marks = plan_marks(db, project["id"])
    return jsonify(project=project["slug"], autonomy=projects.autonomy(project), last_deploy=last_deploy(db, project["id"]),
                   tasks=[_task(marks, r, moment) for r in tasks.for_project(db, project["id"])],
                   runners=[dict(runners.public(r, moment), id=r["id"], paused_by_supervisor=(
                       r["control"] == "pause" and runners.paused_by_supervisor(r)))
                            for r in runners.for_project(db, project["id"])],
                   blockers=[_blocker(r) for r in blocked])


@bp.post("/api/v1/supervisor/tasks")
def add_task():
    """The supervisor adds a task (decision record 0010, 6a) with `?project=<slug>` and `{"title", "description", "from",
    "assignee": email, "plan", "items", "priority", "depends_on"}` (priority and depends_on as on any task). `from` (what the task traces to) is required and is appended to the description
    as "From: ...". The assignee must be a member who can run runners (developer or above); their runner takes the task.
    Without an assignee (left out or null) the task goes to the project's pool and the first free runner takes it.
    With `plan` and `items` the task waits for plan approval (`plan_review`, no claim) and a person decides it: the
    supervisor never approves or sends back a plan on a task it added. Otherwise the task is `open` and the assignee's
    runner plans it. Writes `task.create` and `supervisor.task.add` audit rows."""
    db = get_db()
    account, project, refused = _stage_project(db, "adding a task this way needs a supervisor account or a developer+ member")
    if refused is not None:
        return refused
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    email = body.get("assignee")
    assignee = None
    if email is not None and not (isinstance(email, str) and not email.strip()):
        assignee = accounts.find_by_email(db, email.strip()) if isinstance(email, str) else None
        if assignee is None:
            return _error("assignee must be the email of a member who can run runners, or left out for the pool", 400)
    moment = auth.now()
    if open_task_titled(db, project, body.get("title")) is not None:     # two passes adding the same task (T-39)
        return _error("an open task already has this title: another supervisor added it", 409)
    plan, items = body.get("plan"), body.get("items")
    with_plan = bool((isinstance(plan, str) and plan.strip()) or (isinstance(items, str) and items.strip()))
    try:
        if with_plan:
            plan = tasks._text(plan, tasks.MAX_PLAN, "the plan", required=True)
            items = tasks._text(items, tasks.MAX_PLAN, "the items", required=True)
        row = tasks.create(db, project, account, assignee, body.get("title"), body.get("description"), moment,
                           status="plan_review" if with_plan else "open", plan=plan if with_plan else "",
                           items=items if with_plan else "", source=body.get("from"),
                           priority=body.get("priority"), depends_on=body.get("depends_on"), as_stage=True)
    except tasks.TaskError as e:
        db.rollback()
        return _error(str(e), e.status)
    audit.record(db, "task.create", sessions.iso(moment), account_id=account["id"], project_id=project["id"],
                 detail={"number": row["number"], "via": "supervisor", "approval": "page" if with_plan else None})
    audit.record(db, "supervisor.task.add", sessions.iso(moment), account_id=account["id"], project_id=project["id"],
                 detail={**_as(account), "number": row["number"], "from": body.get("from").strip(), "assignee": assignee["email"] if assignee else None,
                         "with_plan": with_plan})
    if with_plan:
        tasks.notify_plan(db, project, row, moment)
    db.commit()
    response = jsonify(task=tasks.public(row, moment, full=True))
    response.status_code = 201
    return response


def _reasons(value):
    if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
        return []
    return [r.strip()[:300] for r in value if r.strip()][:20]


def _error(message, status):
    response = jsonify(error=message)
    response.status_code = status
    return response


@bp.post("/api/v1/supervisor/tasks/<int:number>/plan-decision")
def plan_decision(number):
    """The supervisor decides on a waiting plan: `{"decision": "approve" | "changes" | "escalate", "reasons": [...],
    "policy_sha": "...", "comment": "..."}` with `?project=<slug>`. Approve and changes go through `tasks.decide`.
    Escalate leaves the plan waiting for a person and tells the managers. Each call writes one
    `supervisor.plan.<decision>` audit row with the policy SHA and the reasons. Repeating the call for a plan post that
    has a decision is a no-op.

    Auto mode (the project's `autonomy` is "auto", the task is not marked manual and the body's optional `autonomy`
    (the caller's repository setting) is not "manual"; decision record 0012): the
    supervisor decides without a manager membership, also on tasks it added itself, and a `changes` after
    PLAN_ROUND_CAP earlier ones becomes `approve` of the latest plan, with the reasons. A task marked manual in an auto
    project: approve and changes become `escalate`. Manual project: as before, a `changes` after PLAN_ROUND_CAP and an
    approve or changes on a task the supervisor added become `escalate`, and approve/changes need a manager membership."""
    db = get_db()
    account, project, refused = _stage_project(db, "plan decisions need a supervisor account or a developer+ member")
    if refused is not None:
        return refused
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    decision = body.get("decision")
    if decision not in DECISIONS:
        return _error('decision is "approve", "changes" or "escalate"', 400)
    row = tasks.get(db, project["id"], number)
    if row is None:
        return _error("no such task", 404)
    moment = auth.now()
    mark = plan_marks(db, project["id"]).get(number, {"rounds": 0, "decided": None})
    if mark["decided"] is not None:                          # this plan post already has a decision
        return jsonify(task=tasks.public(row, moment), decision=mark["decided"], already=True, converted=False)
    reasons = _reasons(body.get("reasons"))
    comment = body.get("comment")
    comment = comment if isinstance(comment, str) and comment.strip() else "; ".join(reasons)
    # auto only when the project is (central's switch), the task is not marked manual, and the caller's repository is
    # not in manual mode (the client sends its `.claude/auto.json` autonomy; none sent counts as auto)
    auto = tasks.auto_mode(project, row) and body.get("autonomy") != "manual"
    converted = decision == "changes" and mark["rounds"] >= PLAN_ROUND_CAP
    if converted and auto:
        decision = "approve"
        reasons.append("the plan was already sent back %d times: the supervisor approves the latest plan (auto mode)"
                       % mark["rounds"])
        comment = "; ".join(reasons)
    elif converted:
        decision = "escalate"
        reasons.append("the plan was already sent back %d times: a person decides" % mark["rounds"])
    if decision != "escalate" and tasks.manual(row) and projects.autonomy(project) == "auto":
        converted = True                                     # a person marked this task manual
        decision = "escalate"
        reasons.append("this task is marked manual: a person decides its plan")
    elif decision != "escalate" and not auto and row["created_by"] == account["id"]:
        converted = True                                     # manual mode: it never decides on work it added itself
        decision = "escalate"
        reasons.append("the supervisor added this task: a person decides its plan")
    sha = body.get("policy_sha") if isinstance(body.get("policy_sha"), str) else None
    try:
        if decision == "escalate":
            if row["status"] != "plan_review":
                raise tasks.TaskError("task %d has no plan waiting for approval" % number, 409)
            tasks.notify_plan(db, project, row, moment)
            updated = row
        else:
            updated = tasks.decide(db, project, row, account, decision, comment, moment, as_stage=True)
    except tasks.TaskError as e:
        db.rollback()
        return _error(str(e), e.status)
    audit.record(db, "supervisor.plan." + decision, sessions.iso(moment), account_id=account["id"], project_id=project["id"],
                 detail={**_as(account), "number": number, "policy_sha": sha, "reasons": reasons, "converted": converted,
                         "round": mark["rounds"] + (1 if decision == "changes" else 0)})
    db.commit()
    return jsonify(task=tasks.public(updated, moment), decision=decision, already=False, converted=converted)


# ---------- each Supervisor decision once (central task T-39) ----------
# Every developer's watcher runs a Supervisor pass, so two passes may see the same ready pull request, the same new
# deploy or the same due release at once. The first to record it wins; the others get 409 and skip it. A lease ends
# when its outcome is recorded, or after its time runs out (a pass that died midway does not block the next forever).

MERGE_LEASE = datetime.timedelta(minutes=15)
DEPLOY_LEASE = datetime.timedelta(minutes=20)


def open_task_titled(db, project, title):
    """-> the number of a task of the project that is not finished and has this title (case and spaces ignored), or
    None."""
    want = " ".join(str(title or "").split()).casefold()
    if not want:
        return None
    for r in db.query("SELECT number, title, status FROM project_task WHERE project_id = ?", (project["id"],)):
        if r["status"] not in tasks.FINISHED and " ".join((r["title"] or "").split()).casefold() == want:
            return r["number"]
    return None


def _rows(db, project_id, like):
    out = []
    for r in db.query("SELECT action, detail, at FROM audit WHERE project_id = ? AND action LIKE ? ORDER BY at, id",
                      (project_id, like)):
        try:
            detail = json.loads(r["detail"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(detail, dict):
            out.append((r["action"].rsplit(".", 1)[1], detail, sessions.parse_iso(r["at"])))
    return out


def merge_in_progress(db, project_id, number, moment):
    """True while another pass holds the merge of task `number`: its latest merge row is a `decided` younger than
    MERGE_LEASE (no `done` or `failed` after it)."""
    rows = [r for r in _rows(db, project_id, "supervisor.merge.%") if r[1].get("number") == number]
    return bool(rows) and rows[-1][0] == "decided" and moment - rows[-1][2] < MERGE_LEASE


def deploy_in_progress(db, project_id, moment):
    """True while another pass holds a deploy: the project's latest deploy row is a `started` younger than
    DEPLOY_LEASE (no `done`, `failed` or `rolled_back` after it)."""
    rows = _rows(db, project_id, "supervisor.deploy.%")
    return bool(rows) and rows[-1][0] == "started" and moment - rows[-1][2] < DEPLOY_LEASE


MERGE_PHASES = ("decided", "done", "failed", "refused")


def merge_marks(db, project_id, number):
    """-> the task's `supervisor.merge.*` audit rows as (phase, detail), oldest first."""
    found = db.query("SELECT action, detail FROM audit WHERE project_id = ? AND action LIKE 'supervisor.merge.%' "
                     "ORDER BY at, id", (project_id,))
    out = []
    for row in found:
        try:
            detail = json.loads(row["detail"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(detail, dict) and detail.get("number") == number:
            out.append((row["action"].rsplit(".", 1)[1], detail))
    return out


@bp.post("/api/v1/supervisor/tasks/<int:number>/merge")
def merge_record(number):
    """The supervisor records a merge in phases, with `?project=<slug>` and `{"phase": "decided" | "done" | "failed" |
    "refused", "sha", "method", "reasons", "evidence", "merge_sha"}`. It merges nothing itself (the pass calls the forge
    between `decided` and `done`/`failed`); it writes one `supervisor.merge.<phase>` audit row per call, and `done` also
    sets `project_task.merged_at` and makes the task `done` (claim ended; a `task.done` audit row) unless it is already
    done or rejected. `decided` is refused (409) for a task already merged; `done` and `failed` need an
    earlier `decided` for the same SHA. A `refused` that repeats the previous row (same SHA and reasons) and a `done`
    for a merged task are no-ops (`already: true`)."""
    db = get_db()
    account, project, refused = _stage_project(db, "merge records need a supervisor account or a developer+ member")
    if refused is not None:
        return refused
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    phase = body.get("phase")
    if phase not in MERGE_PHASES:
        return _error('phase is "decided", "done", "failed" or "refused"', 400)
    row = tasks.get(db, project["id"], number)
    if row is None:
        return _error("no such task", 404)
    sha = body.get("sha") if isinstance(body.get("sha"), str) else None
    if phase != "refused" and not sha:
        return _error("sha is required", 400)
    moment = auth.now()
    reasons = _reasons(body.get("reasons"))
    marks = merge_marks(db, project["id"], number)
    if (phase == "refused" and marks and marks[-1][0] == "refused" and marks[-1][1].get("sha") == sha
            and marks[-1][1].get("reasons") == reasons):
        return jsonify(task=tasks.public(row, moment), phase=phase, already=True)
    if phase == "decided" and row["merged_at"]:
        return _error("task %d is already merged" % number, 409)
    if phase == "decided" and merge_in_progress(db, project["id"], number, moment):
        return _error("another supervisor is merging task %d" % number, 409)
    if phase in ("done", "failed"):
        if not any(p == "decided" and d.get("sha") == sha for p, d in marks):
            return _error("no merge was decided for that SHA", 409)
        if phase == "done" and row["merged_at"]:
            return jsonify(task=tasks.public(row, moment), phase=phase, already=True)
    evidence = body.get("evidence") if isinstance(body.get("evidence"), dict) else {}
    merge_sha = body.get("merge_sha") if isinstance(body.get("merge_sha"), str) else None
    method = body.get("method") if isinstance(body.get("method"), str) else None
    branch = _branch_outcome(body.get("branch")) if phase == "done" else None
    if phase == "done":
        db.execute("UPDATE project_task SET merged_at = ? WHERE id = ?", (sessions.iso(moment), row["id"]))
        if tasks.mark_done(db, project, row, account["id"], moment):      # merged is done: the task leaves the pool
            audit.record(db, "task.done", sessions.iso(moment), account_id=account["id"], project_id=project["id"],
                         detail={"number": number, "via": "merge", "from": row["status"]})
        row = tasks.get(db, project["id"], number)
    audit.record(db, "supervisor.merge." + phase, sessions.iso(moment), account_id=account["id"], project_id=project["id"],
                 detail={**_as(account), "number": number, "sha": sha, "method": method, "reasons": reasons, "evidence": evidence,
                         "merge_sha": merge_sha, **({"branch": branch} if branch else {})})
    db.commit()
    return jsonify(task=tasks.public(row, moment), phase=phase, already=False)


BRANCH_OUTCOMES = ("deleted", "gone", "kept", "failed")


def _branch_outcome(value):
    """What the merge step did with the merged PR's branch (T-36, Y9), as recorded: {branch, outcome, reason} with
    short texts, or None when the pass sent nothing usable."""
    if not isinstance(value, dict) or value.get("outcome") not in BRANCH_OUTCOMES:
        return None
    text = lambda v, n: v[:n] if isinstance(v, str) else ""                      # noqa: E731
    return {"branch": text(value.get("branch"), 300), "outcome": value["outcome"], "reason": text(value.get("reason"), 300)}


DEPLOY_PHASES = ("started", "done", "failed", "rolled_back")
MAX_DEPLOY_OUTPUT = 2000


def last_deploy(db, project_id):
    """-> the project's latest `supervisor.deploy.*` audit row as {"sha", "phase", "at"}, or None (never deployed)."""
    row = db.query_one("SELECT action, detail, at FROM audit WHERE project_id = ? AND action LIKE 'supervisor.deploy.%' "
                       "ORDER BY at DESC, id DESC LIMIT 1", (project_id,))
    if row is None:
        return None
    try:
        detail = json.loads(row["detail"] or "{}")
    except (TypeError, ValueError):
        detail = {}
    return {"sha": detail.get("sha") if isinstance(detail, dict) else None,
            "phase": row["action"].rsplit(".", 1)[1], "at": row["at"]}


@bp.post("/api/v1/supervisor/deploys")
def deploy_record():
    """The supervisor records a deploy of the base branch (decision record 0012, Phase 5), with `?project=<slug>` and
    `{"phase": "started" | "done" | "failed" | "rolled_back", "sha", "reasons", "output", "task"}`. It deploys nothing
    itself (the pass runs the project's deploy command between `started` and `done`/`failed`). One
    `supervisor.deploy.<phase>` audit row per call; `output` (the command's last lines) is cut to its last
    MAX_DEPLOY_OUTPUT characters. `done`, `failed` and `rolled_back` need an earlier `started` for the same SHA (409).
    Supervisor role only. Answers `{"last_deploy"}`."""
    db = get_db()
    account, project, refused = _stage_project(db, "deploy records need a supervisor account or a developer+ member")
    if refused is not None:
        return refused
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    phase = body.get("phase")
    if phase not in DEPLOY_PHASES:
        return _error('phase is "started", "done", "failed" or "rolled_back"', 400)
    sha = body.get("sha") if isinstance(body.get("sha"), str) and body.get("sha").strip() else None
    if sha is None:
        return _error("sha is required", 400)
    if phase == "started" and deploy_in_progress(db, project["id"], auth.now()):
        return _error("another supervisor is deploying", 409)
    if phase != "started":
        started = db.query("SELECT detail FROM audit WHERE project_id = ? AND action = 'supervisor.deploy.started'",
                           (project["id"],))
        if not any(json.loads(r["detail"] or "{}").get("sha") == sha for r in started):
            return _error("no deploy was started for that SHA", 409)
    output = body.get("output") if isinstance(body.get("output"), str) else ""
    task = body.get("task") if isinstance(body.get("task"), int) else None
    moment = auth.now()
    audit.record(db, "supervisor.deploy." + phase, sessions.iso(moment), account_id=account["id"],
                 project_id=project["id"], detail={**_as(account), "sha": sha, "reasons": _reasons(body.get("reasons")),
                                                   "output": output[-MAX_DEPLOY_OUTPUT:], "task": task})
    from . import knowledge_derive                    # a failed or rolled-back deploy is an incident (record 0013)
    knowledge_derive.deploy_failed(db, project, phase, sha, _reasons(body.get("reasons")), output, task,
                                   sessions.iso(moment), moment)
    db.commit()
    return jsonify(last_deploy=last_deploy(db, project["id"]))


@bp.put("/api/v1/supervisor/order")
def set_order():
    """The supervisor sets queue ranks, with `?project=<slug>` and `{"orders": [{"number", "rank", "reason"}]}`. Supervisor
    role only. Every number must be a task of the project and every rank a whole number of 1 or more, or nothing is
    written (400/404). A rank equal to the stored one is skipped; each changed rank is written with one
    `supervisor.order` audit row (detail: number, from, to, reason). Answers `{"changed": [numbers]}`, so repeating a
    call changes nothing."""
    db = get_db()
    account, project, refused = _stage_project(db, "queue order needs a supervisor account or a developer+ member")
    if refused is not None:
        return refused
    body = request.get_json(silent=True)
    orders = body.get("orders") if isinstance(body, dict) else None
    if not isinstance(orders, list) or len(orders) > 1000:
        return _error('orders is a list of {"number", "rank", "reason"}', 400)
    wanted = {}
    for o in orders:
        number, rank = (o.get("number"), o.get("rank")) if isinstance(o, dict) else (None, None)
        if (not all(isinstance(v, int) and not isinstance(v, bool) for v in (number, rank)) or rank < 1
                or number in wanted):
            return _error("each order needs a distinct whole task number and a rank of 1 or more", 400)
        reason = o.get("reason")
        wanted[number] = (rank, reason.strip()[:300] if isinstance(reason, str) else "")
    rows = {}
    for number in wanted:
        rows[number] = tasks.get(db, project["id"], number)
        if rows[number] is None:
            return _error("no such task: %d" % number, 404)
    at = sessions.iso(auth.now())
    changed = []
    for number, (rank, reason) in wanted.items():
        if rows[number]["rank"] == rank:
            continue
        db.execute("UPDATE project_task SET rank = ? WHERE id = ?", (rank, rows[number]["id"]))
        audit.record(db, "supervisor.order", at, account_id=account["id"], project_id=project["id"],
                     detail={**_as(account), "number": number, "from": rows[number]["rank"], "to": rank, "reason": reason})
        changed.append(number)
    db.commit()
    return jsonify(changed=changed)


@bp.post("/api/v1/supervisor/runners/<runner_id>/<action>")
def control_runner(runner_id, action):
    """The supervisor pauses, resumes or wakes a runner, with `?project=<slug>`. Supervisor role only (403); an unknown
    runner or action is 404. Resume works only on a pause the supervisor made (403 on a person's pause or stop, 409 when
    nothing is paused). Pause is refused (409) on a runner asked to stop, and wake on one with a pause or stop pending.
    Repeating a call changes nothing. Each change writes a `supervisor.runner.<action>` audit row. Answers
    `{"runner", "changed"}`."""
    db = get_db()
    account, project, refused = _stage_project(db, "runner control needs a supervisor account or a developer+ member")
    if refused is not None:
        return refused
    if action not in ("pause", "resume", "wake"):
        return _error("no such action", 404)
    row = runners.by_id(db, project["id"], runner_id)
    if row is None:
        return _error("no such runner", 404)
    current = row["control"] or None
    if action == "resume":
        if current in ("pause", "stop") and not runners.paused_by_supervisor(row):
            return _error("this runner was paused or stopped by a person; only a person can resume it", 403)
        if current not in ("pause", "stop"):
            return _error("this runner is not paused", 409)
    elif action == "pause" and current == "stop":
        return _error("this runner is asked to stop", 409)
    elif action == "wake" and current in ("pause", "stop"):
        return _error("this runner is asked to %s; waking it would override that" % current, 409)
    moment = auth.now()
    changed = runners.set_control(db, row, action, account, moment, source="supervise")
    if changed:
        audit.record(db, "supervisor.runner." + action, sessions.iso(moment), account_id=account["id"],
                     project_id=project["id"], detail={**_as(account), "label": row["label"], "owner": row["account_email"],
                                                       "state": row["state"]})
    db.commit()
    return jsonify(runner=runners.public(runners.by_id(db, project["id"], runner_id), moment), changed=changed)


def _supervisor_task(number):
    """-> (db, account, project, row) for a supervisor call on task `number`; on a problem `row` is an error response."""
    db = get_db()
    account, project, refused = _stage_project(db, "this needs a supervisor account or a developer+ member")
    if refused is not None:
        return db, account, project, refused
    row = tasks.get(db, project["id"], number)
    if row is None:
        return db, account, project, _error("no such task", 404)
    if row["status"] in ("done", "done_elsewhere", "closed", "rejected"):
        return db, account, project, _error("task %d is already %s" % (number, row["status"]), 409)
    return db, account, project, row


def _reason(body):
    reason = body.get("reason") if isinstance(body, dict) else None
    return reason.strip()[:300] if isinstance(reason, str) else ""


@bp.post("/api/v1/supervisor/tasks/<int:number>/release")
def release_task(number):
    """The supervisor ends a task's claim, with `?project=<slug>` and `{"reason"}`: the runner gets 409 at its next call
    and the task goes back one step (planning to open, building to approved), assignee, branch and pull request kept, so
    its person's next runner (or the pool) takes it again. Writes `task.release` and `supervisor.task.release` audit rows.
    Answers `{"task", "changed"}`; a task without a claim is not changed."""
    db, account, project, row = _supervisor_task(number)
    if not isinstance(row, dict):
        return row
    body = request.get_json(silent=True)
    moment = auth.now()
    if not row["claim_id"]:
        return jsonify(task=tasks.public(row, moment), changed=False)
    updated = tasks.release(db, project, row, None, moment)
    for action in ("task.release", "supervisor.task.release"):
        audit.record(db, action, sessions.iso(moment), account_id=account["id"], project_id=project["id"],
                     detail={**_as(account), "number": number, "runner": row["claim_runner"], "reason": _reason(body)})
    db.commit()
    return jsonify(task=tasks.public(updated, moment), changed=True)


@bp.post("/api/v1/supervisor/tasks/<int:number>/reassign")
def reassign_task(number):
    """The supervisor gives a task to a member, with `?project=<slug>` and `{"assignee": email or null, "reason"}`;
    null puts it back in the pool. The claim ends (as release). The member must be a developer or above (400). Writes
    `task.reassign` and `supervisor.task.reassign` audit rows (from, to, reason). Answers `{"task", "changed"}`; giving it
    to its current assignee changes nothing."""
    db, account, project, row = _supervisor_task(number)
    if not isinstance(row, dict):
        return row
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    if "assignee" not in body:
        return _error("assignee is the email of a member, or null for the pool", 400)
    email = body.get("assignee")
    moment = auth.now()
    to = None
    if email is not None:
        to = accounts.find_by_email(db, email.strip()) if isinstance(email, str) and email.strip() else None
        if to is None or not tasks._can_run(db, project, to):
            return _error("assignee must be the email of a member who is a developer or above", 400)
    if (to["id"] if to else None) == row["assignee_id"]:
        return jsonify(task=tasks.public(row, moment), changed=False)
    updated = tasks.release(db, project, row, to, moment, pool=to is None)
    for action in ("task.reassign", "supervisor.task.reassign"):
        audit.record(db, action, sessions.iso(moment), account_id=account["id"], project_id=project["id"],
                     detail={**_as(account), "number": number, "runner": row["claim_runner"], "from": row["assignee_email"],
                             "to": to["email"] if to else None, "pool": to is None, "reason": _reason(body)})
    db.commit()
    return jsonify(task=tasks.public(updated, moment), changed=True)
