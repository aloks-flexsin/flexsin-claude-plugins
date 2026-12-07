"""
Set a project up for the auto-runner. Shows a preview; nothing is written without --apply.

    python auto_init.py --central-url https://central.example.com   # preview; the project is read from this folder's origin
    python auto_init.py --central-url ... --apply                    # write what the preview listed
    python auto_init.py --local            # no central service: blockers are answered on this machine
    python auto_init.py --apply --with-rules   # also write a short AUTO_RULES.md when the project has no CLAUDE.md
    python auto_init.py --remove           # preview of what init added and would take away
    python auto_init.py --remove --apply   # take it away

What it does, and only this:
  * `.claude/settings.json`: appends the deny rules the preflight demands (git remote/reset --hard/clean, checkout of the base
    branch, reading .env; git tag too when `changelog.enabled`). `git push` is blocked by the runner itself for every agent it
    starts, so no rule is added for it (an existing one is kept). Existing rules, other keys and the order are kept; duplicates are skipped; nothing is removed or overwritten.
    Also `"autoCompactWindow": 400000` when the key is absent (sessions compact near 400k tokens; another value is kept),
    and `extraKnownMarketplaces` and `enabledPlugins` for the auto-runner plugin when they are absent, so cloning this
    project brings the plugin with it; an entry already there (another source, or the plugin turned off) is kept.
  * `.claude/auto.json`: created only if absent, with the detected test command (pytest, npm test, dotnet test, go test, cargo test),
    `env_files: [".env"]` when a gitignored `.env` exists (copied into each run's worktree, values redacted), and with
    --allow-env-read `"safety": {"allow_env_read": true}` (then the .env read deny rules are not written).
  * Refuses in a linked git worktree (for example `.claude/worktrees/...`), naming the main checkout to use instead.
  * The central service is the default. With --central-url (and --central-project, which defaults to the slug read from
    this folder's origin; once the token is set the service's own slug for this repository wins), the `central` section (enabled, url, project and
    `token_env`, default AUTO_RUNNER_TOKEN_<SLUG>) goes into a new auto.json, or into an existing one that has no `central` key.
    The preview says what to create on the site and how to store the token. When the token's variable is set, init asks the
    service (`GET /api/v1/project`) and refuses, writing nothing, unless the token is that project's and this folder's
    `origin` remote is the project's repository (https and ssh forms compare equal). An existing `central` section is never
    changed; when it is enabled, the same check runs. Without those options and without --local, init refuses.
  * With the central service enabled (new or existing section): appends a short "Work goes through the auto-runner"
    section (between `<!-- auto-runner:routing:start/end -->` markers, naming `autotasks.py propose`) to CLAUDE.md, or to
    AUTO_RULES.md when there is no CLAUDE.md (into the one --with-rules creates). The rest of the file stays byte-for-byte.
  * `.auto/queue.md`: created only if absent. `.gitignore`: appends missing lines.
  * Reports an existing project `auto` command or auto_run scripts; never touches them.
  * Says when AUTO_RUNNER_USER or AUTO_RUNNER_ACCOUNT (who runs it and with which Claude account; run branches are
    `<user>/<account>-claude-auto-runner/<type>/<brief>`) is not set, and how to set it; per person or machine, never in a file.
Everything it adds is recorded in `.auto/init-manifest.json`, so --remove takes away only that. Running it again changes nothing.
After --apply it commits exactly the files it wrote (not .auto/ files): on the base branch on a new
`<user>/<account>-claude-<surface>/chore/auto-runner-setup` branch (--surface cli|desktop|browser), elsewhere on the
current branch. It never pushes, and with --no-commit, a missing identity or a target file that already had uncommitted
edits it commits nothing and prints the reason and the commands.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import subprocess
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
autochange = _load('autorunner_change', 'autochange.py')
autosafe = _load('autorunner_safe', 'autosafe.py')
autocentral = _load('autorunner_central', 'autocentral.py')

MANIFEST = Path('.auto') / 'init-manifest.json'
GITIGNORE_LINES = ['.auto/*', '!.auto/queue.md']
QUEUE_TEMPLATE = """# Auto queue

Work the auto-runner may do without a person, in order, one item per iteration. Each item needs an ID not used before, a sentence or two
of what to build, and an *Acceptance:* line that a command or test can prove. Tick the box in the same commit that finishes the item.

## Needs a person (the runner never does these)
- Push, merge, deploy, or anything outside this repository.
- Decisions about what the product should do.
"""
RULES_TEMPLATE = """# Rules for unattended runs

- Work only inside this repository's worktree. Never push, add a remote, merge, deploy or read `.env` files.
- One queue item per iteration. It is finished only when its acceptance line holds, shown by a command or test, and the checks pass.
- Never loosen or skip a test to get green. If blocked, write the question in the item's status line and stop.
- Use synthetic data only. Do not invent facts, results or figures.
"""
ROUTING_START = '<!-- auto-runner:routing:start -->'
ROUTING_END = '<!-- auto-runner:routing:end -->'
ROUTING_SECTION = ROUTING_START + """
## Work goes through the auto-runner

This project is connected to the auto-runner's central service. Do not build a new request in this checkout: plan it
with `/auto-runner:auto`, then send the plan for approval with `autotasks.py propose`:
`python "${CLAUDE_PLUGIN_ROOT}/bin/autotasks.py" propose --title "<title>" --plan <plan file> --items <items file>`.
The runner builds it in its own worktree once a person approves it on the page.
""" + ROUTING_END + '\n'


def _read_exact(path):
    """The file's text with its line endings as they are (no newline translation)."""
    return path.read_bytes().decode('utf-8')


def _routing_append(text):
    """-> the exact text to append to `text` so the routing section follows it on its own lines."""
    sep = '' if not text else ('\n' if text.endswith('\n') else '\n\n')
    return sep + ROUTING_SECTION


def routing_plan(project, central_enabled):
    """-> (rel, how) for the routing rule, or (None, note). `how` is 'append' (to an existing file) or 'with-rules'
    (goes into the AUTO_RULES.md that --with-rules creates). Only for projects with central enabled."""
    if not central_enabled:
        return None, None
    for rel in ('CLAUDE.md', 'AUTO_RULES.md'):
        path = project / rel
        if path.exists():
            try:
                text = _read_exact(path)
            except (OSError, UnicodeDecodeError):
                return None, f'{rel} could not be read as UTF-8, so the auto-runner routing rule was not added to it.'
            if ROUTING_START in text:
                return None, f'{rel} already has the auto-runner routing rule.'
            return rel, 'append'
    return 'AUTO_RULES.md', 'with-rules'


CI_PATH = Path('.github') / 'workflows' / 'tests.yml'
CI_SETUP = {
    'npm test': ('      - uses: actions/setup-node@v4\n        with:\n          node-version: 20\n'
                 '      - run: npm ci\n'),
    'python -m pytest -q': ('      - uses: actions/setup-python@v5\n        with:\n          python-version: \'3.12\'\n'
                            '      - run: |\n          python -m pip install --upgrade pip pytest\n'
                            '          if [ -f requirements.txt ]; then pip install -r requirements.txt; fi\n'),
    'dotnet test': '      - uses: actions/setup-dotnet@v4\n        with:\n          dotnet-version: 8.0.x\n',
    'go test ./...': '      - uses: actions/setup-go@v5\n        with:\n          go-version: stable\n',
    'cargo test': '',
}


PIPELINES_PATH = Path('bitbucket-pipelines.yml')            # Bitbucket Cloud's CI (central task T-40)
PIPELINES_SETUP = {
    'npm test': ('node:20', ['npm ci']),
    'python -m pytest -q': ('python:3.12', ['python -m pip install --upgrade pip pytest',
                                            'if [ -f requirements.txt ]; then pip install -r requirements.txt; fi']),
    'dotnet test': ('mcr.microsoft.com/dotnet/sdk:8.0', []),
    'go test ./...': ('golang:1', []),
    'cargo test': ('rust:1', []),
}


def origin_forge(project):
    """'bitbucket' or 'github' for the project's origin (as configured), else None."""
    got = subprocess.run(['git', '-C', str(project), 'config', '--get', 'remote.origin.url'], capture_output=True,
                         text=True, encoding='utf-8', errors='replace')
    return _load('autorunner_forge_init', 'autoforge.py').forge_for(got.stdout.strip())[0] if got.returncode == 0 else None


def pipelines_ci(cmd):
    """A minimal bitbucket-pipelines.yml that runs `cmd` on every pull request (the check the Supervisor's merge gate
    waits for on Bitbucket), or None for a command it has no image for."""
    cmd = ci_command(cmd)
    found = PIPELINES_SETUP.get(cmd, PIPELINES_SETUP['python -m pytest -q'] if cmd.startswith('python ') else None)
    if found is None:
        return None
    image, setup = found
    script = ''.join(f'          - {line}\n' for line in [*setup, cmd])
    return ('# Added by /auto-runner:setup: the Supervisor merges a pull request only when its checks pass.\n'
            f'image: {image}\n\npipelines:\n  pull-requests:\n    \'**\':\n      - step:\n          name: tests\n'
            f'          script:\n{script}')


RELEASE_WF = Path('.github') / 'workflows' / 'release.yml'
VERSION_WF = Path('.github') / 'workflows' / 'version.yml'
VERSION_SCRIPT = Path('.github') / 'scripts' / 'version_check.py'
VERSION_TEMPLATE = HERE.parent / 'templates' / 'version_check.py'


def release_workflow(base, files, changelog_file, tag_format):
    """The project's `release` workflow (central task #33): on a push to `base` that changes a version file or the
    changelog, tag the version (`tag_format`) and publish a GitHub release with its changelog section, once. The version
    comes from the first of `files` that holds one, else the changelog's newest `## [x.y.z]` heading. Tags only."""
    paths = [*files, changelog_file]
    lines = [
        'name: release', '',
        '# Added by /auto-runner:init (central task #33): when a release reaches the base branch, tag it and publish a',
        '# GitHub release with that version\'s changelog section. It only creates the tag and the release, never a commit.',
        'on:', '  push:', f'    branches: [{base}]', '    paths:', *[f'      - {json.dumps(p)}' for p in paths], '',
        'permissions:', '  contents: write', '',
        'concurrency:', '  group: release', '  cancel-in-progress: false', '',
        'jobs:', '  release:', '    runs-on: ubuntu-latest', '    steps:',
        '      - uses: actions/checkout@v4', '        with:', '          fetch-depth: 0',
        '      - name: Tag and publish the new version', '        env:', '          GH_TOKEN: ${{ github.token }}',
        '        run: |',
        "          python3 - > version.txt <<'PY'",
        '          import json, pathlib, re',
        f'          files = {json.dumps(list(files))}',
        f'          changelog = {json.dumps(changelog_file)}',
        '          def found(rel, text):',
        "              if rel.endswith('.json'):",
        "                  m = re.search(r'\"version\"\\s*:\\s*\"v?(\\d+\\.\\d+\\.\\d+)\"', text)",
        "              elif rel.endswith('.toml'):",
        "                  m = re.search(r'^version\\s*=\\s*\"v?(\\d+\\.\\d+\\.\\d+)\"', text, re.M)",
        '              else:',
        "                  m = re.fullmatch(r'\\s*v?(\\d+\\.\\d+\\.\\d+)\\s*', text)",
        '              return m.group(1) if m else None',
        '          for rel in files:',
        '              p = pathlib.Path(rel)',
        '              v = found(rel, p.read_text()) if p.is_file() else None',
        '              if v:',
        '                  print(v); break',
        '          else:',
        "              text = pathlib.Path(changelog).read_text() if pathlib.Path(changelog).is_file() else ''",
        "              heads = re.findall(r'^## \\[v?(\\d+)\\.(\\d+)\\.(\\d+)\\]', text, re.M)",
        "              print('.'.join(map(str, max(tuple(map(int, h)) for h in heads))) if heads else '')",
        '          PY',
        '          version=$(cat version.txt)',
        '          if [ -z "$version" ]; then echo "no version found: nothing to tag"; exit 0; fi',
        f'          tag="{tag_format.replace("{version}", "${version}")}"',
        '          if git rev-parse -q --verify "refs/tags/${tag}" >/dev/null; then echo "${tag} already exists"; exit 0; fi',
        f"          awk -v v=\"$version\" 'index($0, \"## [\" v \"]\") == 1 || index($0, \"## [v\" v \"]\") == 1 {{on=1; next}} on && substr($0, 1, 4) == \"## [\" {{exit}} on {{print}}' {json.dumps(changelog_file)} > notes.md",
        '          gh release create "${tag}" --target "${GITHUB_SHA}" --title "${tag}" --notes-file notes.md',
    ]
    return '\n'.join(lines) + '\n'


def version_workflow(base):
    """The project's `version` workflow (central task #33): run `.github/scripts/version_check.py` on every pull request
    into `base`, with `--no-changelog` when the pull request carries that label."""
    return '\n'.join([
        'name: version', '',
        '# Added by /auto-runner:init (central task #33): the version files and the changelog agree, every change adds a',
        '# changelog line (label the pull request no-changelog to skip), and the version never goes back.',
        'on:', '  pull_request:', f'    branches: [{base}]', '    types: [opened, synchronize, reopened, labeled, unlabeled]', '',
        'permissions:', '  contents: read', '',
        'jobs:', '  version:', '    runs-on: ubuntu-latest', '    steps:',
        '      - uses: actions/checkout@v4', '        with:', '          fetch-depth: 0',
        '      - uses: actions/setup-python@v5', '        with:', "          python-version: '3.12'",
        '      - name: Check the version and the changelog', '        env:',
        "          NO_CHANGELOG: ${{ contains(github.event.pull_request.labels.*.name, 'no-changelog') }}",
        '        run: |',
        '          if [ "$NO_CHANGELOG" = "true" ]; then flag=--no-changelog; else flag=; fi',
        '          python .github/scripts/version_check.py --base "origin/${{ github.base_ref }}" $flag',
    ]) + '\n'


def release_files(project, base, new_cfg):
    """-> [(path, text)] init proposes so the project releases and tags itself (central task #33): the `release`
    workflow, and the `version` workflow with its script. Only when the changelog is on (in the new or existing
    `.claude/auto.json`), and never over a file that exists."""
    cfg = new_cfg if new_cfg is not None else _raw_config(project)
    changelog = cfg.get('changelog') if isinstance(cfg.get('changelog'), dict) else {}
    if not changelog.get('enabled') or not base:
        return []
    rel = cfg.get('release') if isinstance(cfg.get('release'), dict) else {}
    configured = [f for f in rel.get('version_files') or [] if isinstance(f, str)]
    files = autochange.version_files(project, configured)
    out = []
    if not (project / RELEASE_WF).exists():
        out.append((RELEASE_WF, release_workflow(base, files, changelog.get('file') or 'CHANGELOG.md',
                                                 rel.get('tag_format') or 'v{version}')))
    if not (project / VERSION_WF).exists():
        out.append((VERSION_WF, version_workflow(base)))
        if not (project / VERSION_SCRIPT).exists():
            out.append((VERSION_SCRIPT, VERSION_TEMPLATE.read_text(encoding='utf-8')))
    return out


def has_ci(project):
    """True when the project already has a GitHub Actions workflow (any .yml or .yaml in .github/workflows)."""
    wf = Path(project) / '.github' / 'workflows'
    return wf.is_dir() and (any(wf.glob('*.yml')) or any(wf.glob('*.yaml')))


def ci_workflow(cmd):
    """A minimal GitHub Actions workflow that runs `cmd` on every pull request (the check the Supervisor's merge gate
    waits for), or None for a command it has no setup for."""
    cmd = ci_command(cmd)
    setup = CI_SETUP.get(cmd, CI_SETUP['python -m pytest -q'] if cmd.startswith('python ') else None)
    if setup is None:
        return None
    return ('name: tests\n\n# Added by /auto-runner:init: the Supervisor merges a pull request only when its checks pass.\n'
            'on:\n  pull_request:\n\npermissions:\n  contents: read\n\njobs:\n  tests:\n    runs-on: ubuntu-latest\n'
            '    steps:\n      - uses: actions/checkout@v4\n' + setup + f'      - run: {cmd}\n')


VENV_PYTHONS = ('.venv/Scripts/python.exe', 'venv/Scripts/python.exe', '.venv/bin/python', 'venv/bin/python')


def project_python(project):
    """The interpreter of the project's own venv (Windows layout first), or plain 'python' when it has none."""
    p = Path(project)
    return next((rel for rel in VENV_PYTHONS if (p / rel).is_file()), 'python')


def venv_dir(cmd):
    """'.venv' or 'venv' when `cmd` runs a venv interpreter from VENV_PYTHONS, else None."""
    first = (cmd or '').split(' ', 1)[0]
    return first.split('/', 1)[0] if first in VENV_PYTHONS else None


def ci_command(cmd):
    """`cmd` as CI runs it: a venv interpreter becomes plain `python` (the venv is not on the CI runner)."""
    first, _, rest = (cmd or '').partition(' ')
    return 'python' + (' ' + rest if rest else '') if first in VENV_PYTHONS else cmd


def _pytest_reason(p):
    if any((p / f).exists() for f in ('pytest.ini', 'conftest.py', 'tox.ini')):
        return 'pytest files found'
    if (p / 'pyproject.toml').exists() and 'pytest' in (p / 'pyproject.toml').read_text(encoding='utf-8', errors='replace'):
        return 'pyproject.toml mentions pytest'
    tests = p / 'tests'
    if tests.is_dir() and (any(tests.glob('**/test_*.py')) or any(tests.glob('**/*_test.py'))):
        return 'test files found under tests/'
    if any(p.glob('test_*.py')):
        return 'test_*.py files found in the project root'
    return None


def detect_test_command(project):
    """-> (command, reason) or ('', reason). A proposal: the person confirms it by applying and may edit .claude/auto.json.
    Python commands use the project's venv interpreter when it has one (project_python)."""
    p = Path(project)
    pkg = p / 'package.json'
    if pkg.exists():
        try:
            scripts = json.loads(pkg.read_text(encoding='utf-8')).get('scripts', {})
        except (OSError, ValueError, AttributeError):
            scripts = {}
        if isinstance(scripts, dict) and scripts.get('test'):
            return 'npm test', 'package.json has a "test" script'
    py = project_python(p)
    via = f' (run with {py})' if py != 'python' else ''
    for runner in ('tests/run_all.py', 'run_tests.py'):
        if (p / runner).is_file():
            return f'{py} {runner}', f'{runner} found{via}'
    why = _pytest_reason(p)
    if why:
        return f'{py} -m pytest -q', why + via
    if any(p.glob('*.sln')) or any(p.glob('*.csproj')) or any(p.glob('*/*.csproj')):
        return 'dotnet test', 'a .NET solution or project found'
    if (p / 'go.mod').exists():
        return 'go test ./...', 'go.mod found'
    if (p / 'Cargo.toml').exists():
        return 'cargo test', 'Cargo.toml found'
    return '', 'no known test setup found'


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _read_manifest(project):
    path = project / MANIFEST
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def _empty_manifest():
    return {'files': {}, 'settings_created': False, 'settings_rules': [], 'settings_plugin': [], 'gitignore_lines': []}


CENTRAL_REQUIRED = ('The central service is the default: pass --central-url (the service\'s address; the project is read from '
                    'this folder\'s origin), or --local to answer blockers on this machine only.')


def _raw_config(project):
    try:
        data = json.loads((project / autocfg.CONFIG_PATH).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _url_ok(url):
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    local = parts.hostname in ('localhost', '127.0.0.1', '::1')
    return bool(parts.hostname) and (parts.scheme == 'https' or (parts.scheme == 'http' and local)) and not (
        parts.username or parts.password or parts.query or parts.fragment)


def _verify(project, url, slug, name, env, send, derived=False):
    """-> (notes, problems, steps, slug): ask the service about the token in `name`, when it is set. With `derived` (the
    slug was read from origin, not given) the service's slug wins when the token's project is this repository: the
    service may have named it `<owner>-<repo>`."""
    origin = autocentral.remote_url(project)
    token, source = autosafe.central_token({'central': {'token_env': name}}, env)
    if not token:
        steps = autocentral.token_steps(url, slug, name, origin)
        return [f'Central: no token yet (sign in with /auto-runner:central, or a project token in {name}), so the '
                'repository check waits until there is one; run init again after that.'], [], steps, slug
    personal = autocentral.is_personal(token)
    try:
        info = autocentral.lookup(url, token, send=send, project=slug if personal and not derived else None,
                                  repo=autocentral.repo_key(origin or '') if personal and derived else None)
    except autocentral.autodeliver.TransportRefused as e:
        if personal:
            return [], [f'the central service refused this computer\'s personal token for this repository ({e}): you '
                        'need to be a developer or above in its project; sign in again with /auto-runner:central if '
                        'the token was revoked.'], [], slug
        return [], [f'the central service refused the token in {source} ({e}). Make a new token on '
                    f'{url.rstrip("/")}/projects/{slug}/tokens and store it again.'], [], slug
    except autocentral.autodeliver.TransportUnavailable as e:
        return [], [f'the central service at {url} could not be reached ({e}). Try again.'], [], slug
    if derived and info.get('slug') and info['slug'] != slug and not autocentral.check(info, info['slug'], origin):
        slug = info['slug']
    problems = autocentral.check(info, slug, origin)
    if problems:
        return [], problems, [], slug
    who = f'signed in as {info["account"]}' if info.get('account') else f'the token in {source}'
    return [f'Central: {who}, project "{slug}", and origin is its repository ({info["repo_url"]}).'], [], [], slug


def central_plan(project, central, env=None, send=None):
    """-> (section to add or None, notes, problems, steps). `central` is None (not asked), {'local': True}, or
    {'url', 'project', 'token_env'}. `env` (default os.environ) and `send` (an HTTP sender) are for tests."""
    env = os.environ if env is None else env
    central = central or {}
    existing = _raw_config(project).get('central')
    if existing is not None:
        if not isinstance(existing, dict) or existing.get('enabled') is not True:
            return None, ['.claude/auto.json already has a "central" section with the service off; it is left as it is.'], [], []
        url, slug = (existing.get('url') or '').strip(), (existing.get('project') or '').strip()
        name = autosafe.token_env({'central': existing})
        if not url or not slug:
            return None, [], ['.claude/auto.json has "central.enabled" without "central.url" and "central.project"; set them.'], []
        notes, problems, steps, _ = _verify(project, url, slug, name, env, send)
        return None, ['.claude/auto.json already has a "central" section; it is left as it is.'] + notes, problems, steps
    if central.get('local'):
        return None, ['Local mode (--local): blockers are answered on this machine; no central section is written.'], [], []
    url, slug = (central.get('url') or '').strip().rstrip('/'), (central.get('project') or '').strip().lower()
    if not url and not slug:
        return None, [], [CENTRAL_REQUIRED], []
    problems, derived = [], False
    if not slug:
        # one project per repository: the slug comes from origin, never from typing; the service confirms it
        slug, derived = autocentral.slug_from_repo(autocentral.remote_url(project) or '') or '', True
        if not slug:
            return None, [], ['This folder has no "origin" remote to read the project from. Clone the repository (or add '
                              'its origin), or pass --central-project SLUG.'], []
    if not _url_ok(url):
        problems.append('--central-url must be an https:// address (http only for localhost), with no user, query or fragment.')
    if not autocentral.SLUG.match(slug):
        problems.append('--central-project must be the project\'s slug: lower-case letters, digits and dashes.')
    name = (central.get('token_env') or '').strip() or autocentral.default_token_env(slug)
    if name.startswith(autosafe.CENTRAL_TOKEN_PREFIX):
        problems.append('--token-env takes the NAME of an environment variable, not the token. Replace (rotate) that token.')
    elif not autosafe.ENV_NAME.match(name):
        problems.append('--token-env must be an environment variable name (letters, digits and _).')
    if problems:
        return None, [], problems, []
    notes, problems, steps, slug = _verify(project, url, slug, name, env, send, derived)
    if derived:
        notes.insert(0, f'Central: project "{slug}", read from this folder\'s origin'
                     + ('' if (env.get(name) or '').strip() else ' (the service confirms it once the token is set)') + '.')
    section = {'enabled': True, 'url': url, 'project': slug, 'token_env': name}
    return section, notes, problems, steps


def make_plan(project, central=None, env=None, send=None, allow_env_read=False):
    """-> dict describing what --apply would write. Reads only (the central check is a GET).
    `central`: see central_plan; None means neither the service nor --local was chosen, which is refused.
    `allow_env_read` (--allow-env-read) writes safety.allow_env_read into a new auto.json and leaves out the .env read rules."""
    project = Path(project).resolve()
    notes, problems = [], list(autosafe.worktree_problems(project))
    try:
        base = autocfg.detect_base_branch(project)
    except autocfg.BaseBranchUnknown as e:
        base = ''
        notes.append(f'{e} The checkout/switch deny rules are skipped until the base branch is known.')
    settings, err = autosafe.load_settings(project)
    if err:
        problems.append(err)
    have = set(autosafe.deny_list(settings))
    cfg = autocfg.load(project) if not problems else dict(autocfg.DEFAULTS)
    auto_json_exists = (project / autocfg.CONFIG_PATH).exists()
    env_read = autosafe.env_read_allowed(cfg) or (allow_env_read and not auto_json_exists)
    if allow_env_read and auto_json_exists and not autosafe.env_read_allowed(cfg):
        notes.append('--allow-env-read only applies to a new .claude/auto.json: add "safety": {"allow_env_read": true} '
                     'to the existing one yourself.')
    changelog_on = autosafe.changelog_enabled(cfg) or not auto_json_exists     # a new auto.json turns it on
    rules = [r for r in autosafe.required_rules(base, changelog_on, env_read) if r not in have]
    settings_exists = (project / autosafe.SETTINGS_PATH).exists()
    auto_compact = None if autosafe.AUTO_COMPACT_KEY in settings else autosafe.AUTO_COMPACT_TOKENS
    plugin_keys = autosafe.missing_plugin_keys(settings) if not problems else {}

    cmd, why = detect_test_command(project)
    auto_json = project / autocfg.CONFIG_PATH
    new_cfg = None
    if not auto_json.exists():
        new_cfg = {}
        if cmd:
            new_cfg['test_command'] = cmd
            if venv_dir(cmd):                    # git does not carry the venv: link it into each run's worktree
                new_cfg['share_dirs'] = [venv_dir(cmd)]
                notes.append(f'share_dirs: {venv_dir(cmd)} is linked into the worktree of each run so the tests use '
                             "the project's venv; CI runs the same command with plain python.")
        else:
            new_cfg['check_only'] = True
            notes.append(f'{why}: auto.json will say check_only (results are "{autosafe.NO_TESTS}") until you set test_command.')
        if (project / 'CLAUDE.md').exists():
            new_cfg['rules_files'] = ['CLAUDE.md']
        new_cfg['changelog'] = {'enabled': True}   # decision 0012: every project gets a changelog and SemVer releases
        if env_read:
            new_cfg['safety'] = {'allow_env_read': True}
            notes.append('--allow-env-read: the agent may read .env files, so their values can reach its transcript.')
        if (project / '.env').is_file():
            env_problems = autosafe.env_file_problems(project, {'env_files': ['.env']})
            if env_problems:
                notes.append('.env is not copied into run worktrees: ' + env_problems[0])
            else:
                new_cfg['env_files'] = ['.env']
                notes.append('env_files: .env is copied into the worktree of each run so tests use it; its values are '
                             'redacted from logs and events. Prefer a file with test settings over production ones.')
    else:
        notes.append('.claude/auto.json exists and is left as it is' + (f' (detected test command would be: {cmd})' if cmd else ''))
    rules_file = None
    if not (project / 'CLAUDE.md').exists():
        rules_file = project / 'AUTO_RULES.md'
        if rules_file.exists():
            rules_file = None
        else:
            notes.append('No CLAUDE.md: a short AUTO_RULES.md is available with --with-rules.')
    for problem in autosafe.runner_name_problems(env):
        var = next(v for v in (autosafe.RUNNER_USER_ENV, autosafe.RUNNER_ACCOUNT_ENV) if v in problem)
        notes.append(problem + f" In PowerShell: [Environment]::SetEnvironmentVariable('{var}', '<value>', 'User')")

    queue_path = project / cfg['queue_file']
    gi = project / '.gitignore'
    gi_have = set(gi.read_text(encoding='utf-8').splitlines()) if gi.exists() else set()
    gi_add = [x for x in GITIGNORE_LINES if x not in gi_have]

    central_add, central_notes, central_problems, central_steps = (
        central_plan(project, central, env, send) if not problems else (None, [], [], []))
    if central_add is not None and new_cfg is not None:
        new_cfg['central'] = central_add
    existing_central = _raw_config(project).get('central')
    central_on = not problems and not central_problems and (central_add is not None or (
        isinstance(existing_central, dict) and existing_central.get('enabled') is True))
    routing_file, routing_how = routing_plan(project, central_on)
    if routing_file is None and routing_how:
        notes.append(routing_how)
        routing_how = None

    bitbucket = origin_forge(project) == 'bitbucket'
    if bitbucket:                                        # Bitbucket Cloud (central task T-40): Pipelines, no GH Actions
        has = (project / PIPELINES_PATH).exists()
        ci_text, ci_rel = (pipelines_ci(cmd) if cmd and not has else None), PIPELINES_PATH
        if cmd and not has and ci_text is None:
            notes.append(f'No bitbucket-pipelines.yml and none is known for `{cmd}`: add one so the Supervisor can '
                         'merge (it waits for green checks).')
        notes.append('Bitbucket repository: the release and version workflows are GitHub Actions only, so they are not '
                     'added here.')
        if _load('autorunner_forge_init', 'autoforge.py').bitbucket_credentials(env)[0] is None:
            notes.append('Bitbucket credentials are missing: set AUTO_RUNNER_BITBUCKET_USER and '
                         'AUTO_RUNNER_BITBUCKET_PASSWORD (an app password or API token with repository and pull '
                         'request read/write), or AUTO_RUNNER_BITBUCKET_TOKEN (an access token), on the runner\'s '
                         'computer; without them the runner pushes but opens no pull request and nothing is merged.')
    else:
        ci_text, ci_rel = (ci_workflow(cmd) if cmd and not has_ci(project) else None), CI_PATH
        if cmd and not has_ci(project) and ci_text is None:
            notes.append(f'No CI workflow and none is known for `{cmd}`: add one so the Supervisor can merge (it waits '
                         'for green checks).')
    found = []
    if (project / '.claude' / 'commands' / 'auto.md').exists():
        found.append('.claude/commands/auto.md (project `auto` command)')
    for f in sorted((project / 'scripts').glob('auto_run*')) if (project / 'scripts').is_dir() else []:
        found.append(f'scripts/{f.name}')
    return {'project': project, 'base': base, 'rules': rules, 'auto_compact': auto_compact, 'plugin_keys': plugin_keys, 'settings_exists': settings_exists, 'new_cfg': new_cfg,
            'test_cmd': cmd, 'rules_file': rules_file, 'queue_path': queue_path if not queue_path.exists() else None,
            'gitignore_add': gi_add, 'existing': found, 'notes': notes, 'problems': problems,
            'central_add': central_add if new_cfg is None else None, 'central_notes': central_notes,
            'central_problems': central_problems, 'central_steps': central_steps,
            'routing_file': routing_file, 'routing_how': routing_how,
            'ci_path': project / ci_rel if ci_text else None, 'ci_text': ci_text,
            'release_files': [] if problems or bitbucket else release_files(project, base, new_cfg)}


def describe(plan):
    lines = []
    if plan['problems']:
        lines += [f'PROBLEM: {p}' for p in plan['problems']]
        lines.append('Fix that file by hand first; init will not overwrite it.')
        return lines
    if plan['central_problems']:
        lines += [f'REFUSED: {p}' for p in plan['central_problems']]
        lines.append('Nothing was written.')
        return lines
    lines.append(f'Base branch: {plan["base"] or "unknown"}')
    s = 'create' if not plan['settings_exists'] else 'append to'
    lines.append(f'.claude/settings.json: {s} deny rules: ' + (', '.join(plan['rules']) if plan['rules'] else 'none missing'))
    if plan['auto_compact']:
        lines.append(f'.claude/settings.json: add "{autosafe.AUTO_COMPACT_KEY}": {plan["auto_compact"]} (sessions here compact '
                     'near that many tokens)')
    if plan['plugin_keys']:
        lines.append(f'.claude/settings.json: add {", ".join(sorted(plan["plugin_keys"]))} for the plugin '
                     f'{autosafe.PLUGIN_ID} (from {autosafe.MARKETPLACE_REPO}), so anyone who clones this project '
                     'loads it here')
    if plan['new_cfg'] is not None:
        lines.append(f'.claude/auto.json: create {json.dumps(plan["new_cfg"])}')
    elif plan['central_add'] is not None:
        lines.append(f'.claude/auto.json: add "central": {json.dumps(plan["central_add"])}')
    else:
        lines.append('.claude/auto.json: unchanged')
    lines.append('queue: ' + (f'create {plan["queue_path"].relative_to(plan["project"]).as_posix()}' if plan['queue_path'] else 'exists'))
    lines.append('.gitignore: ' + (('add ' + ', '.join(plan['gitignore_add'])) if plan['gitignore_add'] else 'nothing to add'))
    if plan.get('routing_how') == 'append':
        lines.append(f'{plan["routing_file"]}: add the section "Work goes through the auto-runner" at the end (names '
                     '`autotasks.py propose`; the rest of the file is left as it is)')
    elif plan.get('routing_how') == 'with-rules':
        lines.append('AUTO_RULES.md: with --with-rules, includes the section "Work goes through the auto-runner" (names '
                     '`autotasks.py propose`); without it no routing rule is written (there is no CLAUDE.md)')
    for rel, _text in plan.get('release_files') or []:
        lines.append(f'{rel.as_posix()}: create (central task #33: the project tags its releases and checks its version '
                     'on every pull request)')
    if plan.get('ci_path'):
        lines.append(f'{plan["ci_path"].relative_to(plan["project"]).as_posix()}: create (runs `{plan["test_cmd"]}` on '
                     'every pull request; the Supervisor merges only when checks pass)')
    for f in plan['existing']:
        lines.append(f'Found, left untouched: {f}')
    lines += plan['notes'] + plan['central_notes']
    if plan['central_steps']:
        lines.append('To connect this project to the central service:')
        lines += ['  ' + s for s in plan['central_steps']]
    return lines


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def apply(plan, with_rules=False):
    """Write the plan. -> list of what changed (empty when there was nothing to do). The repo-relative paths it wrote or
    changed (none under .auto/) are recorded in plan['written'], for commit_setup."""
    if plan['problems'] or plan['central_problems']:
        raise SystemExit('Not applied: ' + '; '.join(plan['problems'] + plan['central_problems']))
    project = plan['project']
    man = _read_manifest(project) or _empty_manifest()
    for k, v in _empty_manifest().items():
        man.setdefault(k, v)
    changed, written = [], []
    plan['written'] = written

    def wrote(path):
        rel = _rel(project, path)
        if not rel.startswith('.auto/') and rel not in written:
            written.append(rel)

    if plan['rules'] or plan['auto_compact'] or plan['plugin_keys']:
        settings, _ = autosafe.load_settings(project)
        if not (project / autosafe.SETTINGS_PATH).exists():
            man['settings_created'] = True
        if plan['rules']:
            deny = settings.setdefault('permissions', {}).setdefault('deny', [])
            for r in plan['rules']:
                if r not in deny:
                    deny.append(r)
                    if r not in man['settings_rules']:
                        man['settings_rules'].append(r)
            changed.append('settings.json: ' + ', '.join(plan['rules']))
        if plan['auto_compact']:
            settings[autosafe.AUTO_COMPACT_KEY] = man['auto_compact'] = plan['auto_compact']
            changed.append(f'settings.json: {autosafe.AUTO_COMPACT_KEY} {plan["auto_compact"]}')
        if plan['plugin_keys']:
            autosafe.add_plugin_keys(settings, plan['plugin_keys'])
            man['settings_plugin'] = sorted(plan['plugin_keys'])
            changed.append(f'settings.json: {autosafe.PLUGIN_ID} ({", ".join(sorted(plan["plugin_keys"]))})')
        _write(project / autosafe.SETTINGS_PATH, json.dumps(settings, indent=2) + '\n')
        wrote(autosafe.SETTINGS_PATH)

    def create(path, text):
        _write(path, text)
        wrote(path)
        man['files'][path.relative_to(project).as_posix()] = _sha(text)
        changed.append(f'created {path.relative_to(project).as_posix()}')

    cfg_data = plan['new_cfg']
    how = plan.get('routing_how')
    if with_rules and plan['rules_file']:
        text = RULES_TEMPLATE + (_routing_append(RULES_TEMPLATE) if how == 'with-rules' else '')
        create(plan['rules_file'], text)  # recorded as a whole file: --remove deletes it (and the rule) when unedited
        if cfg_data is not None:
            cfg_data['rules_files'] = ['AUTO_RULES.md']
    if how == 'append':
        path = project / plan['routing_file']
        text = _read_exact(path)
        if ROUTING_START not in text:
            added = _routing_append(text)
            path.write_bytes((text + added).encode('utf-8'))
            man['routing_rule'] = {'file': plan['routing_file'], 'added': added}
            wrote(plan['routing_file'])
            changed.append(f'{plan["routing_file"]}: added the auto-runner routing rule')
    if cfg_data is not None:
        create(project / autocfg.CONFIG_PATH, json.dumps(cfg_data, indent=2) + '\n')
    if plan['central_add'] is not None:
        path = project / autocfg.CONFIG_PATH
        data = json.loads(path.read_text(encoding='utf-8'))
        if 'central' not in data:
            data['central'] = plan['central_add']
            _write(path, json.dumps(data, indent=2) + '\n')
            man['auto_json_central'] = plan['central_add']
            wrote(autocfg.CONFIG_PATH)
            changed.append('.claude/auto.json: added "central"')
    if plan['queue_path']:
        create(plan['queue_path'], QUEUE_TEMPLATE)
    if plan.get('ci_path') and not plan['ci_path'].exists():
        create(plan['ci_path'], plan['ci_text'])
    for rel, text in plan.get('release_files') or []:
        if not (project / rel).exists():
            create(project / rel, text)
    if plan['gitignore_add']:
        gi = project / '.gitignore'
        text = gi.read_text(encoding='utf-8') if gi.exists() else ''
        if text and not text.endswith('\n'):
            text += '\n'
        _write(gi, text + '\n'.join(plan['gitignore_add']) + '\n')
        man['gitignore_lines'] += [x for x in plan['gitignore_add'] if x not in man['gitignore_lines']]
        wrote('.gitignore')
        changed.append('.gitignore: ' + ', '.join(plan['gitignore_add']))
    if changed:
        _write(project / MANIFEST, json.dumps(man, indent=2) + '\n')
    return changed


def _rel(project, path):
    path = Path(path)
    return (path.relative_to(project) if path.is_absolute() else path).as_posix()


SURFACES = ('cli', 'desktop', 'browser')
SETUP_MESSAGE = 'chore: set up auto-runner'


def planned_paths(plan, with_rules=False):
    """The repo-relative paths apply() may write for this plan (not .auto/ files): checked for local edits before it runs."""
    project, out = plan['project'], []
    if plan['rules'] or plan['auto_compact'] or plan['plugin_keys']:
        out.append(autosafe.SETTINGS_PATH)
    if plan['new_cfg'] is not None or plan['central_add'] is not None:
        out.append(autocfg.CONFIG_PATH)
    if with_rules and plan['rules_file']:
        out.append(plan['rules_file'])
    if plan.get('routing_how') == 'append':
        out.append(plan['routing_file'])
    if plan['queue_path']:
        out.append(plan['queue_path'])
    if plan.get('ci_path'):
        out.append(plan['ci_path'])
    out += [rel for rel, _text in plan.get('release_files') or []]
    if plan['gitignore_add']:
        out.append('.gitignore')
    rels = [_rel(project, p) for p in out]
    return [r for i, r in enumerate(rels) if not r.startswith('.auto/') and r not in rels[:i]]


def _git(project, *args):
    return subprocess.run(['git', '-C', str(project), *args], capture_output=True, text=True)


def dirty_paths(project, paths):
    """-> the paths among `paths` with uncommitted changes (modified, staged or untracked); [] outside a git repo."""
    if not paths:
        return []
    got = _git(project, 'status', '--porcelain', '--untracked-files=all', '--', *paths)
    return [ln[3:].strip().strip('"') for ln in got.stdout.splitlines() if ln.strip()] if got.returncode == 0 else []


def setup_prefix(env=None, surface='cli'):
    """-> (branch prefix '<user>/<account>-claude-<surface>', problems). The prefix is '' when there are problems."""
    if surface not in SURFACES:
        return '', [f'--surface must be one of {", ".join(SURFACES)} (got "{surface}").']
    problems = autosafe.runner_name_problems(env)
    if problems:
        return '', problems
    user, account = autosafe.runner_identity(env)
    return f'{user}/{account}-claude-{surface}', []


def commit_commands(base, paths, prefix=''):
    """The commands that commit setup's files by hand (printed when setup does not commit them itself)."""
    prefix = prefix or '<user>/<account>-claude-cli'
    quoted = ' '.join(f'"{p}"' for p in paths) or '<the files setup wrote>'
    return [f'git switch -c {prefix}/chore/auto-runner-setup' + (f'   (when you are on {base})' if base else ''),
            f'git add -- {quoted}',
            f'git commit -m "{SETUP_MESSAGE}" -- {quoted}',
            f'git push -u origin {prefix}/chore/auto-runner-setup, then open a pull request to {base or "the base branch"}']


def commit_setup(project, base, paths, env=None, surface='cli'):
    """Commit exactly `paths` (what setup wrote) -> (branch, sha), or (None, reason) when nothing was committed.
    On the base branch it first creates and switches to <user>/<account>-claude-<surface>/chore/auto-runner-setup
    (suffix -YYYYMMDD when that branch exists here or on the remote); on any other branch it commits there. The author
    name is the identity prefix, the email comes from git config. Other uncommitted files stay uncommitted. Never pushes."""
    project = Path(project).resolve()
    prefix, problems = setup_prefix(env, surface)
    if problems:
        return None, ' '.join(problems)
    if _git(project, 'rev-parse', '--is-inside-work-tree').stdout.strip() != 'true':
        return None, f'{project} is not a git repository.'
    if _git(project, 'rev-parse', '--verify', '--quiet', 'HEAD').returncode != 0:
        return None, 'the repository has no commits yet.'
    head = _git(project, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    if head.returncode != 0:
        return None, 'HEAD is detached (not on a branch).'
    current = head.stdout.strip()
    paths = [p for p in paths if p in set(dirty_paths(project, paths))]
    if not paths:
        return None, 'nothing changed.'
    branch = current
    if current == base:
        auto_run = _load('autorunner_run', 'auto_run.py')
        remote = autosafe.publish_settings(autocfg.load(project))['remote']
        taken = auto_run.branch_taken(project, remote)
        branch = f'{prefix}/chore/auto-runner-setup'
        if taken(branch):
            branch += '-' + datetime.date.today().strftime('%Y%m%d')
        if taken(branch):
            return None, f'the branch {branch} already exists.'
        switched = _git(project, 'switch', '-c', branch)
        if switched.returncode != 0:
            return None, f'git switch -c {branch} failed: {switched.stderr.strip()}'
    added = _git(project, 'add', '--', *paths)
    if added.returncode != 0:
        return None, f'git add failed on {branch}: {added.stderr.strip()}'
    done =_git(project, '-c', f'user.name={prefix}', 'commit', '-q', '-m', SETUP_MESSAGE, '--', *paths)
    if done.returncode != 0:
        return None, f'git commit failed: {(done.stderr or done.stdout).strip()}'
    return branch, _git(project, 'rev-parse', 'HEAD').stdout.strip()


def remove_plan(project):
    """-> (actions, manifest). Each action is (kind, detail). Only what the manifest says init added."""
    project = Path(project).resolve()
    man = _read_manifest(project)
    actions = []
    if not man:
        return actions, man
    settings, _ = autosafe.load_settings(project)
    present = set(autosafe.deny_list(settings))
    for r in man.get('settings_rules', []):
        if r in present:
            actions.append(('rule', r))
    if man.get('auto_compact') and settings.get(autosafe.AUTO_COMPACT_KEY) == man['auto_compact']:
        actions.append(('compact', f'"{autosafe.AUTO_COMPACT_KEY}" in .claude/settings.json'))
    for key in man.get('settings_plugin', []):
        inner = autosafe.MARKETPLACE if key == 'extraKnownMarketplaces' else autosafe.PLUGIN_ID
        want = autosafe.MARKETPLACE_ENTRY if key == 'extraKnownMarketplaces' else True
        if (settings.get(key) or {}).get(inner) == want:
            actions.append(('plugin', f'{key} for {autosafe.PLUGIN_ID} in .claude/settings.json'))
    added = man.get('auto_json_central')
    if added is not None and _raw_config(project).get('central') == added:
        actions.append(('central', '"central" in .claude/auto.json'))
    rule = man.get('routing_rule')
    if isinstance(rule, dict) and rule.get('file') and rule.get('added'):
        path = project / rule['file']
        try:
            text = _read_exact(path) if path.exists() else ''
        except (OSError, UnicodeDecodeError):
            text = ''
        if rule['added'] in text:
            actions.append(('routing', rule['file']))
        elif ROUTING_START in text:
            actions.append(('keep', f'the routing rule in {rule["file"]}'))
    for rel, sha in man.get('files', {}).items():
        path = project / rel
        if not path.exists():
            continue
        same = _sha(path.read_text(encoding='utf-8')) == sha
        actions.append(('file' if same else 'keep', rel))
    gi = project / '.gitignore'
    have = set(gi.read_text(encoding='utf-8').splitlines()) if gi.exists() else set()
    for line in man.get('gitignore_lines', []):
        if line in have:
            actions.append(('ignore', line))
    return actions, man


def remove(project):
    project = Path(project).resolve()
    actions, man = remove_plan(project)
    done = []
    rules = {d for k, d in actions if k == 'rule'}
    compact = any(k == 'compact' for k, _ in actions)
    plugin = [d for k, d in actions if k == 'plugin']
    if rules or compact or plugin:
        settings, _ = autosafe.load_settings(project)
        if compact:
            settings.pop(autosafe.AUTO_COMPACT_KEY)
        for key in (d.split(' ')[0] for d in plugin):
            settings.get(key, {}).pop(autosafe.MARKETPLACE if key == 'extraKnownMarketplaces' else autosafe.PLUGIN_ID, None)
            if not settings.get(key):
                settings.pop(key, None)
        if rules:
            settings['permissions']['deny'] = [r for r in settings['permissions']['deny'] if r not in rules]
        path = project / autosafe.SETTINGS_PATH
        empty = settings in ({}, {'permissions': {'deny': []}})
        if man.get('settings_created') and empty:
            path.unlink()
            done.append('removed .claude/settings.json (init created it and nothing else is in it)')
        else:
            _write(path, json.dumps(settings, indent=2) + '\n')
            if rules:
                done.append('removed deny rules: ' + ', '.join(sorted(rules)))
            if compact:
                done.append(f'removed "{autosafe.AUTO_COMPACT_KEY}" from .claude/settings.json')
            if plugin:
                done.append(f'removed {autosafe.PLUGIN_ID} from .claude/settings.json')
    if any(k == 'central' for k, _ in actions):
        path = project / autocfg.CONFIG_PATH
        data = json.loads(path.read_text(encoding='utf-8'))
        data.pop('central', None)
        _write(path, json.dumps(data, indent=2) + '\n')
        done.append('removed "central" from .claude/auto.json')
    for kind, rel in actions:
        if kind == 'routing':
            path = project / rel
            text, added = _read_exact(path), man['routing_rule']['added']
            i = text.rfind(added)
            path.write_bytes((text[:i] + text[i + len(added):]).encode('utf-8'))
            done.append(f'removed the auto-runner routing rule from {rel}')
    for kind, rel in actions:
        if kind == 'file':
            (project / rel).unlink()
            done.append(f'removed {rel}')
    lines = {d for k, d in actions if k == 'ignore'}
    if lines:
        gi = project / '.gitignore'
        keep = [ln for ln in gi.read_text(encoding='utf-8').splitlines() if ln not in lines]
        _write(gi, '\n'.join(keep) + ('\n' if keep else ''))
        done.append('removed .gitignore lines: ' + ', '.join(sorted(lines)))
    if man:
        (project / MANIFEST).unlink()
        done.append(f'removed {MANIFEST.as_posix()}')
    return done


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--project', default=os.environ.get('CLAUDE_PROJECT_DIR') or '.')
    ap.add_argument('--apply', action='store_true', help='write the changes (default: preview only)')
    ap.add_argument('--with-rules', action='store_true', help='write AUTO_RULES.md when the project has no CLAUDE.md')
    ap.add_argument('--remove', action='store_true', help='take away what init added (preview unless --apply)')
    ap.add_argument('--central-url', default='', help='the central service, e.g. https://auto-runner-central.vercel.app')
    ap.add_argument('--central-project', default='', metavar='SLUG',
                    help="the project's slug on the central service (default: read from this folder's origin)")
    ap.add_argument('--token-env', default='', help='the variable that holds the token (default AUTO_RUNNER_TOKEN_<SLUG>)')
    ap.add_argument('--local', action='store_true', help='no central service: answer blockers on this machine')
    ap.add_argument('--allow-env-read', action='store_true', help='let the agent read .env files (no Read(./.env) rules)')
    ap.add_argument('--no-commit', action='store_true', help='after --apply, leave the written files uncommitted')
    ap.add_argument('--surface', choices=SURFACES, default='cli',
                    help='where this session runs, for the setup branch <user>/<account>-claude-<surface>/... (default cli)')
    a = ap.parse_args(argv)
    project = Path(a.project).resolve()
    if a.remove:
        actions, man = remove_plan(project)
        if not man:
            print('Nothing recorded: init has not added anything here.')
            return 0
        for kind, detail in actions:
            print({'rule': 'remove deny rule', 'file': 'remove file', 'ignore': 'remove .gitignore line',
                   'routing': 'remove the auto-runner routing rule from', 'central': 'remove', 'compact': 'remove', 'plugin': 'remove',
                   'keep': 'KEEP (edited since init)'}[kind] + f': {detail}')
        if a.apply:
            for line in remove(project):
                print(line)
        else:
            print('Preview only. Add --apply to remove.')
        return 0
    central = {'local': True} if a.local else (
        {'url': a.central_url, 'project': a.central_project, 'token_env': a.token_env}
        if a.central_url or a.central_project else None)
    plan = make_plan(project, central, allow_env_read=a.allow_env_read)
    for line in describe(plan):
        print(line)
    if plan['problems'] or plan['central_problems']:
        return 1
    if not a.apply:
        print('Preview only. Add --apply to write.')
        return 0
    targets = planned_paths(plan, a.with_rules)
    dirty = dirty_paths(project, targets)          # before apply: the person's own edits are never committed for them
    changed = apply(plan, a.with_rules)
    print('Done.' if changed else 'Nothing to do: already set up.')
    for c in changed:
        print(f'  {c}')
    written = plan.get('written') or []
    if written:
        report_commit(project, written, dirty, a.no_commit, a.surface)
    return 0


def report_commit(project, written, dirty, no_commit, surface, env=None):
    """After --apply: commit setup's files (commit_setup) or say why not and print the commands to do it by hand."""
    try:
        base = autocfg.detect_base_branch(project)
    except autocfg.BaseBranchUnknown as e:
        base, reason = '', f'the base branch is unknown ({e})'
    else:
        reason = ''
    prefix, _ = setup_prefix(env, surface)
    if no_commit:
        reason = '--no-commit was given'
    elif dirty:
        reason = ('these files had uncommitted changes before setup, so committing them would include your edits: '
                  + ', '.join(dirty))
    if not reason:
        branch, got = commit_setup(project, base, written, env, surface)
        if branch:
            print(f'Committed setup\'s files on branch {branch} ({got[:7]}): ' + ', '.join(written))
            print(f'Next: push it and open a pull request to {base}: git push -u origin {branch}')
            return branch
        reason = got
    print(f'Not committed: {reason}')
    print('To commit setup\'s files yourself:')
    for c in commit_commands(base, written, prefix):
        print(f'  {c}')
    return None


if __name__ == '__main__':
    autosafe.utf8_console()
    sys.exit(main())
