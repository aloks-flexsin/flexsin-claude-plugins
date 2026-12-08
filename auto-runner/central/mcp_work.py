"""MCP tools for project work (central task T-54): what a person does on the task pages, the blockers, the runners and
the notifications, through the same functions and role checks the pages use, so they get through MCP what they get in
the browser and no more. Each change also writes the page's own audit row, marked `via: mcp` (the board's activity
says "through Claude"), and the token's `mcp.<tool>` row.

Read (any member): `my_work`, `get_attachment` (a task's screenshot as an MCP image block), `list_blockers`, `get_blocker`, `list_runners`, `list_runs`, `list_notifications`,
`project_report`, `client_summary`, `project_timesheet`. Write (a token with full access): `edit_task`, `decide_plan`, `close_task`,
`release_task`, `set_task_manual`, `take_task`, `answer_blocker`, `control_runner`, `hand_over_runner`,
`mark_notifications_read`.
"""
import base64
import json

from . import accounts, attachments, audit, blockers, deliveries, mywork, notifications, projects, runners, runs, sessions, summary, tasks
from .mcp import PRECHECKS, Blocks, TASK_PLANNING, ToolError, _audit, _compact, _visible_project, tool

# ---------- shared ----------


def _at(ctx):
    return sessions.iso(ctx.moment)


def _task(ctx, project, number):
    row = tasks.get(ctx.db, project["id"], number)
    if row is None:
        raise ToolError("no task T-%d in %s" % (number, project["slug"]))
    return row


def _task_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except tasks.TaskError as exc:
        raise ToolError(str(exc))


def _need_role(role, minimum, what):
    if not projects.allows(role, minimum):
        raise ToolError("only %ss and above can %s in this project" % (minimum, what))


def _task_line(t):
    return _compact({"project": t["project"]["slug"] if isinstance(t.get("project"), dict) else None,
                     "number": t["number"], "title": t["title"], "status": t["status"],
                     "meaning": tasks.DESCRIBE.get(t["status"], t["status"]), "assignee": t.get("assignee_email"),
                     "updated_at": t["updated_at"], "pr": t["pr_url"],
                     "progress": t.get("progress") and {k: t["progress"].get(k) for k in ("done", "total", "current")}})


def _blocker_line(b):
    content = blockers._content(b)
    return _compact({"blocker_id": b["blocker_id"], "status": b["status"], "meaning": blockers.describe(b["status"]),
                     "task": b["task"], "question": content.get("question"), "created_at": b["created_at"],
                     "can_answer_now": b["status"] in blockers.ANSWERABLE})


def _blocker_row(ctx, project, blocker_id):
    row = ctx.db.query_one(blockers._ROW + " AND b.blocker_id = ?", (project["id"], blocker_id))
    if row is None:
        raise ToolError("no blocker %r in %s" % (blocker_id, project["slug"]))
    return row


# ---------- read ----------

@tool("my_work", "What waits for the person across their projects: plans they may approve, blockers they may answer, "
      "their own unfinished tasks, and runners they control. The best first look at what needs attention.")
def t_my_work(ctx, args):
    data = mywork.collect(ctx.db, ctx.account, ctx.moment)
    return {"waiting_for_you": [
                dict(kind="plan", **_task_line(w["task"])) if w["kind"] == "plan"
                else dict(kind="blocker", project=w["blocker"]["project"]["slug"], **_blocker_line(w["blocker"]))
                for w in data["waiting"]],
            "your_tasks": [_task_line(t) for t in data["mine"]],
            "runners": [_compact({"project": r["project"]["slug"], "id": r["id"], "label": r["label"], "state": r["text"],
                                  "control": r["control"]}) for r in data["runners"]]}


@tool("get_attachment", "One screenshot of a task, as an image you can see (get_task and claim_next list a task's "
      "screenshots with their ids). Look at every screenshot a task has before you plan or build it.",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1},
       "attachment_id": {"type": "string"}}, ["project", "number", "attachment_id"])
def t_get_attachment(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = attachments.get(ctx.db, project["id"], args["number"], args["attachment_id"], with_data=True)
    if row is None:
        raise ToolError("no screenshot %r on task T-%d in %s (get_task lists them)"
                        % (args["attachment_id"], args["number"], project["slug"]))
    about = {"project": project["slug"], "number": args["number"], "attachment_id": row["id"],
             "filename": row["filename"], "type": row["content_type"], "size": row["size"],
             "added_by": row["uploader_email"], "added_at": row["created_at"]}
    return Blocks([{"type": "text", "text": json.dumps(about, ensure_ascii=False, separators=(",", ":"))},
                   {"type": "image", "data": base64.b64encode(row["data"]).decode("ascii"),
                    "mimeType": row["content_type"]}])


@tool("list_blockers", "A project's blockers (questions a runner is waiting on), waiting ones first.",
      {"project": {"type": "string"}, "waiting_only": {"type": "boolean", "description": "default true"}}, ["project"])
def t_list_blockers(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    rows = ctx.db.query(blockers._ROW + " ORDER BY b.created_at DESC, b.blocker_id", (project["id"],))
    if args.get("waiting_only", True):
        rows = [r for r in rows if r["status"] in blockers.ANSWERABLE]
    return {"project": project["slug"], "can_answer": projects.allows(role, deliveries.DECIDER_ROLE),
            "blockers": [_blocker_line(r) for r in rows[:100]]}


@tool("get_blocker", "One blocker in full: the question, why it is needed, the options and their trade-offs, the "
      "recommendation, and answers so far.", {"project": {"type": "string"}, "blocker_id": {"type": "string"}},
      ["project", "blocker_id"])
def t_get_blocker(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    row = _blocker_row(ctx, project, args["blocker_id"])
    content = blockers._content(row)
    texts = {k: content.get(k) for k in ("question", "why_needed", "prevents", "impact_if_delayed", "impact_if_wrong",
                                         "owner_role", "recommendation")}
    answers = ctx.db.query("SELECT c.version, c.option_label, c.text, c.created_at, a.email FROM decision c LEFT JOIN "
                           "account a ON a.id = c.account_id WHERE c.blocker_ref = ? ORDER BY c.version", (row["id"],))
    return _compact(dict(texts, blocker_id=row["blocker_id"], project=project["slug"], status=row["status"],
                         meaning=blockers.describe(row["status"]), task=row["task"], options=blockers._options(content),
                         assumptions=blockers._texts(content.get("assumptions")), evidence=blockers._texts(content.get("evidence")),
                         answers=[{"by": a["email"], "option": a["option_label"], "text": a["text"], "at": a["created_at"]}
                                  for a in answers],
                         you_can_answer=projects.allows(role, deliveries.DECIDER_ROLE) and row["status"] in blockers.ANSWERABLE))


@tool("list_runners", "A project's runners (the computers building its tasks): who, state, current task, and whether "
      "the person may pause, resume or stop each.", {"project": {"type": "string"}}, ["project"])
def t_list_runners(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    return {"project": project["slug"], "runners": [
        _compact({"id": r["id"], "label": r["label"], "person": r["person"], "state": r["text"], "task": r["task"],
                  "control": r["control"], "note": r["note"], "last_beat": r["beat_at"], "spend_usd": r["spend_usd"],
                  "you_can_control": r["can_control"], "can_be_given_to": [h["email"] for h in r["hand_over"]]})
        for r in runners.views(ctx.db, project, ctx.account, ctx.moment)]}


@tool("list_runs", "A project's latest runner runs: task, branch, state, items done, tests, pull request.",
      {"project": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "default 15"}},
      ["project"])
def t_list_runs(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    found = runs.summarise(runs.project_events(ctx.db, project["id"]), ctx.moment)
    limit = args.get("limit", 15)
    return {"project": project["slug"], "total": len(found), "runs": [
        _compact({"run": r["run"], "task": r["task"], "user": r["user"], "branch": r["branch"], "started": r["started"],
                  "ended": r["ended"], "exit": r["exit"], "reason": r["reason"], "items_done": r["done"],
                  "items_blocked": r["blocked"], "tests": r["tests"], "pr": r["pr_url"], "blockers": r["blockers"],
                  "current_item": r["current"]}) for r in found[:limit]]}


@tool("list_notifications", "The person's notifications (plans to approve, changes asked, tasks given, blockers), "
      "waiting ones first.", {"unread_only": {"type": "boolean"},
                              "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "default 30"}})
def t_list_notifications(ctx, args):
    rows = notifications.for_account(ctx.db, ctx.account["id"])
    if args.get("unread_only"):
        rows = [r for r in rows if not r["read_at"]]
    return {"notifications": [_compact({"id": r["id"], "project": r["project_slug"], "kind": r["kind"], "text": r["text"],
                                        "link": r["link"], "created_at": r["created_at"], "read": bool(r["read_at"]),
                                        "resolved": bool(r["resolved_at"])}) for r in rows[:args.get("limit", 30)]]}


@tool("project_report", "A project's rollups: tasks done per week, cycle time and its phases, cost by size, rework "
      "rate and blocker answer time.", {"project": {"type": "string"}}, ["project"])
def t_project_report(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    return {"project": project["slug"], "report": summary.report(ctx.db, project, ctx.moment)}


@tool("project_timesheet", "The project's timesheet (managers and above): each task delivered between two dates (UTC, "
      "default this month so far) with its Claude hours, person hours, tokens and cost, and the totals.",
      {"project": {"type": "string"}, "from": {"type": "string", "description": "YYYY-MM-DD"},
       "to": {"type": "string", "description": "YYYY-MM-DD"}}, ["project"])
def t_project_timesheet(ctx, args):
    from . import timesheet
    project, role = _visible_project(ctx, args["project"])
    if not projects.allows(role, timesheet.ROLE):
        raise ToolError("only managers and above see the timesheet")
    try:
        first, last = timesheet.parse_range(args.get("from"), args.get("to"), ctx.moment)
    except ValueError as e:
        raise ToolError("dates are YYYY-MM-DD (%s)" % e)
    return {"project": project["slug"], **timesheet.as_json(timesheet.sheet(ctx.db, project, first, last))}


@tool("my_timesheet", "The person's own timesheet: the to-dos and project tasks they finished between two dates (their "
      "local days, default this month so far), by day, with hours and totals.",
      {"from": {"type": "string", "description": "YYYY-MM-DD"}, "to": {"type": "string", "description": "YYYY-MM-DD"}})
def t_my_timesheet(ctx, args):
    from . import mytime, timesheet, todos
    _need_mytime(ctx)
    offset = ctx.offset
    try:
        first, last = timesheet.parse_range(args.get("from"), args.get("to"), todos.local_now(offset, ctx.moment))
    except ValueError as e:
        raise ToolError("dates are YYYY-MM-DD (%s)" % e)
    mytime.catch_up(ctx.db, ctx.account)
    return mytime.as_json(mytime.sheet(ctx.db, ctx.account, first, last, offset))


@tool("set_timesheet_hours", "Correct the hours of an entry of the person's own timesheet (its id is in my_timesheet).",
      {"id": {"type": "string"}, "hours": {"type": "string", "description": "like 1.5, 2h or 1h30m; empty for none"}},
      ["id", "hours"], level="write")
def t_set_timesheet_hours(ctx, args):
    from . import mytime, todos
    _need_mytime(ctx)
    try:
        mytime.set_hours(ctx.db, ctx.account, args["id"], args["hours"])
    except todos.TodoError as e:
        raise ToolError(str(e))
    _audit(ctx, "set_timesheet_hours", id=args["id"])
    row = mytime.entry(ctx.db, ctx.account, args["id"])
    return {"id": row["id"], "title": row["title"], "hours": round(row["minutes"] / 60, 2) if row["minutes"] else None}


def _need_mytime(ctx):
    from . import mytime
    if not mytime.available(ctx.db):
        raise ToolError("the timesheet is not ready yet: an administrator runs python -m central init-db")


@tool("client_summary", "A finished task's summary for the client, in plain markdown (no internals).",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1}}, ["project", "number"])
def t_client_summary(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    if row["status"] != "done":
        raise ToolError("only a done task has a client summary")
    return {"markdown": summary.client_markdown(summary.views(ctx.db, project, row, ctx.moment)["client"])}


# ---------- write: tasks ----------

@tool("edit_task", "Change a task's title, description, priority, due date, labels or estimate (the task's assignee, or a manager, owner or admin).",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1}, "title": {"type": "string"},
       "description": {"type": "string"}, **TASK_PLANNING}, ["project", "number"], level="write")
def t_edit_task(ctx, args):
    planning = {k: args[k] for k in TASK_PLANNING if k in args}
    if "title" not in args and "description" not in args and not planning:
        raise ToolError("nothing to change: give a title, a description or a planning field")
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    change = _task_call(tasks.edit, ctx.db, project, row, ctx.account, args.get("title"), args.get("description"), ctx.moment,
                        **planning)
    tasks._audit_edit(ctx.db, project, ctx.account, args["number"], change, ctx.moment, via="mcp")
    ctx.db.commit()
    _audit(ctx, "edit_task", project=project, number=args["number"])
    return {"project": project["slug"], "number": args["number"], "changed": change.get("fields")}


@tool("decide_plan", "Decide on a task's plan that waits for approval: approve it, ask for changes (say what), or reject "
      "it (closes the task). The assignee, or a manager, owner or admin. Rejecting cannot be undone: confirm with the "
      "person first.", {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1},
                        "decision": {"type": "string", "enum": ["approve", "changes", "reject"]},
                        "comment": {"type": "string", "description": "required for changes"}},
      ["project", "number", "decision"], level="write")
def t_decide_plan(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    _task_call(tasks.decide, ctx.db, project, row, ctx.account, args["decision"], args.get("comment"), ctx.moment)
    audit.record(ctx.db, "task.plan.%s" % args["decision"], _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": args["number"], "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "decide_plan", project=project, number=args["number"], decision=args["decision"])
    return {"project": project["slug"], "number": args["number"], "status": tasks.get(ctx.db, project["id"], args["number"])["status"]}


@tool("close_task", "Close a task that will not be built: as closed (not done; give a reason) or done_elsewhere (the "
      "work was done outside the runner; give the https pull request link). Not while it is being built.",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1},
       "as": {"type": "string", "enum": ["closed", "done_elsewhere"]}, "reason": {"type": "string"},
       "pr_url": {"type": "string"}}, ["project", "number", "as"], level="write")
def t_close_task(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    reason = _task_call(tasks.close, ctx.db, project, row, ctx.account, args.get("reason"), ctx.moment,
                        as_=args["as"], pr_url=args.get("pr_url"))
    audit.record(ctx.db, "task.close", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": args["number"], "reason": reason, "as": args["as"], "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "close_task", project=project, number=args["number"])
    return {"project": project["slug"], "number": args["number"], "status": args["as"]}


@tool("release_task", "Take a task back from its runner, or give it to another member (their email) or back to the pool "
      "('pool'). The assignee, or a manager, owner or admin. The runner stops at its next step.",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1},
       "assignee": {"type": "string", "description": "an email, or pool; leave out to just release"}},
      ["project", "number"], level="write")
def t_release_task(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    if not tasks.can_manage(ctx.db, project, row, ctx.account):
        raise ToolError("only the assignee or a manager, owner or admin manages this task")
    chosen = (args.get("assignee") or "").strip()
    pool = chosen == "pool" and row["assignee_id"] is not None
    to = None
    if chosen and chosen != "pool":
        to = accounts.find_by_email(ctx.db, chosen.lower())
        if to is None or not tasks._can_run(ctx.db, project, to):
            raise ToolError("choose a member of the project who is a developer or above")
        if to["id"] == row["assignee_id"]:
            to = None
    tasks.release(ctx.db, project, row, to, ctx.moment, pool=pool)
    audit.record(ctx.db, "task.reassign" if (to or pool) else "task.release", _at(ctx), account_id=ctx.account["id"],
                 project_id=project["id"], detail={"number": args["number"], "runner": row["claim_runner"],
                                                   "from": row["assignee_email"], "to": to["email"] if to else None,
                                                   "pool": pool, "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "release_task", project=project, number=args["number"])
    return {"project": project["slug"], "number": args["number"], "status": tasks.get(ctx.db, project["id"], args["number"])["status"]}


@tool("set_task_manual", "Mark a task manual (a person decides its plan; the supervisor leaves it alone) or back to the "
      "project's mode. The assignee, or a manager, owner or admin.",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1}, "manual": {"type": "boolean"}},
      ["project", "number", "manual"], level="write")
def t_set_task_manual(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    if not tasks.can_manage(ctx.db, project, row, ctx.account):
        raise ToolError("only the assignee or a manager, owner or admin manages this task")
    before = tasks.set_manual(ctx.db, row, args["manual"])
    audit.record(ctx.db, "task.manual", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": args["number"], "manual": args["manual"], "before": before, "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "set_task_manual", project=project, number=args["number"])
    return {"project": project["slug"], "number": args["number"], "manual": args["manual"]}


@tool("take_task", "Make a task the person's own (a developer or above), so their runner takes it next. Not when it is "
      "already theirs, finished, or held by a running runner.",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1}}, ["project", "number"], level="write")
def t_take_task(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    done = _task_call(tasks.take, ctx.db, project, row, ctx.account, ctx.moment)
    _audit(ctx, "take_task", project=project, number=args["number"])
    return {"project": project["slug"], "number": args["number"], "status": done["status"]}


# ---------- write: blockers, runners, notifications ----------

@tool("answer_blocker", "Answer a blocker a runner is waiting on, with one of its options and/or your own text. Managers, "
      "owners and admins. The answer is delivered to the runner.", {
          "project": {"type": "string"}, "blocker_id": {"type": "string"},
          "option": {"type": "string", "description": "an option label from get_blocker"},
          "text": {"type": "string", "description": "your own answer or a note"}}, ["project", "blocker_id"], level="write")
def t_answer_blocker(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    _need_role(role, deliveries.DECIDER_ROLE, "answer blockers")
    row = _blocker_row(ctx, project, args["blocker_id"])
    option, text = (args.get("option") or "").strip(), (args.get("text") or "").strip()
    if row["status"] not in blockers.ANSWERABLE:
        raise ToolError("this blocker is %s and cannot be answered again" % blockers.describe(row["status"]))
    if option and option not in [o["label"] for o in blockers._options(blockers._content(row))]:
        raise ToolError("choose one of the listed options (see get_blocker)")
    if not option and not text:
        raise ToolError("give an option or a text answer")
    if len(text) > blockers.MAX_TEXT:
        raise ToolError("the answer is longer than %d characters" % blockers.MAX_TEXT)
    try:
        deliveries.record_decision(ctx.db, project, args["blocker_id"], ctx.account, option or None, text or None,
                                   now=ctx.moment)
    except deliveries.DecisionRefused as exc:
        raise ToolError(str(exc))
    except deliveries.DecisionError as exc:
        raise ToolError(str(exc))
    _audit(ctx, "answer_blocker", project=project, number=None, blocker=args["blocker_id"])
    return {"project": project["slug"], "blocker_id": args["blocker_id"], "status": "answered; waiting for the runner to pick it up"}


@tool("control_runner", "Pause, resume or stop a runner (its own person, or an admin). Pause and stop take effect after "
      "the step it is on; a stopped runner must be started again on its computer.",
      {"project": {"type": "string"}, "runner_id": {"type": "string", "description": "the id from list_runners"},
       "action": {"type": "string", "enum": ["pause", "resume", "stop"]}}, ["project", "runner_id", "action"], level="write")
def t_control_runner(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = runners.by_id(ctx.db, project["id"], args["runner_id"])
    if row is None:
        raise ToolError("no runner %r in %s" % (args["runner_id"], project["slug"]))
    if not runners.can_control(row, ctx.account):
        raise ToolError("only the runner's own person or an admin controls it")
    if runners.set_control(ctx.db, row, args["action"], ctx.account, ctx.moment):
        audit.record(ctx.db, "runner." + args["action"], _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                     detail={"label": row["label"], "owner": row["account_email"], "state": row["state"], "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "control_runner", project=project, action=args["action"], runner=row["label"])
    return {"project": project["slug"], "runner": row["label"], "asked": args["action"]}


@tool("hand_over_runner", "Give a runner label to another member who is a developer or above (the runner's person, or a "
      "manager, owner or admin). Its next beat must come with that person's sign-in.",
      {"project": {"type": "string"}, "runner_id": {"type": "string"}, "to": {"type": "string", "description": "an email"}},
      ["project", "runner_id", "to"], level="write")
def t_hand_over_runner(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = runners.by_id(ctx.db, project["id"], args["runner_id"])
    if row is None or not runners.can_hand_over(ctx.db, project, row, ctx.account):
        raise ToolError("you cannot give this runner away: only its person, or a manager, owner or admin")
    to = accounts.find_by_email(ctx.db, args["to"].strip().lower())
    if to is None:
        raise ToolError("no account %r" % args["to"])
    try:
        runners.hand_over(ctx.db, project, row, to, ctx.account, ctx.moment)
    except runners.RunnerError as exc:
        raise ToolError(str(exc))
    ctx.db.commit()
    _audit(ctx, "hand_over_runner", project=project, runner=row["label"], to=args["to"])
    return {"project": project["slug"], "runner": row["label"], "now_with": args["to"]}


@tool("mark_notifications_read", "Mark one notification read (its id), or all of the person's when no id is given.",
      {"id": {"type": "string"}}, level="write")
def t_mark_notifications_read(ctx, args):
    if args.get("id"):
        if notifications.find_own(ctx.db, ctx.account["id"], args["id"]) is None:
            raise ToolError("no such notification")
        notifications.mark_read(ctx.db, ctx.account["id"], args["id"], ctx.moment)
        count = 1
    else:
        count = notifications.mark_all_read(ctx.db, ctx.account["id"], ctx.moment)
    ctx.db.commit()
    return {"marked_read": count}


# ---------- checks before a confirmation is asked for (MCP pivot, phase 2) ----------

def _pre_decide(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    if row["status"] != "plan_review":
        raise ToolError("task %d has no plan waiting for approval" % row["number"])
    if not tasks.can_decide(ctx.db, project, row, ctx.account):
        raise ToolError("only the assignee or a manager, owner or admin decides on a plan")


def _pre_close(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _task(ctx, project, args["number"])
    if not tasks.can_decide(ctx.db, project, row, ctx.account):
        raise ToolError("only the assignee or a manager, owner or admin closes a task")
    _task_call(tasks._check_close, row, args.get("reason"), args["as"], args.get("pr_url"))


PRECHECKS.update(decide_plan=_pre_decide, close_task=_pre_close)
