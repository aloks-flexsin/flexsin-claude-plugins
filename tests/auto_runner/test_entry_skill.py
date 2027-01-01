"""The one entry point: the `auto-runner` skill, the hidden commands and the hook strings. The skill is an instruction to
Claude, so these tests check what it says and in what order; the real Claude Code check is manual."""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / 'auto-runner'
SKILL = ROOT / 'skills' / 'auto-runner' / 'SKILL.md'
CONFIRM_CODED = ('close_task', 'decide_plan', 'remove_member', 'revoke_account_tokens')


def parts():
    _, head, body = SKILL.read_text(encoding='utf-8').split('---', 2)
    return head, body


def test_frontmatter_names_the_skill_and_leaves_chat_invocation_on():
    head, _ = parts()
    assert re.search(r'^name: auto-runner$', head, re.M) and 'argument-hint:' in head
    assert 'disable-model-invocation' not in head and 'user-invocable' not in head
    description = re.search(r'^description: (.*)$', head, re.M).group(1).strip('"')
    assert description.startswith('Pick up a task') and 'T-12' in description


def test_allowed_tools_cover_the_routine_calls_under_both_names_and_no_confirm_coded_tool():
    head, _ = parts()
    tools = re.findall(r'^  - (.+)$', head, re.M)
    for name in ('claim_next', 'renew_claim', 'post_plan', 'finish_task', 'whoami', 'confirm_setup',
                 'get_attachment'):
        assert 'mcp__flexsin-central__' + name in tools
        assert 'mcp__plugin_auto-runner_flexsin-central__' + name in tools
    for name in CONFIRM_CODED:
        assert not any(t.endswith('__' + name) for t in tools)
    assert not any(t.endswith('__*') for t in tools)                   # a wildcard would pre-approve the confirm-coded ones
    assert 'Bash(git worktree:*)' in tools and 'Bash(gh pr merge --auto:*)' in tools
    assert 'Bash' not in tools and not any('force' in t for t in tools)


def test_every_route_is_present_in_order():
    _, body = parts()
    routes = ('`whoami`', 'central://rules/work', '`claim_next` with `number`', '`add_task`', 'central://rules/intake',
              '`my_work`', '`answer_blocker`', '`release_claim`', '`set_task_manual`', 'autoupdate.py" check',
              'Ask one clarifying question')
    at = [body.index(r) for r in routes]
    assert at == sorted(at)
    assert body.index('git remote get-url origin') < body.index('`whoami`')
    assert 'git worktree add ../<repo>.tasks/T-<n>' in body and 'until `claim_next` returns nothing' in body


def test_plugin_files_are_named_with_the_plugin_folder():
    _, body = parts()
    found = list(re.finditer(r'(\S*?)(commands/[\w-]+\.md|bin/\w+\.py)', body))
    assert found
    for m in found:
        assert m.group(1).endswith('${CLAUDE_PLUGIN_ROOT}/'), m.group(0)


def test_no_routine_step_asks_for_approval():
    _, body = parts()
    lowered = body.lower().replace('do not ask the person to accept the plan', '')
    for phrase in ('accept the plan', 'ask whether', 'after one yes', 'ask once'):
        assert phrase not in lowered
    for kept in ('destructive migrations', 'new secrets', 'licences', 'architecture change', 'confirm-coded'):
        assert kept in body


def test_every_command_is_hidden_from_the_menu_and_keeps_its_description():
    files = sorted((ROOT / 'commands').glob('*.md'))
    assert len(files) == 18
    for f in files:
        head = f.read_text(encoding='utf-8').split('---', 2)[1]
        assert re.search(r'^user-invocable: false\s*$', head, re.M), f.name
        assert re.search(r'^description: \S', head, re.M), f.name
    for name in ('start', 'stop', 'tick'):
        head = (ROOT / 'commands' / (name + '.md')).read_text(encoding='utf-8').split('---', 2)[1]
        assert '/loop /mcp__flexsin-central__work' not in head and 'use /auto-runner' in head


def test_the_hook_points_to_the_one_command():
    spec = importlib.util.spec_from_file_location('autohook', ROOT / 'bin' / 'autohook.py')
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    assert '/auto-runner' in hook.REMINDER and 'pick up a task' in hook.REMINDER and ':auto' not in hook.REMINDER
    assert '/auto-runner (it builds' in hook.BLOCKED and '/auto-runner allow edits' in hook.BLOCKED and ':allow-edits' not in hook.BLOCKED
    assert '/auto-runner setup' in hook.COMPACT_REMINDER and ':init' not in hook.COMPACT_REMINDER
    assert hook.ALLOW_COMMAND == '/auto-runner:allow-edits'


def test_command_frontmatter_values_with_a_colon_are_quoted_so_the_file_still_parses():
    # an unparseable header makes Claude Code drop every field of the file, user-invocable: false included
    for f in sorted((ROOT / 'commands').glob('*.md')) + sorted((ROOT / 'skills').glob('*/SKILL.md')):
        head = f.read_text(encoding='utf-8').split('---', 2)[1]
        for line in re.findall(r'^[\w-]+: .*$', head, re.M):
            value = line.split(': ', 1)[1]
            assert not (': ' in value or value.startswith(('[', '(', '<'))) or value.startswith('"'), (f.name, line)
