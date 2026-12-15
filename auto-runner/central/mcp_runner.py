"""MCP tools for working on tasks from the person's own Claude session (MCP pivot, phase 1: "work over MCP").

The person's Claude does what the runner did, in its own checkout, through these tools: no runner, no watcher. It
claims a task (`claim_next`, by the repository's origin URL), keeps the claim alive (`renew_claim`), posts a plan
(`post_plan`, decided on the server by the plan gate in auto mode), raises a blocker (`raise_blocker`), reports the
result with its evidence (`finish_task`), gives the task back (`release_claim`) and records the merge it made
(`record_merge`). The claim id the tools return is the lease: every later call names it, and a call with a claim that
was released, reassigned or expired is refused, so two sessions never work on one task.

Each call writes the same audit rows as the runner's API (`task.claim`, `task.plan.post`, `task.report`,
`task.release`, `task.done`, `supervisor.plan.<decision>`), marked `via: mcp`, so the board, the summaries and the
report read them as before, plus the token's `mcp.<tool>` row.

The `work` prompt (the slash command `/mcp__flexsin-central__work` in Claude Code) and the `central://rules/work`
resource carry the working rules (`work-rules.md`). The engineering principles (`engineering-principles.md`, a copy of
the plugin's `docs/engineering-principles.md`) and the plan template (`plan-template.md`) are the resources
`central://rules/principles` and `central://rules/plan`, and `claim_next` returns them as its `guidance` (with the
rules' "Models" section), so a session that claims a task the person named, without the `work` prompt, plans and
builds by them too. `post_plan` runs the plan gate with the principles' checks on (a Reuse check, a Slice line on every
item) unless the session sends `principles: false`.

The intake stage (decision record 0015): the `intake` prompt and the `central://rules/intake` resource carry
`intake-rules.md`. Once a project has an approved requirements baseline, `post_plan` links the task to the
requirements its items trace to and checks the `*Traces:*` lines (requirements.plan_reasons): auto mode sends a plan
that misses them back, manual mode returns them as `warnings`.
"""
import hashlib
import os
import re
import secrets

from . import (attachments, audit, ingest, knowledge, knowledge_derive, mcp_setup, plangate, projects, requirements,
               sessions, supervisor, tasks)
from .mcp import PROMPTS, RESOURCES, ToolError, _audit, _compact, _visible_project, tool

HERE = os.path.dirname(os.path.abspath(__file__))
RULES_PATH = os.path.join(HERE, "work-rules.md")
PRINCIPLES_PATH = os.path.join(HERE, "engineering-principles.md")
PLAN_TEMPLATE_PATH = os.path.join(HERE, "plan-template.md")
INTAKE_RULES_PATH = os.path.join(HERE, "intake-rules.md")
MAX_SESSION = 120
MAX_BLOCKER_TEXT = 2000
MAX_OPTIONS = 6
PR_URL = re.compile(r"^https://[^\s/]+/[^\s]+/(pull|pulls|merge_requests|pull-requests)/\d+/?$")


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _models_section(rules):
    """The rules' "## Models" section (heading included), up to the next "## " heading."""
    start = rules.index("\n## Models")
    end = rules.find("\n## ", start + 1)
    return rules[start + 1:end if end != -1 else len(rules)].strip()


RULES = _read(RULES_PATH)
PRINCIPLES = _read(PRINCIPLES_PATH)
PLAN_TEMPLATE = _read(PLAN_TEMPLATE_PATH)
MODELS = _models_section(RULES)
WORK_PROMPT = (
    "Work on the next Cairnwright task for this repository, following these rules exactly.\n\n" + RULES +
    "\nStart now: run `git remote get-url origin`, then call `claim_next` with that URL.")

PROMPTS["work"] = {"name": "work", "title": "Work on the next task",
                   "description": "Claim this repository's next Cairnwright task, then plan or build it, test, open the pull "
                                  "request and report (one task per call; use with /loop to keep going)",
                   "text": WORK_PROMPT}
RESOURCES["central://rules/work"] = {
    "uri": "central://rules/work", "name": "work-rules", "title": "Rules for working on Cairnwright tasks",
    "description": "How the person's Claude claims, plans, builds, tests and reports a Cairnwright task", "mimeType": "text/markdown",
    "text": RULES}
RESOURCES["central://rules/principles"] = {
    "uri": "central://rules/principles", "name": "engineering-principles", "title": "Engineering principles",
    "description": "How work is planned and built: think like a senior technical manager, build in vertical slices, use "
                   "what exists before you build", "mimeType": "text/markdown", "text": PRINCIPLES}
RESOURCES["central://rules/plan"] = {
    "uri": "central://rules/plan", "name": "plan-template", "title": "Plan template",
    "description": "The sections and queue-item form of a plan for a Cairnwright task (Slices, Journeys, Reuse check, ...)",
    "mimeType": "text/markdown", "text": PLAN_TEMPLATE}
# the intake stage (decision record 0015): from requirements and specifications to an approved, traced backlog
INTAKE_RULES = _read(INTAKE_RULES_PATH)
INTAKE_PROMPT = (
    "Run the intake stage for this repository's Cairnwright project, following these rules exactly.\n\n" + INTAKE_RULES +
    "\nStart now: run `git remote get-url origin`, call whoami with it, then ask the person where the requirements and "
    "specifications are.")
PROMPTS["intake"] = {"name": "intake", "title": "Requirements intake",
                     "description": "Read a project's requirements and specifications, audit them, record them with IDs, "
                                    "raise the open questions, get a baseline approved, then propose a traced backlog",
                     "text": INTAKE_PROMPT}
RESOURCES["central://rules/intake"] = {
    "uri": "central://rules/intake", "name": "intake-rules", "title": "Rules for the intake stage",
    "description": "How the person's Claude turns requirements and specifications into an audited register, an approved "
                   "baseline and a backlog that traces to it (decision record 0015)", "mimeType": "text/markdown",
    "text": INTAKE_RULES}


def guidance(action):
    """What claim_next hands the session with a task: the principles and the Models rules, and the plan template when
    it plans. A project that replaced or turned off the principles in `.claude/auto.json` says so (the work rules)."""
    out = {"principles": PRINCIPLES, "models": MODELS}
    if action == "plan":
        out["plan_template"] = PLAN_TEMPLATE
    out["follow"] = ("plan and build by these: the principles, the plan template (when planning) and the models per "
                     "role; `.claude/auto.json` in the repository may name its own principles file or models")
    out["read_first"] = ("call project_brief for this project before you plan or build: its commitments, decisions "
                         "and why, systems, access holders, incidents and gaps; send your key decisions with "
                         "post_plan and finish_task (decisions)")
    return out


# ---------- shared ----------

def _at(ctx):
    return sessions.iso(ctx.moment)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except tasks.TaskError as exc:
        raise ToolError(str(exc))


def _text(value, limit, what):
    value = "".join(ch for ch in str(value or "") if ch.isprintable() or ch in "\n\t").strip()
    if len(value) > limit:
        raise ToolError("%s is at most %d characters" % (what, limit))
    return value


def _project_for(ctx, args):
    """The project named by `project` (a slug) or `repo_url` (the checkout's origin URL), with the person's role."""
    if args.get("project"):
        return _visible_project(ctx, args["project"])
    key = projects.repo_key(args.get("repo_url") or "")
    if key is None:
        raise ToolError("give project (a slug) or repo_url (the output of `git remote get-url origin`)")
    project = projects.get_by_repo_key(ctx.db, key)
    role = projects.effective_role(ctx.db, project, ctx.account) if project else None
    if project is None or role is None:
        raise ToolError("no central project for %s that you are a member of (list_projects shows yours)" % key)
    return project, role


def _held(ctx, project, number, claim):
    return _call(tasks._held, ctx.db, project, number, claim, ctx.moment)


def _mode(project, row, autonomy=None):
    return "auto" if tasks.auto_mode(project, row) and autonomy != "manual" else "manual"


def _task_view(row, moment, db=None):
    t = tasks.public(row, moment, full=True)
    return _compact({"number": t["number"], "title": t["title"], "status": t["status"],
                     "meaning": tasks.DESCRIBE.get(t["status"], t["status"]), "description": t["description"],
                     "plan": t["plan"], "items": t["items"], "comment": t["comment"], "branch": t["branch"],
                     "pr_url": t["pr_url"], "priority": t["priority"], "depends_on": t["depends_on"],
                     "attachments": attachments.listed(db, row["project_id"], row["number"]) if db is not None else None})


PROJECT_ARGS = {"project": {"type": "string", "description": "the project's slug"},
                "number": {"type": "integer", "minimum": 1},
                "claim": {"type": "string", "description": "the claim id claim_next returned"}}


# ---------- claim ----------

@tool("claim_next", "Claim the next task to work on in this repository's central project, for this session: your own "
      "tasks first (approved ones to build, then plans to write), then the project's pool. Returns the task, the claim "
      "id every later call needs, the action (plan or build), the project's mode and the guidance to plan and build by "
      "(engineering principles, plan template, models per role). Give `number` to claim the task the person named. "
      "Nothing to do -> task null.",
      {"repo_url": {"type": "string", "description": "the output of `git remote get-url origin`"},
       "project": {"type": "string", "description": "the project's slug, instead of repo_url"},
       "session": {"type": "string", "description": "a short label for this session, for example 'laptop erp-suite'"},
       "number": {"type": "integer", "minimum": 1,
                  "description": "claim this task (the one the person named), by the same rules, instead of the next"},
       "plans_only": {"type": "boolean", "description": "only take tasks that need a plan"}},
      ["session"], level="write")
def t_claim_next(ctx, args):
    project, _ = _project_for(ctx, args)
    if not tasks._can_run(ctx.db, project, ctx.account):
        raise ToolError("only developers and above work on tasks in this project")
    mcp_setup.require_ready(ctx, project)
    session = _text(args["session"], MAX_SESSION, "session")
    if not session:
        raise ToolError("give the session a short label")
    runner = "claude: " + session
    number = args.get("number")
    row, claim = tasks.take_next(ctx.db, project, ctx.account, runner, ctx.moment, plans_only=args.get("plans_only") is True,
                                 number=number)
    if row is None:
        if number is not None:
            return {"project": project["slug"], "task": None,
                    "next": "T-%d cannot be claimed by you now (it is not open or approved, is another person's, waits "
                            "for a task it depends on, or another session holds it); get_task shows why" % number}
        return {"project": project["slug"], "task": None, "next": "nothing to work on in %s right now" % project["slug"]}
    audit.record(ctx.db, "task.claim", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": row["number"], "runner": runner, "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "claim_next", project=project, number=row["number"])
    action = "build" if row["status"] == "building" else "plan"
    nxt = "read project_brief first, then " + (
        "build the approved plan's items on a new branch, test, open a pull request, then call finish_task"
        if action == "build" else "write a plan with queue items and call post_plan")
    return {"project": project["slug"], "task": _task_view(row, ctx.moment, ctx.db), "claim": claim, "action": action,
            "mode": _mode(project, row), "claim_expires_after_minutes": int(tasks.CLAIM_TTL.total_seconds() // 60),
            "guidance": guidance(action),
            "next": nxt + "; call renew_claim at each phase and at least every 30 minutes"}


@tool("renew_claim", "Keep your claim on a task alive and show your progress on its page. Call it at each phase and at "
      "least every 30 minutes; a claim with no renewal for 2 hours expires and the task goes back to the pool.",
      dict(PROJECT_ARGS, phase={"type": "string", "enum": list(tasks.PHASES)},
           step={"type": "string", "description": "what you are doing now, in a few words"},
           item={"type": "string", "description": "the queue item id, for example A2"}),
      ["project", "number", "claim"], level="write")
def t_renew_claim(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    progress = None
    if args.get("phase"):
        progress = {"phase": args["phase"], "step": args.get("step") or "", "item": args.get("item") or "",
                    "step_at": _at(ctx)}
    row = _call(tasks.beat, ctx.db, project, args["number"], args["claim"], ctx.moment, None, None, progress)
    return {"project": project["slug"], "number": row["number"], "status": row["status"], "renewed_at": _at(ctx)}


@tool("release_claim", "Give a task back: you cannot go on with it. Work in progress goes back a step (planning -> "
      "open, building -> approved); the branch and pull request are kept, and someone else can take it.",
      dict(PROJECT_ARGS, reason={"type": "string", "description": "why you stop, for the next person"}),
      ["project", "number", "claim", "reason"], level="write")
def t_release_claim(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _held(ctx, project, args["number"], args["claim"])
    reason = _text(args["reason"], 500, "reason")
    updated = tasks.release(ctx.db, project, row, None, ctx.moment)
    audit.record(ctx.db, "task.release", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": row["number"], "runner": row["claim_runner"], "reason": reason, "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "release_claim", project=project, number=row["number"])
    return {"project": project["slug"], "number": row["number"], "status": updated["status"]}


# ---------- plan ----------

def _gate(ctx, project, row, args, traces=None):
    """Decide a freshly posted plan as the Supervisor would (supervisor.plan_decision's rules), on the server, plus
    central's own `traces` reasons (requirements.plan_reasons: each sends the plan back).
    -> (decision: approve | changes | escalate, reasons, converted)."""
    policy_text = args.get("policy")
    if policy_text:
        policy, error = plangate.parse_policy(policy_text)     # an invalid file still stops: a person fixes it
    else:
        # no policy file: auto mode uses the Supervisor's default (only secrets restricted) instead of a person
        policy, error = plangate.default_policy("main"), None
    verdict = plangate.plan_gate(tasks.public(row, ctx.moment, full=True), policy, "auto",
                                 principles=args.get("principles") is not False)
    reasons = ([error] if error else []) + verdict["reasons"] + list(traces or [])
    decision = {"approve": "approve", "changes": "changes", "person": "escalate"}[verdict["verdict"]]
    if traces and decision == "approve":
        decision = "changes"
    rounds = supervisor.plan_marks(ctx.db, project["id"]).get(row["number"], {"rounds": 0})["rounds"]
    converted = decision == "changes" and rounds >= supervisor.PLAN_ROUND_CAP
    if converted:
        decision = "approve"
        reasons.append("the plan was already sent back %d times: the latest plan is approved (auto mode)" % rounds)
    sha = hashlib.sha256(policy_text.encode("utf-8")).hexdigest() if policy_text else None
    return decision, reasons, converted, rounds, sha


USAGE = {"type": "object", "description": "added by the auto-runner plugin's hook: {input_tokens, output_tokens, "
                                          "cache_read_tokens, cache_write_tokens, seconds} this session spent on the "
                                          "task; leave it out"}
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
MAX_TOKENS = 10 ** 10
MAX_USAGE_SECONDS = 24 * 3600


def usage_facts(value):
    """A post_plan's or finish_task's `usage` (from the plugin's hook) -> the facts it adds: the four token counts and
    `duration_s` (the session's time on the task; both add up per task, tasks.SUMMED), or {} when none was sent."""
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - set(USAGE_KEYS) - {"seconds"}:
        raise ToolError("usage is {input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, seconds}")
    out = {}
    for key in USAGE_KEYS:
        v = value.get(key)
        if v is None:
            continue
        if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= MAX_TOKENS:
            raise ToolError("usage.%s is a whole number of tokens" % key)
        out[key] = v
    seconds = value.get("seconds")
    if seconds is not None:
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not 0 <= seconds <= MAX_USAGE_SECONDS:
            raise ToolError("usage.seconds is 0 to %d seconds" % MAX_USAGE_SECONDS)
        out["duration_s"] = round(float(seconds), 1)
    return out


DECISIONS = {"type": "array", "maxItems": knowledge_derive.MAX_DECISIONS,
             "description": "optional: choices you made that someone taking over should know, [{title, reason}] "
                            "(at most 20); each becomes a decision in the project's memory, linked to the task"}


def _decisions(value):
    try:
        return knowledge_derive.agent_decisions(value)
    except knowledge.KnowledgeError as exc:
        raise ToolError(str(exc))


def _remember(ctx, project, role, number, decisions):
    return knowledge_derive.record_agent_decisions(ctx.db, project, ctx.account, role, number, decisions, ctx.moment)


@tool("post_plan", "Post your plan for the claimed task. In auto mode the server's plan gate decides at once (the "
      "Supervisor's checks: queue items, an Acceptance line each, 'Needs a person' is 'None.', no restricted paths; and "
      "the engineering principles': a 'Reuse check' section, a Slice line on every item in slice order): approve (build "
      "now), changes (fix and post again) or a person decides. In manual mode a person decides.",
      dict(PROJECT_ARGS,
           plan={"type": "string", "description": "the plan in markdown, with a '## Needs a person' section"},
           items={"type": "string", "description": "the queue items: '- [ ] **A1 Title.** ...' each with an "
                                                    "'*Acceptance:*' line"},
           policy={"type": "string", "description": "the text of .claude/supervisor-policy.json, when the repository has it"},
           autonomy={"type": "string", "enum": ["auto", "manual"],
                     "description": "the autonomy in .claude/auto.json, when the repository has it"},
           principles={"type": "boolean", "description": "false only when .claude/auto.json turns the principles off "
                                                         "(\"principles\": {\"enabled\": false}); default true"},
           decisions=DECISIONS, usage=USAGE),
      ["project", "number", "claim", "plan", "items"], level="write")
def t_post_plan(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    mcp_setup.require_ready(ctx, project)
    number = args["number"]
    decisions = _decisions(args.get("decisions"))
    spent = usage_facts(args.get("usage"))
    row = _call(tasks.post_plan, ctx.db, project, number, args["claim"], args["plan"], args["items"], ctx.moment,
                spent or None)
    audit.record(ctx.db, "task.plan.post", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": number, "via": "mcp"})
    # the plan's *Traces:* lines link the task to the requirements it builds (decision record 0015)
    traced = requirements.set_task_traces(ctx.db, project, ctx.account, number, requirements.traced_refs(args["items"]),
                                          _at(ctx))
    ctx.db.commit()
    _audit(ctx, "post_plan", project=project, number=number)
    out = {"project": project["slug"], "number": number}
    if traced:
        out["traces"] = traced
    if decisions:
        out["decisions"] = _remember(ctx, project, role, number, decisions)
    traces = requirements.plan_reasons(ctx.db, project, args["items"])
    if _mode(project, row, args.get("autonomy")) != "auto":
        if traces:
            out["warnings"] = traces
        return dict(out, status=row["status"], decision="person",
                    next="the project is in manual mode: a person approves the plan on the task page; stop here and "
                         "call claim_next later (an approved plan comes back to you to build)")
    decision, reasons, converted, rounds, sha = _gate(ctx, project, row, args, traces)
    comment = "; ".join(reasons) or "the plan passed the plan gate"
    if decision != "escalate":
        row = _call(tasks.decide, ctx.db, project, row, ctx.account, decision, comment, ctx.moment, as_stage=True)
    audit.record(ctx.db, "supervisor.plan." + decision, _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"as": "plan gate", "via": "mcp", "number": number, "policy_sha": sha, "reasons": reasons,
                         "converted": converted, "round": rounds + (1 if decision == "changes" else 0)})
    if decision == "approve":
        # the session that planned it builds it now: approved -> building on the same claim (as take_next would)
        ctx.db.execute("UPDATE project_task SET status = 'building', heartbeat_at = ?, note = NULL, updated_at = ?"
                       " WHERE id = ? AND claim_id = ? AND status = 'approved'",
                       (_at(ctx), _at(ctx), row["id"], args["claim"]))
        audit.record(ctx.db, "task.claim", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                     detail={"number": number, "runner": row["claim_runner"], "via": "mcp"})
    ctx.db.commit()
    row = tasks.get(ctx.db, project["id"], number)
    nxt = {"approve": "approved: build it now on a new branch (action build), keep the same claim",
           "changes": "sent back: fix what the reasons say and call post_plan again with the same claim",
           "escalate": "a person decides this plan: stop here and call claim_next later"}[decision]
    return dict(out, status=row["status"], decision=decision, reasons=reasons, action="build" if decision == "approve" else None,
                next=nxt)


# ---------- blockers ----------

@tool("raise_blocker", "Ask a person a question you cannot answer yourself (a product decision, a missing secret, a "
      "contradiction). It shows on the project's Blockers page and notifies its managers. Carry on with work that does "
      "not depend on it; read the answer later with get_blocker.",
      dict(PROJECT_ARGS,
           question={"type": "string"}, why_needed={"type": "string"},
           options={"type": "array", "description": "[{label, tradeoffs}], 2 to 6 choices"},
           recommendation={"type": "string", "description": "the option you would pick, and why"},
           prevents={"type": "string", "description": "what cannot go on until it is answered"},
           impact_if_wrong={"type": "string"},
           item={"type": "string", "description": "the queue item id it blocks, for example A2"}),
      ["project", "number", "claim", "question", "why_needed"], level="write")
def t_raise_blocker(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    row = _held(ctx, project, args["number"], args["claim"])
    question = _text(args["question"], MAX_BLOCKER_TEXT, "question")
    if not question:
        raise ToolError("ask a question")
    options = []
    for o in (args.get("options") or [])[:MAX_OPTIONS]:
        if isinstance(o, dict) and isinstance(o.get("label"), str) and o["label"].strip():
            options.append({"label": _text(o["label"], 200, "an option's label"),
                            "tradeoffs": _text(o.get("tradeoffs") if isinstance(o.get("tradeoffs"), str) else "", 1000,
                                               "an option's trade-offs")})
        else:
            raise ToolError("each option is {label, tradeoffs}")
    item = (args.get("item") or "").strip()
    if item and not re.match(r"^[A-Z]{1,3}\d+$", item):
        raise ToolError("item is a queue item id, for example A2")
    blocker_id = "T%d-%s" % (row["number"], secrets.token_hex(4))
    content = {"question": question, "why_needed": _text(args["why_needed"], MAX_BLOCKER_TEXT, "why_needed"),
               "options": options}
    for key in ("recommendation", "prevents", "impact_if_wrong"):
        if args.get(key):
            content[key] = _text(args[key], MAX_BLOCKER_TEXT, key)
    event = {"schema": ingest.SCHEMA, "id": "mcp-" + secrets.token_hex(12), "time": _at(ctx), "run": "mcp-" + args["claim"][:40],
             "project": project["slug"], "type": "blocker", "item": "T%d%s" % (row["number"], ("-" + item) if item else ""),
             "detail": {"id": blocker_id, "action": "raised", "blocker": content, "task": row["number"], "via": "mcp"},
             "evidence_class": "agent_reported"}
    errors = ingest.validate(event)
    if errors:
        raise ToolError("; ".join(errors))
    ingest.store(ctx.db, project, [event], _at(ctx))
    _call(tasks.beat, ctx.db, project, row["number"], args["claim"], ctx.moment)
    _audit(ctx, "raise_blocker", project=project, number=row["number"], blocker=blocker_id)
    return {"project": project["slug"], "number": row["number"], "blocker_id": blocker_id, "status": "OPEN",
            "next": "carry on with work that does not depend on it; read the answer with get_blocker"}


# ---------- finish ----------

TESTS = {"type": "object", "description": "{command, passed (true/false), summary, seconds}: the tests you ran, their "
                                          "result line and how long they took"}
MAX_TEST_SECONDS = 24 * 3600


def _tests(value):
    if value is None:
        return None
    command = value.get("command")
    passed = value.get("passed")
    summary = value.get("summary") or ""
    if not isinstance(command, str) or not command.strip() or not isinstance(passed, bool) or not isinstance(summary, str):
        raise ToolError("tests is {command: the command you ran, passed: true or false, summary: its result line}")
    seconds = value.get("seconds")
    if seconds is not None and (not isinstance(seconds, (int, float)) or isinstance(seconds, bool)
                                or not 0 <= seconds <= MAX_TEST_SECONDS):
        raise ToolError("tests.seconds is how long the tests took, 0 to %d seconds" % MAX_TEST_SECONDS)
    extra = set(value) - {"command", "passed", "summary", "seconds"}
    if extra:
        raise ToolError("tests has only command, passed, summary and seconds (not %s)" % ", ".join(sorted(extra)))
    out = {"command": _text(command, 300, "tests.command"), "passed": passed, "summary": _text(summary, 500, "tests.summary")}
    if seconds is not None:
        out["seconds"] = round(seconds, 1)
    return out


SEVERITIES = ("critical", "major", "minor")
AREAS = ("authz", "injection", "secret", "data_loss", "race", "idempotency", "invariant", "contract", "performance",
         "ui_state", "design_system", "a11y", "other")
MAX_FINDINGS = 50
REVIEW = {"type": "object", "description": "the work review (required for done): {reviewer (the model or person), "
          "findings: [{severity: critical|major|minor, area: authz|injection|secret|data_loss|race|idempotency|"
          "invariant|contract|performance|ui_state|design_system|a11y|other, detail, fixed (true/false)}]}; an empty "
          "findings list when it found nothing. Done is refused while a critical finding is not fixed"}


def _review(value):
    """The work review -> its cleaned dict (None when not sent); refuses unknown keys, a bad severity or area, and
    over-long text."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ToolError("review is {reviewer, findings: [{severity, area, detail, fixed}]}")
    extra = set(value) - {"reviewer", "findings"}
    if extra:
        raise ToolError("review has only reviewer and findings (not %s)" % ", ".join(sorted(extra)))
    reviewer, findings = value.get("reviewer"), value.get("findings")
    if not isinstance(reviewer, str) or not reviewer.strip() or not isinstance(findings, list):
        raise ToolError("review is {reviewer: who or which model reviewed, findings: a list (empty when none)}")
    if len(findings) > MAX_FINDINGS:
        raise ToolError("review.findings is at most %d findings" % MAX_FINDINGS)
    out = []
    for n, f in enumerate(findings, 1):
        where = "review.findings[%d]" % n
        if not isinstance(f, dict) or set(f) - {"severity", "area", "detail", "fixed"}:
            raise ToolError("%s has only severity, area, detail and fixed" % where)
        if f.get("severity") not in SEVERITIES:
            raise ToolError("%s.severity is one of %s" % (where, ", ".join(SEVERITIES)))
        if f.get("area") not in AREAS:
            raise ToolError("%s.area is one of %s" % (where, ", ".join(AREAS)))
        if not isinstance(f.get("fixed"), bool):
            raise ToolError("%s.fixed is true or false" % where)
        out.append({"severity": f["severity"], "area": f["area"], "detail": _text(f.get("detail"), 500, where + ".detail"),
                    "fixed": f["fixed"]})
    return {"reviewer": _text(reviewer, 100, "review.reviewer"), "findings": out}


@tool("finish_task", "Report the claimed task: result done (the pull request is open and the tests you ran passed: give "
      "its URL and the test evidence) or stopped (with a note saying what is left; the task goes back to approved for "
      "the next session). Done is refused without a pull request URL, passing tests and the work review (review), and "
      "while the review holds a critical finding that is not fixed.",
      dict(PROJECT_ARGS, result={"type": "string", "enum": ["done", "stopped"]},
           branch={"type": "string"}, pr_url={"type": "string", "description": "the pull request's https URL"},
           tests=TESTS, review=REVIEW, note={"type": "string"}, decisions=DECISIONS, usage=USAGE),
      ["project", "number", "claim", "result"], level="write")
def t_finish_task(ctx, args):
    project, role = _visible_project(ctx, args["project"])
    number, result = args["number"], args["result"]
    decisions = _decisions(args.get("decisions"))
    if result == "done":
        mcp_setup.require_ready(ctx, project)           # a stopped report always goes through: work is handed back
    tests = _tests(args.get("tests"))
    review = _review(args.get("review"))
    pr_url = (args.get("pr_url") or "").strip()
    if result == "done":
        missing = []
        if not PR_URL.match(pr_url):
            missing.append("the pull request's https URL (pr_url)")
        if tests is None:
            missing.append("the tests you ran (tests)")
        elif not tests["passed"]:
            missing.append("passing tests (fix them, or report stopped)")
        if review is None:
            missing.append("the work review (review)")
        if missing:
            raise ToolError("done needs " + " and ".join(missing))
        open_critical = [f for f in review["findings"] if f["severity"] == "critical" and not f["fixed"]]
        if open_critical:
            raise ToolError("done is refused: %d critical finding(s) are not fixed (%s). Fix them and send the review "
                            "again, or report stopped" % (len(open_critical), "; ".join(
                                "%s: %s" % (f["area"], f["detail"]) for f in open_critical)))
    facts = dict(usage_facts(args.get("usage")), via="mcp")
    if review:
        facts["review"] = review
    if tests:
        facts.update(tests_run=tests, suite="%s: %s" % (tests["command"], tests["summary"] or ("passed" if tests["passed"] else "failed")))
        if "seconds" in tests:
            facts["test_seconds"] = tests["seconds"]          # adds up across reports (tasks.SUMMED): test time recorded
    row = _call(tasks.report, ctx.db, project, number, args["claim"], result, args.get("branch"), pr_url or None,
                args.get("note"), ctx.moment, facts)
    audit.record(ctx.db, "task.report", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": number, "result": "done" if row["status"] == "done" else "stopped", "via": "mcp"})
    ctx.db.commit()
    _audit(ctx, "finish_task", project=project, number=number, result=result)
    mode = _mode(project, row)
    if result == "stopped":
        nxt = "the task is back to approved with its branch kept; the next claim_next picks it up"
    elif mode == "auto":
        nxt = ("auto mode: turn on the pull request's auto-merge (for example `gh pr merge --auto --squash`), so GitHub "
               "merges it when its required checks are green; then call record_merge with the head SHA and the checks "
               "once it is merged (pending_merges lists what waits). Never merge with red or missing checks")
    else:
        nxt = "manual mode: a person reviews and merges the pull request"
    out = {"project": project["slug"], "number": number, "status": row["status"], "mode": mode, "next": nxt}
    if decisions:
        out["decisions"] = _remember(ctx, project, role, number, decisions)
    return out


CHECKS = {"type": "array", "description": "the pull request's checks at its head: [{name, conclusion}], every one success"}
GREEN = ("success", "neutral", "skipped")


def _checks(value):
    """The merge's check evidence -> [{name, conclusion}], or ToolError unless there is at least one and none failed."""
    if not isinstance(value, list) or not value:
        raise ToolError("checks lists the pull request's checks at its head ([{name, conclusion}]): a merge needs green "
                        "checks, and none were given")
    out = []
    for c in value[:100]:
        if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not isinstance(c.get("conclusion"), str):
            raise ToolError("each check is {name, conclusion}")
        out.append({"name": _text(c["name"], 200, "a check's name"), "conclusion": c["conclusion"].strip().lower()})
    red = [c["name"] for c in out if c["conclusion"] not in GREEN]
    if red:
        raise ToolError("checks not green: %s; a pull request is merged only on green checks" % ", ".join(red))
    if all(c["conclusion"] != "success" for c in out):
        raise ToolError("no check succeeded: a merge needs at least one successful check")
    return out


@tool("pending_merges", "Your tasks whose pull request is open and not recorded as merged, in this repository's "
      "project: check each with the forge (for example `gh pr view <url> --json state,mergeCommit`) and call "
      "record_merge for the merged ones.",
      {"repo_url": {"type": "string", "description": "the output of `git remote get-url origin`"},
       "project": {"type": "string", "description": "the project's slug, instead of repo_url"}})
def t_pending_merges(ctx, args):
    project, _ = _project_for(ctx, args)
    rows = ctx.db.query("SELECT number, title, pr_url, branch, status FROM project_task WHERE project_id = ? AND"
                        " assignee_id = ? AND pr_url IS NOT NULL AND merged_at IS NULL AND status = 'done'"
                        " ORDER BY number", (project["id"], ctx.account["id"]))
    return {"project": project["slug"], "tasks": [dict(r) for r in rows]}


@tool("record_merge", "Record that the task's pull request was merged on green checks (by its auto-merge, by you or by a "
      "person). Give the head SHA that was merged and its checks; it is refused unless they are green. The task is "
      "marked merged and done; the project's deploy step follows.",
      {"project": {"type": "string"}, "number": {"type": "integer", "minimum": 1},
       "pr_url": {"type": "string", "description": "the merged pull request's URL"},
       "head_sha": {"type": "string", "description": "the pull request's head commit that was merged"},
       "checks": CHECKS,
       "merge_sha": {"type": "string", "description": "the merge commit's SHA"}},
      ["project", "number", "pr_url", "head_sha", "checks"], level="write")
def t_record_merge(ctx, args):
    project, _ = _visible_project(ctx, args["project"])
    if not tasks._can_run(ctx.db, project, ctx.account):
        raise ToolError("only developers and above record merges in this project")
    row = tasks.get(ctx.db, project["id"], args["number"])
    if row is None:
        raise ToolError("no task T-%d in %s" % (args["number"], project["slug"]))
    pr_url = args["pr_url"].strip()
    if not PR_URL.match(pr_url):
        raise ToolError("pr_url is the pull request's https URL")
    if row["pr_url"] and row["pr_url"].rstrip("/") != pr_url.rstrip("/"):
        raise ToolError("task T-%d's pull request is %s, not %s" % (row["number"], row["pr_url"], pr_url))
    if row["status"] in ("closed", "rejected", "done_elsewhere"):
        raise ToolError("task T-%d is %s" % (row["number"], row["status"]))
    if row["merged_at"]:
        return {"project": project["slug"], "number": row["number"], "status": row["status"], "already": True}
    sha = (args.get("merge_sha") or "").strip()
    if sha and not re.match(r"^[0-9a-f]{7,64}$", sha):
        raise ToolError("merge_sha is a commit SHA")
    head = args["head_sha"].strip()
    if not re.match(r"^[0-9a-f]{7,64}$", head):
        raise ToolError("head_sha is a commit SHA")
    checks = _checks(args["checks"])
    ctx.db.execute("UPDATE project_task SET merged_at = ?, pr_url = COALESCE(pr_url, ?) WHERE id = ?",
                   (_at(ctx), pr_url, row["id"]))
    tasks.mark_done(ctx.db, project, row, ctx.account["id"], ctx.moment)
    audit.record(ctx.db, "task.done", _at(ctx), account_id=ctx.account["id"], project_id=project["id"],
                 detail={"number": row["number"], "via": "mcp", "from": row["status"], "pr_url": pr_url,
                         "merge_sha": sha or None, "head_sha": head, "checks": checks})
    ctx.db.commit()
    _audit(ctx, "record_merge", project=project, number=row["number"])
    return {"project": project["slug"], "number": row["number"], "status": tasks.get(ctx.db, project["id"], row["number"])["status"],
            "already": False}

