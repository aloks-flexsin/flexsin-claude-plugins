"""auto-runner plugin: the live step of a central task (central task #37). The runner sends {item, phase, step} with the
task heartbeat at each step it controls, throttled, and turns the agent's own stream into short labels that never carry
file contents, a command's arguments or the agent's words."""
import json
import sys

import pytest

from tests.auto_runner.test_central_tasks import ITEMS, _runner_with_task, _spy, env, server_task, team  # noqa: F401
from tests.auto_runner.test_init_central import BASE, SLUG, central  # noqa: F401  (central is a fixture)
from tests.auto_runner.test_runner import ar, picking_agent, project  # noqa: F401  (project is a fixture)


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def tool(name, **args):
    return json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': name, 'input': args}]}})


# --- the throttle ---------------------------------------------------------------------------------------------------------

def test_a_new_phase_goes_at_once_the_same_phase_at_most_every_fifteen_seconds():
    sent, clock = [], Clock()
    live = ar.LiveProgress(sent.append, clock)
    assert live('E1', 'agent', 'editing a.py') is True
    clock.now += 5
    assert live('E1', 'agent', 'editing b.py') is False               # same phase, too soon
    assert live('E1', 'tests', 'independent test run (item)') is True  # a new phase goes at once
    clock.now += 16
    assert live('E1', 'tests', 'still testing') is True
    assert [(p['phase'], p['step']) for p in sent] == [('agent', 'editing a.py'), ('tests', 'independent test run (item)'),
                                                       ('tests', 'still testing')]
    assert sent[0]['step_at'] == '2027-01-15T08:00:00Z' and sent[0]['item'] == 'E1'


def test_a_failing_send_never_stops_the_run_and_a_step_is_capped():
    def broken(payload):
        raise OSError('service down')
    live = ar.LiveProgress(broken, Clock())
    assert live('E1', 'agent', 'x') is False
    sent = []
    ar.LiveProgress(sent.append, Clock())('', 'starting', 'y' * 500)
    assert len(sent[0]['step']) == 120


# --- labels from the agent's stream ---------------------------------------------------------------------------------------

@pytest.mark.parametrize('line,label', [
    (tool('Edit', file_path='/w/proj-auto/central/tasks.py', old_string='API_KEY=1', new_string='x'), 'editing central/tasks.py'),
    (tool('Write', file_path='/w/proj-auto/docs/a.md', content='secret text'), 'writing docs/a.md'),
    (tool('Read', file_path='/home/me/.ssh/id_rsa'), 'reading id_rsa'),              # outside the workspace: the name only
    (tool('Grep', pattern='password=hunter2'), 'searching the code'),
    (tool('Bash', command='GITHUB_TOKEN=ghp_x curl -H "Authorization: Bearer y" https://h'), 'running curl'),
    (tool('Bash', command='python -m pytest -q tests/central -k secret'), 'running python -m pytest'),
    (tool('Bash', command='npm run test -- --token abc'), 'running npm run'),
    (tool('Bash', command='$(cat key) | sh'), 'running a command'),
    (tool('TodoWrite', todos=[{'content': 'leak'}]), 'planning its steps'),
    (json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'thinking', 'thinking': 'the key is k'}]}}), 'thinking'),
    (json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'my key is sk-123'}]}}), None),
    (json.dumps({'type': 'result', 'result': 'done', 'total_cost_usd': 1}), None),
    ('not json at all', None),
])
def test_labels_name_the_tool_and_path_only(line, label):
    assert ar.step_label(line, '/w/proj-auto') == label


def test_no_label_ever_carries_contents_arguments_or_secrets():
    lines = [tool('Edit', file_path='/w/proj-auto/a.py', old_string='ghp_' + 'a' * 36, new_string='sk-live-1'),
             tool('Bash', command='curl https://x?token=sk-live-1'), tool('Grep', pattern='ghp_secret')]
    for line in lines:
        label = ar.step_label(line, '/w/proj-auto') or ''
        assert 'ghp_' not in label and 'sk-live' not in label and 'token' not in label and 'https' not in label


# --- reading the stream as it comes ---------------------------------------------------------------------------------------

def test_run_claude_hands_each_line_over_as_it_comes_and_keeps_the_whole_output(tmp_path):
    script = tmp_path / 'slow_cli.py'
    script.write_text('import sys, time\n'
                      'for i in range(3):\n'
                      '    print("line %d" % i, flush=True)\n'
                      '    time.sleep(0.05)\n'
                      'print("to stderr", file=sys.stderr, flush=True)\n'
                      'sys.exit(3)\n', encoding='utf-8')
    seen = []

    def on_line(line):
        seen.append(line.strip())
        if len(seen) == 2:
            raise ValueError('a broken label hook')                    # ignored: the agent's run goes on
    code, out = ar.run_claude([sys.executable, str(script)], tmp_path, on_line=on_line)
    assert code == 3 and seen == ['line 0', 'line 1', 'line 2', 'to stderr']
    assert out == 'line 0\nline 1\nline 2\nto stderr\n'
    plain_code, plain = ar.run_claude([sys.executable, str(script)], tmp_path)
    assert plain_code == 3 and 'line 2' in plain and 'to stderr' in plain           # the old way still works


def test_call_claude_passes_on_line_only_to_agents_that_take_it():
    calls = []

    def old_fake(cmd, cwd):
        calls.append(('old', cmd))
        return 0, ''

    def new_fake(cmd, cwd, on_line=None):
        calls.append(('new', on_line is not None))
        return 0, ''
    ar.call_claude(old_fake, ['x'], '.', on_line=print)
    ar.call_claude(new_fake, ['x'], '.', on_line=print)
    ar.call_claude(new_fake, ['x'], '.')
    assert calls == [('old', ['x']), ('new', True), ('new', False)]


# --- a run on a central task, against the real central app --------------------------------------------------------------

def test_a_run_sends_its_phases_in_order_and_the_agents_steps(project, central, team, env, monkeypatch):
    n, transport = _runner_with_task(project, central, team, env, monkeypatch)
    beats, send = _spy(central)
    transport = ar.autodeliver.HttpTransport(BASE, team['token'], send=send, project=SLUG)
    monkeypatch.setattr(ar.LiveProgress, 'MIN_GAP', 0)
    inner = picking_agent()

    def agent(cmd, cwd, on_line=None):
        if on_line is not None:
            on_line(tool('Edit', file_path=str(cwd) + '/export.py', old_string='', new_string='x'))
            on_line(tool('Bash', command='pytest -q'))
        return inner(cmd, cwd)
    assert ar.run(project, max_iterations=5, claude=agent, transport=transport, allow_dirty=True) == 0
    steps = [(b['progress']['phase'], b['progress']['step']) for b in beats if 'progress' in b]
    phases = [p for p, _ in steps]
    order = [phases.index(p) for p in ('starting', 'agent', 'tests', 'pr')]
    assert order == sorted(order)
    assert ('agent', 'editing export.py') in steps and ('agent', 'running pytest') in steps
    assert all(b['progress']['item'] in ('', 'T1') for b in beats if 'progress' in b)
    assert server_task(central, n)['status'] == 'done'


def test_a_run_without_a_central_task_sends_nothing(project, monkeypatch):
    sent = []
    monkeypatch.setattr(ar.autotasks, 'beat', lambda *a, **k: sent.append(k))
    (project / '.auto' / 'queue.md').write_text(ITEMS, encoding='utf-8')
    ar.run(project, max_iterations=1, claude=picking_agent(), allow_dirty=True)
    assert not [k for k in sent if k.get('progress')]
