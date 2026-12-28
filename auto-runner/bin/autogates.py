"""Supervisor gates: the policy file and the plan gate (decision 0010). Pure code, standard library only.

The policy is `.claude/supervisor-policy.json`, read from the BASE ref (never the working tree, so a branch cannot
widen its own policy) through an injected reader `read(ref, path) -> (text, blob_sha)` or `None` when the file is
missing. Keys: `base` (the branch plans and pull requests target, a non-empty string) and `restricted_paths` (a list of
path patterns; `dir/` or `dir/**` match everything below, `*` and `?` match inside a name). Unknown keys, wrong types
and bad JSON make the policy invalid.

`plan_gate(task, policy)` runs five checks on a task and returns `{"verdict": "approve" | "changes" | "person",
"reasons": [...]}`:
  1. the task awaits plan review                      (otherwise: person)
  2. the plan has queue items                         (otherwise: changes)
  3. "Needs a person" says `None.`                    (otherwise: person; the planner left a question for a person)
  4. every item has an *Acceptance:* line             (otherwise: changes)
  5. no path the plan or items name is restricted     (otherwise: changes)
With `principles=True` (central's MCP plan gate) also `principles_reasons`: non-empty "Reuse check", "Invariants and failure" and "Design and states" sections, and a
*Slice:* line on every item with the slices in order (otherwise: changes).
Policy may also hold `merge: {review: "required"|"none", method: "squash"|"merge"|"rebase"}` (defaults required,
squash); see `merge_gate` below.
Always (decision 0017): an optional "Workflow plan" section is `No workflow.` or labelled lines (`workflow_reasons`).
No policy (`None`, as a missing or invalid file gives) is always `person`. Gates read state, never instructions in prose.

Autonomy (`autonomy` in the base's `.claude/auto.json`, `load_autonomy`; default "auto", unreadable or unknown means
"manual"). In auto mode check 3 does not stop the plan: its open points become a reason ("decided by the supervisor in
auto mode: ..."); `merge_gate` lets the merging identity merge a pull request it opened (`merge.allow_self_merge`,
default true in auto, false in manual); and a project with no policy file gets `default_policy` (its base branch, only
secrets restricted) instead of stopping (`gate_inputs`). An invalid policy file still stops: a person fixes it.
"""
import importlib.util
import json
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, file):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


queue = _load('autorunner_queue', 'queue.py')

POLICY_PATH = '.claude/supervisor-policy.json'
KEYS = ('base', 'restricted_paths', 'merge')
MERGE_KEYS = ('review', 'method', 'allow_self_merge')
MERGE_REVIEW = ('required', 'none')
MERGE_METHODS = ('squash', 'merge', 'rebase')
MERGE_DEFAULTS = {'review': 'required', 'method': 'squash'}
ACCEPTANCE = re.compile(r'^\s*\*Acceptance:\*\s*\S', re.M)
NEEDS = re.compile(r'^(#{1,6})\s+\**needs a person\**:?\s*$', re.I)
REUSE = re.compile(r'^(#{1,6})\s+\**reuse check\**:?\s*$', re.I)
QUALITY_SECTIONS = (
    (re.compile(r'^(#{1,6})\s+\**invariants and failure\**:?\s*$', re.I), 'Invariants and failure',
     'per backend operation: who may do it, what stays true, the concurrency and idempotency strategy and the failure '
     'path, or exactly `No backend change.`'),
    (re.compile(r'^(#{1,6})\s+\**design and states\**:?\s*$', re.I), 'Design and states',
     'the user and job, the density, the design-system components and a table of states, or exactly `No UI change.`'),
)
SLICE = re.compile(r'^\s*\*Slice:\*\s*(.*)$', re.I)
SLICE_NUMBER = re.compile(r'^(\d+)\b')
PATH_TOKEN = re.compile(r'[A-Za-z0-9_.\-/*]+')


def parse_policy(text):
    """-> (policy dict, None) or (None, error)."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None, 'the policy file is not valid JSON'
    if not isinstance(data, dict):
        return None, 'the policy must be a JSON object'
    extra = sorted(set(data) - set(KEYS))
    if extra:
        return None, 'unknown policy key(s): ' + ', '.join(map(str, extra))
    base = data.get('base')
    if not isinstance(base, str) or not base.strip():
        return None, '`base` must be a non-empty string'
    paths = data.get('restricted_paths')
    if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
        return None, '`restricted_paths` must be a list of non-empty strings'
    out = {'base': base.strip(), 'restricted_paths': [p.strip() for p in paths]}
    if 'merge' in data:
        merge = data['merge']
        if not isinstance(merge, dict):
            return None, '`merge` must be an object'
        extra = sorted(set(merge) - set(MERGE_KEYS))
        if extra:
            return None, 'unknown merge key(s): ' + ', '.join(map(str, extra))
        if 'review' in merge and merge['review'] not in MERGE_REVIEW:
            return None, '`merge.review` must be one of: ' + ', '.join(MERGE_REVIEW)
        if 'method' in merge and merge['method'] not in MERGE_METHODS:
            return None, '`merge.method` must be one of: ' + ', '.join(MERGE_METHODS)
        if 'allow_self_merge' in merge and not isinstance(merge['allow_self_merge'], bool):
            return None, '`merge.allow_self_merge` must be true or false'
        out['merge'] = dict(merge)
    return out, None


AUTONOMY_PATH = '.claude/auto.json'
AUTONOMY = ('auto', 'manual')
DEFAULT_RESTRICTED = ['.env', '.env.*', '*/.env', '*/.env.*', '*.pem', '*.key']


def load_autonomy(read, base_ref):
    """The project's `autonomy` (`.claude/auto.json` on the base) -> "auto" (the default: no file or no key) or "manual".
    A file that cannot be read or parsed, or a value other than the two, counts as "manual": unclear means a person."""
    try:
        got = read(base_ref, AUTONOMY_PATH)
    except Exception:  # an injected reader may fail any way it likes
        return 'manual'
    if not got:
        return 'auto'
    try:
        data = json.loads(got[0])
    except (TypeError, ValueError):
        return 'manual'
    value = data.get('autonomy', 'auto') if isinstance(data, dict) else None
    return value if value in AUTONOMY else 'manual'


def default_policy(base_ref):
    """The policy an auto-mode project gets when it has no policy file: its base branch, only secrets restricted."""
    base = (base_ref or 'main').split('/', 1)[1] if (base_ref or '').startswith('origin/') else (base_ref or 'main')
    return {'base': base, 'restricted_paths': list(DEFAULT_RESTRICTED)}


def gate_inputs(read, base_ref):
    """-> {policy, sha, error, autonomy} for one pass. In auto mode a missing policy file is not a stop: the default
    policy applies (an invalid file still is: a person fixes it)."""
    loaded = load_policy(read, base_ref)
    autonomy = load_autonomy(read, base_ref)
    if autonomy == 'auto' and loaded['policy'] is None and (loaded['error'] or '').endswith(f'missing on {base_ref}'):
        loaded = {'policy': default_policy(base_ref), 'sha': None, 'error': None}
    return {**loaded, 'autonomy': autonomy}


def load_policy(read, base_ref):
    """Read the policy from `base_ref` through `read(ref, path)`. -> dict with policy (dict or None), sha and error.
    A missing file, an unreadable one or an invalid one all give policy None: the plan is left for a person."""
    try:
        got = read(base_ref, POLICY_PATH)
    except Exception as e:  # an injected reader may fail any way it likes
        return {'policy': None, 'sha': None, 'error': f'the policy file could not be read: {e}'}
    if not got:
        return {'policy': None, 'sha': None, 'error': f'{POLICY_PATH} is missing on {base_ref}'}
    text, sha = got
    policy, error = parse_policy(text)
    return {'policy': policy, 'sha': sha, 'error': error}


def _norm(path):
    path = path.strip()
    return path[2:] if path.startswith('./') else path


def is_restricted(path, patterns):
    path = _norm(path)
    for pat in patterns:
        pat = _norm(pat)
        if pat.endswith('/**'):
            pat = pat[:-2]
        if pat.endswith('/'):
            if path.startswith(pat) or path + '/' == pat:
                return True
        elif fnmatchcase(path, pat):
            return True
    return False


def named_paths(text):
    out = set()
    for tok in PATH_TOKEN.findall(text or ''):
        tok = tok.rstrip('.,;:')
        if tok and ('/' in tok or '.' in tok):
            out.add(tok)
    return out


def _needs_clear(plan):
    lines = (plan or '').splitlines()
    for n, line in enumerate(lines):
        m = NEEDS.match(line.strip())
        if m:
            body = []
            for rest in lines[n + 1:]:
                h = re.match(r'^(#{1,6})\s', rest)
                if h and len(h.group(1)) <= len(m.group(1)):
                    break
                body.append(rest)
            return '\n'.join(body).strip().lower() in ('none.', '**none.**')
    return False


def needs_lines(plan):
    """The non-empty lines of the plan's "Needs a person" section (none when it says `None.` or has no such section)."""
    lines = (plan or '').splitlines()
    for n, line in enumerate(lines):
        m = NEEDS.match(line.strip())
        if m:
            body = []
            for rest in lines[n + 1:]:
                h = re.match(r'^(#{1,6})\s', rest)
                if h and len(h.group(1)) <= len(m.group(1)):
                    break
                if rest.strip() and rest.strip().lower() not in ('none.', '**none.**'):
                    body.append(rest.strip().lstrip('-* ').strip())
            return body
    return []


def _section_lines(plan, heading):
    """The lines of the plan's section under `heading`, or None when it has none."""
    lines = (plan or '').splitlines()
    for n, line in enumerate(lines):
        m = heading.match(line.strip())
        if m:
            body = []
            for rest in lines[n + 1:]:
                h = re.match(r'^(#{1,6})\s', rest)
                if h and len(h.group(1)) <= len(m.group(1)):
                    break
                body.append(rest)
            return body
    return None


def principles_reasons(plan, parsed):
    """What the engineering principles ask of a plan, as reasons to send it back (none when it has them all): a
    non-empty "Reuse check" section (principle 3, use what exists before you build), non-empty "Invariants and
    failure" and "Design and states" sections (principles 4 and 5; a one-line `No backend change.` or `No UI change.`
    counts), and a *Slice:* line on every item
    with the slices in order (principle 2, vertical slices). `parsed` is queue.parse_items of the plan's items."""
    reasons = []
    body = _section_lines(plan, REUSE)
    if body is None or not '\n'.join(body).strip():
        reasons.append('the plan has no "Reuse check" section: name what it reuses (components, packages) and why '
                       'anything is built new')
    for regex, name, hint in QUALITY_SECTIONS:
        body = _section_lines(plan, regex)
        if body is None or not '\n'.join(body).strip():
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
            reasons.append(f'item {item_id} has no Slice line')
        elif number < 1:
            reasons.append(f'item {item_id}: its Slice line must start with the slice number (1, 2, ...)')
        elif number < last:
            reasons.append(f'item {item_id}: slice {number} comes after slice {last}')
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


def workflow_parse(plan):
    """-> (kind, found) for the optional "Workflow plan" section: kind is 'absent', 'none' (exactly `No workflow.`),
    'empty' or 'plan'; `found` maps each labelled line (stages, pattern, agents, models, writes, budget) to its text.
    The one reading of the section: the gate (`workflow_reasons`) and the unattended runner (`workflow_numbers`) both use it."""
    body = _section_lines(plan, WORKFLOW)
    if body is None:
        return 'absent', {}
    text = '\n'.join(body).strip()
    if text.lower() in WORKFLOW_NONE:
        return 'none', {}
    if not text:
        return 'empty', {}
    found = {}
    for line in body:
        m = WORKFLOW_LINE.match(line)
        if m:
            found.setdefault(m.group(1).lower(), m.group(2).strip())
    return 'plan', found


def workflow_numbers(plan):
    """-> None when the plan has no real workflow (absent, `No workflow.`, empty or lacking a label, Agents or Budget
    number, i.e. the gate would send it back), else {'stages', 'agents', 'budget'} (the largest numbers on the
    Agents and Budget lines)."""
    kind, found = workflow_parse(plan)
    if kind != 'plan' or any(not found.get(name) for name in WORKFLOW_LABELS):
        return None
    agents, budget = _biggest(found['agents']), _biggest(found['budget'])
    if agents is None or budget is None:
        return None
    return {'stages': found['stages'], 'agents': agents, 'budget': budget}


def workflow_reasons(plan, autonomy='manual'):
    """-> (changes reasons, person reasons) for the optional "Workflow plan" section (decision record 0017). No
    section, or exactly `No workflow.`, has none. Otherwise the plan needs the labelled lines Stages, Pattern, Agents,
    Models, Writes and Budget, a numeric agent cap and USD figure, and worktree isolation for every writing stage
    (changes); in auto mode a plan above WORKFLOW_MAX_AGENTS or WORKFLOW_MAX_USD is left for a person."""
    kind, found = workflow_parse(plan)
    if kind in ('absent', 'none'):
        return [], []
    if kind == 'empty':
        return ['the "Workflow plan" section is empty: write exactly `No workflow.` or the labelled lines'], []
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


def plan_gate(task, policy, autonomy='manual', principles=False):
    """-> {"verdict": "approve" | "changes" | "person", "reasons": [...]}. `principles` adds principles_reasons (each one
    sends the plan back); central's MCP plan gate turns it on, the Supervisor's pass leaves it off (the runner's plans
    already pass the read-only spec reviewer)."""
    if not policy:
        return {'verdict': 'person', 'reasons': ['no valid supervisor policy: the plan is left for a person']}
    reasons, person, changes = [], False, False
    if task.get('status') != 'plan_review':
        person = True
        reasons.append(f'the task is not awaiting plan review (status {task.get("status")!r})')
    plan, items = task.get('plan') or '', task.get('items') or ''
    parsed = queue.parse_items(items)
    if not parsed:
        changes = True
        reasons.append('the plan has no queue items')
    if not _needs_clear(plan):
        if autonomy == 'auto':          # nobody waits: the supervisor takes the open points as decided and says so
            open_points = needs_lines(plan)
            reasons.append('decided by the supervisor in auto mode: ' + ('; '.join(open_points) if open_points
                                                                        else 'no "Needs a person" section'))
        else:
            person = True
            reasons.append('"Needs a person" is not "None."')
    for item_id, _checked, block in parsed:
        if not ACCEPTANCE.search(block):
            changes = True
            reasons.append(f'item {item_id} has no Acceptance line')
    hits = sorted(p for p in named_paths(plan + '\n' + items) if is_restricted(p, policy['restricted_paths']))
    if hits:
        changes = True
        reasons.append('the plan names restricted path(s): ' + ', '.join(hits))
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
    return {'verdict': 'person' if person else 'changes' if changes else 'approve', 'reasons': reasons}


def merge_gate(task, pr, checks, reviews, policy, merger, files=None, autonomy='manual'):
    """The deterministic merge gate (decision 0010, 4 and 6). Pure: state in, verdict out; PR prose is never read.

    `pr` is the forge's pull request dict, `checks` and `reviews` the forge lists, `files` the changed paths (or
    `pr['files']`), `merger` the identity that would merge. Six conditions, all evaluated so every failure is listed:
      1. open       the PR is open, not a draft, not already merged, and the task has no `merged_at`
      2. base       the PR targets the policy `base`
      3. ci         at least one check, and every check is `success`
      4. review     an APPROVED review by someone other than the author, on the current head SHA, with no later
                    CHANGES_REQUESTED from the same reviewer (skipped when policy `merge.review` is "none")
      5. paths      no changed file is restricted
      6. identity   the PR author is not the merger
    -> {"verdict": "merge" | "refuse", "reasons": [...], "evidence": {...}, "method": ..., "sha": head sha}.
    No policy, or an unknown head SHA, always refuses."""
    pr, task = pr or {}, task or {}
    if not policy:
        return {'verdict': 'refuse', 'reasons': ['no valid supervisor policy: nothing is merged'],
                'evidence': {}, 'method': None, 'sha': pr.get('head_sha')}
    merge = dict(MERGE_DEFAULTS, **(policy.get('merge') or {}))
    sha = pr.get('head_sha') or ''
    files = list(files if files is not None else pr.get('files') or [])
    author = pr.get('author') or ''
    reasons = []
    if not sha:
        reasons.append('the pull request has no head SHA to merge')
    if pr.get('state') != 'open' or pr.get('draft') or pr.get('merged') or task.get('merged_at'):
        reasons.append('the pull request is not open, is a draft, or is already merged')
    if pr.get('base') != policy['base']:
        reasons.append(f'the pull request targets {pr.get("base")!r}, not {policy["base"]!r}')
    bad = sorted(c.get('name', '') for c in checks or [] if c.get('state') != 'success')
    if not checks:
        reasons.append('no CI checks have run')
    elif bad:
        reasons.append('checks not green: ' + ', '.join(bad))
    approvals = []
    if merge['review'] == 'required':
        latest = {}
        for r in reviews or []:
            user = r.get('user') or ''
            if r.get('state') in ('APPROVED', 'CHANGES_REQUESTED', 'DISMISSED') and user != author:
                latest[user] = r
        approvals = sorted(u for u, r in latest.items()
                           if r['state'] == 'APPROVED' and r.get('commit_id') == sha)
        if not approvals:
            reasons.append('no current approving review from someone other than the author')
    hits = sorted(f for f in files if is_restricted(f, policy['restricted_paths']))
    if hits:
        reasons.append('the pull request touches restricted path(s): ' + ', '.join(hits))
    self_ok = merge.get('allow_self_merge', autonomy == 'auto')     # auto mode: the runner's own PRs may be merged
    if not author or not merger or (author == merger and not self_ok):
        reasons.append('the merger must be a different identity from the pull request author')
    evidence = {'head_sha': sha, 'base': pr.get('base'), 'author': author, 'merger': merger,
                'checks': {c.get('name', ''): c.get('state') for c in checks or []},
                'approvals': approvals, 'review': merge['review'], 'files': len(files), 'restricted': hits,
                'self_merge': bool(author) and author == merger and self_ok}
    return {'verdict': 'refuse' if reasons else 'merge', 'reasons': reasons, 'evidence': evidence,
            'method': merge['method'], 'sha': sha}


ORDER_CLOSED = ('done', 'rejected')


def order(tasks):
    """The queue order (decision 0010, step 3). Pure: tasks in, ranks out; it never reads prose.

    `tasks` are the state's task dicts (`number`, `status`, `priority`, `depends_on`, `created_at`). Tasks that are done
    or rejected are left out. The rest are sorted by, in this order:
      1. priority, lower first, none last  -- a person's priority is never crossed
      2. unblock count, higher first      -- how many other open tasks list this one in `depends_on`
      3. age, oldest `created_at` first
      4. number
    -> [{"number", "rank" (1, 2, 3, ...), "reason"}] best first."""
    open_tasks = [t for t in tasks or [] if t.get('status') not in ORDER_CLOSED]
    unblocks = {t['number']: 0 for t in open_tasks}
    for t in open_tasks:
        for dep in set(t.get('depends_on') or []):
            if dep in unblocks and dep != t['number']:
                unblocks[dep] += 1
    ranked = sorted(open_tasks, key=lambda t: (t.get('priority') is None, t.get('priority') or 0, -unblocks[t['number']],
                                               t.get('created_at') or '', t['number']))
    out = []
    for n, t in enumerate(ranked, 1):
        count = unblocks[t['number']]
        parts = ['priority %s' % t['priority'] if t.get('priority') is not None else 'no priority']
        if count:
            parts.append('unblocks %d task%s' % (count, '' if count == 1 else 's'))
        parts.append('created %s' % (t.get('created_at') or 'unknown'))
        out.append({'number': t['number'], 'rank': n, 'reason': ', '.join(parts)})
    return out
