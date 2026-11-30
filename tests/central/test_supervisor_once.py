"""Central service and plugin: each Supervisor decision happens once when every developer's watcher supervises
(central task T-39, O3). A merge `decided` and a deploy `started` hold a short lease; a task the Supervisor adds is
refused while an open task has its title; the pass skips on 409 instead of reporting an error."""
import datetime

from central import tasks

from tests.auto_runner.fake_forge import FakeForge

from .test_account_admin import new_client
from .test_repo_url import AT, conn, world  # noqa: F401  (fixtures)
from .test_supervisor_api import add_as_supervisor
from .test_supervisor_e2e import (MERGER, _Deployer, add, audit_for, deploy_reader, finish, http_for, pr_entry, reader,
                                  release_reader, release_tasks, sup, sup_mod)  # noqa: F401  (sup is a fixture)
from .test_tasks import START, api, clock, team  # noqa: F401  (fixtures)

DEPLOYS = '/api/v1/supervisor/deploys?project=alpha'


def merge(app, token, n, phase, sha='s'):
    return api(app, 'POST', '/api/v1/supervisor/tasks/%d/merge' % n, token, dict(phase=phase, sha=sha))


def deploy(app, token, phase, sha='c' * 40):
    return new_client(app).post(DEPLOYS, json={'phase': phase, 'sha': sha}, headers={'Authorization': 'Bearer ' + token})


def test_a_second_merge_decision_waits_for_the_first(app, team, conn, sup, clock):
    n = add(team)
    finish(app, team, n, 61)
    assert merge(app, sup, n, 'decided').status_code == 200
    resp = merge(app, sup, n, 'decided')
    assert resp.status_code == 409 and 'another supervisor' in resp.get_json()['error']
    assert merge(app, sup, n, 'failed').status_code == 200                   # the first one ends: the next may try
    assert merge(app, sup, n, 'decided').status_code == 200
    clock.now = START + datetime.timedelta(minutes=16)                       # a pass that died: the lease runs out
    assert merge(app, sup, n, 'decided').status_code == 200


def test_a_second_deploy_waits_for_the_first(app, team, conn, sup, clock):
    assert deploy(app, sup, 'started').status_code == 200
    resp = deploy(app, sup, 'started', 'd' * 40)
    assert resp.status_code == 409 and 'another supervisor is deploying' in resp.get_json()['error']
    assert deploy(app, sup, 'done').status_code == 200
    assert deploy(app, sup, 'started', 'd' * 40).status_code == 200
    clock.now = START + datetime.timedelta(minutes=21)
    assert deploy(app, sup, 'started', 'e' * 40).status_code == 200


def test_a_task_title_that_is_open_is_not_added_twice(app, team, conn, sup):
    first = add_as_supervisor(app, sup, title='Release 0.2.0')
    assert first.status_code == 201
    again = add_as_supervisor(app, sup, title='  release   0.2.0 ')
    assert again.status_code == 409 and 'already has this title' in again.get_json()['error']
    n = first.get_json()['task']['number']
    conn.execute("UPDATE project_task SET status = 'done' WHERE project_id = ? AND number = ?", (team['alpha']['id'], n))
    conn.commit()
    assert add_as_supervisor(app, sup, title='Release 0.2.0').status_code == 201


def test_two_passes_merge_a_ready_pull_request_once(app, team, conn, sup):
    http = http_for(app, sup)
    n = add(team)
    finish(app, team, n, 71)
    forge = FakeForge({71: pr_entry(sha='abc')})
    real, other = forge.merge, []

    def merge_while_another_pass_runs(pr, sha, method):
        other.extend(sup_mod.merge_step('alpha', http, reader(), 'origin/main', forge, MERGER))
        return real(pr, sha, method)
    forge.merge = merge_while_another_pass_runs
    [mine] = sup_mod.merge_step('alpha', http, reader(), 'origin/main', forge, MERGER)
    assert mine['outcome'] == 'merged' and forge.merges == [(71, 'abc', 'squash')]
    assert [o['outcome'] for o in other] == ['skipped'] and other[0]['reasons'] == ['another supervisor is on it']
    assert len(audit_for(conn, 'supervisor.merge.decided')) == 1 and len(audit_for(conn, 'supervisor.merge.done')) == 1
    assert sup_mod.bad_steps({'plans': [], 'merges': other}) == []                 # skipped is not an error


def test_two_passes_deploy_once(app, team, conn, sup):
    http = http_for(app, sup)
    read = deploy_reader({'command': 'make deploy'})
    other = []

    class Racing(_Deployer):
        def run(self, command, sha, timeout):
            other.extend(sup_mod.deploy_step('alpha', http, read, 'origin/main', _Deployer([0])))
            return super().run(command, sha, timeout)
    d = Racing([0])
    [mine] = sup_mod.deploy_step('alpha', http, read, 'origin/main', d)
    assert mine['outcome'] == 'deployed' and d.ran == ['make deploy']
    assert [o['outcome'] for o in other] == ['skipped'] and other[0]['reasons'] == ['another supervisor is deploying']
    assert len(audit_for(conn, 'supervisor.deploy.started')) == 1
    assert sup_mod.bad_steps({'plans': [], 'merges': [], 'deploys': other}) == []


def test_a_release_another_pass_just_added_is_skipped(app, team, conn, sup, monkeypatch):
    http = http_for(app, sup)
    monkeypatch.setattr(sup_mod, 'add_task', lambda *a, **k: (409, {'error': 'an open task already has this title'}))
    [r] = sup_mod.release_step('alpha', http, release_reader(), 'origin/main')
    assert r['task'] is None and r['error'] is None and r['skipped'] == 'another supervisor added it'
    assert sup_mod.summary({'plans': [], 'merges': [], 'releases': [r]}) == [
        'release: %s skipped: another supervisor added it' % r['version']]
    assert release_tasks(conn, team) == []
