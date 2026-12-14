"""Project memory (decision record 0013): what a project knows that would otherwise leave with a person.

A **node** is one thing worth remembering, numbered per project (K-1, K-2, ...):

- `decision`: what was chosen and why (context, choice, reason, alternatives);
- `system`: something the project runs on or talks to (type, url, environment), with its owner;
- `commitment`: what was promised to a client (client, due_on), open until met, broken or dropped;
- `incident`: something that went wrong (happened_at, impact, cause, fix), open until resolved;
- `access`: who holds access to what and **where the secret is kept** (system, location, scope, rotate_on). Never the
  secret: text that looks like one is refused for this kind (and redacted for every other kind);
- `note`: anything else;
- `requirement` and `baseline` (decision record 0015, requirements.py): what a project must do, with its ID (FR-001,
  NFR-001, BR-001), and the approved set of requirements the work traces to. A requirement is recorded here (its ref
  unique per project) or in bulk; a baseline only through requirements.py, never recorded, edited or superseded here.

The node's `owner` is the person responsible (for `access`, the holder). **Edges** relate two refs of one project:
`node:<n>`, `task:<n>`, `account:<id>` or `blocker:<blocker_id>`, so tasks, people and blockers stay in their own
tables. Nothing is deleted: an edit keeps the earlier text in `knowledge_revision`, and a node that no longer holds is
superseded by another.

Who may do what (the project role, `projects.allows`): any member reads; developers and above record and link; the
node's creator or owner, and managers and above, edit and supersede it (a derived node: managers and above). Every
change is audited (`knowledge.record`, `knowledge.edit`, `knowledge.supersede`, `knowledge.link`).
"""
import datetime
import json
import logging
import re
import secrets

from . import accounts, audit, ingest, projects
from .db import schema_missing

KINDS = {
    "decision": {"attrs": ("context", "choice", "reason", "alternatives", "status"), "states": ("active",)},
    "system": {"attrs": ("type", "url", "environment"), "states": ("active", "retired")},
    "commitment": {"attrs": ("client", "due_on"), "states": ("open", "met", "broken", "dropped")},
    "incident": {"attrs": ("happened_at", "impact", "cause", "fix"), "states": ("open", "resolved")},
    "access": {"attrs": ("system", "location", "scope", "rotate_on"), "states": ("active", "revoked")},
    "note": {"attrs": (), "states": ("active",)},
    "requirement": {"attrs": ("ref", "type", "source", "acceptance", "finding"),
                    "states": ("draft", "confirmed", "open", "dropped")},
    "baseline": {"attrs": ("version", "refs", "changed", "summary", "approved_by", "approved_at"),
                 "states": ("draft", "approved", "replaced")},
}
RECORDABLE = tuple(k for k in KINDS if k != "baseline")     # a baseline is made only by requirements.py
SUPERSEDED = "superseded"
RELS = ("about", "decided_in", "owns", "holds", "depends_on", "caused", "fixed_by", "supersedes", "relates_to",
        "implements", "includes")
REQ_REF = re.compile(r"^(FR|NFR|BR)-\d{3,4}$")
REQ_TYPES = ("functional", "non_functional", "business_rule")
FINDINGS = ("covered", "partial", "missing", "contradiction", "assumption")
SOURCES = ("recorded", "derived")
DATE_ATTRS = ("due_on", "rotate_on")
RECORD_ROLE, CHANGE_ROLE = "developer", "manager"
MAX_TITLE, MAX_BODY, MAX_ATTR, MAX_REASON = 200, 20000, 1000, 500
SEARCH_LIMIT = 50
SECRET_HELP = ("that looks like a secret: central never keeps secrets. Record only where it is kept (for example "
               "'1Password, vault Ops, entry Prod DB') and who holds it")

REF = re.compile(r"^(node|task|account|blocker):(.+)$")
SHORT_REF = re.compile(r"^([KkTt])-?(\d+)$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class KnowledgeError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _at(moment):
    if isinstance(moment, str):             # an ISO time the caller already made
        return moment
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- checks ----------

def _text(value, limit, what, required=False):
    value = (value or "").strip()
    if required and not value:
        raise KnowledgeError("%s is required" % what)
    if len(value) > limit:
        raise KnowledgeError("%s is longer than %d characters" % (what, limit))
    return value


def _guard(kind, text, what):
    """Refuse a secret in an access item; redact one anywhere else."""
    if not text or not ingest.SECRET_VALUE.search(text):
        return text
    if kind == "access":
        raise KnowledgeError("%s: %s" % (what, SECRET_HELP))
    return ingest.redact_text(text)


def _attrs(kind, given, current=None):
    """Merge `given` into `current` -> the kind's attrs (an empty value removes one)."""
    allowed = KINDS[kind]["attrs"]
    out = dict(current or {})
    for key, value in (given or {}).items():
        if key not in allowed:
            raise KnowledgeError("a %s has no field %r (its fields: %s)" % (kind, key, ", ".join(allowed) or "none"))
        if value is None or (isinstance(value, str) and not value.strip()):
            out.pop(key, None)
            continue
        if not isinstance(value, str):
            raise KnowledgeError("%s must be text" % key)
        value = _guard(kind, _text(value, MAX_ATTR, key), key)
        if key in DATE_ATTRS and not _is_date(value):
            raise KnowledgeError("%s must be a date, yyyy-mm-dd" % key)
        out[key] = value
    if kind == "requirement":
        _check_requirement(out)
    return out


def _check_requirement(fields):
    """A requirement's ref, type and finding are from their lists (the ref is required)."""
    if not REQ_REF.match(fields.get("ref", "")):
        raise KnowledgeError("a requirement's ref is FR-, NFR- or BR- and three or four digits (for example FR-001)")
    if "type" in fields and fields["type"] not in REQ_TYPES:
        raise KnowledgeError("a requirement's type is one of: %s" % ", ".join(REQ_TYPES))
    if "finding" in fields and fields["finding"] not in FINDINGS:
        raise KnowledgeError("a requirement's finding is one of: %s" % ", ".join(FINDINGS))


def requirement_key(ref):
    """The source_ref that keeps a requirement's ref unique in its project."""
    return "req:%s" % ref


def _is_date(value):
    if not DATE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _state(kind, state):
    states = KINDS[kind]["states"]
    if state is None:
        return states[0]
    if state not in states:
        raise KnowledgeError("a %s is one of: %s" % (kind, ", ".join(states)))
    return state


def _kind(kind):
    if kind not in KINDS:
        raise KnowledgeError("kind is one of: %s" % ", ".join(KINDS))
    return kind


def _owner(db, project, owner):
    """An account dict (or None) -> its id, when it may see the project."""
    if owner is None:
        return None
    if projects.effective_role(db, project, owner) is None:
        raise KnowledgeError("%s is not a member of %s" % (owner["email"], project["slug"]))
    return owner["id"]


def can_record(role):
    return projects.allows(role, RECORD_ROLE)


def can_change(role, account, node):
    if projects.allows(role, CHANGE_ROLE):
        return True
    if node["source"] != "recorded" or not projects.allows(role, RECORD_ROLE):
        return False
    return account["id"] in (node["created_by"], node["owner_id"])


def _need(allowed, what):
    if not allowed:
        raise KnowledgeError("you cannot %s in this project" % what, 403)


# ---------- reading ----------

_SELECT = ("SELECT n.*, o.email AS owner_email, c.email AS created_by_email FROM knowledge_node n"
           " LEFT JOIN account o ON o.id = n.owner_id LEFT JOIN account c ON c.id = n.created_by")


def node(db, project, number):
    return db.query_one(_SELECT + " WHERE n.project_id = ? AND n.number = ?", (project["id"], number))


def _need_node(db, project, number):
    row = node(db, project, number)
    if row is None:
        raise KnowledgeError("no K-%s in %s" % (number, project["slug"]), 404)
    return row


def view(row):
    """A node as pages and tools show it."""
    return {"number": row["number"], "ref": "K-%d" % row["number"], "kind": row["kind"], "title": row["title"],
            "body": row["body"] or "", "fields": json.loads(row["attrs"] or "{}"), "state": row["state"],
            "source": row["source"], "owner": row["owner_email"], "created_by": row["created_by_email"],
            "superseded_by": row["superseded_by"], "created_at": row["created_at"], "updated_at": row["updated_at"]}


def search(db, project, query=None, kind=None, state=None, include_superseded=False, owner=None, limit=SEARCH_LIMIT,
           finding=None):
    """Nodes whose title, text or fields hold every word of `query`, newest change first. `finding` keeps only the
    requirements with that finding (decision record 0015)."""
    sql, params = _SELECT + " WHERE n.project_id = ?", [project["id"]]
    if kind is not None:
        sql += " AND n.kind = ?"
        params.append(_kind(kind))
    if state is not None:
        sql += " AND n.state = ?"
        params.append(state)
    elif not include_superseded:
        sql += " AND n.state <> ?"
        params.append(SUPERSEDED)
    if owner is not None:
        sql += " AND n.owner_id = ?"
        params.append(owner["id"])
    if finding is not None:
        if finding not in FINDINGS:
            raise KnowledgeError("finding is one of: %s" % ", ".join(FINDINGS))
        sql += " AND n.kind = 'requirement' AND n.attrs LIKE ?"
        params.append('%%"finding": "%s"%%' % finding)
    for word in (query or "").lower().split()[:8]:
        like = "%" + word.replace("\\", "").replace("%", "").replace("_", "") + "%"
        sql += (" AND (LOWER(n.title) LIKE ? OR LOWER(COALESCE(n.body, '')) LIKE ?"
                " OR LOWER(COALESCE(n.attrs, '')) LIKE ?)")
        params += [like, like, like]
    sql += " ORDER BY n.updated_at DESC, n.number DESC LIMIT %d" % max(1, min(int(limit), 200))
    return db.query(sql, tuple(params))


def ref_label(db, project, ref):
    """A stored ref -> words a person reads (None when what it names is gone)."""
    kind, key = REF.match(ref).groups()
    if kind == "node":
        row = node(db, project, int(key))
        return "K-%d %s" % (row["number"], row["title"]) if row else None
    if kind == "task":
        row = db.query_one("SELECT number, title FROM project_task WHERE project_id = ? AND number = ?",
                           (project["id"], int(key)))
        return "T-%d %s" % (row["number"], row["title"]) if row else None
    if kind == "account":
        row = accounts.get(db, key)
        return row["email"] if row else None
    row = db.query_one("SELECT question FROM blocker WHERE project_id = ? AND blocker_id = ?", (project["id"], key))
    return ("blocker %s: %s" % (key, (row["question"] or "")[:80])) if row else None


def edges(db, project, ref):
    """{"out": [...], "in": [...]}: the relations from and to one ref, each with the other end's label."""
    out = db.query("SELECT * FROM knowledge_edge WHERE project_id = ? AND from_ref = ? ORDER BY created_at, rel, to_ref",
                   (project["id"], ref))
    inn = db.query("SELECT * FROM knowledge_edge WHERE project_id = ? AND to_ref = ? ORDER BY created_at, rel, from_ref",
                   (project["id"], ref))
    return {"out": [{"rel": e["rel"], "ref": e["to_ref"], "label": ref_label(db, project, e["to_ref"])} for e in out],
            "in": [{"rel": e["rel"], "ref": e["from_ref"], "label": ref_label(db, project, e["from_ref"])} for e in inn]}


def revisions(db, node_id):
    return db.query("SELECT r.*, a.email AS changed_by_email FROM knowledge_revision r"
                    " LEFT JOIN account a ON a.id = r.changed_by WHERE r.node_id = ? ORDER BY r.changed_at, r.id",
                    (node_id,))


def get(db, project, number):
    """One node with its relations and its earlier versions -> dict, or KnowledgeError (404)."""
    row = _need_node(db, project, number)
    out = view(row)
    out["links"] = edges(db, project, "node:%d" % row["number"])
    out["history"] = [{"title": r["title"], "body": r["body"] or "", "fields": json.loads(r["attrs"] or "{}"),
                       "state": r["state"], "changed_by": r["changed_by_email"], "reason": r["reason"],
                       "changed_at": r["changed_at"]} for r in revisions(db, row["id"])]
    return out


# ---------- refs ----------

def resolve_ref(db, project, value):
    """'K-3', 'T-12', 'node:3', 'task:12', 'blocker:<id>', 'account:<id>' or a member's email -> the stored ref, when
    what it names exists in this project; else KnowledgeError."""
    value = (value or "").strip()
    short = SHORT_REF.match(value)
    if short:
        value = ("node:" if short.group(1) in "Kk" else "task:") + short.group(2)
    elif "@" in value and ":" not in value:
        who = accounts.find_by_email(db, value)
        if who is None or projects.effective_role(db, project, who) is None:
            raise KnowledgeError("%s is not a member of %s" % (value, project["slug"]))
        return "account:" + who["id"]
    m = REF.match(value)
    if not m or (m.group(1) in ("node", "task") and not m.group(2).isdigit()):
        raise KnowledgeError("%r is not a ref: use K-<n>, T-<n>, blocker:<id> or a member's email" % value)
    ref = "%s:%s" % (m.group(1), int(m.group(2)) if m.group(1) in ("node", "task") else m.group(2))
    if m.group(1) == "account":
        who = accounts.get(db, m.group(2))
        if who is None or projects.effective_role(db, project, who) is None:
            raise KnowledgeError("no member %s in %s" % (m.group(2), project["slug"]))
    elif ref_label(db, project, ref) is None:
        raise KnowledgeError("%s does not exist in %s" % (value, project["slug"]))
    return ref


def _add_edge(db, project, from_ref, rel, to_ref, by_id, at):
    """Insert one relation unless it is there -> True when added."""
    if rel not in RELS:
        raise KnowledgeError("rel is one of: %s" % ", ".join(RELS))
    if from_ref == to_ref:
        raise KnowledgeError("a thing cannot relate to itself")
    if db.query_one("SELECT 1 AS x FROM knowledge_edge WHERE project_id = ? AND from_ref = ? AND rel = ? AND to_ref = ?",
                    (project["id"], from_ref, rel, to_ref)):
        return False
    db.execute("INSERT INTO knowledge_edge (project_id, from_ref, rel, to_ref, created_by, created_at)"
               " VALUES (?, ?, ?, ?, ?, ?)", (project["id"], from_ref, rel, to_ref, by_id, at))
    return True


# ---------- changes ----------

def _by_source(db, project, source_ref):
    return db.query_one(_SELECT + " WHERE n.project_id = ? AND n.source_ref = ?", (project["id"], source_ref))


def _insert(db, project, by_id, kind, title, body, fields, state, owner_id, source, source_ref, links, at):
    """Insert one node and its relations, without committing -> its number. A numbering clash (two writers at once)
    retries inside its own savepoint, so the caller's uncommitted work is never rolled back; a source_ref that was
    stored meanwhile returns that node's number."""
    for _ in range(3):
        number = (db.query_one("SELECT MAX(number) AS n FROM knowledge_node WHERE project_id = ?",
                               (project["id"],))["n"] or 0) + 1
        db.savepoint("knowledge_number")
        try:
            db.execute("INSERT INTO knowledge_node (id, project_id, number, kind, title, body, attrs, state, source,"
                       " source_ref, owner_id, created_by, created_at, updated_at)"
                       " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (secrets.token_hex(16), project["id"], number, kind, title, body or None,
                        json.dumps(fields, sort_keys=True) if fields else None, state, source, source_ref, owner_id,
                        by_id, at, at))
        except Exception as exc:            # noqa: BLE001 - a numbering clash (or a derivation that raced) retries
            db.execute("ROLLBACK TO SAVEPOINT knowledge_number")
            db.execute("RELEASE SAVEPOINT knowledge_number")
            if schema_missing(exc):
                raise
            if source_ref:
                done = _by_source(db, project, source_ref)
                if done is not None:
                    return done["number"]
            continue
        db.execute("RELEASE SAVEPOINT knowledge_number")
        for rel, ref in links:
            _add_edge(db, project, "node:%d" % number, rel, ref, by_id, at)
        return number
    raise KnowledgeError("could not number the entry; try again", 409)


def record(db, project, by, kind, title, moment, body="", attrs=None, owner=None, state=None, links=(),
           role=None, source="recorded", source_ref=None, via=None):
    """Add a node and commit -> its row. `links` is a list of (rel, ref): relations from the new node, refs already
    resolved or in any form `resolve_ref` takes. A recorded node needs `role` developer or above; a derived one
    (`source` derived, by central) needs a `source_ref`. A node whose source_ref was stored before is returned as it is."""
    if source not in SOURCES:
        raise KnowledgeError("source is recorded or derived")
    if source == "recorded":
        _need(can_record(role), "record knowledge")
    elif not source_ref:
        raise KnowledgeError("a derived node needs its source_ref")
    kind = _kind(kind)
    if kind == "baseline":
        raise KnowledgeError("a baseline is proposed with propose_baseline, not recorded")
    if kind == "requirement":
        source_ref = requirement_key(_attrs(kind, attrs)["ref"])
        done = _by_source(db, project, source_ref)
        if done is not None:
            raise KnowledgeError("%s is already K-%d; change it with edit_knowledge or record_requirements"
                                 % (source_ref[4:], done["number"]), 409)
    elif source_ref:
        done = _by_source(db, project, source_ref)
        if done is not None:
            return done
    title = _guard(kind, _text(title, MAX_TITLE, "the title", required=True), "the title")
    body = _guard(kind, _text(body, MAX_BODY, "the text"), "the text")
    fields = _attrs(kind, attrs)
    state = _state(kind, state)
    owner_id = _owner(db, project, owner)
    resolved = [(rel, resolve_ref(db, project, ref)) for rel, ref in links]
    for rel, _ in resolved:
        if rel not in RELS:
            raise KnowledgeError("rel is one of: %s" % ", ".join(RELS))
    by_id = by["id"] if by else None
    at = _at(moment)
    try:
        number = _insert(db, project, by_id, kind, title, body, fields, state, owner_id, source, source_ref, resolved, at)
        audit.record(db, "knowledge.record", at, account_id=by_id, project_id=project["id"],
                     detail=_detail({"number": number, "kind": kind, "source": source}, via))
    except Exception:
        db.rollback()
        raise
    db.commit()
    return node(db, project, number)


def _clip(value, limit):
    value = (value or "").strip() if isinstance(value, str) else ""
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "\u2026"


def derive(db, project, kind, title, moment, source_ref, body="", attrs=None, owner_id=None, links=(), state=None):
    """Central's own entry (source derived, no person) from a row it already keeps, inside the caller's transaction:
    never commits, and never fails the caller. Long text is cut, a secret is redacted, a link that does not resolve is
    dropped; anything else that goes wrong (the tables missing before init-db included) rolls back only this entry,
    is logged and returns None. The same source_ref returns the entry made before. -> the node row (with
    `created` True when it was made now), or None."""
    db.execute("SAVEPOINT knowledge_derive")
    try:
        out = _derive(db, project, kind, title, moment, source_ref, body, attrs, owner_id, links, state)
    except Exception as exc:                # noqa: BLE001 - remembering never breaks the action it remembers
        db.execute("ROLLBACK TO SAVEPOINT knowledge_derive")
        db.execute("RELEASE SAVEPOINT knowledge_derive")
        logging.getLogger(__name__).warning("knowledge entry %s skipped%s: %s", source_ref,
                                            " (run python -m central init-db)" if schema_missing(exc) else "", exc)
        return None
    db.execute("RELEASE SAVEPOINT knowledge_derive")
    return out


def _derive(db, project, kind, title, moment, source_ref, body, attrs, owner_id, links, state):
    if not source_ref or len(source_ref) > 200:
        raise KnowledgeError("a derived entry needs a source_ref of at most 200 characters")
    done = _by_source(db, project, source_ref)
    if done is not None:
        return dict(done, created=False)
    kind = _kind(kind)
    if kind in ("access", "requirement", "baseline"):
        raise KnowledgeError("central never derives an access item, a requirement or a baseline")
    title = _guard(kind, _clip(title, MAX_TITLE) or "Untitled", "the title")
    body = _guard(kind, _clip(body, MAX_BODY), "the text")
    fields = _attrs(kind, {k: _clip(v, MAX_ATTR) for k, v in (attrs or {}).items() if isinstance(v, str) and v.strip()})
    resolved = []
    for rel, ref in links:
        try:
            resolved.append((rel, resolve_ref(db, project, ref)))
        except KnowledgeError:
            continue                        # what it names is gone (or never was): keep the entry without the link
    at = _at(moment)
    number = _insert(db, project, None, kind, title, body, fields, _state(kind, state), owner_id, "derived", source_ref,
                     [(rel, ref) for rel, ref in resolved if rel in RELS], at)
    audit.record(db, "knowledge.record", at, project_id=project["id"],
                 detail={"number": number, "kind": kind, "source": "derived", "ref": source_ref})
    return dict(node(db, project, number), created=True)


def _detail(detail, via):
    return dict(detail, via=via) if via else detail


def _keep_revision(db, row, by, reason, at):
    db.execute("INSERT INTO knowledge_revision (id, node_id, title, body, attrs, state, owner_id, changed_by, reason,"
               " changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (secrets.token_hex(16), row["id"], row["title"], row["body"], row["attrs"], row["state"],
                row["owner_id"], by["id"], reason, at))


_UNSET = object()


def edit(db, project, by, role, number, moment, reason, title=None, body=None, attrs=None, state=None, owner=_UNSET,
         via=None):
    """Change a node and commit -> its row; the earlier version is kept with `reason`. `owner` None clears it."""
    row = _need_node(db, project, number)
    _need(can_change(role, by, row), "change K-%d" % number)
    if row["state"] == SUPERSEDED:
        raise KnowledgeError("K-%d was superseded by K-%s; change that one" % (number, row["superseded_by"]))
    if row["kind"] == "baseline":
        raise KnowledgeError("a baseline changes only through propose_baseline and decide_baseline")
    reason = _text(reason, MAX_REASON, "the reason (why it changes)", required=True)
    kind = row["kind"]
    changes = {}
    if title is not None:
        changes["title"] = _guard(kind, _text(title, MAX_TITLE, "the title", required=True), "the title")
    if body is not None:
        changes["body"] = _guard(kind, _text(body, MAX_BODY, "the text"), "the text") or None
    if attrs is not None:
        before = json.loads(row["attrs"] or "{}")
        fields = _attrs(kind, attrs, before)
        if kind == "requirement" and fields.get("ref") != before.get("ref"):
            raise KnowledgeError("a requirement keeps its ref (%s); record a new one instead" % before.get("ref"))
        changes["attrs"] = json.dumps(fields, sort_keys=True) if fields else None
    if state is not None:
        changes["state"] = _state(kind, state)
    if owner is not _UNSET:
        changes["owner_id"] = _owner(db, project, owner)
    changes = {k: v for k, v in changes.items() if v != row[k]}
    if not changes:
        raise KnowledgeError("nothing to change")
    at = _at(moment)
    _keep_revision(db, row, by, reason, at)
    db.execute("UPDATE knowledge_node SET %s, updated_at = ? WHERE id = ?" % ", ".join("%s = ?" % k for k in changes),
               tuple(changes.values()) + (at, row["id"]))
    audit.record(db, "knowledge.edit", at, account_id=by["id"], project_id=project["id"],
                 detail=_detail({"number": number, "changed": sorted(changes), "reason": reason}, via))
    if kind == "requirement":
        from . import requirements          # it imports this module
        try:
            requirements.changed(db, project, by, row, at, via)
        except Exception:
            db.rollback()
            raise
    db.commit()
    return node(db, project, number)


MAX_SYNC = 200
ADR_STATUS = 60


def sync_records(db, project, by, role, records, moment):
    """A repository's decision records ([{path, title, status, body}], at most MAX_SYNC) -> {"added", "changed",
    "unchanged", "entries": [K-n, ...]}. Each is one decision with source_ref `adr:<path>`; a record whose title, text
    or status changed keeps its earlier version (reason: synced from <path>) and is audited `knowledge.edit` via sync.
    Developers and above; commits once."""
    _need(can_record(role), "sync decision records")
    if not isinstance(records, list) or len(records) > MAX_SYNC:
        raise KnowledgeError("records is a list of at most %d {path, title, status, body}" % MAX_SYNC)
    checked = []
    for r in records:
        if not isinstance(r, dict) or set(r) - {"path", "title", "status", "body"} or not all(
                isinstance(r.get(k, ""), str) for k in ("path", "title", "status", "body")):
            raise KnowledgeError("each record is {path, title, status, body}: text")
        path = _text(r.get("path"), 180, "a record's path", required=True)
        title = _guard("decision", _text(r.get("title"), MAX_TITLE, "the title of %s" % path, required=True), "the title")
        body = _guard("decision", _text(r.get("body"), MAX_BODY, "the text of %s" % path), "the text") or None
        status = _text(r.get("status"), ADR_STATUS, "the status of %s" % path)
        checked.append((path, title, body, status))
    counts, refs, at = {"added": 0, "changed": 0, "unchanged": 0}, [], _at(moment)
    try:
        for path, title, body, status in checked:
            source_ref = "adr:%s" % path
            row = _by_source(db, project, source_ref)
            if row is None:
                fields = {"status": status} if status else {}
                number = _insert(db, project, by["id"], "decision", title, body, fields, "active", None, "recorded",
                                 source_ref, [], at)
                audit.record(db, "knowledge.record", at, account_id=by["id"], project_id=project["id"],
                             detail={"number": number, "kind": "decision", "source": "recorded", "via": "sync",
                                     "ref": source_ref})
                counts["added"] += 1
            else:
                number = row["number"]
                fields = json.loads(row["attrs"] or "{}")
                if status:
                    fields["status"] = status
                else:
                    fields.pop("status", None)
                attrs = json.dumps(fields, sort_keys=True) if fields else None
                changes = {k: v for k, v in (("title", title), ("body", body), ("attrs", attrs)) if v != row[k]}
                if not changes or row["state"] == SUPERSEDED:
                    counts["unchanged"] += 1
                else:
                    _keep_revision(db, row, by, "synced from %s" % path, at)
                    db.execute("UPDATE knowledge_node SET %s, updated_at = ? WHERE id = ?"
                               % ", ".join("%s = ?" % k for k in changes), tuple(changes.values()) + (at, row["id"]))
                    audit.record(db, "knowledge.edit", at, account_id=by["id"], project_id=project["id"],
                                 detail={"number": number, "changed": sorted(changes), "reason": "synced from %s" % path,
                                         "via": "sync"})
                    counts["changed"] += 1
            refs.append("K-%d" % number)
    except Exception:
        db.rollback()
        raise
    db.commit()
    return dict(counts, entries=refs)


def supersede(db, project, by, role, number, by_number, moment, reason, via=None):
    """Mark K-number as replaced by K-by_number and commit -> the old node's row."""
    old = _need_node(db, project, number)
    new = _need_node(db, project, by_number)
    _need(can_change(role, by, old), "supersede K-%d" % number)
    if "baseline" in (old["kind"], new["kind"]):
        raise KnowledgeError("a baseline is replaced by approving the next one, not superseded")
    if number == by_number:
        raise KnowledgeError("a node cannot supersede itself")
    if old["state"] == SUPERSEDED:
        raise KnowledgeError("K-%d was already superseded by K-%s" % (number, old["superseded_by"]))
    if new["state"] == SUPERSEDED:
        raise KnowledgeError("K-%d is itself superseded; supersede with the one that replaced it" % by_number)
    reason = _text(reason, MAX_REASON, "the reason (why it no longer holds)", required=True)
    at = _at(moment)
    _keep_revision(db, old, by, reason, at)
    db.execute("UPDATE knowledge_node SET state = ?, superseded_by = ?, updated_at = ? WHERE id = ?",
               (SUPERSEDED, by_number, at, old["id"]))
    _add_edge(db, project, "node:%d" % by_number, "supersedes", "node:%d" % number, by["id"], at)
    audit.record(db, "knowledge.supersede", at, account_id=by["id"], project_id=project["id"],
                 detail=_detail({"number": number, "by": by_number, "reason": reason}, via))
    if old["kind"] == "requirement":        # a baselined requirement that no longer holds is a change request too
        from . import requirements
        try:
            requirements.changed(db, project, by, old, at, via)
        except Exception:
            db.rollback()
            raise
    db.commit()
    return node(db, project, number)


def link(db, project, by, role, from_value, rel, to_value, moment, via=None):
    """Relate two things of the project and commit -> {"from", "rel", "to", "added"}."""
    _need(can_record(role), "link knowledge")
    from_ref, to_ref = resolve_ref(db, project, from_value), resolve_ref(db, project, to_value)
    if not (from_ref.startswith("node:") or to_ref.startswith("node:")):
        raise KnowledgeError("one end must be a knowledge entry (K-<n>)")
    at = _at(moment)
    added = _add_edge(db, project, from_ref, rel, to_ref, by["id"], at)
    if added:
        audit.record(db, "knowledge.link", at, account_id=by["id"], project_id=project["id"],
                     detail=_detail({"from": from_ref, "rel": rel, "to": to_ref}, via))
    db.commit()
    return {"from": from_ref, "rel": rel, "to": to_ref, "added": added}
