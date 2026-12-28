"""
The unattended runner and workflows (decision record 0018). Pure decisions and parsers, standard library only; auto_run.py
does the launching.

A workflow is used for an item only when ALL of these hold:
  * the project's config turns `workflows.enabled` on (off by default);
  * workflows are available to the child (`CLAUDE_CODE_DISABLE_WORKFLOWS` and the `disableWorkflows` setting are not set);
  * the item's approved plan has a real `## Workflow plan` (not absent, not `No workflow.`), read with the plan gate's
    own parser (`autogates.workflow_numbers`);
  * the plan's Agents and Budget are within the config caps (`max_agents`, `max_usd`).
Otherwise the item runs the old way, and when a plan asked for a workflow and could not have one, the runner records a
`gate_stop` friction naming why (`workflow_over_cap`, `workflow_disabled`, `workflow_plan_unreadable`, ...).

The plan text only ever supplies two numbers and the stage list for the prompt; it never decides a permission. The allow
rules come from the config's `allow` list intersected with the workflows the plugin ships.
"""
import json
import os
import re
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SHIPPED_DIR = PLUGIN_ROOT / 'workflows'
DISABLE_ENV = 'CLAUDE_CODE_DISABLE_WORKFLOWS'
CONCURRENT_ENV = 'CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS'
WORKTREES_REL = '.claude/worktrees'            # where isolated agent worktrees of a workflow live, inside the item worktree
TIMEOUT_MARK = '--- auto-runner-timeout ---'  # the line run_claude appends when it stopped the agent for running too long
CLAIM_RENEW_SECONDS = 600                      # renew the item's central claim this often while the agent runs (a claim lasts 2 h)
_TRUE = ('1', 'true', 'yes', 'on')
_AGENT_ID = re.compile(r'^[A-Za-z0-9_.-]{4,80}$')
_NAME = re.compile(r'^(?:[A-Za-z0-9_.-]+:)?([A-Za-z][A-Za-z0-9_-]*)$')


def plugin_name():
    """The plugin's own name as Claude Code namespaces its workflows (`<plugin>:<workflow>`), from its manifest."""
    try:
        name = json.loads((PLUGIN_ROOT / '.claude-plugin' / 'plugin.json').read_text(encoding='utf-8')).get('name')
    except (OSError, ValueError, AttributeError):
        name = None
    return name if isinstance(name, str) and re.match(r'^[A-Za-z0-9_-]{1,40}$', name) else 'auto-runner'


def shipped():
    """-> the workflow names the plugin ships (the file names under workflows/)."""
    try:
        return sorted(p.stem for p in SHIPPED_DIR.glob('*.js'))
    except OSError:
        return []


def full_name(name):
    return f'{plugin_name()}:{name}'


def allowed_names(wcfg):
    """-> the workflows an item may run: the config's `allow` that the plugin really ships, in the config's order."""
    have = set(shipped())
    return [n for n in wcfg['allow'] if n in have]


def allow_rules(wcfg):
    """-> the `--allowedTools` entries for the allowed workflows, in the one syntax verified by trial (claude 2.1.347):
    `Workflow(<plugin>:<name>)`. Never a bare `Workflow` or a wildcard: those were not tried (decision record 0018)."""
    return [f'Workflow({full_name(n)})' for n in allowed_names(wcfg)]


def child_env(wcfg):
    """-> the extra environment for an item's agent: how many workflow agents run at once."""
    return {CONCURRENT_ENV: str(int(wcfg['max_concurrent']))}


def _settings_disable(paths):
    for p in paths:
        try:
            data = json.loads(Path(p).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get('disableWorkflows') is True:
            return str(p)
    return None


def unavailable(project, env=None, home=None):
    """-> why workflows cannot run in the child ('' when nothing says so): the kill-switch variable, or `disableWorkflows`
    in a project or user settings file. Managed settings are not read (unverified)."""
    env = os.environ if env is None else env
    if str(env.get(DISABLE_ENV, '')).strip().lower() in _TRUE:
        return DISABLE_ENV
    home = Path(home) if home else Path(env.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
    found = _settings_disable([Path(project) / '.claude' / 'settings.json', Path(project) / '.claude' / 'settings.local.json',
                               home / 'settings.json'])
    return 'disableWorkflows' if found else ''


def decide(wcfg, plan_text, gates, blocked_by=''):
    """-> {'enabled', 'why', 'agents', 'budget', 'stages', 'allow', 'rules', 'env'}. `wcfg` is autocfg.workflows(cfg),
    `plan_text` the item's approved plan ('' or None when none is found), `gates` the autogates module, `blocked_by` the
    reason `unavailable` gave. `why` is '' when workflows are simply not in play (config off, or the plan wants none) and
    a fixed word when a plan wanted one and could not have it (the caller records a friction):
    over_cap, plan_unreadable, disabled, none_allowed."""
    off = {'enabled': False, 'why': '', 'agents': None, 'budget': None, 'stages': '', 'allow': [], 'rules': [], 'env': {}}
    if not wcfg['enabled'] or not plan_text:
        return off
    kind, _found = gates.workflow_parse(plan_text)
    if kind in ('absent', 'none'):
        return off
    numbers = gates.workflow_numbers(plan_text)
    if numbers is None:
        return {**off, 'why': 'plan_unreadable'}
    if numbers['agents'] > wcfg['max_agents'] or numbers['budget'] > wcfg['max_usd']:
        return {**off, 'why': 'over_cap'}
    if blocked_by:
        return {**off, 'why': 'disabled'}
    names = allowed_names(wcfg)
    if not names:
        return {**off, 'why': 'none_allowed'}
    return {'enabled': True, 'why': '', 'agents': max(1, int(min(numbers['agents'], wcfg['max_agents']))),
            'budget': min(numbers['budget'], float(wcfg['max_usd'])), 'stages': numbers['stages'],
            'allow': names, 'rules': allow_rules(wcfg), 'env': child_env(wcfg)}


def prompt_block(wf, wcfg):
    """The short block added to the implementer's prompt for an item that runs with workflows."""
    names = ', '.join(f'`{full_name(n)}`' for n in wf['allow'])
    return (
        'Workflows are enabled for this item: its approved plan has a "Workflow plan". Run the stages that plan lists '
        f'by calling the Workflow tool with one of these names: {names}. The `ultracode` keyword does nothing here, so '
        'name the workflow in the tool call. Run ONE stage at a time: wait for it to finish and read its result before '
        'the next (a workflow cannot ask a question while it runs). Pass '
        f'`max_agents: {wf["agents"]}` in its args: the script refuses to start when it would need more.\n'
        f'Limits for the whole item: at most {wf["agents"]} agent() calls in total, {wcfg["max_concurrent"]} agents at a '
        f'time, ${wf["budget"]:g} spent; stop launching stages when you are near them.\n'
        'Guard rails: you, this session, merge the slice branches the implement stage returns, run the tests yourself and '
        'make the ONE commit for the item (with the usual trailers). Subagents never commit the item, never push, never '
        'merge and never call central tools. Never push anything yourself either. If the Workflow tool is refused or '
        'missing, build the item the usual way without it and say so in your report.')


def hide_worktrees(wt):
    """Add the workflow's agent worktrees (`.claude/worktrees/`, untracked, inside the item worktree) to the worktree's
    `info/exclude`, so `git status` and `git add -A` never see them. Idempotent. -> True when the file was written."""
    import subprocess
    r = subprocess.run(['git', '-C', str(wt), 'rev-parse', '--git-path', 'info/exclude'], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        return False
    path = Path(r.stdout.strip())
    path = path if path.is_absolute() else Path(wt) / path
    line = f'/{WORKTREES_REL}/'
    try:
        text = path.read_text(encoding='utf-8') if path.exists() else ''
        if line in text.splitlines():
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + ('' if not text or text.endswith('\n') else '\n') + line + '\n', encoding='utf-8')
        return True
    except OSError:
        return False


def prune_worktrees(wt):
    """After an item's agent ran with workflows: remove the agent worktrees under `.claude/worktrees/` whose branch is
    merged into the item's HEAD and have no uncommitted changes (a dirty or locked one is kept), delete those branches (`git branch -d`
    refuses unmerged ones) and run `git worktree prune`. Worktrees holding unmerged work stay. -> (removed, kept) lists
    of paths relative to the item worktree."""
    import subprocess

    def git(*args):
        return subprocess.run(['git', '-C', str(wt), *args], capture_output=True, text=True, encoding='utf-8',
                              errors='replace')
    root = (Path(wt) / WORKTREES_REL).resolve()
    listing = git('worktree', 'list', '--porcelain').stdout
    removed, kept = [], []
    for block in listing.split('\n\n'):
        fields = dict(line.split(' ', 1) for line in block.splitlines() if ' ' in line)
        path = fields.get('worktree')
        if not path:
            continue
        try:
            rel = Path(path).resolve().relative_to(root)
        except ValueError:
            continue                                            # the item worktree itself, or another one
        shown = f'{WORKTREES_REL}/{rel.as_posix()}'
        branch = (fields.get('branch') or '').replace('refs/heads/', '', 1)
        tip = branch or fields.get('HEAD') or ''                # a detached worktree is judged by its commit
        merged = bool(tip) and git('merge-base', '--is-ancestor', tip, 'HEAD').returncode == 0
        if not merged:
            kept.append(shown)
            continue
        if git('worktree', 'remove', path).returncode != 0:
            kept.append(shown)
            continue
        if branch:
            git('branch', '-d', branch)
        removed.append(shown)
    git('worktree', 'prune')
    return removed, kept


def _lines(output):
    for line in (output or '').splitlines():
        line = line.strip()
        if line.startswith('{'):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


def stream_stages(output):
    """-> one record per Workflow tool call in a `claude -p --output-format stream-json` transcript:
    {'name': <workflow name without the plugin prefix>, 'denied': bool}. `denied` is true when the final result lists that
    call in its `permission_denials` (the CLI does not error then: the result looks like a success). Calls whose name is
    not a plain word are ignored, so project text never reaches an event."""
    calls, denied_ids = [], set()
    for obj in _lines(output):
        if obj.get('type') == 'assistant' and isinstance(obj.get('message'), dict):
            for part in obj['message'].get('content') or []:
                if isinstance(part, dict) and part.get('type') == 'tool_use' and part.get('name') == 'Workflow':
                    args = part.get('input') if isinstance(part.get('input'), dict) else {}
                    m = _NAME.match(str(args.get('name', '')))
                    if m:
                        calls.append((part.get('id'), m.group(1)))
        elif obj.get('type') == 'result' and isinstance(obj.get('permission_denials'), list):
            denied_ids = {d.get('tool_use_id') for d in obj['permission_denials']
                          if isinstance(d, dict) and d.get('tool_name') == 'Workflow'}
    return [{'name': n, 'denied': i in denied_ids} for i, n in calls]


def agents_seen(output):
    """-> the number of distinct subagents the stream names (`agent_id` on its events), or None when it names none. Best
    effort: the probe saw `agent_id` on permission events only (decision record 0018), so this may undercount."""
    ids = {obj['agent_id'] for obj in _lines(output) if isinstance(obj.get('agent_id'), str) and _AGENT_ID.match(obj['agent_id'])}
    return len(ids) or None


def stage_details(output, wf, wcfg):
    """-> the `workflow_stage` event details for an item's attempt (decision record 0018), one per Workflow call."""
    seen = agents_seen(output)
    return [{'name': s['name'], 'denied': s['denied'], 'agents_seen': seen, 'max_agents': wf['agents'],
             'max_usd': wf['budget'], 'max_concurrent': int(wcfg['max_concurrent'])} for s in stream_stages(output)]


def tool_listed(output):
    """-> True/False whether the stream's init event lists a `Workflow` tool, None when there is no init event."""
    for obj in _lines(output):
        if obj.get('type') == 'system' and obj.get('subtype') == 'init' and isinstance(obj.get('tools'), list):
            return 'Workflow' in obj['tools']
    return None


def timed_out(output):
    """True when run_claude stopped the agent for running longer than its timeout."""
    return any(line.strip() == TIMEOUT_MARK for line in (output or '').splitlines() if not line.lstrip().startswith('{'))
