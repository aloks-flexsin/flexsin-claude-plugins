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

An LLM (Groq's OpenAI-compatible API, `groq_guess_from`) is used only when a person set `CENTRAL_AUTOFILL` to groq or
compare and put GROQ_API_KEY in the deployment (config.autofill). It is sent the note with secret-looking text
redacted, the person's project names and labels, and nothing else; any failure falls back to the rules. `choose`
applies the mode; `report` scores each guesser against what the to-dos ended up with; `replay` scores both on a
person's past to-dos.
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


def record(db, todo, guesses, applied, at):
    """Keep the guesses for to-do `todo` (each with "shown"; `applied`: the fields the shown one filled) and commit.
    Before init-db made the table this does nothing (the to-do is already saved)."""
    from . import db as _db
    try:
        for got in guesses:
            db.execute("INSERT INTO todo_guess (id, todo_id, account_id, source, project_name, priority, labels,"
                       " confidence, applied, shown, model, ms, error, created_at)"
                       " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (secrets.token_hex(16), todo["id"], todo["account_id"], got.get("source") or "rules",
                        got.get("project"), got.get("priority"), json.dumps(got.get("labels") or []),
                        json.dumps(got.get("confidence") or {}), json.dumps(list(applied)),
                        1 if got.get("shown", True) else 0, got.get("model"), got.get("ms"), got.get("error"), at))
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


# ---------- an LLM through Groq (decision record 0014, decision 7) ----------

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
USER_AGENT = "auto-runner-central/1.0"   # Groq's front end refuses Python's default urllib agent with a 403
GROQ_TIMEOUT = 4                  # seconds; a slower answer falls back to the rules
MAX_CANDIDATES = 60               # project names and labels sent with a note
MAX_NOTE = 500
MAX_REPLY = 1500                  # tokens; a reasoning model spends part of them thinking before the JSON
PROMPT = ("You file a person's to-do. Reply with JSON only: {\"project\": one name from PROJECTS or null, "
          "\"priority\": 1 (most urgent) to 4, \"labels\": up to 2 from LABELS, \"confidence\": {\"project\": 0..1, "
          "\"priority\": 0..1, \"labels\": 0..1}}. Choose only from the lists; never invent a project or a label. Use "
          "null for project when nothing fits.")


class LLMError(RuntimeError):
    """The LLM gave nothing usable (network, status, timeout, or a reply that is not the JSON asked for)."""


def groq_sender(url, headers, body, timeout):
    """POST `body` as JSON -> the parsed JSON reply; raises LLMError on any failure. Tests put a fake in
    app.config["LLM_SENDER"] instead, so they never reach the network."""
    import urllib.error
    import urllib.request
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers=dict(headers, **{"Content-Type": "application/json",
                                                              "Accept": "application/json",
                                                              "User-Agent": USER_AGENT}))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:      # noqa: S310 - a fixed https URL
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:                                            # Groq says why in the body; never the request, so no key
            why = " ".join(exc.read(700).decode("utf-8", "replace").split())
        except Exception:                               # noqa: BLE001 - the status alone is enough
            why = ""
        raise LLMError(("HTTP %d: %s" % (exc.code, why)) if why else "HTTP %d" % exc.code)
    except (OSError, ValueError) as exc:
        raise LLMError(type(exc).__name__)


def _vocab(history):
    """The labels a person can be given: their own (most recent first), then the everyday ones."""
    seen = []
    for h in history:
        for label in _labels_of(h):
            if label not in seen:
                seen.append(label)
    return (seen + [x for x in LABEL_WORDS if x not in seen])[:MAX_CANDIDATES]


def _names(project_rows, history):
    names = {p["name"].lower(): p["name"] for p in project_rows}
    for h in history:
        if h.get("project_name"):
            names.setdefault(h["project_name"].lower(), h["project_name"])
    return list(names.values())[:MAX_CANDIDATES]


def _unit(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(min(1.0, max(0.0, number)), 2)


def groq_guess_from(note, project_rows, history, rules, settings, send, clock=None):
    """The LLM's guess for `note` -> the shape of `guess_from` with "source": "groq", "model", "ms" and "kept". A field
    it left out or got wrong (a project or label not offered, a priority outside 1-4) takes the rules' value and is
    listed in "kept". Only the redacted note, project names and the person's labels are sent. Raises LLMError when
    nothing usable came back."""
    import time
    from . import ingest
    names, labels = _names(project_rows, history), _vocab(history)
    body = {"model": settings["model"], "temperature": 0, "max_tokens": MAX_REPLY, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": PROMPT},
                         {"role": "user", "content": "PROJECTS: %s\nLABELS: %s\nNOTE: %s" % (
                             json.dumps(names), json.dumps(labels), ingest.redact_text((note or "")[:MAX_NOTE]))}]}
    if "gpt-oss" in settings["model"]:                  # a reasoning model: keep its thinking short so the JSON fits
        body["reasoning_effort"] = "low"
    clock = clock or time.monotonic
    started = clock()
    reply = send(GROQ_URL, {"Authorization": "Bearer %s" % settings["key"]}, body, GROQ_TIMEOUT)
    ms = int((clock() - started) * 1000)
    try:
        answer = json.loads(reply["choices"][0]["message"]["content"])
        if not isinstance(answer, dict):
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError):
        raise LLMError("the reply is not the JSON asked for")
    conf = answer.get("confidence") if isinstance(answer.get("confidence"), dict) else {}
    out = {"source": "groq", "model": settings["model"], "ms": ms, "kept": [], "confidence": {}}

    def keep(field):
        out[field], out["confidence"][field] = rules[field], rules["confidence"][field]
        out["kept"].append(field)

    by_lower = {n.lower(): n for n in names}
    project = answer.get("project")
    if project is None or (isinstance(project, str) and project.strip().lower() in ("", "null", "none")):
        out["project"], out["confidence"]["project"] = None, 0.0
    elif isinstance(project, str) and project.strip().lower() in by_lower:
        out["project"], out["confidence"]["project"] = by_lower[project.strip().lower()], _unit(conf.get("project"))
    else:
        keep("project")
    priority = answer.get("priority")
    if not isinstance(priority, bool) and str(priority).strip() in ("1", "2", "3", "4"):
        out["priority"], out["confidence"]["priority"] = int(str(priority).strip()), _unit(conf.get("priority"))
    else:
        keep("priority")
    got, allowed = answer.get("labels"), {x.lower(): x for x in labels}
    if isinstance(got, list) and all(isinstance(x, str) and x.strip().lstrip("#").lower() in allowed for x in got):
        picked = []
        for x in got:
            label = allowed[x.strip().lstrip("#").lower()]
            if label not in picked:
                picked.append(label)
        out["labels"] = picked[:MAX_LABELS]
        out["confidence"]["labels"] = _unit(conf.get("labels")) if picked else 0.0
    else:
        keep("labels")
    if len(out["kept"]) == len(FIELDS):
        raise LLMError("no usable field in the reply")
    return out


def choose(db, account, note, number, cfg):
    """Every guess for a new to-do (number `number`) under the configured mode -> (the guess to apply, [each guess to
    keep, with "shown"]). rules: the rules. groq: the LLM, else the rules. compare: both, the LLM's shown on odd numbers
    and the rules' on even ones, so neither collects every accepted answer. A failed LLM call is kept with its error
    (never shown) and the rules' guess is applied."""
    from . import config
    settings = config.autofill(cfg)
    visible, history, task_rows, corrected = rows_for(db, account)
    rules = guess_from(note, visible, history, task_rows, corrected)
    if settings["mode"] == "rules":
        return rules, [dict(rules, shown=True)]
    try:
        llm = groq_guess_from(note, visible, history, rules, settings, cfg.get("LLM_SENDER") or groq_sender)
    except LLMError as exc:
        failed = {"source": "groq", "model": settings["model"], "project": None, "priority": None, "labels": [],
                  "confidence": {}, "error": str(exc)[:200], "shown": False}
        return rules, [dict(rules, shown=True), failed]
    show_llm = settings["mode"] == "groq" or number % 2 == 1
    return (llm if show_llm else rules), [dict(rules, shown=not show_llm), dict(llm, shown=show_llm)]


# ---------- comparing the guessers ----------

SETTLE_HOURS = 24                 # a guess is judged once its to-do is done or this old


def _same(field, guessed, actual):
    if field == "project":
        return (guessed or "").strip().lower() == (actual or "").strip().lower()
    if field == "labels":
        return sorted(guessed or []) == sorted(actual or [])
    return guessed == actual


def _median(values):
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) // 2


def _empty_stats():
    return {"guesses": 0, "judged": 0, "shown": 0, "corrected": 0, "errors": 0, "ms": [], "reasons": {},
            "fields": {f: [0, 0] for f in FIELDS}}


def _finish(stats):
    for s in stats.values():
        s["ms"] = _median(s["ms"])
        s["rate"] = {f: (round(100.0 * right / total) if total else None) for f, (right, total) in s["fields"].items()}
        s["corrected_rate"] = round(100.0 * s["corrected"] / s["shown"]) if s["shown"] else None
        s["error_rate"] = round(100.0 * s["errors"] / s["guesses"]) if s["guesses"] else None
    return stats


def report(db, moment, account_id=None):
    """How each guesser did -> {source: {"guesses", "judged", "rate": {field: % right or None}, "corrected_rate" (% of
    shown guesses the person changed), "error_rate" (% of calls that fell back), "ms" (median)}}. A guess is judged
    against its to-do's values once the to-do is done or SETTLE_HOURS old, on the fields autofill filled (typed tokens
    are no test). Before init-db: {}."""
    import datetime
    from . import db as _db, sessions
    cut = sessions.iso(moment - datetime.timedelta(hours=SETTLE_HOURS))
    sql = ("SELECT g.source, g.project_name, g.priority, g.labels, g.applied, g.shown, g.ms, g.error, g.corrected,"
           " t.project_name AS t_project, t.priority AS t_priority, t.labels AS t_labels, t.status, t.created_at AS t_at"
           " FROM todo_guess g JOIN todo t ON t.id = g.todo_id")
    try:
        rows = db.query(sql + (" WHERE g.account_id = ?" if account_id else ""), (account_id,) if account_id else ())
    except Exception as exc:                            # noqa: BLE001 - only a missing table is forgiven
        if not _db.schema_missing(exc):
            raise
        db.rollback()
        return {}
    stats = {}
    for r in rows:
        s = stats.setdefault(r["source"], _empty_stats())
        s["guesses"] += 1
        if r["error"]:
            s["errors"] += 1
            s["reasons"][r["error"]] = s["reasons"].get(r["error"], 0) + 1
            continue
        if r["ms"] is not None:
            s["ms"].append(r["ms"])
        if r["shown"]:
            s["shown"] += 1
            s["corrected"] += 1 if json.loads(r["corrected"] or "[]") else 0
        if r["status"] != "done" and (r["t_at"] or "") > cut:
            continue
        s["judged"] += 1
        guessed = {"project": r["project_name"], "priority": r["priority"], "labels": json.loads(r["labels"] or "[]")}
        actual = {"project": r["t_project"], "priority": r["t_priority"], "labels": _labels_of({"labels": r["t_labels"]})}
        for f in json.loads(r["applied"] or "[]"):
            if f in FIELDS:
                s["fields"][f][1] += 1
                s["fields"][f][0] += 1 if _same(f, guessed[f], actual[f]) else 0
    return _finish(stats)


def replay(db, account, settings, send=None, limit=100, pause=0.0, sleep=None):
    """Score the guessers on the person's own past to-dos that have a project (newest `limit`): each is guessed from
    its title alone, with itself left out of the history, and compared with what it has. The rules always; the LLM too
    when `settings` (config.autofill) has a key, `pause` seconds apart (Groq's free tier allows about 30 calls a
    minute). -> {source: stats as in `report`}."""
    import time
    sleep = sleep or time.sleep
    visible, history, task_rows, corrected = rows_for(db, account)
    targets = [h for h in history if h.get("project_name")][:limit]
    stats = {"rules": _empty_stats()}
    if settings.get("key"):
        stats["groq"] = _empty_stats()
    for i, t in enumerate(targets):
        others = [h for h in history if h["id"] != t["id"]]
        actual = {"project": t["project_name"], "priority": t["priority"], "labels": _labels_of(t)}
        rules = guess_from(t["title"], visible, others, task_rows, corrected - {t["id"]})
        guesses = {"rules": rules}
        if "groq" in stats:
            if i and pause:
                sleep(pause)
            try:
                guesses["groq"] = groq_guess_from(t["title"], visible, others, rules, settings, send or groq_sender)
            except LLMError as exc:
                stats["groq"]["guesses"] += 1
                stats["groq"]["errors"] += 1
                why = str(exc)[:200]
                stats["groq"]["reasons"][why] = stats["groq"]["reasons"].get(why, 0) + 1
        for source, got in guesses.items():
            s = stats[source]
            s["guesses"] += 1
            s["judged"] += 1
            if got.get("ms") is not None:
                s["ms"].append(got["ms"])
            for f in FIELDS:
                if f != "project" and not actual[f]:
                    continue                            # no priority or labels on it: nothing to compare
                s["fields"][f][1] += 1
                s["fields"][f][0] += 1 if _same(f, got[f], actual[f]) else 0
    return _finish(stats)


def report_lines(stats):
    """The CLI's table of `report` or `replay`."""
    if not stats:
        return ["no guesses yet"]
    lines = ["%-6s %7s %6s %8s %9s %7s %10s %8s %8s" % ("source", "guesses", "judged", "project", "priority", "labels",
                                                        "corrected", "errors", "ms")]
    pct = lambda v: "-" if v is None else "%d%%" % v                          # noqa: E731
    for source in sorted(stats):
        s = stats[source]
        lines.append("%-6s %7d %6d %8s %9s %7s %10s %8s %8s" % (
            source, s["guesses"], s["judged"], pct(s["rate"]["project"]), pct(s["rate"]["priority"]),
            pct(s["rate"]["labels"]), pct(s["corrected_rate"]), pct(s["error_rate"]),
            "-" if s["ms"] is None else s["ms"]))
    for source in sorted(stats):
        for why, count in sorted(stats[source].get("reasons", {}).items(), key=lambda x: -x[1]):
            lines.append("%s failed %d time%s: %s" % (source, count, "" if count == 1 else "s", why))
    return lines
