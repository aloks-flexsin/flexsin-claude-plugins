"""
Central tasks from the plugin's side (decision record 0007, step 4). Needs the central service and a personal token
(sign in with /auto-runner:central): a task is someone's, and the service knows whose from the token.

    python autotasks.py next   [--project DIR]                      # claim my next task; print what to do (plan or build)
                                                                    # and download its screenshots (paths printed under
                                                                    # "Screenshots", in .auto/run/tasks/<N>/attachments/)
    python autotasks.py attachments N [--project DIR]               # download task N's screenshots again and print the
                                                                    # "Screenshots" block, without claiming anything
    python autotasks.py plan N --plan FILE --items FILE [--project DIR]   # post the plan of task N; it waits for approval
    python autotasks.py start N [--project DIR]                     # an approved task N -> .auto/pending/task-N-<brief>/
    python autotasks.py record --slug SLUG --title T --plan FILE --items FILE [--project DIR]
                                                                    # a task planned in the terminal, recorded as building
    python autotasks.py propose --title T --plan FILE --items FILE [--project DIR]
                                                                    # a task planned in the terminal, sent for approval
                                                                    # on the central page (plan_review, claimed here)
    python autotasks.py list   [--project DIR]                      # every task of the project and who works on it
    python autotasks.py decide N approve|changes|reject [--comment TEXT] [--project DIR]
                                                                    # decide on task N's waiting plan, as on its page
                                                                    # ("changes" needs --comment)

The claim of a task this computer took is kept in `.auto/run/tasks/<N>.json` (git-ignored). A request made from a task
carries `task.json`; when the runner adds that request to its queue it becomes `.auto/run/current-task.json`, and the
runner then beats the claim before every iteration (`beat`: a released or reassigned task stops the run, reason
`claim_lost`) and reports at the end (`finish`: done when the queue is empty after a clean run, else stopped with the
reason). Nothing here prints a token.
"""
import argparse
import importlib.util
import json
import os
import re
import sys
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


autocfg = _load('autorunner_cfg', 'autocfg.py')
autosafe = _load('autorunner_safe', 'autosafe.py')
autodeliver = _load('autorunner_deliver', 'autodeliver.py')

CURRENT = Path('run') / 'current-task.json'
CLAIMS = Path('run') / 'tasks'


class TaskError(RuntimeError):
    pass


def transport(project, env=None, send=None):
    """-> HttpTransport for this project with the personal token. TaskError when central is off or there is no
    personal token (a project token cannot take tasks: they are someone's)."""
    cfg = autocfg.load(project)
    if not autosafe.central_enabled(cfg):
        raise TaskError('this project is not connected to the central service: run /auto-runner:central first')
    token, _ = autosafe.central_token(cfg, env)
    if not token.startswith(autosafe.PERSONAL_TOKEN_PREFIX):
        raise TaskError('tasks need you signed in (a personal token): run /auto-runner:central and sign this computer in')
    return autodeliver.HttpTransport(cfg['central']['url'], token, send=send, project=cfg['central']['project'])


def _call(t, method, path, payload=None):
    try:
        return t.request(method, path, payload)
    except autodeliver.TransportRefused as e:
        raise TaskError(str(e)) from None


def _auto(project):
    return Path(project).resolve() / '.auto'


def _save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')


def _claim(project, number):
    try:
        return json.loads((_auto(project) / CLAIMS / f'{number}.json').read_text(encoding='utf-8'))['claim']
    except (OSError, ValueError, KeyError):
        raise TaskError(f'this computer holds no claim on {task_ref(number)}: take it with "next" first') from None


def runner_label(env=None):
    return autosafe.runner_name(env) or 'auto-runner'


def take_next(project, env=None, send=None, plans_only=False):
    """Claim my next task -> the reply ({'task', 'claim', 'action'} or {'task': None}); the claim is saved.
    `plans_only` asks for a task to plan, never one to build (the headroom pause, central task #34)."""
    body = {'runner': runner_label(env)}
    if plans_only:
        body['plans_only'] = True
    reply = _call(transport(project, env, send), 'POST', '/api/v1/tasks/next', body)
    task = reply.get('task')
    if task:
        _save(_auto(project) / CLAIMS / f'{task["number"]}.json',
              {'number': task['number'], 'claim': reply['claim'], 'title': task['title'], 'action': reply.get('action')})
    return reply


def reopen_build(project, number, env=None, send=None):
    """A build that failed before its run began: put the queued task back to building so `next` offers it again."""
    try:
        _call(transport(project, env, send), 'POST', f'/api/v1/tasks/{int(number)}/heartbeat',
              {'claim': _claim(project, number), 'state': 'building'})
    except Exception:
        pass                                            # best effort: the claim expires and the task is taken again


def check_claim(project, number, claim, env=None, send=None):
    """Is `claim` still this computer's hold on task `number`? -> 'ok' or 'lost' (409: released, reassigned or expired).
    Beats the task with state 'queued' (never 'building': the task stays Queued until its run begins). Any other refusal
    raises TaskError; an unreachable service raises TransportUnavailable."""
    try:
        transport(project, env, send).request('POST', f'/api/v1/tasks/{int(number)}/heartbeat',
                                              {'claim': claim, 'state': 'queued'})
    except autodeliver.TransportRefused as e:
        if getattr(e, 'status', None) == 409:
            return 'lost'
        raise TaskError(str(e)) from None
    return 'ok'


SAFE_CHARS = re.compile(r'[^A-Za-z0-9._-]')


def attachment_name(attachment_id, filename):
    """The local name of a screenshot: `<id>-<basename>`, every character outside letters, digits, `.`, `-` and `_`
    replaced by `_`, so it never leaves the folder (no `/` or `\\`, never `.` or `..`) and two screenshots of the same
    name do not collide. None when the id has nothing but dots and underscores."""
    safe_id = SAFE_CHARS.sub('_', str(attachment_id or ''))
    if not safe_id.strip('._'):
        return None
    base = str(filename or '').replace('\\', '/').rsplit('/', 1)[-1]
    return f'{safe_id}-{SAFE_CHARS.sub("_", base) or "screenshot"}'


def attachments_dir(project, number):
    return _auto(project) / CLAIMS / str(int(number)) / 'attachments'


def fetch_attachments(project, number, env=None, send=None):
    """Download task N's screenshots to `.auto/run/tasks/<N>/attachments/<id>-<basename>` -> (paths, problems).
    A file already there is not downloaded again; a failed download is named in `problems` and never stops `next`."""
    t = transport(project, env, send)
    listed = _call(t, 'GET', f'/api/v1/tasks/{int(number)}')['task'].get('attachments') or []
    folder = attachments_dir(project, number)
    paths, problems = [], []
    for item in listed:
        name = attachment_name(item.get('id') if isinstance(item, dict) else None,
                               item.get('filename') if isinstance(item, dict) else None)
        if name is None:
            problems.append('a screenshot without an id was skipped')
            continue
        path = folder / name
        if path.resolve().parent != folder.resolve():   # cannot happen with attachment_name; never write outside
            problems.append(f'{name}: skipped, not inside the attachments folder')
            continue
        if not path.exists():
            try:
                data = t.fetch(f'/api/v1/tasks/{int(number)}/attachments/{SAFE_CHARS.sub("_", str(item["id"]))}')
            except (RuntimeError, ConnectionError) as e:   # TransportRefused / TransportUnavailable
                problems.append(f'{item.get("filename") or name}: could not download ({e})')
                continue
            folder.mkdir(parents=True, exist_ok=True)
            partial = folder / f'.{name}.part'          # a half-written file is never taken as downloaded
            partial.write_bytes(data)
            partial.replace(path)
        paths.append(path)
    return paths, problems


def post_plan(project, number, plan_text, items_text, env=None, send=None, facts=None):
    body = {'claim': _claim(project, number), 'plan': plan_text, 'items': items_text}
    if facts:
        body['facts'] = facts                       # what planning cost (central task #34)
    return _call(transport(project, env, send), 'POST', f'/api/v1/tasks/{int(number)}/plan', body)['task']


def whole_words(slug, limit):
    """A dashed slug cut to at most `limit` characters at the last '-' (one long word is cut at the limit)."""
    if len(slug) <= limit:
        return slug.strip('-')
    cut = slug[:limit]
    if slug[limit] != '-' and '-' in cut:
        cut = cut[:cut.rindex('-')]
    return cut.strip('-')


def brief(title):
    return whole_words(re.sub(r'[^a-z0-9]+', '-', (title or '').lower()).strip('-'), 30) or 'task'


def start(project, number, env=None, send=None):
    """An approved task this computer claimed -> its request folder slug: `.auto/pending/task-<N>-<brief>/` with the
    approved items, the plan and task.json, ready for `auto_run.py --enqueue <slug>`."""
    claim = _claim(project, number)
    task = _call(transport(project, env, send), 'GET', f'/api/v1/tasks/{int(number)}')['task']
    if task['status'] not in ('building', 'queued') or not task['items'].strip():
        raise TaskError(f'{task_ref(number)} is {task["status"]}, not approved for building')
    slug = f'task-{int(number)}-{brief(task["title"])}'
    folder = _auto(project) / 'pending' / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'items.md').write_text(task['items'].rstrip() + '\n', encoding='utf-8')
    (folder / 'plan.md').write_text(task['plan'].rstrip() + '\n', encoding='utf-8')
    data = {'number': int(number), 'claim': claim}
    for key in ('branch', 'pr_url'):                    # an earlier run's pushed work: this run continues it
        if isinstance(task.get(key), str) and task[key].strip():
            data[key] = task[key].strip()
    _save(folder / 'task.json', data)
    _call(transport(project, env, send), 'POST', f'/api/v1/tasks/{int(number)}/heartbeat',
          {'claim': claim, 'state': 'queued'})          # the request waits for its run: the page says Queued
    return slug


def record(project, slug, title, plan_text, items_text, env=None, send=None):
    """A task planned and approved in the terminal: recorded on the service as building, claimed by this runner, and
    tied to the request folder `.auto/pending/<slug>` (task.json) -> its number."""
    reply = _call(transport(project, env, send), 'POST', '/api/v1/tasks',
                  {'runner': runner_label(env), 'title': title, 'plan': plan_text, 'items': items_text})
    number = reply['task']['number']
    _save(_auto(project) / 'pending' / slug / 'task.json', {'number': number, 'claim': reply['claim']})
    return number


def propose(project, title, plan_text, items_text, env=None, send=None):
    """A task planned in the terminal, sent for approval on the central page: recorded as plan_review, claimed by this
    runner (the claim is saved like one taken with `next`) -> its number. Once approved, `next` hands it back to build."""
    if not plan_text.strip() or not items_text.strip():
        raise TaskError('propose needs the plan (--plan FILE) and its queue items (--items FILE)')
    reply = _call(transport(project, env, send), 'POST', '/api/v1/tasks',
                  {'runner': runner_label(env), 'title': title, 'plan': plan_text, 'items': items_text,
                   'approval': 'page'})
    task = reply['task']
    _save(_auto(project) / CLAIMS / f'{task["number"]}.json',
          {'number': task['number'], 'claim': reply['claim'], 'title': task['title'], 'action': 'plan'})
    return task['number']


def add(project, title, description='', pool=False, env=None, send=None, follow_up_of=None, depends_on=None):
    """An open task for this person, or for the project's pool (`pool`), to be planned by a runner later
    (/auto-runner:add; decision record 0012). `follow_up_of` is a task number and `depends_on` a list of them; the
    service checks that they are tasks of this project. -> its number."""
    if not title.strip():
        raise TaskError('add needs a title (--title)')
    body = {'title': title, 'description': description, 'approval': 'open', 'pool': bool(pool)}
    if follow_up_of is not None:
        body['follow_up_of'] = int(follow_up_of)
    if depends_on:
        body['depends_on'] = [int(n) for n in depends_on]
    reply = _call(transport(project, env, send), 'POST', '/api/v1/tasks', body)
    return reply['task']['number']


def task_ref(n):
    """How a task is named for people: 31 -> "T-31" (the API and slugs keep the bare number)."""
    return f'T-{int(n)}'


def parse_task_ref(text):
    """A task number from "T-31", "t-31", "#31" or "31" -> int, or None when it is not one."""
    body = str(text if text is not None else '').strip()
    if body[:1] == '#':
        body = body[1:]
    elif body[:2].lower() == 't-':
        body = body[2:]
    body = body.strip()
    return int(body) if body.isascii() and body.isdigit() else None


def _number_arg(text):
    n = parse_task_ref(text)
    if n is None:
        raise argparse.ArgumentTypeError(f'{text!r} is not a task number (use T-12, #12 or 12)')
    return n


def parse_numbers(text):
    """'4,5', '#4, 5' or 'T-4, T-5' -> [4, 5]; TaskError for anything that is not a task number."""
    parts = [p.strip() for p in (text or '').split(',') if p.strip()]
    numbers = [parse_task_ref(p) for p in parts]
    if any(n is None for n in numbers):
        raise TaskError(f'--depends-on takes task numbers such as T-4,T-5, not {text!r}')
    return numbers


def set_manual(project, number, on, env=None, send=None):
    """Mark task `number` manual (a person decides its plan) or back to the project's mode. -> the task."""
    return _call(transport(project, env, send), 'POST', f'/api/v1/tasks/{int(number)}/manual', {'manual': bool(on)})['task']


def listing(project, env=None, send=None):
    return _call(transport(project, env, send), 'GET', '/api/v1/tasks')['tasks']


DECISIONS = {'approve': 'approved', 'changes': 'changes requested', 'reject': 'rejected'}


def decide(project, number, decision, comment='', env=None, send=None):
    """Decide on task `number`'s waiting plan as the signed-in person, with the task page's rules (the assignee or a
    manager and above; `changes` needs a comment; the service refuses otherwise) -> the task as the service returns it."""
    if decision not in DECISIONS:
        raise TaskError('the decision is approve, changes or reject')
    return _call(transport(project, env, send), 'POST', f'/api/v1/tasks/{number}/decide',
                 {'decision': decision, 'comment': comment or ''})['task']


SHOWN = {'plan_review': 'waiting for approval', 'changes_requested': 'changes requested',
         'approved': 'approved, waiting to be built'}


def line(task):
    """One task as `list` prints it."""
    who = f' (worked by {task["runner"]})' if task.get('runner') else ''
    status = SHOWN.get(task['status'], task['status'])
    return f'{task_ref(task["number"])} [{status}] {task["title"]} - {task["assignee"]}{who}'


# ---------- used by the runner ----------

def adopt(auto_dir, request_dir, items=None):
    """The runner adds a request to its queue: a task.json in it becomes the run's current task. `items`, the request's
    item IDs, is kept with it as `items`: the run's scope (it works, finishes and reports on those items only)."""
    src = Path(request_dir) / 'task.json'
    if src.exists():
        data = json.loads(src.read_text(encoding='utf-8'))
        if items:
            data['items'] = list(items)
        _save(Path(auto_dir) / CURRENT, data)


def run_task(auto_dir, request_dir, new_branch):
    """The central task a run is about to work on, known before it starts -> its number or None: the request it takes
    on a new branch (its task.json), else the task the branch is already working on."""
    if new_branch and request_dir is not None:
        try:
            number = json.loads((Path(request_dir) / 'task.json').read_text(encoding='utf-8')).get('number')
            return number if isinstance(number, int) else None
        except (OSError, ValueError, AttributeError):
            return None
    task = current(auto_dir)
    return task['number'] if task else None


def current(auto_dir):
    """The run's current task ({'number', 'claim', ...}) or None. When `next` has since re-claimed the task (a resumed
    run gets a new claim, saved in `run/tasks/<N>.json`), that newest claim wins and `current-task.json` is rewritten
    with it, so `beat` and `finish` do not send a stale claim. No `current-task.json` means no current task."""
    try:
        data = json.loads((Path(auto_dir) / CURRENT).read_text(encoding='utf-8'))
        if not (isinstance(data.get('number'), int) and data.get('claim')):
            return None
    except (OSError, ValueError, AttributeError):
        return None
    try:
        newest = json.loads((Path(auto_dir) / CLAIMS / f'{data["number"]}.json').read_text(encoding='utf-8')).get('claim')
    except (OSError, ValueError, AttributeError):
        newest = None
    if isinstance(newest, str) and newest and newest != data['claim']:
        data = {**data, 'claim': newest}
        _save(Path(auto_dir) / CURRENT, data)
    return data


def error_route(path):
    """The request path for an error report: no query string, and each all-digit segment (a task number) as `N`, so
    `/api/v1/tasks/12/heartbeat?project=x` -> `/api/v1/tasks/N/heartbeat`."""
    return re.sub(r'(?<=/)\d+(?=/|$)', 'N', str(path).split('?', 1)[0])


def _report(on_error, e, path):
    """Tell `on_error(status, route)` about a failed call: status the HTTP code, or None when nothing answered."""
    if on_error is not None:
        status = getattr(e, 'status', None)
        on_error(status if isinstance(status, int) else None, error_route(path))


def beat(t, auto_dir, state=None, on_error=None, progress=None):
    """-> 'none' (no current task), 'ok', 'lost' (released, reassigned or expired: stop) or 'unavailable'.
    `state` ('queued' or 'building') is sent along when given, so the task page says what the claim is doing.
    `progress` ({item, phase, step, step_at}, task #37) is the run's latest live step for the task page.
    `on_error(status, route)`, when given, is called on every failed call (a 409 included)."""
    task = current(auto_dir)
    if task is None:
        return 'none'
    path = f'/api/v1/tasks/{task["number"]}/heartbeat'
    try:
        t.request('POST', path, {'claim': task['claim'], **({'state': state} if state else {}),
                                 **({'progress': progress} if progress else {})})
        return 'ok'
    except (RuntimeError, ConnectionError) as e:        # TransportRefused / TransportUnavailable, whichever module copy
        _report(on_error, e, path)
        if getattr(e, 'status', None) == 409:
            (Path(auto_dir) / CURRENT).unlink(missing_ok=True)
            return 'lost'
        return 'unavailable'


def wait_note(t, request_dir, note, on_error=None):
    """A request left waiting for a merge: tell the service why, on the request's own task (its task.json), which stays
    queued and keeps its claim. Best effort: no task.json, a refusal or an unreachable service changes nothing -> bool.
    `on_error(status, route)`, when given, is called when the service refused the note or could not be reached."""
    try:
        data = json.loads((Path(request_dir) / 'task.json').read_text(encoding='utf-8'))
        if not (isinstance(data.get('number'), int) and data.get('claim')):
            return False
    except (OSError, ValueError, AttributeError):
        return False
    path = f'/api/v1/tasks/{data["number"]}/heartbeat'
    try:
        t.request('POST', path, {'claim': data['claim'], 'state': 'queued', 'note': note[:300]})
        return True
    except (RuntimeError, ConnectionError) as e:        # TransportRefused / TransportUnavailable, whichever module copy
        _report(on_error, e, path)
        return False


TOKEN_KEYS = ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens')
_CLI_TOKENS = (('input_tokens', 'input_tokens'), ('output_tokens', 'output_tokens'),
               ('cache_read_tokens', 'cache_read_input_tokens'), ('cache_write_tokens', 'cache_creation_input_tokens'))


def parse_tokens(output):
    """The tokens of a `claude -p` call from the `usage` of its JSON result line (the line with total_cost_usd) ->
    {input_tokens, output_tokens, cache_read_tokens, cache_write_tokens}, or None when the CLI reported none. Never
    estimated."""
    for line in reversed((output or '').splitlines()):
        line = line.strip()
        if not (line.startswith('{') and 'total_cost_usd' in line):
            continue
        try:
            usage = json.loads(line).get('usage')
        except (ValueError, AttributeError):
            continue
        if not isinstance(usage, dict):
            return None
        out = {}
        for key, cli in _CLI_TOKENS:
            v = usage.get(cli)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                out[key] = v
        return out or None
    return None


def _five_hour(entry):
    usage = entry.get('plan_usage') if isinstance(entry, dict) else None
    w = usage.get('five_hour') if isinstance(usage, dict) else None
    u = w.get('utilization') if isinstance(w, dict) else None
    return (float(u), w.get('resets_at')) if isinstance(u, (int, float)) and not isinstance(u, bool) else None


def cost_facts(entries, attempts=None, baseline=None):
    """What a run or a plan cost (central task #34) from its `.auto/runs.jsonl` lines (or the planner's calls, in the
    same shape) -> {cost_usd, duration_s, attempts, window_points}, plus the TOKEN_KEYS summed over the lines that carry
    `tokens` (left out when none does). `window_points` is the 5-hour utilization of the last
    line minus that of the first, in percentage points, floored at 0; the newest line before the run (`baseline`) is
    the start instead when it is of the same 5-hour window. None when no line has usage."""
    entries = [e for e in entries if isinstance(e, dict)]

    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
    fives = [f for f in map(_five_hour, entries) if f]
    points = None
    if fives:
        start = fives[0]
        before = _five_hour(baseline) if baseline else None
        if before and before[1] == fives[0][1]:
            start = before
        points = round(max(0.0, (fives[-1][0] - start[0]) * 100), 1)
    out = {'cost_usd': round(sum(num(e.get('cost_usd')) for e in entries), 4),
           'duration_s': round(sum(num(e.get('duration_s')) for e in entries), 1),
           'attempts': len(entries) if attempts is None else attempts, 'window_points': points}
    counted = [e['tokens'] for e in entries if isinstance(e.get('tokens'), dict)]
    if counted:                         # the timesheet's tokens (central timesheet.py); left out when no call reported any
        for key in TOKEN_KEYS:
            out[key] = int(sum(num(t.get(key)) for t in counted))
    return out


def runs_lines(auto_dir):
    """The parsed lines of `.auto/runs.jsonl` (unreadable lines skipped)."""
    try:
        text = (Path(auto_dir) / 'runs.jsonl').read_text(encoding='utf-8')
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            out.append(None)
    return out


def finish(t, auto_dir, done, branch, pr_url, note, on_error=None, facts=None):
    """Report the end of a run on the current task -> a line to say, or None. Done clears the current task.
    `on_error(status, route)`, when given, is called when the report failed. `facts` (what the run cost, central task
    #34) is sent with the report when given."""
    task = current(auto_dir)
    if task is None:
        return None
    path = f'/api/v1/tasks/{task["number"]}/report'
    body = {'claim': task['claim'], 'result': 'done' if done else 'stopped', 'branch': branch, 'pr_url': pr_url,
            'note': note}
    if facts:
        body['facts'] = facts
    try:
        t.request('POST', path, body)
    except (RuntimeError, ConnectionError) as e:        # TransportRefused / TransportUnavailable, whichever module copy
        _report(on_error, e, path)
        if getattr(e, 'status', None) == 409:
            (Path(auto_dir) / CURRENT).unlink(missing_ok=True)
        return f'{task_ref(task["number"])}: could not report to the central service ({e})'
    if done:
        (Path(auto_dir) / CURRENT).unlink(missing_ok=True)
        return f'{task_ref(task["number"])} reported done'
    return f'{task_ref(task["number"])} reported stopped ({note})'


def print_screenshots(paths, problems):
    """Print the `--- Screenshots ---` block of `next` and `attachments`; nothing when there is nothing to say.
    It neither catches nor raises."""
    if paths or problems:
        print('--- Screenshots ---')
        for p in paths:
            print(p)
        for p in problems:
            print(f'Not downloaded: {p}')
        print()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=('next', 'attachments', 'plan', 'start', 'record', 'propose', 'list', 'decide', 'add',
                                    'manual'))
    ap.add_argument('number', nargs='?', type=_number_arg)
    ap.add_argument('decision', nargs='?', choices=(*DECISIONS, 'on', 'off'))
    ap.add_argument('--description-file', default='')
    ap.add_argument('--pool', action='store_true', help='add: put the task in the pool instead of taking it yourself')
    ap.add_argument('--follow-up-of', type=_number_arg, default=None, help='add: the number of the task this one follows up')
    ap.add_argument('--depends-on', default='', help='add: task numbers this one waits for, e.g. 4,5')
    ap.add_argument('--comment', default='')
    ap.add_argument('--project', default=os.environ.get('CLAUDE_PROJECT_DIR') or '.')
    ap.add_argument('--plan', default='')
    ap.add_argument('--items', default='')
    ap.add_argument('--slug', default='')
    ap.add_argument('--title', default='')
    a = ap.parse_args(argv)
    if a.cmd == 'decide' and (a.number is None or a.decision is None):
        ap.error('decide needs the task number and approve, changes or reject')
    if a.cmd == 'decide' and a.decision not in DECISIONS:
        ap.error('decide takes approve, changes or reject')
    if a.cmd == 'manual' and (a.number is None or a.decision not in ('on', 'off')):
        ap.error('manual needs the task number and on or off')
    if a.cmd == 'attachments' and a.number is None:
        ap.error('attachments needs the task number')
    read = lambda p: Path(p).read_text(encoding='utf-8') if p else ''   # noqa: E731
    try:
        if a.cmd == 'next':
            reply = take_next(a.project)
            task = reply.get('task')
            if not task:
                print('No task waiting for you in this project. Add one on the central page (Tasks) or give /auto-runner:auto a task.')
                return 0
            print(f'{task_ref(task["number"])}: {task["title"]}\nAction: {reply["action"]}\n')
            for key in ('description', 'comment', 'plan', 'items'):
                if task.get(key):
                    print(f'--- {key} ---\n{task[key]}\n')
            try:
                paths, problems = fetch_attachments(a.project, task['number'])
            except (TaskError, autodeliver.TransportUnavailable, OSError) as e:
                paths, problems = [], [f'could not list them ({e})']
            print_screenshots(paths, problems)
        elif a.cmd == 'attachments':
            print_screenshots(*fetch_attachments(a.project, a.number))
        elif a.cmd == 'plan':
            task = post_plan(a.project, a.number, read(a.plan), read(a.items))
            print(f'{task_ref(task["number"])}: the plan waits for approval on the central page (Tasks).')
        elif a.cmd == 'start':
            print(start(a.project, a.number))
        elif a.cmd == 'record':
            print(f'Recorded as {task_ref(record(a.project, a.slug, a.title, read(a.plan), read(a.items)))}.')
        elif a.cmd == 'propose':
            n = propose(a.project, a.title, read(a.plan), read(a.items))
            print(f'{task_ref(n)}: the plan waits for approval on the central page (Tasks); once approved, '
                  f'"autotasks.py next" hands it back to build.')
        elif a.cmd == 'add':
            n = add(a.project, a.title, read(a.description_file), a.pool, follow_up_of=a.follow_up_of,
                    depends_on=parse_numbers(a.depends_on))
            print(f'{task_ref(n)}: added {"to the pool" if a.pool else "for you"}; a runner plans it next'
                  ' (in auto mode the plan is approved and built without waiting for a person).')
        elif a.cmd == 'manual':
            task = set_manual(a.project, a.number, a.decision == 'on')
            print(f'{task_ref(task["number"])}: ' + ('manual: a person decides its plan.' if task.get('manual')
                                               else 'decided like the rest of the project.'))
        elif a.cmd == 'decide':
            task = decide(a.project, a.number, a.decision, a.comment)
            print(f'{task_ref(task["number"])}: {DECISIONS[a.decision]}')
        else:
            for t in listing(a.project):
                print(line(t))
    except (TaskError, autodeliver.TransportUnavailable, OSError) as e:
        print(f'Not done: {e}')
        return 1
    return 0


if __name__ == '__main__':
    autosafe.utf8_console()
    sys.exit(main())
