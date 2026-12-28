"""auto-runner plugin: the hook that blocks force pushes, branch deletion and ruleset changes (decision record 0020)."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parents[2] / 'auto-runner' / 'bin'
_spec = importlib.util.spec_from_file_location('autorunner_gitguard_t', BIN / 'autogitguard.py')
gg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gg)

BLOCKED = [
    'git push --force', 'git push -f origin b', 'git push -uf origin b --no-verify', 'git push --force-with-lease',
    'git push --force-with-lease=b:abc origin b', 'git push origin +b', 'git push origin +a:b', 'git push --mirror',
    'git push origin --delete b', 'git push -d origin b', 'git push origin --del b', 'git push origin :b', 'git push --prune origin',
    'git -C /x push -uf origin b', 'git -c user.name=x --no-pager push -f', 'cd x && git push origin +b', 'git fetch; git push -f',
    'git status\ngit push -f', 'git push \\\n  --force origin b', 'GIT_TRACE=1 git push -f', 'sudo -E git push -f',
    'timeout 60 git push -f', 'env A=1 git push -f', '/usr/bin/git push -f', '"C:\\Program Files\\Git\\cmd\\git.exe" push -f',
    'C:/Git/bin/git.exe push -f', '& git push -f', 'bash -c "git push -f"', "sh -lc 'cd x && git push --force'",
    'powershell -Command git push -f', 'eval "git push -f"', 'bash <<EOF\ngit push -f\nEOF', '(git push -f)', 'echo $(git push -f)',
    'if true; then git push -f; fi', 'git push 2>&1 --force', "# it's fine\ngit push -f", 'git push -f | tail -1',
    'git branch -D b', 'git branch --delete --force b', 'git branch -d -f b', 'git branch -df b',
    'gh pr merge 5 --squash --delete-branch', 'gh pr merge 5 -sd', 'gh repo delete o/r --yes',
    'gh api -X DELETE repos/o/r/rulesets/5', 'gh api -XPUT repos/o/r/rulesets/5 --input x.json', 'gh api $R/rulesets --input x.json',
    'gh api --method=patch repos/o/r/rulesets/5 -f enforcement=disabled', 'gh api repos/o/r/rulesets -f name=x',
    'gh api -X DELETE repos/o/r/branches/main/protection', 'gh api -X PUT repos/o/r/branches/feat/x/protection/enforce_admins',
    'gh api -X DELETE $R/git/refs/heads/b', 'gh api -X PATCH repos/o/r/git/refs/heads/b -f sha=1 -F force=true',
    "gh api graphql -f query='mutation { deleteRef(input: {refId: \"x\"}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { deleteRepositoryRuleset(input: {}) { x } }'",
    'curl -X DELETE https://api.github.com/repos/o/r/git/refs/heads/b',
    'curl -sXPUT -d @x.json https://api.github.com/repos/o/r/rulesets/5',
    'curl --json \'{"sha":"1","force":true}\' -X PATCH https://api.github.com/repos/o/r/git/refs/heads/b',
    'Invoke-RestMethod -Method Delete -Uri https://api.github.com/repos/o/r/rulesets/5',
]

ALLOWED = [
    '', None, 'ls', 'git status', 'git push', 'git push -u origin b', 'git push origin a:b', 'git push origin HEAD:refs/heads/b',
    'git push origin :', 'git push --no-force-with-lease origin b', 'git push --follow-tags', 'git push -o --force origin b',
    'git push --dry-run origin b', 'git push origin fix-f', 'git push --set-upstream origin feat/force-delete',
    'git commit -m "never git push --force"', "git commit -m 'x; git push -f'", 'grep -rn "git push --force" .', 'echo git push -f',
    'git log --grep="push --force"', 'git fetch --prune', 'git fetch -f', 'git branch -d b', 'git branch -m a b', 'git branch -f b HEAD',
    'git branch --show-current', 'git checkout -f', 'git clean -fd', 'git worktree remove --force x', 'git remote prune origin',
    'git commit -F - <<\'EOF\'\nBlock it\n\ngit push --force origin b\nEOF',
    'git commit -m "$(cat <<\'EOF\'\nIt\'s about\ngit push --force\nEOF\n)"', 'cat > a.md <<EOF\ngit push -f\nEOF\ngit push origin b',
    '# git push --force', 'rm -f x && git push origin b', 'git push origin b && rm -rf build -d',
    'gh pr merge 5 --merge', 'gh pr merge 5 -b "-d" -m', 'gh pr merge 5 --delete-branch=false',
    'gh api repos/o/r/rulesets', 'gh api -X GET repos/o/r/rulesets -f per_page=5', 'gh api repos/o/r/branches/main/protection --jq .url',
    'gh api repos/o/r/git/refs -f ref=refs/heads/b -f sha=1', 'gh api -X PATCH repos/o/r/git/refs/heads/b -f sha=1',
    'gh api repos/o/r/issues/5/comments -f body="see /rulesets/5 and git push --force"', 'gh api -X PUT repos/o/r/pulls/5/merge -f sha=1',
    "gh api graphql -f query='query { viewer { login } }'", 'curl https://api.github.com/repos/o/r/rulesets',
    'curl -X DELETE https://example.com/rulesets/5', 'git push origin "unbalanced',
]


@pytest.mark.parametrize('command', BLOCKED)
def test_blocked(command):
    assert gg.reason(command)


@pytest.mark.parametrize('command', ALLOWED)
def test_allowed(command):
    assert gg.reason(command) == ''


def run(p, command, tool='Bash'):
    body = json.dumps({'session_id': 's1', 'cwd': str(p), 'tool_name': tool, 'tool_input': {'command': command}})
    r = subprocess.run([sys.executable, str(BIN / 'autohook.py'), 'git'], input=body, capture_output=True, text=True,
                       env={'PATH': '', 'SYSTEMROOT': '', 'CLAUDE_PROJECT_DIR': str(p)})
    return r.returncode, r.stderr


def test_the_hook_as_a_real_process(tmp_path):
    assert run(tmp_path, 'git push -f') == (0, '')             # not an auto-runner project
    (tmp_path / '.claude').mkdir()
    config = tmp_path / '.claude' / 'auto.json'
    for text in ('{}', '{"safety": {"git_guard": true}}', 'not json', '{"safety": {"git_guard": "false"}}'):
        config.write_text(text, encoding='utf-8')
        code, err = run(tmp_path, 'git push -f')
        assert code == 2 and 'ask the person' in err and 'git_guard' not in err, text
        assert run(tmp_path, 'git push origin b') == (0, '')
    config.write_text('{"safety": {"git_guard": false}}', encoding='utf-8')
    assert run(tmp_path, 'git push -f') == (0, '')
