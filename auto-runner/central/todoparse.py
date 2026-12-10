"""Quick add for My to-dos (central task T-41, D4): one line in, the to-do's fields out.

    parse("Demo to CEO fri 3pm !1 #sales @CBPP", today) ->
        {"title": "Demo to CEO", "priority": 1, "labels": ["sales"], "project": "CBPP",
         "due_on": "2026-12-04", "due_time": "15:00"}

Tokens (each a whole word, anywhere in the line; the rest is the title):
- `!1` to `!4`: priority (1 is the most urgent).
- `#label`: a label (letters, digits, `_` and `-`, at most 30); a `#` inside a word is text.
- `@name`: a project (a central project's slug or name, else kept as a plain name by the caller).
- A date: `today`, `tomorrow` (`tmrw`), a weekday (`mon` ... `sunday`: the next one, today when it is today),
  `next week` (next Monday), `dd/mm`, `dd/mm/yyyy` or `yyyy-mm-dd` (a dd/mm already past this year means next year).
- A time: `3pm`, `3:30pm`, `15:00`, optionally after `at`.
- A time slot (the Now page): `3-4pm`, `3pm-4:30pm`, `15:00-16:30`, `10 to 11am`, `3pm - 4pm`, or a time and a length
  (`3pm 45m`, `15:00 1h30m`) -> `due_time` (the start) and `est` (the length, unless `~` gave one). The end needs am/pm
  or a colon (`3-4` is text); a start without am/pm takes the end's, or the other one when that would start later.
- An estimate (central task T-43): `~2h`, `~1.5h`, `~90m`, `~1h30m` -> `est` (the text after `~`).
- A schedule (central task T-42): `every day`, `every weekday`, `every weekend`, `every mon wed fri` or
  `every mon,wed,fri` -> `repeat_days` (seven 0/1 characters, Monday first). `every` with no day after it is text.
`today` is the person's local date; nothing here reads a clock.
"""
import datetime
import re

WEEKDAYS = {name: i for i, names in enumerate((("mon", "monday"), ("tue", "tues", "tuesday"),
                                                ("wed", "wednesday"), ("thu", "thur", "thurs", "thursday"),
                                                ("fri", "friday"), ("sat", "saturday"), ("sun", "sunday")))
            for name in names}
LABEL = re.compile(r"^#([\w-]{1,30})$", re.UNICODE)
PROJECT = re.compile(r"^@([\w.-]{1,100})$", re.UNICODE)
PRIORITY = re.compile(r"^!([1-4])$")
DMY = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))?$")
ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
TIME12 = re.compile(r"^(\d{1,2})(?::(\d{2}))?(am|pm)$", re.I)
TIME24 = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
MAX_LABELS = 10
RANGE = re.compile(r"^(\d{1,2}(?::\d{2})?(?:am|pm)?)[-–](\d{1,2}(?::\d{2})?(?:am|pm)?)$", re.I)
BARE = re.compile(r"^(\d{1,2})(?::(\d{2}))?$")
RANGE_WORDS = ("-", "–", "to", "till", "until")
LENGTH = re.compile(r"^(\d+(?:\.\d+)?h(?:\d+m)?|\d+m(?:in)?)$", re.I)
ESTIMATE = re.compile(r"^~(\d+(?:\.\d+)?h(?:\d+m)?|\d+(?:\.\d+)?|\d+m)$", re.I)
EVERY = {"day": "1111111", "days": "1111111", "weekday": "1111100", "weekdays": "1111100", "weekend": "0000011",
         "weekends": "0000011"}


def _every(words, i):
    """The schedule after `every` at words[i] -> (mask, how many words it used) or (None, 0)."""
    if i + 1 >= len(words):
        return None, 0
    nxt = words[i + 1].lower()
    if nxt in EVERY:
        return EVERY[nxt], 2
    days, used = set(), 1
    for word in words[i + 1:]:
        parts = [p for p in word.lower().split(",") if p]
        if not parts or any(p not in WEEKDAYS for p in parts):
            break
        days.update(WEEKDAYS[p] for p in parts)
        used += 1
    if not days:
        return None, 0
    return "".join("1" if d in days else "0" for d in range(7)), used


def _date(word, today):
    w = word.lower()
    if w == "today":
        return today
    if w in ("tomorrow", "tmrw"):
        return today + datetime.timedelta(days=1)
    if w in WEEKDAYS:
        return today + datetime.timedelta(days=(WEEKDAYS[w] - today.weekday()) % 7)
    m = ISO.match(w)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = DMY.match(w)
    if m:
        year = int(m.group(3)) if m.group(3) else today.year
        try:
            got = datetime.date(year, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
        if not m.group(3) and got < today:
            try:
                got = got.replace(year=year + 1)
            except ValueError:
                return None
        return got
    return None


def _time(word):
    m = TIME12.match(word)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if not 1 <= hour <= 12 or minute > 59:
            return None
        hour = hour % 12 + (12 if m.group(3).lower() == "pm" else 0)
        return "%02d:%02d" % (hour, minute)
    m = TIME24.match(word)
    if m:
        return "%02d:%02d" % (int(m.group(1)), int(m.group(2)))
    return None


def _minutes(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def _range(start, end):
    """Two words of a time slot -> (start "hh:mm", length in minutes) or None. The end must be a time with am/pm or a
    colon; a bare start takes the end's am/pm (or the other one when that would start after the end). An end before the
    start runs past midnight."""
    to = _time(end)
    if not to:
        return None
    frm = _time(start)
    if not frm:
        m = BARE.match(start)
        if not m:
            return None
        suffix = TIME12.match(end)
        if suffix:
            options = [suffix.group(3).lower()] + [x for x in ("am", "pm") if x != suffix.group(3).lower()]
            tries = [_time("%s%s" % (start, x)) for x in options]
            frm = next((t for t in tries if t and _minutes(t) < _minutes(to)), tries[0])
        elif 0 <= int(m.group(1)) <= 23 and int(m.group(2) or 0) <= 59:
            frm = "%02d:%02d" % (int(m.group(1)), int(m.group(2) or 0))
        if not frm:
            return None
    length = (_minutes(to) - _minutes(frm)) % (24 * 60)
    return (frm, length) if length else None


def _slot(words, i):
    """A time slot starting at words[i] -> (start, length, how many words it used) or None."""
    m = RANGE.match(words[i])
    if m:
        got = _range(m.group(1), m.group(2))
        return (got[0], got[1], 1) if got else None
    if i + 2 < len(words) and words[i + 1].lower() in RANGE_WORDS:
        got = _range(words[i], words[i + 2])
        if got:
            return got[0], got[1], 3
    return None


TOKENS = ("priority", "label", "project", "date", "time", "estimate", "every", "slot")


def parse(text, today, only=TOKENS):
    """-> {"title", "priority", "labels", "project", "due_on", "due_time"}; the title keeps every word that is not a
    token. When nothing but tokens was typed, the title is the whole line as typed. `only`: the kinds of token to read;
    the others stay in the title."""
    words = (text or "").split()
    out = {"title": "", "priority": None, "labels": [], "project": None, "due_on": None, "due_time": None,
           "repeat_days": None, "est": None}
    keep = []
    slot_est = None
    i = 0
    while i < len(words):
        word, low = words[i], words[i].lower()
        nxt = words[i + 1].lower() if i + 1 < len(words) else ""
        if "every" in only and low == "every" and out["repeat_days"] is None and _every(words, i)[0]:
            out["repeat_days"], used = _every(words, i)
            i += used
            continue
        if "estimate" in only and ESTIMATE.match(word) and out["est"] is None:
            out["est"] = word[1:]
            i += 1
            continue
        if "slot" in only and out["due_time"] is None and _slot(words, i):
            out["due_time"], slot_est, used = _slot(words, i)
            i += used
            continue
        if "slot" in only and out["due_time"] is None and (_time(word) or (low == "at" and _time(nxt))):
            at = 1 if low == "at" else 0
            if i + at + 1 < len(words) and LENGTH.match(words[i + at + 1]):
                out["due_time"], slot_est = _time(words[i + at]), words[i + at + 1].lower()
                i += at + 2
                continue
        if "priority" in only and PRIORITY.match(word) and out["priority"] is None:
            out["priority"] = int(word[1])
        elif "label" in only and LABEL.match(word):
            label = LABEL.match(word).group(1).lower()
            if label not in out["labels"] and len(out["labels"]) < MAX_LABELS:
                out["labels"].append(label)
        elif "project" in only and PROJECT.match(word) and out["project"] is None:
            out["project"] = PROJECT.match(word).group(1)
        elif "date" in only and low == "next" and nxt == "week" and out["due_on"] is None:
            out["due_on"] = (today + datetime.timedelta(days=7 - today.weekday())).isoformat()
            i += 1
        elif "time" in only and low == "at" and out["due_time"] is None and _time(nxt):
            out["due_time"] = _time(nxt)
            i += 1
        elif "date" in only and out["due_on"] is None and _date(word, today):
            out["due_on"] = _date(word, today).isoformat()
        elif "time" in only and out["due_time"] is None and _time(word):
            out["due_time"] = _time(word)
        else:
            keep.append(word)
        i += 1
    if slot_est is not None and out["est"] is None:
        out["est"] = slot_est if isinstance(slot_est, str) else "%dm" % slot_est
    if out["due_time"] and not out["due_on"] and not out["repeat_days"]:
        out["due_on"] = today.isoformat()          # with a schedule the caller picks its first chosen day
    out["title"] = " ".join(keep) or " ".join(words)
    return out
