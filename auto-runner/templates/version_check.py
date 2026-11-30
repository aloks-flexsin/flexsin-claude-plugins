"""The `version` check for a project auto-runner builds (central task #33; installed by /auto-runner:init as
`.github/scripts/version_check.py` and run by `.github/workflows/version.yml` on every pull request). Standard library
only; reads nothing but this repository.

    python .github/scripts/version_check.py --base origin/main [--no-changelog]

Rules:
1. The project's version agrees everywhere: every version file (package.json, pyproject.toml, .claude-plugin/plugin.json,
   VERSION and `release.version_files` from `.claude/auto.json`) and the newest `## [x.y.z]` heading of the changelog
   (`changelog.file`, default CHANGELOG.md). Before the first release (no such heading) only the version files must
   agree with each other.
2. A pull request that changes anything besides docs (`docs/`, `*.md`) and the runner's own folder (`.auto/`) adds a
   line to the changelog. `--no-changelog` (the pull request's `no-changelog` label) skips this; nothing else does.
3. A pull request that changes the version moves it forward, never back.
Exit 0 when every rule holds, 1 with one line per problem otherwise.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

KNOWN = ('package.json', 'pyproject.toml', '.claude-plugin/plugin.json', 'VERSION')
HEADING = re.compile(r'^## \[v?(\d+)\.(\d+)\.(\d+)\]', re.M)
JSON_VERSION = re.compile(r'"version"\s*:\s*"v?(\d+)\.(\d+)\.(\d+)"')
TOML_VERSION = re.compile(r'^version\s*=\s*"v?(\d+)\.(\d+)\.(\d+)"', re.M)
PLAIN = re.compile(r'^\s*v?(\d+)\.(\d+)\.(\d+)\s*$')
NO_ENTRY_NEEDED = re.compile(r'(^docs/|\.md$|^\.auto/)')


def version_in(rel, text):
    """-> (major, minor, patch) from a version file's text, or None."""
    if text is None:
        return None
    pattern = JSON_VERSION if rel.endswith('.json') else TOML_VERSION if rel.endswith('.toml') else PLAIN
    m = pattern.search(text)
    return tuple(int(x) for x in m.groups()) if m else None


def heading_version(text):
    found = [tuple(int(x) for x in m.groups()) for m in HEADING.finditer(text or '')]
    return max(found) if found else None


def show(v):
    return '.'.join(map(str, v))


def settings(read):
    """-> (changelog file, version file candidates) from `.claude/auto.json` (read through `read`)."""
    try:
        cfg = json.loads(read('.claude/auto.json') or '{}')
    except ValueError:
        cfg = {}
    cfg = cfg if isinstance(cfg, dict) else {}
    changelog = (cfg.get('changelog') or {}).get('file') if isinstance(cfg.get('changelog'), dict) else None
    extra = (cfg.get('release') or {}).get('version_files') if isinstance(cfg.get('release'), dict) else None
    files = list(KNOWN) + [f for f in (extra or []) if isinstance(f, str) and f not in KNOWN]
    return changelog or 'CHANGELOG.md', files


def versions(read, files):
    """-> {file: version} for the version files that exist and hold a version."""
    out = {}
    for rel in files:
        v = version_in(rel, read(rel))
        if v is not None:
            out[rel] = v
    return out


def problems(read, base_read, changed, added_changelog_lines, no_changelog=False):
    """The three rules on injected readers (`read(path)` for this branch, `base_read(path)` for the base; each returns
    the text or None) -> [problem]."""
    out = []
    changelog, files = settings(read)
    found = versions(read, files)
    heading = heading_version(read(changelog))
    seen = dict(found)
    if heading is not None:
        seen[changelog] = heading
    if len(set(seen.values())) > 1:
        out.append('the version differs: ' + ', '.join(f'{k} says {show(v)}' for k, v in seen.items())
                   + '. Make a release with `autochange.py release --apply`, which updates them together.')
    code = [f for f in changed if not NO_ENTRY_NEEDED.search(f)]
    if code and not added_changelog_lines and not no_changelog:
        out.append(f'{len(code)} file(s) changed (e.g. {code[0]}) but {changelog} gained no entry: add a line under '
                   '"## [Unreleased]" saying what changed (or label the pull request "no-changelog").')
    now = max(seen.values()) if seen else None
    b_changelog, b_files = settings(base_read)
    before_seen = list(versions(base_read, b_files).values())
    b_heading = heading_version(base_read(b_changelog))
    if b_heading is not None:
        before_seen.append(b_heading)
    before = max(before_seen) if before_seen else None
    if before is not None and now is not None and now < before:
        out.append(f'the version goes back from {show(before)} to {show(now)}')
    return out


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, encoding='utf-8', errors='replace',
                          check=True).stdout


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--base', default='origin/main')
    ap.add_argument('--no-changelog', action='store_true')
    a = ap.parse_args(argv)

    def read(path):
        p = Path(path)
        return p.read_text(encoding='utf-8') if p.is_file() else None

    def base_read(path):
        try:
            return git('show', f'{a.base}:{path}')
        except subprocess.CalledProcessError:
            return None
    changelog, _files = settings(read)
    changed = [f for f in git('diff', '--name-only', f'{a.base}...HEAD').splitlines() if f]
    diff = git('diff', '--unified=0', f'{a.base}...HEAD', '--', changelog)
    added = [ln for ln in diff.splitlines() if ln.startswith('+') and not ln.startswith('+++') and ln[1:].strip()]
    found = problems(read, base_read, changed, added, a.no_changelog)
    for p in found:
        print(f'version check: {p}')
    if not found:
        print(f'version check: ok ({len(changed)} file(s) changed)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
