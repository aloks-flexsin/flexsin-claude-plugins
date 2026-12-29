"""
Config loader for the auto-runner plugin (stdlib only).

The project file is `.claude/auto.json`; every key is optional and a missing file means all defaults:

    test_command     command that proves the suite is green ('' = none; then check_only must be true to run)
    item_test_command  command that tests one item's own test files ('' = `test_command + ' {tests}'` for a pytest
                     test_command, else always run test_command; 'off' = always run test_command); `{tests}` is replaced
                     by the quoted paths, or they are appended when it has no `{tests}`
    check_only       true = no tests exist; every status and log then says "unverified: no tests"
    queue_file       the one file a person reads (default .auto/queue.md)
    rules_files      files the agent must read first (none assumed; list them)
    share_dirs       folders linked into the worktree instead of copied (a venv, node_modules)
    worktree_suffix  worktree folder = <project folder name><suffix> next to the project (default -auto)
    base_branch      branch the worktree starts from ('' = detect)
    branch_prefix    deprecated, ignored since 0.14.0 (run branches are <user>/<account>-claude-auto-runner/<type>/<brief>)
    commit_trailer   line added to each commit message ('' = none)
    enforce_runner   true = the PreToolUse guard (autohook.py guard) blocks edits in the main checkout (default false)
    autonomy         "auto" (default) or "manual". In auto mode the Supervisor decides instead of escalating: it approves
                     plans whose "Needs a person" is not empty (recording the open points as decided) and may merge pull
                     requests the merging identity opened; "manual" keeps every person-in-the-loop step (autogates)

Schema v2 adds optional sections (objects; each nested key optional, unknown nested keys and wrong types fail naming
`section.key`). They are parsed and validated only: a section is in the loaded dict only when the file sets it, so a
config with only the old keys loads exactly as before. Read them with `section(cfg, name)`.

    models   role -> model alias or name (implementer, planner, plan_reviewer, work_reviewer, tester, scribe)
    lanes    protected / sandbox branch patterns, deploy_command (nothing acts on lanes yet)
    review   model, max_plan_revisions, max_fix_rounds, max_budget_usd
    budgets  iteration_usd, run_usd, max_iterations
    docs     adr_dir, required (files a run must keep up to date), map (the doc map autodocs.py reads;
             default docs/doc-map.json, read it with `docs_map(cfg)`), check (false turns the runner's docs gate
             off; default on, and the gate runs only when the map file exists; read it with `docs_check(cfg)`)
    central  enabled, url, project, token_env (never a token: secrets do not belong in this file)
    publish  push, pull_request, remote (default origin): after a run that ends cleanly the runner (not the agent) pushes its
             own run branch, never the base or a `lanes.protected` branch and never with force, and may open a pull
             request with `gh`; merging stays with a person (auto_run.publish, autosafe.publish_problems)
    principles  enabled (default true), file (default: the plugin's docs/engineering-principles.md), require_slices
             (default true while enabled: every new queue item needs a `*Slice:*` line). Read them with `principles(cfg)`.
    safety   allow_env_read (true drops the `.env` read rules from what init writes and preflight demands; default false);
             git_guard (false turns off the hook that blocks force pushes, branch deletion and ruleset changes; default on)
    env_files (top level) gitignored files such as `.env` copied into the worktree at the start of a run, so tests and the
             app use the real configuration; their values are redacted from logs and events (autosafe.env_file_problems)
    locks    path, stale_after_minutes
    acceptance  browser: enabled, base_url, command, headless, exploratory,
                         accounts: method (seed_command | signup), seed_command
                (nested objects are checked the same way, naming the full path such as `acceptance.browser.accounts.method`;
                a set base_url must pass `autobrowser.check_base_url`, which preflight checks)
    changelog   enabled, file, versioning (semver); defaults off, CHANGELOG.md, semver (read them with `changelog(cfg)`).
                When on, queue items need a `*Kind:*` line and the prompt asks for one change sentence per item.
    sandbox     enabled (default true), required (default false), allowed_domains (default the git host and package
                registries); read them with `sandbox(cfg)`. Where Claude Code's sandbox works (macOS, Linux and WSL2 with
                bubblewrap and socat) each item's agent runs in it and may run any shell command; elsewhere it keeps the
                shell allowlist, or with `required` the runner refuses to start.

`plugins/auto-runner/config.schema.json` describes every key; keep it in step with DEFAULTS and SECTIONS (a test checks).

Base branch order: config, `git symbolic-ref refs/remotes/origin/HEAD`, the current branch when it is main/master/trunk/develop,
otherwise BaseBranchUnknown: one answer is needed from the person, we never guess.
"""
import json
import subprocess
from pathlib import Path

CONFIG_PATH = Path('.claude') / 'auto.json'
AUTONOMY = ('auto', 'manual')
KNOWN_BRANCHES = ('main', 'master', 'trunk', 'develop')

DEFAULTS = {
    'test_command': '',
    'check_command': '',
    'item_test_command': '',
    'path_prepend': [],
    'check_only': False,
    'queue_file': '.auto/queue.md',
    'rules_files': [],
    'share_dirs': [],
    'env_files': [],
    'worktree_suffix': '-auto',
    'base_branch': '',
    'branch_prefix': 'auto/',
    'commit_trailer': '',
    'enforce_runner': False,
    'autonomy': 'auto',
}

# Nested key -> kind: 'text', 'flag', 'count' (whole number >= 0), 'amount' (number >= 0), 'percent' (whole number 1-100), 'texts' (list of text).
SECTIONS = {
    'models': {r: 'text' for r in ('implementer', 'planner', 'plan_reviewer', 'work_reviewer', 'tester', 'scribe')},
    'lanes': {'protected': 'texts', 'sandbox': 'texts', 'deploy_command': 'text'},
    'review': {'model': 'text', 'max_plan_revisions': 'count', 'max_fix_rounds': 'count', 'max_budget_usd': 'amount'},
    'budgets': {'iteration_usd': 'amount', 'run_usd': 'amount', 'max_iterations': 'count'},
    'docs': {'adr_dir': 'text', 'required': 'texts', 'map': 'text', 'check': 'flag'},
    'central': {'enabled': 'flag', 'url': 'text', 'project': 'text', 'token_env': 'text'},
    'locks': {'path': 'text', 'stale_after_minutes': 'count'},
    'usage_limit': {'wait': 'flag', 'max_wait_minutes': 'count', 'stop_at_percent': 'percent',
                    'headroom_percent': 'percent'},
    # A dict kind is a nested object (same rules, deeper path); a tuple kind is one of those words.
    'acceptance': {'browser': {'enabled': 'flag', 'base_url': 'text', 'command': 'text', 'headless': 'flag',
                               'exploratory': 'flag',
                               'accounts': {'method': ('seed_command', 'signup'), 'seed_command': 'text'}},
                   'journeys': {'enabled': 'flag', 'start_command': 'text', 'ready_timeout_s': 'count',
                                'max_fix_rounds': 'count', 'max_budget_usd': 'amount'}},
    'changelog': {'enabled': 'flag', 'file': 'text', 'versioning': ('semver',)},
    'safety': {'allow_env_read': 'flag', 'git_guard': 'flag'},
    'publish': {'push': 'flag', 'pull_request': 'flag', 'remote': 'text'},
    'principles': {'enabled': 'flag', 'file': 'text', 'require_slices': 'flag'},
    'watch': {'poll_seconds': 'count', 'plan_budget_usd': 'amount', 'daily_budget_usd': 'amount',
              'supervise_minutes': 'count'},
    'sandbox': {'enabled': 'flag', 'required': 'flag', 'allowed_domains': 'texts'},
    'release': {'version_files': 'texts', 'tag_format': 'text', 'auto': 'flag', 'every_hours': 'count'},
    'workflows': {'enabled': 'flag', 'allow': 'texts', 'max_agents': 'count', 'max_usd': 'amount',
                  'max_concurrent': 'count', 'timeout_minutes': 'count'},
    'deploy': {'command': 'text', 'smoke_url': 'text', 'rollback_command': 'text', 'smoke_tries': 'count',
               'timeout_s': 'count'},
}
# Values a section means when the file leaves a key out (section() still returns only what the file sets).
CHANGELOG_DEFAULTS = {'enabled': False, 'file': 'CHANGELOG.md', 'versioning': 'semver'}
WATCH_DEFAULTS = {'poll_seconds': 300, 'plan_budget_usd': 2, 'daily_budget_usd': 20, 'supervise_minutes': 15}
SANDBOX_DEFAULTS = {'enabled': True, 'required': False,
                    'allowed_domains': ['github.com', '*.github.com', 'pypi.org', 'files.pythonhosted.org',
                                        'registry.npmjs.org']}
RELEASE_DEFAULTS = {'version_files': [], 'tag_format': 'v{version}', 'auto': True, 'every_hours': 24}
DEPLOY_DEFAULTS = {'command': '', 'smoke_url': '', 'rollback_command': '', 'smoke_tries': 3, 'timeout_s': 600}
# The shipped workflows (auto-runner/workflows/*.js) a project may allow. Off by default (decision record 0018).
SHIPPED_WORKFLOWS = ('understand', 'implement', 'verify')
WORKFLOWS_DEFAULTS = {'enabled': False, 'allow': list(SHIPPED_WORKFLOWS), 'max_agents': 40, 'max_usd': 15,
                      'max_concurrent': 4, 'timeout_minutes': 120}
DOCS_MAP_DEFAULT = 'docs/doc-map.json'
KIND_TEXT = {'text': 'text', 'flag': 'true/false', 'count': 'a whole number >= 0',
             'amount': 'a number >= 0', 'texts': 'a list of text', 'percent': 'a whole number from 1 to 100'}


class ConfigError(ValueError):
    pass


class BaseBranchUnknown(RuntimeError):
    pass


def load(project_dir):
    """-> dict with every key of DEFAULTS. Unknown keys and wrong types are errors that name the key."""
    path = Path(project_dir) / CONFIG_PATH
    cfg = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    if not path.exists():
        return cfg
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise ConfigError(f'{CONFIG_PATH.as_posix()} is not valid JSON: {e}')
    if not isinstance(raw, dict):
        raise ConfigError(f'{CONFIG_PATH.as_posix()} must hold a JSON object')
    for key, value in raw.items():
        if key in SECTIONS:
            cfg[key] = _section(key, value)
            continue
        if key not in DEFAULTS:
            raise ConfigError(f'{CONFIG_PATH.as_posix()}: unknown key "{key}" (known: {", ".join([*DEFAULTS, *SECTIONS])})')
        want = DEFAULTS[key]
        ok = (isinstance(value, bool) if isinstance(want, bool)
              else all(isinstance(x, str) for x in value) if isinstance(want, list) and isinstance(value, list)
              else isinstance(value, type(want)) and not isinstance(value, bool))
        if not ok:
            raise ConfigError(f'{CONFIG_PATH.as_posix()}: "{key}" must be {"true/false" if isinstance(want, bool) else "a list of text" if isinstance(want, list) else "text"}')
        if key == 'autonomy' and value not in AUTONOMY:
            raise ConfigError(f'{CONFIG_PATH.as_posix()}: "autonomy" must be one of: {", ".join(AUTONOMY)}')
        cfg[key] = value
    return cfg


def _kind_ok(kind, v):
    if isinstance(kind, tuple):
        return isinstance(v, str) and v in kind
    if kind == 'text':
        return isinstance(v, str)
    if kind == 'flag':
        return isinstance(v, bool)
    if kind == 'texts':
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if kind == 'count':
        return isinstance(v, int) and not isinstance(v, bool) and v >= 0
    if kind == 'percent':
        return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 100
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0      # amount


def _section(name, value, spec=None):
    where = CONFIG_PATH.as_posix()
    if not isinstance(value, dict):
        raise ConfigError(f'{where}: "{name}" must be an object')
    spec = SECTIONS[name] if spec is None else spec
    out = {}
    for k, v in value.items():
        path = f'{name}.{k}'
        if k not in spec:
            raise ConfigError(f'{where}: unknown key "{path}" (known: {", ".join(spec)})')
        if isinstance(spec[k], dict):
            out[k] = _section(path, v, spec[k])
            continue
        if not _kind_ok(spec[k], v):
            want = ('one of ' + ', '.join(spec[k])) if isinstance(spec[k], tuple) else KIND_TEXT[spec[k]]
            raise ConfigError(f'{where}: "{path}" must be {want}')
        out[k] = list(v) if isinstance(v, list) else v
    return out


def _copy(value):
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    return list(value) if isinstance(value, list) else value


def section(cfg, name):
    """The section as set in the file, or {} when it is not set. Never a shared object."""
    if name not in SECTIONS:
        raise KeyError(name)
    return _copy(cfg.get(name, {}))


def changelog(cfg):
    """The changelog section with its defaults filled in (off, CHANGELOG.md, semver)."""
    return {**CHANGELOG_DEFAULTS, **section(cfg, 'changelog')}


def watch(cfg):
    """The watch section with its defaults filled in (poll every 300 s, $2 per plan, $20 per local day, a Supervisor
    pass every 15 minutes)."""
    return {**WATCH_DEFAULTS, **section(cfg, 'watch')}


def release(cfg):
    """The `release` section with RELEASE_DEFAULTS filled in (no extra version files, tags like v1.2.3)."""
    out = {**RELEASE_DEFAULTS, **section(cfg, 'release')}
    out['version_files'] = list(out['version_files'])
    return out


def deploy(cfg):
    """The `deploy` section with DEPLOY_DEFAULTS filled in: no command means the Supervisor deploys nothing."""
    return {**DEPLOY_DEFAULTS, **section(cfg, 'deploy')}


def workflows(cfg):
    """The `workflows` section with WORKFLOWS_DEFAULTS filled in: off, the three shipped workflows, at most 40 agent()
    calls and 15 USD per item, 4 agents at a time, 120 minutes. `allow` keeps only the shipped names (a name that is not
    shipped is dropped, so the config can never allow an arbitrary workflow); the caps are at least 1."""
    out = {**WORKFLOWS_DEFAULTS, **section(cfg, 'workflows')}
    out['allow'] = [n for n in dict.fromkeys(out['allow']) if n in SHIPPED_WORKFLOWS]
    for key in ('max_agents', 'max_concurrent', 'timeout_minutes'):
        out[key] = max(1, int(out[key]))
    out['max_usd'] = float(out['max_usd']) if out['max_usd'] > 0 else WORKFLOWS_DEFAULTS['max_usd']
    return out


def sandbox(cfg):
    """The `sandbox` section with SANDBOX_DEFAULTS filled in (on by default, not required, the git host and package
    registries allowed); a set `allowed_domains` replaces the default list."""
    out = {**SANDBOX_DEFAULTS, **section(cfg, 'sandbox')}
    out['allowed_domains'] = list(out['allowed_domains'])
    return out


PRINCIPLES_FILE = Path(__file__).resolve().parent.parent / 'docs' / 'engineering-principles.md'
PRINCIPLES_MAX = 12000      # characters: the text goes into every iteration's prompt


def principles(cfg):
    """{'enabled', 'file', 'require_slices'} with defaults: on, the plugin's own file (an absolute Path), slices required.
    `file` from the config is relative to the project."""
    s = section(cfg, 'principles')
    enabled = s.get('enabled', True)
    return {'enabled': enabled, 'file': s.get('file') or '',
            'require_slices': enabled and s.get('require_slices', True)}


def principles_path(project_dir, cfg):
    """The principles file to use (None when off)."""
    p = principles(cfg)
    if not p['enabled']:
        return None
    return Path(project_dir) / p['file'] if p['file'] else PRINCIPLES_FILE


def docs_map(cfg):
    """The doc map path (relative to the project) from `docs.map`, else docs/doc-map.json."""
    return section(cfg, 'docs').get('map') or DOCS_MAP_DEFAULT


def docs_check(cfg):
    """False only when `docs.check` is set to false: the runner's docs gate is on by default (it needs a map to do anything)."""
    return section(cfg, 'docs').get('check', True)


def _git(project_dir, *args):
    r = subprocess.run(['git', '-C', str(project_dir), *args], capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.stdout.strip() if r.returncode == 0 else ''


def remote_head(project_dir):
    """The default branch origin advertises (`git ls-remote --symref origin HEAD`), or '' when it cannot be read."""
    for line in _git(project_dir, 'ls-remote', '--symref', 'origin', 'HEAD').splitlines():
        if line.startswith('ref: refs/heads/') and line.rstrip().endswith('HEAD'):
            return line[len('ref: refs/heads/'):].split()[0]
    return ''


def detect_base_branch(project_dir, cfg=None):
    cfg = cfg if cfg is not None else load(project_dir)
    if cfg['base_branch']:
        return cfg['base_branch']
    head = _git(project_dir, 'symbolic-ref', 'refs/remotes/origin/HEAD')
    if head.startswith('refs/remotes/origin/'):
        return head[len('refs/remotes/origin/'):]
    remote = remote_head(project_dir)          # a clone without origin/HEAD (made by `git init` + `remote add`)
    if remote:
        return remote
    current = _git(project_dir, 'symbolic-ref', '--short', 'HEAD')
    if current in KNOWN_BRANCHES:
        return current
    raise BaseBranchUnknown(
        f'Cannot tell which branch to start from (current: {current or "detached"}). '
        f'Set "base_branch" in {CONFIG_PATH.as_posix()}.')
