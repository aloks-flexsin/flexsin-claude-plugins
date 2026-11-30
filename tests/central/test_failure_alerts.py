"""Central service: alerts on failure (central task #31). A run that stops for a reason someone must act on notifies the
task's assignee once; a runner whose beats stop without a clean stop notifies its person once per silence."""
import datetime

from central import notifications

from .test_my_work import building_task, ev
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_runners import LABEL, beat
from .test_tasks import START, api, clock, team  # noqa: F401  (fixtures)


def rows(conn, kind):
    return conn.query("SELECT * FROM notification WHERE kind = ? ORDER BY created_at, id", (kind,))


def send(app, team, events, who='dev'):
    resp = api(app, 'POST', '/api/v1/events', team['token'][who], events)
    assert resp.status_code == 200, resp.get_data(as_text=True)


def test_a_failed_run_notifies_the_tasks_assignee_once_with_the_next_step(app, team, conn, clock):
    n, _ = building_task(app, team)
    send(app, team, [ev('r1', 'run_start', 0, user='alok', task=n), ev('r1', 'run_end', 5, exit=1, reason='red', task=n)])
    (row,) = rows(conn, 'run_stopped')
    assert row['account_id'] == team['accounts']['dev']['id'] and row['link'] == '/projects/alpha/tasks/%d' % n
    assert row['text'] == 'Run stopped on T-%d CSV export: tests failing. Next: Fix the failing test, then run again.' % n
    assert row['resolved_at'] is None and row['push_state'] == 'off'
    send(app, team, [ev('r2', 'run_start', 10, user='alok', task=n), ev('r2', 'run_end', 15, exit=1, reason='red', task=n)][1:])
    assert len(rows(conn, 'run_stopped')) == 1                       # the same stop still unresolved: no second alert
    page = team['clients']['dev'].get('/notifications').get_data(as_text=True)
    assert 'Run stopped on T-%d CSV export: tests failing.' % n in page


def test_a_new_run_on_the_task_resolves_the_alert(app, team, conn, clock):
    n, _ = building_task(app, team)
    send(app, team, [ev('r1', 'run_start', 0, user='alok', task=n), ev('r1', 'run_end', 5, exit=1, reason='no_progress', task=n)])
    send(app, team, [ev('r2', 'run_start', 20, user='alok', task=n)])
    (row,) = rows(conn, 'run_stopped')
    assert row['resolved_at'] is not None
    send(app, team, [ev('r2', 'run_end', 30, exit=1, reason='error', task=n)])
    assert sorted(r['resolved_at'] is None for r in rows(conn, 'run_stopped')) == [False, True]   # a new stop alerts again


def test_quiet_endings_do_not_alert(app, team, conn, clock):
    n, _ = building_task(app, team)
    for i, (code, reason) in enumerate(((0, 'queue_empty'), (75, 'usage_limit'), (1, 'usage_threshold'),
                                        (1, 'stop_file'), (1, 'claim_lost'))):
        send(app, team, [ev('q%d' % i, 'run_end', i, exit=code, reason=reason, task=n)])
    assert rows(conn, 'run_stopped') == []


def test_a_run_without_a_task_alerts_the_person_whose_runner_sent_it(app, team, conn, clock):
    send(app, team, [ev('r9', 'run_start', 0, user='alok'), ev('r9', 'run_end', 3, exit=1, reason='leftovers')])
    (row,) = rows(conn, 'run_stopped')
    assert row['account_id'] == team['accounts']['dev']['id'] and row['link'] == '/projects/alpha/runs'
    assert row['text'].startswith('Run stopped on a run: uncommitted files left.') and row['dedupe'].endswith(':r9:stopped')


def test_a_silent_runner_alerts_its_person_once_and_beating_again_resolves_it(app, team, conn, clock):
    assert beat(app, team, state='building #3', task=3).status_code == 200
    clock.now = START + datetime.timedelta(hours=1)
    team['clients']['viewer'].get('/projects/alpha/tasks')
    assert rows(conn, 'runner_silent') == []                         # not yet two hours
    clock.now = START + datetime.timedelta(hours=2, minutes=1)
    team['clients']['viewer'].get('/projects/alpha/tasks')           # someone opens the board: a contact
    (row,) = rows(conn, 'runner_silent')
    assert row['account_id'] == team['accounts']['dev']['id'] and row['link'] == '/projects/alpha/runs#runners'
    assert row['text'].startswith('Runner silent: ') and 'has sent nothing since' in row['text']
    team['clients']['viewer'].get('/projects/alpha/runs')
    team['clients']['dev'].get('/my')
    assert len(rows(conn, 'runner_silent')) == 1                     # once per silence, not every contact
    assert beat(app, team, state='watching').status_code == 200      # it is back
    (row,) = rows(conn, 'runner_silent')
    assert row['resolved_at'] is not None


def test_another_runners_beat_notices_the_silence(app, team, conn, clock):
    assert beat(app, team).status_code == 200
    clock.now = START + datetime.timedelta(hours=3)
    assert beat(app, team, who='manager', label='manager-runner').status_code == 200
    (row,) = rows(conn, 'runner_silent')
    assert row['account_id'] == team['accounts']['dev']['id']


def test_a_clean_stop_or_a_stop_request_is_not_a_silence(app, team, conn, clock):
    assert beat(app, team, state='stopped').status_code == 200        # the watcher's last beat after .auto/STOP
    assert beat(app, team, who='manager', label='manager-runner').status_code == 200
    conn.execute("UPDATE runner SET control = 'stop' WHERE label = 'manager-runner'")
    conn.commit()
    clock.now = START + datetime.timedelta(hours=5)
    team['clients']['dev'].get('/my')
    team['clients']['viewer'].get('/projects/alpha/runs')
    assert rows(conn, 'runner_silent') == []


def test_kinds_are_known_and_keys_are_stable(team):
    assert {'run_stopped', 'runner_silent'} <= set(notifications.KINDS)
    project = team['alpha']
    assert notifications.run_key(project, {'run': 'x', 'detail': {'task': 4}}) == 'task:%s:4:stopped' % project['id']
    assert notifications.run_key(project, {'run': 'x', 'detail': {'task': True}}) == 'run:%s:x:stopped' % project['id']
