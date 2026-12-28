"""The plan gate on central (MCP pivot, phase 1): the same deterministic check the Supervisor runs on a waiting plan,
so a plan posted by a person's own Claude through MCP is decided on the server in auto mode, with no Supervisor pass
to wait for.

A copy of the plugin's `bin/autogates.py` (`parse_policy`, `default_policy`, `is_restricted`, `named_paths`,
`plan_gate`, `principles_reasons` and their helpers), because central is deployed on its own and cannot import the plugin;
`tests/central/test_plangate.py` keeps the two equal. Pure: text in, verdict out.

Central's own addition (decision record 0015), not in the plugin: `traces_reasons`, which `mcp_runner._gate` adds
once a project has an approved requirements baseline (each item names the requirements it builds).
"""
import json
import re
from fnmatch import fnmatchcase

POLICY_PATH = ".claude/supervisor-policy.json"
KEYS = ("base", "restricted_paths", "merge")
MERGE_KEYS = ("review", "method", "allow_self_merge")
MERGE_REVIEW = ("required", "none")
MERGE_METHODS = ("squash", "merge", "rebase")
ACCEPTANCE = re.compile(r"^\s*\*Acceptance:\*\s*\S", re.M)
NEEDS = re.compile(r"^(#{1,6})\s+\**needs a person\**:?\s*$", re.I)
REUSE = re.compile(r"^(#{1,6})\s+\**reuse check\**:?\s*$", re.I)
QUALITY_SECTIONS = (
    (re.compile(r"^(#{1,6})\s+\**invariants and failure\**:?\s*$", re.I), "Invariants and failure",
     "per backend operation: who may do it, what stays true, the concurrency and idempotency strategy and the failure "
     "path, or exactly `No backend change.`"),
    (re.compile(r"^(#{1,6})\s+\**design and states\**:?\s*$", re.I), "Design and states",
     "the user and job, the density, the design-system components and a table of states, or exactly `No UI change.`"),
)
SLICE = re.compile(r"^\s*\*Slice:\*\s*(.*)$", re.I)
SLICE_NUMBER = re.compile(r"^(\d+)\b")
PATH_TOKEN = re.compile(r"[A-Za-z0-9_.\-/*]+")
ITEM = re.compile(r"^- \[( |x)\] \*\*([A-Z]{1,3}\d+)\b")
HEADING = re.compile(r"^#{1,6} ")
MAX_POLICY = 20000
DEFAULT_RESTRICTED = [".env", ".env.*", "*/.env", "*/.env.*", "*.pem", "*.key"]


def parse_policy(text):
    """-> (policy dict, None) or (None, error)."""
    if isinstance(text, str) and len(text) > MAX_POLICY:
        return None, "the policy file is over %d characters" % MAX_POLICY
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None, "the policy file is not valid JSON"
    if not isinstance(data, dict):
        return None, "the policy must be a JSON object"
    extra = sorted(set(data) - set(KEYS))
    if extra:
        return None, "unknown policy key(s): " + ", ".join(map(str, extra))
    base = data.get("base")
    if not isinstance(base, str) or not base.strip():
        return None, "`base` must be a non-empty string"
    paths = data.get("restricted_paths")
    if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
        return None, "`restricted_paths` must be a list of non-empty strings"
    out = {"base": base.strip(), "restricted_paths": [p.strip() for p in paths]}
    if "merge" in data:
        merge = data["merge"]
        if not isinstance(merge, dict):
            return None, "`merge` must be an object"
        extra = sorted(set(merge) - set(MERGE_KEYS))
        if extra:
            return None, "unknown merge key(s): " + ", ".join(map(str, extra))
        if "review" in merge and merge["review"] not in MERGE_REVIEW:
            return None, "`merge.review` must be one of: " + ", ".join(MERGE_REVIEW)
        if "method" in merge and merge["method"] not in MERGE_METHODS:
            return None, "`merge.method` must be one of: " + ", ".join(MERGE_METHODS)
        if "allow_self_merge" in merge and not isinstance(merge["allow_self_merge"], bool):
            return None, "`merge.allow_self_merge` must be true or false"
        out["merge"] = dict(merge)
    return out, None


def default_policy(base_ref):
    """The policy an auto-mode project gets when it has no policy file: its base branch, only secrets restricted."""
    base = (base_ref or "main").split("/", 1)[1] if (base_ref or "").startswith("origin/") else (base_ref or "main")
    return {"base": base, "restricted_paths": list(DEFAULT_RESTRICTED)}


def _norm(path):
    path = path.strip()
    return path[2:] if path.startswith("./") else path


def is_restricted(path, patterns):
    path = _norm(path)
    for pat in patterns:
        pat = _norm(pat)
        if pat.endswith("/**"):
            pat = pat[:-2]
        if pat.endswith("/"):
            if path.startswith(pat) or path + "/" == pat:
                return True
        elif fnmatchcase(path, pat):
            return True
    return False


def named_paths(text):
    out = set()
    for tok in PATH_TOKEN.findall(text or ""):
        tok = tok.rstrip(".,;:")
        if tok and ("/" in tok or "." in tok):
            out.add(tok)
    return out


def _section(plan, heading=NEEDS):
    """The lines of the plan's section under `heading` ("Needs a person" by default), or None when it has none."""
    lines = (plan or "").splitlines()
    for n, line in enumerate(lines):
        m = heading.match(line.strip())
        if m:
            body = []
            for rest in lines[n + 1:]:
                h = re.match(r"^(#{1,6})\s", rest)
                if h and len(h.group(1)) <= len(m.group(1)):
                    break
                body.append(rest)
            return body
    return None


def needs_clear(plan):
    body = _section(plan)
    return body is not None and "\n".join(body).strip().lower() in ("none.", "**none.**")


def needs_lines(plan):
    """The non-empty lines of the plan's "Needs a person" section (none when it says `None.` or has no such section)."""
    return [r.strip().lstrip("-* ").strip() for r in _section(plan) or []
            if r.strip() and r.strip().lower() not in ("none.", "**none.**")]


def parse_items(text):
    """-> [(id, checked, block text)], as the plugin's queue.parse_items. A block runs until the next item or heading."""
    items, cur = [], None
    for line in (text or "").splitlines():
        m = ITEM.match(line)
        if m:
            cur = [m.group(2), m.group(1) == "x", [line]]
            items.append(cur)
        elif cur is not None and not HEADING.match(line):
            cur[2].append(line)
        elif HEADING.match(line):
            cur = None
    return [(i, c, "\n".join(b).rstrip()) for i, c, b in items]


def principles_reasons(plan, parsed):
    """What the engineering principles ask of a plan, as reasons to send it back (none when it has them all): a
    non-empty "Reuse check" section (principle 3, use what exists before you build), non-empty "Invariants and
    failure" and "Design and states" sections (principles 4 and 5; a one-line `No backend change.` or `No UI change.`
    counts), and a *Slice:* line on every item
    with the slices in order (principle 2, vertical slices). `parsed` is parse_items of the plan's items."""
    reasons = []
    body = _section(plan, REUSE)
    if body is None or not "\n".join(body).strip():
        reasons.append('the plan has no "Reuse check" section: name what it reuses (components, packages) and why '
                       "anything is built new")
    for regex, name, hint in QUALITY_SECTIONS:
        body = _section(plan, regex)
        if body is None or not "\n".join(body).strip():
            reasons.append('the plan has no "%s" section: %s' % (name, hint))
    last = 0
    for item_id, _checked, block in parsed:
        number = None
        for line in block.splitlines():
            m = SLICE.match(line)
            if m:
                n = SLICE_NUMBER.match(m.group(1).strip())
                number = int(n.group(1)) if n else 0
                break
        if number is None:
            reasons.append("item %s has no Slice line" % item_id)
        elif number < 1:
            reasons.append("item %s: its Slice line must start with the slice number (1, 2, ...)" % item_id)
        elif number < last:
            reasons.append("item %s: slice %d comes after slice %d" % (item_id, number, last))
        else:
            last = number
    return reasons


# ---------- workflows (decision record 0017) ----------

WORKFLOW = re.compile(r'^(#{1,6})\s+\**workflow plan\**:?\s*$', re.I)
WORKFLOW_NONE = ('no workflow.', '**no workflow.**')
WORKFLOW_LABELS = ('stages', 'pattern', 'agents', 'models', 'writes', 'budget')
WORKFLOW_LINE = re.compile(r'^\s*(?:[-*]\s*)?\**(stages|pattern|agents|models|writes|budget)(?:\s+per\s+(?:stage|role))?\**\s*:\**\s*(.*)$',
                           re.I)
WORKFLOW_MAX_AGENTS = 40        # auto mode: a plan asking for more agent() calls than this waits for a person
WORKFLOW_MAX_USD = 15           # auto mode: a plan estimating more than this many USD waits for a person
# A figure as people write it: 24, 15.50, 1,000, 1,00,000, 1 000, 1_000, 1.000, 1.5k. An ambiguous one reads high.
_NUMBER = re.compile(r"([1-9]\d{0,2}(?:[,._' \u00a0\u202f]\d{2,3})*[,._' \u00a0\u202f]\d{3}(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?)"
                     r'(\s?k\b)?', re.I)


def _figure(whole, kilo):
    grouped = re.match(r"\d{1,3}(?:[,._' \u00a0\u202f]\d{2,3})*[,._' \u00a0\u202f]\d{3}(?!\d)", whole)
    if grouped:
        whole = re.sub(r'\D', '', grouped.group(0)) + whole[grouped.end():]
    return float(whole) * (1000 if kilo else 1)


def _biggest(text):
    """The largest number on a line (so `16 at once, max 60` counts as 60, and `1,000` as 1000), or None when it has none."""
    found = [_figure(*m.groups()) for m in _NUMBER.finditer(text or '')]
    return max(found) if found else None


def workflow_reasons(plan, autonomy='manual'):
    """-> (changes reasons, person reasons) for the optional "Workflow plan" section (decision record 0017). No
    section, or exactly `No workflow.`, has none. Otherwise the plan needs the labelled lines Stages, Pattern, Agents,
    Models, Writes and Budget, a numeric agent cap and USD figure, and worktree isolation for every writing stage
    (changes); in auto mode a plan above WORKFLOW_MAX_AGENTS or WORKFLOW_MAX_USD is left for a person."""
    body = _section(plan, WORKFLOW)
    if body is None:
        return [], []
    text = '\n'.join(body).strip()
    if text.lower() in WORKFLOW_NONE:
        return [], []
    if not text:
        return ['the "Workflow plan" section is empty: write exactly `No workflow.` or the labelled lines'], []
    found = {}
    for line in body:
        m = WORKFLOW_LINE.match(line)
        if m:
            found.setdefault(m.group(1).lower(), m.group(2).strip())
    changes, person = [], []
    missing = [name for name in WORKFLOW_LABELS if not found.get(name)]
    if missing:
        changes.append('the "Workflow plan" lacks: ' + ', '.join(m.capitalize() for m in missing)
                       + ' (or write exactly `No workflow.`)')
    agents = _biggest(found.get('agents', ''))
    if 'agents' not in missing:
        if agents is None:
            changes.append('the "Workflow plan" Agents line needs a number: the most agent() calls a run may make')
        elif auto_over(autonomy, agents, WORKFLOW_MAX_AGENTS):
            person.append('the workflow plan asks for %s agents, over the auto-mode cap of %d: a person decides'
                          % (('%g' % agents), WORKFLOW_MAX_AGENTS))
    budget = _biggest(found.get('budget', ''))
    if 'budget' not in missing:
        if budget is None:
            changes.append('the "Workflow plan" Budget line needs a USD figure')
        elif auto_over(autonomy, budget, WORKFLOW_MAX_USD):
            person.append('the workflow plan estimates %s USD, over the auto-mode cap of %d USD: a person decides'
                          % (('%g' % budget), WORKFLOW_MAX_USD))
    writes = found.get('writes', '')
    if writes and not re.match(r'^\W*(none|no)\b', writes, re.I) and 'worktree' not in writes.lower():
        changes.append('the "Workflow plan" has a writing stage without worktree isolation: say `worktree` on the '
                       'Writes line, or write `None.` when no stage writes')
    return changes, person


def auto_over(autonomy, value, cap):
    return autonomy == 'auto' and value > cap


def plan_gate(task, policy, autonomy="manual", principles=False):
    """-> {"verdict": "approve" | "changes" | "person", "reasons": [...]} for a task dict with status, plan and items.
    `principles` adds principles_reasons (each one sends the plan back)."""
    if not policy:
        return {"verdict": "person", "reasons": ["no valid supervisor policy: the plan is left for a person"]}
    reasons, person, changes = [], False, False
    if task.get("status") != "plan_review":
        person = True
        reasons.append("the task is not awaiting plan review (status %r)" % (task.get("status"),))
    plan, items = task.get("plan") or "", task.get("items") or ""
    parsed = parse_items(items)
    if not parsed:
        changes = True
        reasons.append("the plan has no queue items")
    if not needs_clear(plan):
        if autonomy == "auto":
            open_points = needs_lines(plan)
            reasons.append("decided by the supervisor in auto mode: " + ("; ".join(open_points) if open_points
                                                                        else 'no "Needs a person" section'))
        else:
            person = True
            reasons.append('"Needs a person" is not "None."')
    for item_id, _checked, block in parsed:
        if not ACCEPTANCE.search(block):
            changes = True
            reasons.append("item %s has no Acceptance line" % item_id)
    hits = sorted(p for p in named_paths(plan + "\n" + items) if is_restricted(p, policy["restricted_paths"]))
    if hits:
        changes = True
        reasons.append("the plan names restricted path(s): " + ", ".join(hits))
    if principles and parsed:
        missing = principles_reasons(plan, parsed)
        if missing:
            changes = True
            reasons.extend(missing)
    wf_changes, wf_person = workflow_reasons(plan, autonomy)
    if wf_changes:
        changes = True
        reasons.extend(wf_changes)
    if wf_person:
        person = True
        reasons.extend(wf_person)
    return {"verdict": "person" if person else "changes" if changes else "approve", "reasons": reasons}


# ---------- central only: traces to requirements (decision record 0015) ----------

TRACES = re.compile(r"^\s*\*Traces:\*\s*(.*)$", re.I)
TRACE_REF = re.compile(r"\b(?:FR|NFR|BR)-\d{3,4}\b")
TRACE_NONE = re.compile(r"^none\s*\(\s*\S.*\)\s*\.?$", re.I)


def traces_line(block):
    """The text after an item's `*Traces:*`, or None when it has no such line."""
    for line in (block or "").splitlines():
        m = TRACES.match(line)
        if m:
            return m.group(1).strip()
    return None


def traces_reasons(parsed, known_refs):
    """What an approved baseline asks of a plan's items (`parsed` is parse_items of them): a `*Traces:*` line naming
    requirements in `known_refs` (the confirmed ones), or `none (<reason>)` for work no requirement asks for."""
    reasons = []
    for item_id, _checked, block in parsed:
        line = traces_line(block)
        if line is None:
            reasons.append("item %s has no Traces line: name the requirements it builds (*Traces:* FR-001) or "
                           "*Traces:* none (why)" % item_id)
            continue
        refs = TRACE_REF.findall(line)
        if not refs:
            if not TRACE_NONE.match(line):
                reasons.append("item %s: its Traces line names no requirement; write *Traces:* FR-001 or "
                               "*Traces:* none (why)" % item_id)
            continue
        unknown = sorted(set(r for r in refs if r not in known_refs))
        if unknown:
            reasons.append("item %s traces %s, not a confirmed requirement of this project" % (item_id, ", ".join(unknown)))
    return reasons
