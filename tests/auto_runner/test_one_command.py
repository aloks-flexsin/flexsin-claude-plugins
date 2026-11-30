"""auto-runner plugin: one command to start (central task T-39, O4 and O5). `/auto-runner:start ["task"]` sets up when
needed, makes sure the always-on watcher runs, and adds the task; `/auto-runner:setup <slug>` ends with the runner
working. The command files are instructions to Claude, so these tests check what they tell it to do, in order."""
from pathlib import Path

COMMANDS = Path(__file__).resolve().parents[2] / 'auto-runner' / 'commands'


def text(name):
    return (COMMANDS / name).read_text(encoding='utf-8')


def order(body, *parts):
    at = [body.index(p) for p in parts]
    assert at == sorted(at), parts


def test_start_sets_up_then_keeps_the_runner_working_then_adds_the_task():
    body = text('start.md')
    order(body, 'autocentral.py" status', 'commands/setup.md', 'autocentral.py" identity',
          'autoservice.py" status', 'install --project', '--apply', 'autotasks.py" add --title')
    assert 'never a second watcher' in body and 'run_in_background: true' in body
    assert '--description-file .auto/run/add-description.md' in body
    assert 'With no arguments, skip this step' in body


def test_start_says_the_watcher_supervises_and_keeps_the_old_supervisor_for_one_release():
    body = text('start.md')
    assert 'supervise_minutes' in body and 'no separate supervisor to start' in body
    assert 'autosupervisor.py" watch' in body and 'no longer needed' in body


def test_setup_ends_with_the_runner_working():
    body = text('setup.md')
    step6 = body[body.index('6. **Start the runner**'):body.index('7. **Deploy.**')]
    assert 'install --project' in step6 and '`--apply`' in step6 and 'one clear yes' in step6
    assert 'also supervises' in step6
    finish = body[body.index('8. Finish'):]
    assert 'the runner is working' in finish
    assert 'Finish with the next step: `/auto-runner:start` to work hands-free' not in body     # no separate start step


def test_setup_saves_the_identity_once():
    body = text('setup.md')
    step3 = body[body.index('3. **Identity.**'):body.index('4. **Capabilities**')]
    assert 'identity --user <name> --account' in step3 and 'Never guess' in step3
