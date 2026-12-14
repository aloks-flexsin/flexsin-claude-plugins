"""The intake stage (decision record 0015): a project's requirements, the baseline they are approved in, the tasks
that trace to them and how much of the baseline is built.

Everything is project memory (knowledge.py, decision record 0013): no table of its own.

- A **requirement** is a node of kind `requirement` with its ID (`ref`: FR-001, NFR-001, BR-001), type, source,
  acceptance and the audit's finding (covered, partial, missing, contradiction, assumption), in state draft,
  confirmed, open or dropped. Its `source_ref` is `req:<ref>`, so a ref is unique per project. `record_requirements`
  records or updates many at once (an intake re-run keeps each changed one's earlier version).
- A **baseline** is a node of kind `baseline` (`source_ref` `baseline:<version>`) listing the confirmed refs it
  includes (attr `refs`, and an `includes` edge to each), in state draft, approved or replaced. A project has at most
  one approved and at most one draft baseline; `_approve` is the one place that approves (it replaces the approved
  one). Approval follows the project's autonomy: in auto mode a baseline is approved as soon as it is proposed; in
  manual mode it waits for a manager or above (`decide_baseline`, or the Approve button on the Requirements tab).
- A **change request**: editing a confirmed requirement that the approved baseline includes (knowledge.edit or an
  intake re-run calls `changed`) opens the next version listing the ref as changed (manual mode extends an open
  draft) and, in auto mode, approves it at once. Managers get a `baseline` notification for every new draft and
  every approval.
- **Traces**: a plan's items name the requirements they build (`*Traces:* FR-003`); `set_task_traces` keeps a task's
  `implements` edges to them, and `propose_backlog` adds them for the tasks it creates. `coverage` counts a
  requirement of the approved baseline as built when a linked task is done.

Who may do what: any member reads; developers and above record requirements, propose a baseline and a backlog;
managers and above approve a baseline. Every write is one transaction and audited.
"""
import json
import re

from . import accounts, audit, knowledge, notifications, projects, tasks
from .knowledge import KnowledgeError

APPROVE_ROLE = "manager"
MAX_ROWS = 200
MAX_BACKLOG = 50
MAX_KEY = 100
RERUN = "intake re-run"
ROW_KEYS = ("ref", "title", "body", "type", "source", "acceptance", "finding", "state", "blockers")
FIELD_KEYS = ("ref", "type", "source", "acceptance", "finding")
BACKLOG_KEYS = ("title", "description", "priority", "after", "depends_on", "traces", "assignee")
NOT_COUNTED = ("closed", "rejected", "done_elsewhere")     # a task that ended without building it
BUILDING = ("approved", "queued", "building")
COVER_ORDER = ("uncovered", "planned", "building", "built")
REF_IN_TEXT = re.compile(r"\b(?:FR|NFR|BR)-\d{3,4}\b")


def _fields(row):
    return json.loads(row["attrs"] or "{}")


def ref_key(ref):
    """Requirement refs in a person's order: FR, then NFR, then BR, each by number."""
    prefix, _, num = ref.partition("-")
    return ({"FR": 0, "NFR": 1, "BR": 2}.get(prefix, 3), int(num) if num.isdigit() else 0, ref)


def split_refs(text):
    return [r.strip() for r in (text or "").split(",") if r.strip()]


def _join(refs):
    return ", ".join(sorted(set(refs), key=ref_key))


def _mode(project):
    return projects.autonomy(project)


# ---------- reading ----------

def requirement_rows(db, project):
    """Every requirement of the project that was not superseded, in ref order (one query)."""
    rows = db.query(knowledge._SELECT + " WHERE n.project_id = ? AND n.kind = 'requirement' AND n.state <> ?",
                    (project["id"], knowledge.SUPERSEDED))
    return sorted(rows, key=lambda r: ref_key(_fields(r).get("ref", "")))


def by_ref(db, project):
    return {_fields(r)["ref"]: r for r in requirement_rows(db, project) if _fields(r).get("ref")}


def confirmed_refs(db, project):
    return {ref for ref, r in by_ref(db, project).items() if r["state"] == "confirmed"}


def baseline_rows(db, project):
    """The project's baselines, newest version first."""
    rows = db.query(knowledge._SELECT + " WHERE n.project_id = ? AND n.kind = 'baseline'", (project["id"],))
    return sorted(rows, key=lambda r: -int(_fields(r).get("version", "0")))


def _in_state(db, project, state):
    row = db.query_one(knowledge._SELECT + " WHERE n.project_id = ? AND n.kind = 'baseline' AND n.state = ?"
                       " ORDER BY n.number DESC", (project["id"], state))
    return row


def approved(db, project):
    return _in_state(db, project, "approved")


def draft(db, project):
    return _in_state(db, project, "draft")


def baseline_view(row):
    f = _fields(row)
    return {"version": int(f.get("version", "0")), "entry": "K-%d" % row["number"], "state": row["state"],
            "refs": split_refs(f.get("refs")), "changed": split_refs(f.get("changed")), "summary": f.get("summary", ""),
            "approved_by": f.get("approved_by"), "approved_at": f.get("approved_at"), "proposed_by": row["created_by_email"],
            "created_at": row["created_at"]}


def requirement_view(row, in_baseline=None):
    v = knowledge.view(row)
    f = v["fields"]
    return {"entry": v["ref"], "number": v["number"], "ref": f.get("ref"), "title": v["title"], "body": v["body"],
            "type": f.get("type"), "source": f.get("source"), "acceptance": f.get("acceptance"),
            "finding": f.get("finding"), "state": v["state"], "in_baseline": in_baseline,
            "created_by": v["created_by"], "updated_at": v["updated_at"]}


def register(db, project, finding=None):
    """All requirements (with `finding`: only those with it), each marked with the approved baseline's version when it
    includes them."""
    if finding is not None and finding not in knowledge.FINDINGS:
        raise KnowledgeError("finding is one of: %s" % ", ".join(knowledge.FINDINGS))
    base = approved(db, project)
    included = set(split_refs(_fields(base).get("refs"))) if base else set()
    version = int(_fields(base)["version"]) if base else None
    out = []
    for row in requirement_rows(db, project):
        v = requirement_view(row)
        if finding is not None and v["finding"] != finding:
            continue
        v["in_baseline"] = version if v["ref"] in included else None
        out.append(v)
    return out


# ---------- recording in bulk ----------

def _row_text(value, what):
    if value is not None and not isinstance(value, str):
        raise KnowledgeError("%s must be text" % what)
    return value


def _check_row(db, project, by, role, r, existing, seen):
    """One row of record_requirements -> (ref, current row or None, title, body, fields, state, blocker refs, changes)."""
    if not isinstance(r, dict) or set(r) - set(ROW_KEYS):
        raise KnowledgeError("each row is {%s}" % ", ".join(ROW_KEYS))
    ref = (_row_text(r.get("ref"), "ref") or "").strip()
    if not knowledge.REQ_REF.match(ref):
        raise KnowledgeError("%r is not a requirement ref: FR-, NFR- or BR- and three or four digits" % ref)
    if ref in seen:
        raise KnowledgeError("%s is in the rows twice" % ref)
    seen.add(ref)
    current = existing.get(ref)
    given = {k: _row_text(r.get(k), k) for k in FIELD_KEYS if k in r}
    given["ref"] = ref
    try:
        fields = knowledge._attrs("requirement", given, _fields(current) if current else None)
        title = knowledge._guard("requirement", knowledge._text(_row_text(r.get("title"), "title"), knowledge.MAX_TITLE,
                                                                "the title of %s" % ref, required=True), "the title")
        body = knowledge._guard("requirement", knowledge._text(_row_text(r.get("body"), "body"), knowledge.MAX_BODY,
                                                               "the text of %s" % ref), "the text") or None
        if r.get("state") is not None:
            state = knowledge._state("requirement", r["state"])
        else:
            state = current["state"] if current else knowledge._state("requirement", None)
    except KnowledgeError as exc:
        raise KnowledgeError("%s: %s" % (ref, exc), exc.status)
    blockers = r.get("blockers") or []
    if not isinstance(blockers, list) or not all(isinstance(b, str) for b in blockers):
        raise KnowledgeError("%s: blockers is a list of blocker ids" % ref)
    links = [knowledge.resolve_ref(db, project, b if b.startswith("blocker:") else "blocker:" + b) for b in blockers]
    changes = {}
    if current is not None:
        if current["state"] == knowledge.SUPERSEDED:
            raise KnowledgeError("%s (K-%d) was superseded; record the requirement that replaced it"
                                 % (ref, current["number"]))
        attrs = json.dumps(fields, sort_keys=True)
        changes = {k: v for k, v in (("title", title), ("body", body), ("attrs", attrs), ("state", state))
                   if v != current[k]}
        if changes and not knowledge.can_change(role, by, current):
            raise KnowledgeError("you cannot change %s (K-%d): its creator, its owner or a manager can"
                                 % (ref, current["number"]), 403)
    return ref, current, title, body, fields, state, links, changes


def record_requirements(db, project, by, role, rows, moment, via=None):
    """Record or update requirements ([{ref, title, body, type, source, acceptance, finding, state, blockers}], at most
    MAX_ROWS) in one transaction: every row is checked first, so one bad row records nothing. A known ref whose text,
    fields or state changed keeps its earlier version (reason "intake re-run"); an unchanged one writes nothing.
    -> {"added", "changed", "unchanged", "entries": [{"ref", "entry"}]}."""
    knowledge._need(knowledge.can_record(role), "record requirements")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise KnowledgeError("rows is a list of 1 to %d requirements" % MAX_ROWS)
    existing, seen = by_ref(db, project), set()
    checked = [_check_row(db, project, by, role, r, existing, seen) for r in rows]
    at = knowledge._at(moment)
    counts, entries = {"added": 0, "changed": 0, "unchanged": 0}, []
    try:
        for ref, current, title, body, fields, state, links, changes in checked:
            if current is None:
                number = knowledge._insert(db, project, by["id"], "requirement", title, body, fields, state, None,
                                           "recorded", knowledge.requirement_key(ref), [], at)
                audit.record(db, "knowledge.record", at, account_id=by["id"], project_id=project["id"],
                             detail=knowledge._detail({"number": number, "kind": "requirement", "source": "recorded",
                                                       "ref": ref}, via))
                counts["added"] += 1
            elif changes:
                number = current["number"]
                knowledge._keep_revision(db, current, by, RERUN, at)
                db.execute("UPDATE knowledge_node SET %s, updated_at = ? WHERE id = ?"
                           % ", ".join("%s = ?" % k for k in changes), tuple(changes.values()) + (at, current["id"]))
                audit.record(db, "knowledge.edit", at, account_id=by["id"], project_id=project["id"],
                             detail=knowledge._detail({"number": number, "changed": sorted(changes), "reason": RERUN},
                                                      via))
                changed(db, project, by, current, at, via)
                counts["changed"] += 1
            else:
                number = current["number"]
                counts["unchanged"] += 1
            for link in links:
                knowledge._add_edge(db, project, "node:%d" % number, "relates_to", link, by["id"], at)
            entries.append({"ref": ref, "entry": "K-%d" % number})
    except Exception:
        db.rollback()
        raise
    db.commit()
    return dict(counts, entries=entries)


# ---------- baselines ----------

def _baseline_key(project, version, what):
    return "baseline:%s:%d:%s" % (project["id"], version, what)


def _link(project):
    return "/projects/%s/requirements#baseline" % project["slug"]


def _notify(db, project, by, version, what, text, at):
    who = [a for a in notifications.members_with(db, project, APPROVE_ROLE) if not by or a != by["id"]]
    notifications.notify(db, who, project, "baseline", text, _link(project), _baseline_key(project, version, what), at)


def _set_baseline(db, project, by, row, refs, changed_refs, summary, at):
    """Write a draft baseline's refs (and its `includes` edges), changed refs and summary."""
    fields = _fields(row)
    fields["refs"] = _join(refs)
    if changed_refs:
        fields["changed"] = _join(changed_refs)
    else:
        fields.pop("changed", None)
    if summary:
        fields["summary"] = summary
    if not fields["refs"]:
        fields.pop("refs")
    db.execute("UPDATE knowledge_node SET attrs = ?, updated_at = ? WHERE id = ?",
               (json.dumps(fields, sort_keys=True), at, row["id"]))
    me = "node:%d" % row["number"]
    db.execute("DELETE FROM knowledge_edge WHERE project_id = ? AND from_ref = ? AND rel = 'includes'",
               (project["id"], me))
    numbers = by_ref(db, project)
    for ref in sorted(set(refs), key=ref_key):
        if ref in numbers:
            knowledge._add_edge(db, project, me, "includes", "node:%d" % numbers[ref]["number"], by["id"], at)


def _new_draft(db, project, by, refs, changed_refs, summary, at, via):
    """Open the next baseline version as a draft -> its row. Two writers at once: the version's unique source_ref
    makes the second one find the first one's draft, which it then extends."""
    versions = [int(_fields(r).get("version", "0")) for r in baseline_rows(db, project)]
    version = (max(versions) if versions else 0) + 1
    number = knowledge._insert(db, project, by["id"], "baseline", "Baseline v%d" % version, None,
                               {"version": str(version)}, "draft", None, "recorded", "baseline:%d" % version, [], at)
    row = knowledge.node(db, project, number)
    if row["state"] != "draft":
        raise KnowledgeError("baseline v%d was decided just now; try again" % version, 409)
    _set_baseline(db, project, by, row, refs, changed_refs, summary, at)
    audit.record(db, "baseline.propose", at, account_id=by["id"], project_id=project["id"],
                 detail=knowledge._detail({"version": version, "refs": len(set(refs))}, via))
    return knowledge.node(db, project, number)


def _approve(db, project, by, row, at, via):
    """The one way a baseline is approved: the draft becomes approved and the approved one before it replaced, in the
    caller's transaction -> the approved row. An approved one is returned as it is."""
    if row["state"] == "approved":
        return row
    version = int(_fields(row)["version"])
    if row["state"] != "draft":
        raise KnowledgeError("baseline v%d was replaced; approve the newest one" % version, 409)
    refs = split_refs(_fields(row).get("refs"))
    stale = sorted(set(refs) - confirmed_refs(db, project), key=ref_key)
    if stale:
        raise KnowledgeError("%s %s no longer confirmed; propose the baseline again" % (
            ", ".join(stale), "is" if len(stale) == 1 else "are"), 409)
    if not refs:
        raise KnowledgeError("baseline v%d includes no requirement" % version, 409)
    auto = via == "auto"
    fields = dict(_fields(row), approved_by="auto" if auto else by["email"], approved_at=at)
    done = db.execute("UPDATE knowledge_node SET state = 'approved', attrs = ?, updated_at = ? WHERE id = ?"
                      " AND state = 'draft'", (json.dumps(fields, sort_keys=True), at, row["id"])).rowcount
    if done != 1:                       # someone decided it meanwhile
        now = knowledge.node(db, project, row["number"])
        if now["state"] == "approved":
            return now
        raise KnowledgeError("baseline v%d was replaced; approve the newest one" % version, 409)
    before = db.query_one(knowledge._SELECT + " WHERE n.project_id = ? AND n.kind = 'baseline' AND n.state = 'approved'"
                          " AND n.id <> ?", (project["id"], row["id"]))
    if before is not None:
        knowledge._keep_revision(db, before, by, "replaced by baseline v%d" % version, at)
        db.execute("UPDATE knowledge_node SET state = 'replaced', updated_at = ? WHERE id = ?", (at, before["id"]))
    audit.record(db, "baseline.approve", at, account_id=by["id"], project_id=project["id"],
                 detail=knowledge._detail({"version": version, "replaced": int(_fields(before)["version"])
                                           if before else None}, via))
    notifications.resolve(db, _baseline_key(project, version, "draft"), at)
    _notify(db, project, by, version, "approved", "Baseline v%d approved %s: %d requirement%s" % (
        version, "automatically (auto mode)" if auto else "by %s" % by["email"], len(refs), "s" if len(refs) != 1 else ""),
        at)
    return knowledge.node(db, project, row["number"])


def _settle(db, project, by, row, at, via):
    """A new or extended draft: approved at once in auto mode, else managers are told it waits."""
    if _mode(project) == "auto":
        return _approve(db, project, by, row, at, "auto")
    version = int(_fields(row)["version"])
    _notify(db, project, by, version, "draft", "Baseline v%d waits for approval: %s" % (
        version, _fields(row).get("changed") or _fields(row).get("refs") or "no requirements"), at)
    return row


def propose_baseline(db, project, by, role, moment, refs=None, summary="", via=None):
    """Propose a baseline of confirmed requirements (`refs`; None: every confirmed one) and commit -> its row. An open
    draft is updated instead of making a second one. Auto mode approves it at once; manual mode leaves it for a
    manager. Proposing exactly what is approved, with no draft open, changes nothing."""
    knowledge._need(knowledge.can_record(role), "propose a baseline")
    known = by_ref(db, project)
    confirmed = {r for r, row in known.items() if row["state"] == "confirmed"}
    if refs is None:
        chosen = set(confirmed)
    else:
        if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
            raise KnowledgeError("refs is a list of requirement refs (FR-001, ...)")
        chosen = {r.strip() for r in refs}
        for ref in sorted(chosen, key=ref_key):
            if ref not in known:
                raise KnowledgeError("%s is not a requirement of %s" % (ref, project["slug"]))
            if ref not in confirmed:
                raise KnowledgeError("%s is %s: only confirmed requirements go in a baseline" % (ref, known[ref]["state"]))
    if not chosen:
        raise KnowledgeError("there is no confirmed requirement to put in a baseline")
    summary = knowledge._text(summary, knowledge.MAX_ATTR, "the summary")
    at = knowledge._at(moment)
    current, open_draft = approved(db, project), draft(db, project)
    before = set(split_refs(_fields(current).get("refs"))) if current else set()
    if open_draft is None and current is not None and before == chosen:
        return current
    changed_refs = sorted(chosen ^ before, key=ref_key) if current else []
    try:
        if open_draft is not None:
            _set_baseline(db, project, by, open_draft, chosen, changed_refs, summary, at)
            audit.record(db, "baseline.propose", at, account_id=by["id"], project_id=project["id"],
                         detail=knowledge._detail({"version": int(_fields(open_draft)["version"]),
                                                   "refs": len(chosen)}, via))
            row = knowledge.node(db, project, open_draft["number"])
        else:
            row = _new_draft(db, project, by, chosen, changed_refs, summary, at, via)
        row = _settle(db, project, by, row, at, via)
    except Exception:
        db.rollback()
        raise
    db.commit()
    return row


def decide_baseline(db, project, by, role, version, moment, via=None):
    """A manager or above approves baseline `version` and commits -> its row (an approved one is returned as it is)."""
    knowledge._need(projects.allows(role, APPROVE_ROLE), "approve a baseline")
    row = knowledge._by_source(db, project, "baseline:%d" % int(version))
    if row is None:
        raise KnowledgeError("no baseline v%s in %s" % (version, project["slug"]), 404)
    try:
        row = _approve(db, project, by, row, knowledge._at(moment), via)
    except Exception:
        db.rollback()
        raise
    db.commit()
    return row


def changed(db, project, by, before, at, via=None):
    """A requirement changed (`before` is its row as it was), inside the caller's transaction: when it was confirmed
    and the approved baseline includes it, open (or extend) the next version listing it as changed -> that row, or
    None when no change request is needed."""
    ref = _fields(before).get("ref")
    current = approved(db, project)
    if before["state"] != "confirmed" or current is None or ref not in split_refs(_fields(current).get("refs")):
        return None
    confirmed = confirmed_refs(db, project)
    open_draft = draft(db, project)
    base = open_draft if open_draft is not None else current
    refs = {r for r in split_refs(_fields(base).get("refs")) if r in confirmed}
    if ref in confirmed:
        refs.add(ref)
    changed_refs = set(split_refs(_fields(open_draft).get("changed"))) if open_draft is not None else set()
    changed_refs.add(ref)
    if open_draft is not None:
        _set_baseline(db, project, by, open_draft, refs, changed_refs, "", at)
        row = knowledge.node(db, project, open_draft["number"])
        audit.record(db, "baseline.propose", at, account_id=by["id"], project_id=project["id"],
                     detail=knowledge._detail({"version": int(_fields(row)["version"]), "changed": ref}, via))
    else:
        row = _new_draft(db, project, by, refs, changed_refs, "change request: %s" % ref, at, via)
    return _settle(db, project, by, row, at, via)


# ---------- traces and coverage ----------

def set_task_traces(db, project, by, number, refs, at):
    """Replace task `number`'s `implements` edges with the given requirement refs (unknown ones are skipped); does not
    commit -> the refs linked."""
    known = by_ref(db, project)
    me = "task:%d" % number
    db.execute("DELETE FROM knowledge_edge WHERE project_id = ? AND from_ref = ? AND rel = 'implements'",
               (project["id"], me))
    linked = []
    for ref in sorted(set(refs), key=ref_key):
        if ref in known:
            knowledge._add_edge(db, project, me, "implements", "node:%d" % known[ref]["number"], by["id"], at)
            linked.append(ref)
    return linked


def coverage(db, project):
    """Per requirement of the approved baseline: its tasks (through `implements`) and whether it is built (a linked
    task is done; closed, rejected and done-elsewhere tasks do not count) -> {"baseline", "requirements", "built",
    "total"}, uncovered first."""
    base = approved(db, project)
    if base is None:
        return {"baseline": None, "requirements": [], "built": 0, "total": 0}
    known = by_ref(db, project)
    refs = [r for r in split_refs(_fields(base).get("refs")) if r in known]
    node_ref = {"node:%d" % known[r]["number"]: r for r in refs}
    linked = {r: [] for r in refs}
    for e in db.query("SELECT from_ref, to_ref FROM knowledge_edge WHERE project_id = ? AND rel = 'implements'",
                      (project["id"],)):
        if e["to_ref"] in node_ref and e["from_ref"].startswith("task:"):
            linked[node_ref[e["to_ref"]]].append(int(e["from_ref"][5:]))
    numbers = sorted({n for ns in linked.values() for n in ns})
    found = {}
    if numbers:
        found = {t["number"]: t for t in db.query(
            "SELECT number, title, status FROM project_task WHERE project_id = ? AND number IN (%s)"
            % ", ".join("?" * len(numbers)), (project["id"],) + tuple(numbers))}
    out = []
    for ref in refs:
        shown = [{"number": n, "title": found[n]["title"], "status": found[n]["status"]}
                 for n in sorted(linked[ref]) if n in found]
        counted = [t for t in shown if t["status"] not in NOT_COUNTED]
        if any(t["status"] == "done" for t in counted):
            status = "built"
        elif any(t["status"] in BUILDING for t in counted):
            status = "building"
        else:
            status = "planned" if counted else "uncovered"
        row = known[ref]
        out.append({"ref": ref, "entry": "K-%d" % row["number"], "number": row["number"], "title": row["title"],
                    "tasks": shown, "status": status, "built": status == "built"})
    out.sort(key=lambda r: (COVER_ORDER.index(r["status"]), ref_key(r["ref"])))
    return {"baseline": baseline_view(base), "requirements": out, "built": sum(1 for r in out if r["built"]),
            "total": len(out)}


# ---------- backlog ----------

def _int_list(value, what, where):
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise KnowledgeError("%s: %s is a list of numbers" % (where, what))
    return list(dict.fromkeys(value))


def _check_backlog(db, project, rows, confirmed):
    if not isinstance(rows, list) or not rows or len(rows) > MAX_BACKLOG:
        raise KnowledgeError("tasks is a list of 1 to %d tasks" % MAX_BACKLOG)
    numbers = {r["number"] for r in db.query("SELECT number FROM project_task WHERE project_id = ?", (project["id"],))}
    out = []
    for position, r in enumerate(rows, 1):
        where = "task %d" % position
        if not isinstance(r, dict) or set(r) - set(BACKLOG_KEYS):
            raise KnowledgeError("each task is {%s}" % ", ".join(BACKLOG_KEYS))
        try:
            title = tasks.clean_title(r.get("title"))[0]
            priority = tasks.parse_priority(r.get("priority"))
        except tasks.TaskError as exc:
            raise KnowledgeError("%s: %s" % (where, exc))
        description = r.get("description") or ""
        if not isinstance(description, str) or len(description) > tasks.MAX_TEXT:
            raise KnowledgeError("%s: the description is text of at most %d characters" % (where, tasks.MAX_TEXT))
        after = _int_list(r.get("after"), "after (positions of earlier tasks in this list)", where)
        if any(not 1 <= p < position for p in after):
            raise KnowledgeError("%s: after names earlier tasks of this list by position (1 to %d)" % (where, position - 1))
        depends = _int_list(r.get("depends_on"), "depends_on (numbers of existing tasks)", where)
        missing = [n for n in depends if n not in numbers]
        if missing:
            raise KnowledgeError("%s: no task %s in %s to depend on" % (where, ", ".join("T-%d" % n for n in missing),
                                                                        project["slug"]))
        traces = r.get("traces")
        if not isinstance(traces, list) or not traces or not all(isinstance(t, str) for t in traces):
            raise KnowledgeError("%s: traces is a list of the requirements it builds (FR-001, ...)" % where)
        traces = sorted({t.strip() for t in traces}, key=ref_key)
        bad = [t for t in traces if t not in confirmed]
        if bad:
            raise KnowledgeError("%s: %s %s not a confirmed requirement" % (where, ", ".join(bad),
                                                                            "is" if len(bad) == 1 else "are"))
        assignee = r.get("assignee")
        if assignee is not None and (not isinstance(assignee, str) or not assignee.strip()):
            raise KnowledgeError("%s: assignee is a member's email" % where)
        out.append({"position": position, "title": title, "description": description, "priority": priority,
                    "after": after, "depends_on": depends, "traces": traces,
                    "assignee": assignee.strip() if assignee else None})
    return out


def _earlier(db, project, key):
    """The tasks a backlog call with this idempotency key created before, or None."""
    for row in db.query("SELECT detail FROM audit WHERE project_id = ? AND action = 'requirements.backlog'",
                        (project["id"],)):
        detail = json.loads(row["detail"] or "{}")
        if detail.get("key") == key:
            return detail.get("tasks") or []
    return None


def propose_backlog(db, project, by, role, rows, moment, dry_run=True, key=None, via=None):
    """Turn the approved baseline into tasks. `rows`: [{title, description, priority, after (positions of earlier rows),
    depends_on (existing task numbers), traces (confirmed refs), assignee}], at most MAX_BACKLOG. A dry run (the
    default) creates nothing and returns the list; otherwise every task is created in one transaction (pool tasks
    unless an assignee is named, by tasks.create's rule), `after` becomes the new tasks' numbers and each task gets
    `implements` edges. The same `key` again returns the first call's tasks."""
    if not (tasks._can_run(db, project, by) or by["role"] == projects.ADMIN):
        raise KnowledgeError("only developers and above propose a backlog", 403)
    if approved(db, project) is None:
        raise KnowledgeError("%s has no approved baseline: propose one (propose_baseline) first" % project["slug"], 409)
    if key is not None:
        key = knowledge._text(key, MAX_KEY, "key", required=True)
    planned = _check_backlog(db, project, rows, confirmed_refs(db, project))
    if dry_run:
        return {"dry_run": True, "tasks": planned}
    if key is not None:
        before = _earlier(db, project, key)
        if before is not None:
            return {"dry_run": False, "repeat": True, "created": before}
    at = knowledge._at(moment)
    known, created = by_ref(db, project), []
    try:
        for p in planned:
            assignee = None
            if p["assignee"]:
                assignee = accounts.find_by_email(db, p["assignee"])
                if assignee is None:
                    raise KnowledgeError("task %d: no account %s" % (p["position"], p["assignee"]))
            try:
                row = tasks.create(db, project, by, assignee, p["title"], p["description"], moment,
                                   priority=p["priority"], depends_on=p["depends_on"] + [created[a - 1] for a in p["after"]],
                                   commit=False)
            except tasks.TaskError as exc:
                raise KnowledgeError("task %d: %s" % (p["position"], exc), exc.status)
            created.append(row["number"])
            audit.record(db, "task.create", at, account_id=by["id"], project_id=project["id"],
                         detail=knowledge._detail({"number": row["number"], "assignee": p["assignee"]}, via))
            if assignee is not None and assignee["id"] != by["id"]:
                tasks.notify_assigned(db, project, row, moment)
            for ref in p["traces"]:
                knowledge._add_edge(db, project, "task:%d" % row["number"], "implements",
                                    "node:%d" % known[ref]["number"], by["id"], at)
        audit.record(db, "requirements.backlog", at, account_id=by["id"], project_id=project["id"],
                     detail=knowledge._detail({"key": key, "tasks": created}, via))
    except Exception:
        db.rollback()
        raise
    db.commit()
    return {"dry_run": False, "created": created}


# ---------- plans ----------

def traced_refs(items):
    """Every requirement ref the items' `*Traces:*` lines name."""
    from . import plangate                  # pure; imported here to keep this module's imports to the data side
    found = set()
    for _id, _checked, block in plangate.parse_items(items):
        found.update(REF_IN_TEXT.findall(plangate.traces_line(block) or ""))
    return sorted(found, key=ref_key)


def plan_reasons(db, project, items):
    """What the approved baseline asks of a plan's items (plangate.traces_reasons), or None when the project has no
    approved baseline (then plans are checked as before)."""
    if approved(db, project) is None:
        return None
    from . import plangate
    return plangate.traces_reasons(plangate.parse_items(items), confirmed_refs(db, project))
