"""Autofill for the Now page (decision record 0014): from a note alone, guess the to-do's project, priority and labels,
so a person types only a time slot and a note.

Rules (`guess_from`, pure: rows in, a dict out; nothing here reads a clock or the network):
- **Project:** every project the person can see, and every plain project name on their own to-dos, is scored by the
  note's words, each weighted by how rare it is across projects (IDF): the project's name and slug (weight 3), the
  person's past to-dos in it (1, or 2 when the person put it there by correcting a guess) and its recent tasks (0.5).
  Confidence is the lead of the best over the second, times how much evidence there was. No matching word: the
  person's most used recent project, at low confidence.
- **Labels:** only labels the person already uses, scored the same way by the to-dos that carry them and the label's
  own words; a few everyday words (call, meeting, bug, email, review) give their label even before it was used. At most
  MAX_LABELS.
- **Priority:** words (`urgent`, `asap` ... -> 1; `deadline`, `client` ... -> 2; `someday`, `idea` ... -> 4), else the
  usual priority of the guessed project's to-dos (three or more), else 3.
Each field has a confidence from 0 to 1; below LOW the Now page shows the chip with a `?`.
`guess(db, account, note)` reads the rows and calls `guess_from`; `record` keeps what was guessed (table `todo_guess`)
and `mark_corrected` notes when the person changed a guessed field, which makes that project count double next time.
"""
import collections
import json
import math
import re
import secrets

from . import projects

LOW = 0.5
MAX_LABELS = 2
HISTORY = 500                     # the person's latest to-dos read for a guess
TASKS_PER_PROJECT = 50
FIELDS = ("project", "priority", "labels")
WORD = re.compile(r"[^\W_]+", re.UNICODE)
STOP = frozenset("""a an and are as at be but by do for from get go has have i in into is it its me my of on or our
so that the their them then this to up us was we what when will with you your about after before via re fw fwd
""".split())
PRIORITY_WORDS = {
    1: {"urgent", "asap", "blocker", "blocking", "critical", "emergency", "outage", "hotfix", "immediately", "sev1"},
    2: {"important", "deadline", "client", "customer", "eod", "soon", "priority", "escalation", "escalated"},
    4: {"someday", "maybe", "later", "idea", "explore", "optional", "whenever", "nice"},
}
LABEL_WORDS = {
    "meeting": {"call", "meet", "meeting", "sync", "standup", "huddle", "zoom", "interview", "demo"},
    "bug": {"bug", "fix", "error", "crash", "broken", "issue", "hotfix"},
    "email": {"email", "mail", "reply", "inbox"},
    "review": {"review", "pr", "feedback", "approve"},
}


def stem(w):
    """A light stemming (plural s and es, -ing, -ed) so "fixes" meets "fix" and "meetings" meets "meeting"."""
    if w.endswith(("xes", "ches", "shes", "sses")) and len(w) > 4:
        return w[:-2]
    for end, keep in (("ing", 4), ("ed", 4), ("s", 3)):
        if w.endswith(end) and len(w) - len(end) >= keep and not w.endswith("ss"):
            return w[:-len(end)]
    return w


def words(text):
    """Lower-case content words of `text`, stemmed; stop words and numbers left out."""
    return [stem(w) for w in WORD.findall((text or "").lower()) if w not in STOP and not w.isdigit() and len(w) >= 2]


def _score(note_words, docs):
    """{key: Counter(word -> weight)} -> [(score, key)] best first: each note word adds idf * log(1 + its weight)."""
    n = len(docs)
    df = collections.Counter(w for doc in docs.values() for w in doc)
    scores = []
    for key, doc in docs.items():
        s = sum(math.log((n + 1) / (df[w] + 0.5)) * math.log1p(doc[w]) for w in set(note_words) if doc.get(w))
        scores.append((round(s, 4), key))
    scores.sort(key=lambda x: (-x[0], str(x[1]).lower()))
    return scores


def _confidence(scores):
    """The best score's lead over the second, times how strong it is (a score of 2 or more counts in full)."""
    if not scores or scores[0][0] <= 0:
        return 0.0
    best, second = scores[0][0], (scores[1][0] if len(scores) > 1 else 0.0)
    return round(max(0.0, (best - second) / best) * min(1.0, best / 2), 2)


def _labels_of(row):
    value = row.get("labels")
    if isinstance(value, str):
        try:
            value = json.loads(value or "[]")
        except ValueError:
            value = []
    return [x for x in value or [] if isinstance(x, str)]


def guess_from(note, project_rows, history, task_rows=(), corrected=()):
    """The guess for `note` -> {"project", "priority", "labels", "confidence": {field: 0..1}, "source": "rules"}.

    `project_rows`: the projects the person can see ({"id", "slug", "name"}); `history`: their to-dos, newest first
    ({"id", "title", "project_name", "priority", "labels"}); `task_rows`: recent project tasks ({"project_id", "title"});
    `corrected`: ids of to-dos whose guess the person corrected."""
    note_words = words(note)
    corrected = set(corrected)
    docs, names = {}, {}
    for p in project_rows:
        key = p["name"].lower()
        names[key] = p["name"]
        doc = docs.setdefault(key, collections.Counter())
        for w in words(p["name"]) + words(p["slug"].replace("-", " ")):
            doc[w] += 3
    by_id = {p["id"]: p["name"].lower() for p in project_rows}
    for t in task_rows:
        key = by_id.get(t["project_id"])
        if key:
            for w in words(t["title"]):
                docs[key][w] += 0.5
    for h in history:
        if not h.get("project_name"):
            continue
        key = h["project_name"].lower()
        names.setdefault(key, h["project_name"])
        doc = docs.setdefault(key, collections.Counter())
        for w in words(h["title"]):
            doc[w] += 2 if h.get("id") in corrected else 1
    scores = _score(note_words, docs)
    project, project_conf = None, _confidence(scores)
    if scores and scores[0][0] > 0:
        project = names[scores[0][1]]
    else:
        recent = collections.Counter(h["project_name"].lower() for h in history[:30] if h.get("project_name"))
        if recent:
            project, project_conf = names[recent.most_common(1)[0][0]], 0.2

    vocab = collections.Counter(x for h in history for x in _labels_of(h))
    label_docs = {}
    for label in vocab:
        doc = label_docs.setdefault(label, collections.Counter())
        for w in words(label.replace("-", " ").replace("_", " ")):
            doc[w] += 3
        for w in words(" ".join(LABEL_WORDS.get(label, ()))):
            doc[w] += 2
    for h in history:
        for label in _labels_of(h):
            for w in words(h["title"]):
                label_docs[label][w] += 1
    label_scores = [(s, k) for s, k in _score(note_words, label_docs) if s > 0]
    labels = [k for s, k in label_scores if s >= label_scores[0][0] * 0.5][:MAX_LABELS] if label_scores else []
    label_conf = _confidence(label_scores) if labels else 0.0
    plain = set(note_words) | set(WORD.findall((note or "").lower()))
    for label, hints in LABEL_WORDS.items():
        if label not in vocab and label not in labels and plain & hints and len(labels) < MAX_LABELS:
            labels.append(label)
            label_conf = max(label_conf, 0.6)

    priority, priority_conf = None, 0.0
    for level in (1, 2, 4):
        if plain & PRIORITY_WORDS[level]:
            priority, priority_conf = level, 0.8
            break
    if priority is None and project:
        seen = collections.Counter(h["priority"] for h in history
                                   if (h.get("project_name") or "").lower() == project.lower() and h.get("priority"))
        if sum(seen.values()) >= 3:
            priority, priority_conf = seen.most_common(1)[0][0], 0.5
    if priority is None:
        priority, priority_conf = 3, 0.3
    return {"project": project, "priority": priority, "labels": labels, "source": "rules",
            "confidence": {"project": project_conf if project else 0.0, "priority": priority_conf,
                           "labels": label_conf if labels else 0.0}}


def rows_for(db, account):
    """What a guess reads for `account` -> (projects, history, tasks, corrected ids)."""
    visible = [dict(p) for p in projects.visible_to(db, account)]
    history = [dict(r) for r in db.query("SELECT id, title, project_name, priority, labels FROM todo WHERE account_id = ?"
                                         " ORDER BY updated_at DESC, number DESC LIMIT %d" % HISTORY, (account["id"],))]
    task_rows = []
    for p in visible:
        task_rows += [dict(r) for r in db.query("SELECT project_id, title FROM project_task WHERE project_id = ?"
                                                " ORDER BY number DESC LIMIT %d" % TASKS_PER_PROJECT, (p["id"],))]
    corrected = set()
    from . import db as _db
    try:
        corrected = {r["todo_id"] for r in db.query("SELECT todo_id FROM todo_guess WHERE account_id = ?"
                                                    " AND corrected_at IS NOT NULL", (account["id"],))}
    except Exception as exc:                            # noqa: BLE001 - only a missing table is forgiven
        if not _db.schema_missing(exc):
            raise
        db.rollback()
    return visible, history, task_rows, corrected


def guess(db, account, note):
    """The rules' guess for `note`, from the person's projects and to-dos (see `guess_from`)."""
    visible, history, task_rows, corrected = rows_for(db, account)
    return guess_from(note, visible, history, task_rows, corrected)


def record(db, todo, got, applied, at, shown=True):
    """Keep a guess for to-do `todo` (`applied`: the fields it filled) and commit. Before init-db made the table this
    does nothing (the to-do is already saved)."""
    from . import db as _db
    try:
        db.execute("INSERT INTO todo_guess (id, todo_id, account_id, source, project_name, priority, labels, confidence,"
                   " applied, shown, model, ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (secrets.token_hex(16), todo["id"], todo["account_id"], got.get("source") or "rules",
                    got.get("project"), got.get("priority"), json.dumps(got.get("labels") or []),
                    json.dumps(got.get("confidence") or {}), json.dumps(list(applied)), 1 if shown else 0,
                    got.get("model"), got.get("ms"), at))
        db.commit()
    except Exception as exc:                            # noqa: BLE001 - only a missing table is forgiven
        if not _db.schema_missing(exc):
            raise
        db.rollback()


def mark_corrected(db, todo_id, changed, at):
    """The person changed `changed` (fields) on a to-do with a guess: note it on the shown guess and commit."""
    from . import db as _db
    changed = [f for f in FIELDS if f in changed]
    if not changed:
        return
    try:
        for row in db.query("SELECT id, corrected FROM todo_guess WHERE todo_id = ? AND shown = 1", (todo_id,)):
            before = json.loads(row["corrected"] or "[]")
            fields = before + [f for f in changed if f not in before]
            db.execute("UPDATE todo_guess SET corrected = ?, corrected_at = ? WHERE id = ?",
                       (json.dumps(fields), at, row["id"]))
        db.commit()
    except Exception as exc:                            # noqa: BLE001 - only a missing table is forgiven
        if not _db.schema_missing(exc):
            raise
        db.rollback()


def shown_for(db, account_id):
    """{todo id: {"confidence", "applied", "corrected"}} for the account's shown guesses ({} before init-db)."""
    from . import db as _db
    try:
        rows = db.query("SELECT todo_id, confidence, applied, corrected FROM todo_guess WHERE account_id = ? AND shown = 1",
                        (account_id,))
    except Exception as exc:                            # noqa: BLE001 - only a missing table is forgiven
        if not _db.schema_missing(exc):
            raise
        db.rollback()
        return {}
    return {r["todo_id"]: {"confidence": json.loads(r["confidence"] or "{}"), "applied": json.loads(r["applied"] or "[]"),
                           "corrected": json.loads(r["corrected"] or "[]")} for r in rows}


def unsure(info, field):
    """True when `field` was filled by a guess below LOW confidence and the person has not changed it since."""
    if not info or field not in info["applied"] or field in info["corrected"]:
        return False
    return (info["confidence"].get(field) or 0) < LOW
