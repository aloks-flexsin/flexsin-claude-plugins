"""The project brief (decision record 0013, phase 3): one page a person or agent taking over a project reads first.
Computed when asked for, never stored, and built only from what central recorded: a fact nobody recorded reads
NOT_RECORDED.

`brief(db, project, moment)` -> {"project", "state", "commitments", "decisions", "systems", "access", "incidents",
"notes", "gaps", "handover", "generated_at"}; `markdown(b)` -> the same as plain markdown (the page's copy and brief.md).

- commitments: open ones, overdue first, then by due date (none last).
- decisions: the last DECISION_DAYS days, newest first, each with its reason.
- incidents: open ones, and those resolved in the last DECISION_DAYS days.
- notes: active ones, last changed first (then the higher number), each with a one-line `snippet` of its text and no
  `body`, so a long document cannot swamp the page or the `project_brief` answer; a note never makes a gap.
- gaps: an access item or system nobody holds or only one person holds, an owner whose account is disabled or who is
  no longer a member, an open commitment without an owner, a recent decision without a reason, and the open handover.
"""
import datetime
import textwrap

from . import knowledge, knowledge_handover, projects, supervisor, tasks

NOT_RECORDED = "NOT_RECORDED"
DECISION_DAYS = 90
LIST_LIMIT = 100
SNIPPET_CHARS = 200
ELLIPSIS = "\u2026"
HELD_RELS = ("holds", "owns")


def _today(moment):
    return knowledge._at(moment)[:10]


def _snippet(body):
    """The first SNIPPET_CHARS characters of `body` on one line, cut at a word with an ellipsis; "" for no text. One
    line, so a note cannot put a heading or a list into brief.md."""
    text = " ".join((body or "").split())
    if len(text) <= SNIPPET_CHARS:
        return text
    cut = textwrap.shorten(text, SNIPPET_CHARS, placeholder=ELLIPSIS)
    return cut if cut != ELLIPSIS else text[:SNIPPET_CHARS - 1] + ELLIPSIS     # the first word alone is too long


def _rows(db, project, kind, states):
    marks = ", ".join("?" for _ in states)
    return db.query(knowledge._SELECT + " WHERE n.project_id = ? AND n.kind = ? AND n.state IN (%s)"
                    " ORDER BY n.updated_at DESC, n.number DESC LIMIT %d" % (marks, LIST_LIMIT),
                    (project["id"], kind) + tuple(states))


def _holders(db, project, row):
    """The people who hold an entry: its owner, and accounts linked to it by `holds` or `owns` (either way round)."""
    ref = "node:%d" % row["number"]
    people = {row["owner_id"]} if row["owner_id"] else set()
    for e in db.query("SELECT from_ref, to_ref FROM knowledge_edge WHERE project_id = ? AND rel IN (?, ?)"
                      " AND (from_ref = ? OR to_ref = ?)", (project["id"],) + HELD_RELS + (ref, ref)):
        other = e["to_ref"] if e["from_ref"] == ref else e["from_ref"]
        if other.startswith("account:"):
            people.add(other[len("account:"):])
    return people


def _state(db, project):
    counts = {}
    for r in db.query("SELECT status, COUNT(*) AS n FROM project_task WHERE project_id = ? GROUP BY status",
                      (project["id"],)):
        if r["status"] not in tasks.FINISHED:
            counts[r["status"]] = r["n"]
    waiting = db.query_one("SELECT COUNT(*) AS n FROM blocker WHERE project_id = ? AND status IN ('OPEN', 'ESCALATED')",
                           (project["id"],))["n"]
    deploy = supervisor.last_deploy(db, project["id"])
    return {"tasks": counts, "open_tasks": sum(counts.values()), "waiting_blockers": waiting,
            "last_deploy": deploy or NOT_RECORDED}


def open_handover(db, project):
    try:
        return knowledge_handover.open_items(db, project)
    except Exception as exc:              # noqa: BLE001 - before init-db adds the table the brief still reads
        from .db import schema_missing
        if not schema_missing(exc):
            raise
        db.rollback()
        return []


def brief(db, project, moment):
    today = _today(moment)
    since = knowledge._at(moment - datetime.timedelta(days=DECISION_DAYS))
    members = {m["account_id"]: m for m in projects.members(db, project["id"])}
    gaps = []

    def gap(text, ref=None):
        gaps.append({"text": text, "ref": ref})

    def owner_gaps(row):
        if row["owner_id"] and row["owner_id"] not in members:
            gap("%s is owned by %s, who is no longer a member" % (row["title"], row["owner_email"]),
                "K-%d" % row["number"])
        elif row["owner_id"] and members[row["owner_id"]]["disabled"]:
            gap("%s is owned by %s, whose account is disabled" % (row["title"], row["owner_email"]),
                "K-%d" % row["number"])

    commitments = []
    for row in _rows(db, project, "commitment", ("open",)):
        v = knowledge.view(row)
        due = v["fields"].get("due_on")
        v["overdue"] = bool(due and due < today)
        commitments.append(v)
        if not row["owner_id"]:
            gap("commitment %s has no owner" % row["title"], v["ref"])
        owner_gaps(row)
    commitments.sort(key=lambda c: (not c["overdue"], c["fields"].get("due_on") or "9999-99-99", c["number"]))

    decisions = []
    for row in _rows(db, project, "decision", ("active",)):
        if row["created_at"] < since:
            continue
        v = knowledge.view(row)
        decisions.append(v)
        if not (v["fields"].get("reason") or "").strip():
            gap("decision %s has no reason recorded" % row["title"], v["ref"])

    held = {}
    for kind in ("system", "access"):
        held[kind] = []
        for row in _rows(db, project, kind, ("active",)):
            v = knowledge.view(row)
            people = _holders(db, project, row)
            active = [p for p in people if p in members and not members[p]["disabled"]]
            v["holders"] = sorted(members[p]["email"] for p in active)
            held[kind].append(v)
            what = "access" if kind == "access" else "system"
            if not active:
                gap("nobody here holds %s %s" % (what, row["title"]), v["ref"])
            elif len(active) == 1:
                gap("only %s holds %s %s" % (v["holders"][0], what, row["title"]), v["ref"])
            owner_gaps(row)

    incidents = []
    for row in _rows(db, project, "incident", ("open", "resolved")):
        if row["state"] == "resolved" and row["updated_at"] < since:
            continue
        incidents.append(knowledge.view(row))
    incidents.sort(key=lambda i: (i["state"] != "open",))

    notes = []
    for row in _rows(db, project, "note", ("active",)):
        v = knowledge.view(row)
        v["snippet"] = _snippet(v.pop("body"))
        notes.append(v)

    handover = [{"id": h["id"], "person": h["email"], "cause": h["cause"], "ref": h["item_ref"], "label": h["label"],
                 "since": h["created_at"]} for h in open_handover(db, project)]
    if handover:
        for person in sorted({h["person"] for h in handover}):
            n = sum(1 for h in handover if h["person"] == person)
            gap("%d item%s %s held still wait%s for a new holder" % (n, "s" if n != 1 else "", person,
                                                                    "" if n != 1 else "s"))
    return {"project": {"slug": project["slug"], "name": project["name"],
                        "repo_url": project.get("repo_url") or NOT_RECORDED,
                        "autonomy": projects.autonomy(project), "members": len(members)},
            "state": _state(db, project), "commitments": commitments, "decisions": decisions,
            "systems": held["system"], "access": held["access"], "incidents": incidents, "notes": notes,
            "gaps": gaps, "handover": handover, "generated_at": knowledge._at(moment)}


def _line(v, extra=""):
    return "- %s %s%s" % (v["ref"], v["title"], extra)


def markdown(b):
    p, s = b["project"], b["state"]
    out = ["# %s: project brief" % p["name"], "",
           "Generated %s from what central recorded; %s means nobody recorded it." % (b["generated_at"], NOT_RECORDED),
           "", "## Project", "- slug: %s" % p["slug"], "- repository: %s" % p["repo_url"],
           "- autonomy: %s" % p["autonomy"], "- members: %d" % p["members"], "", "## Current state"]
    deploy = s["last_deploy"]
    out.append("- open tasks: %d (%s)" % (s["open_tasks"], ", ".join("%s %d" % kv for kv in sorted(s["tasks"].items()))
                                          or "none"))
    out.append("- blockers waiting for a person: %d" % s["waiting_blockers"])
    out.append("- last deploy: %s" % (deploy if isinstance(deploy, str) else
                                      "%s %s at %s" % ((deploy["sha"] or "")[:12], deploy["phase"], deploy["at"])))

    def section(title, items, render, empty="None recorded."):
        out.extend(["", "## " + title])
        out.extend([render(i) for i in items] or [empty])

    def commitment(c):
        parts = ["OVERDUE"] if c["overdue"] else []
        parts.append("due %s" % c["fields"]["due_on"] if c["fields"].get("due_on") else "no due date")
        if c["fields"].get("client"):
            parts.append("client %s" % c["fields"]["client"])
        return _line(c, " (%s; %s)" % (", ".join(parts), "owner %s" % c["owner"] if c["owner"] else "no owner"))

    section("Open commitments", b["commitments"], commitment)
    section("Decisions (last %d days)" % DECISION_DAYS, b["decisions"],
            lambda d: _line(d, ": %s" % (d["fields"].get("reason") or NOT_RECORDED)))
    section("Systems", b["systems"], lambda v: _line(v, " (held by %s)" % (", ".join(v["holders"]) or "nobody")))
    section("Access (where it is kept, never the secret)", b["access"], lambda v: _line(
        v, " (%s; kept in %s; held by %s)" % (v["fields"].get("system") or NOT_RECORDED,
                                             v["fields"].get("location") or NOT_RECORDED,
                                             ", ".join(v["holders"]) or "nobody")))
    section("Incidents", b["incidents"], lambda i: _line(i, " (%s)" % i["state"]))
    section("Notes", b["notes"], lambda n: _line(n, ": %s" % n["snippet"] if n["snippet"] else ""))
    section("Gaps", b["gaps"], lambda g: "- %s%s" % (g["text"], " (%s)" % g["ref"] if g["ref"] else ""),
            empty="None found.")
    if b["handover"]:
        section("Handover", b["handover"], lambda h: "- %s (%s, %s)" % (h["label"], h["person"], h["cause"]))
    return "\n".join(out) + "\n"
