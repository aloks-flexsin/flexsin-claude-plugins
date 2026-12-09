"""Central service: project memory that fills itself (decision record 0013, phase 2, knowledge_derive.py). A plan
decision, a blocker answer, a failed deploy and a run stopped with an error each leave one entry linked to its evidence,
once; the action never fails because of it; the backfill replays the past and is safe to run twice."""
import io

from central import cli, knowledge, knowledge_derive, tasks

from .test_failure_alerts import send
from .test_my_work import building_task, ev
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_supervisor_e2e import sup  # noqa: F401  (fixture)
from .test_supervisor_once import deploy
from .test_tasks import START, add, clock, decide, plan, take, team  # noqa: F401  (fixtures)

TABLES = ('knowledge_edge', 'knowledge_revision', 'knowledge_node')


def entries(conn, kind=None):
    rows = conn.query("SELECT * FROM knowledge_node ORDER BY number")
    return [r for r in rows if kind is None or r['kind'] == kind]


def links_of(conn, team, number):
    return [(e['rel'], e['ref']) for e in knowledge.edges(conn, team['alpha'], 'node:%d' % number)['out']]


def planned(app, team):
    n = add(team)
    plan(app, team, n, take(app, team)['claim'])
    return n


def drop_tables(conn):
    for table in TABLES:
        conn.execute('DROP TABLE %s' % table)
    conn.commit()


# ---------- plans ----------

def test_a_plan_decision_leaves_one_decision_linked_to_the_task(app, team, conn):
    n = planned(app, team)
    assert decide(team, n, 'changes', who='manager', comment='Split the export.').status_code == 302
    [e] = entries(conn)
    assert e['kind'] == 'decision' and e['source'] == 'derived' and e['created_by'] is None
    assert e['title'] == 'Plan sent back: T-%d CSV export' % n and 'Export CSV.' in e['body']
    assert 'manager@example.com' in e['body'] and '"reason": "Split the export."' in e['attrs']
    assert links_of(conn, team, e['number']) == [('decided_in', 'task:%d' % n)]


def test_the_backfill_replays_the_past_once(app, team, conn):
    n = planned(app, team)
    decide(team, n, 'approve')
    conn.execute('DELETE FROM knowledge_edge')
    conn.execute('DELETE FROM knowledge_node')
    conn.commit()
    assert knowledge_derive.backfill(conn, START) == {'plans': 1, 'blockers': 0, 'deploys': 0, 'runs': 0}
    [e] = entries(conn)
    assert e['title'].startswith('Plan approved: T-%d' % n)
    assert knowledge_derive.backfill(conn, START, team['alpha']) == {'plans': 0, 'blockers': 0, 'deploys': 0, 'runs': 0}
    assert len(entries(conn)) == 1


def test_the_backfill_command_prints_what_it_added(app, team, conn, db_url):
    decide(team, planned(app, team), 'approve')
    conn.execute('DELETE FROM knowledge_edge')
    conn.execute('DELETE FROM knowledge_node')
    conn.commit()
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(['knowledge-backfill', '--project', 'alpha'], {'DATABASE_URL': db_url}, out=out, err=err) == 0
    assert 'entries added: 1 plan decisions, 0 blocker answers, 0 failed deploys, 0 stopped runs' in out.getvalue()
    assert cli.main(['knowledge-backfill', '--project', 'nope'], {'DATABASE_URL': db_url}, out=out, err=err) != 0


def test_the_decision_stands_when_the_knowledge_tables_are_missing(app, team, conn):
    n = planned(app, team)
    drop_tables(conn)
    assert decide(team, n, 'approve').status_code == 302
    assert tasks.get(conn, team['alpha']['id'], n)['status'] == 'approved'


def test_an_entry_that_cannot_be_stored_keeps_the_callers_row(app, team, conn, monkeypatch):
    n = planned(app, team)

    def boom(*a, **k):
        raise RuntimeError('numbering broke')
    monkeypatch.setattr(knowledge, '_insert', boom)
    assert decide(team, n, 'approve').status_code == 302
    assert tasks.get(conn, team['alpha']['id'], n)['status'] == 'approved' and entries(conn) == []


def test_a_link_to_something_missing_is_dropped_and_the_entry_kept(team, conn):
    got = knowledge.derive(conn, team['alpha'], 'incident', 'Outage', START, 'test:1',
                           links=[('about', 'task:999'), ('about', 'blocker:nope')])
    assert got['created'] and links_of(conn, team, got['number']) == []
    again = knowledge.derive(conn, team['alpha'], 'incident', 'Outage', START, 'test:1')
    assert again['number'] == got['number'] and not again['created']


def test_central_never_derives_an_access_item(team, conn):
    assert knowledge.derive(conn, team['alpha'], 'access', 'Prod DB', START, 'test:access') is None
    assert entries(conn) == []


# ---------- deploys and runs ----------

def test_a_failed_deploy_is_an_open_incident_once(app, team, conn, sup):  # noqa: F811
    n = add(team)
    sha = 'c' * 40
    assert deploy(app, sup, 'started', sha).status_code == 200
    body = {'phase': 'failed', 'sha': sha, 'reasons': ['health check failed'], 'output': 'boom', 'task': n}
    from .test_account_admin import new_client
    for _ in range(2):
        resp = new_client(app).post('/api/v1/supervisor/deploys?project=alpha', json=body,
                                    headers={'Authorization': 'Bearer ' + sup})
        assert resp.status_code == 200
    [e] = entries(conn)
    assert (e['kind'], e['state']) == ('incident', 'open') and e['title'] == 'Deploy failed: %s (T-%d)' % (sha[:12], n)
    assert 'health check failed' in e['attrs'] and 'boom' in e['body']
    assert links_of(conn, team, e['number']) == [('about', 'task:%d' % n)]
    assert deploy(app, sup, 'done', 'd' * 40).status_code == 409 and len(entries(conn)) == 1


def test_a_run_stopped_with_an_error_is_an_incident_and_a_clean_stop_is_not(app, team, conn, clock):
    n, _ = building_task(app, team)
    send(app, team, [ev('r1', 'run_start', 0, user='alok', task=n), ev('r1', 'run_end', 5, exit=1, reason='red', task=n)])
    send(app, team, [ev('r2', 'run_start', 6, user='alok', task=n), ev('r2', 'run_end', 9, exit=0, task=n)])
    [e] = entries(conn, 'incident')
    assert e['title'] == 'Run stopped on T-%d: tests failing' % n and 'Run r1 stopped with exit 1' in e['body']
    assert links_of(conn, team, e['number']) == [('about', 'task:%d' % n)]
    conn.execute("DELETE FROM knowledge_edge WHERE from_ref = 'node:%d'" % e['number'])
    conn.execute("DELETE FROM knowledge_node WHERE kind = 'incident'")
    conn.commit()
    assert knowledge_derive.backfill(conn, START)['runs'] == 1
