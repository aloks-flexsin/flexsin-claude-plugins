"""Central service: when will each waiting task probably be picked (central task #34, J3 and J6). picktime.labels on
small fixtures of tasks, people and runners; then the board and the task page show the labels."""
import datetime
import json

from central import picktime, runners, tasks

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

EPOCH = int(START.timestamp())


def acct(team, who):
    return team['accounts'][who]


def task(conn, team, who, title, status='open', **kw):
    row = tasks.create(conn, team['alpha'], acct(team, 'admin'), acct(team, who) if who else None, title, '', START,
                       status=status, **kw)
    return row['number']


def done(conn, team, who, minutes):
    n = task(conn, team, who, 'Done in %d min' % minutes)
    conn.execute("UPDATE project_task SET status = 'done', facts = ? WHERE project_id = ? AND number = ?",
                 (json.dumps({'duration_s': minutes * 60}), team['alpha']['id'], n))
    conn.commit()
    return n


def runner(conn, team, who, label, state='watching', task_number=None, moment=START, **usage):
    runners.beat(conn, team['alpha'], acct(team, who), label, state, task_number, 0, moment, usage)


def labels(conn, team, moment=START):
    return {n: v['text'] for n, v in picktime.labels(conn, team['alpha'], moment).items()}


def test_a_watching_runner_gives_next_then_after_with_the_median(conn, team):
    for m in (10, 20, 50):
        done(conn, team, 'dev', m)                                 # dev's median: 20 min
    a1 = task(conn, team, 'dev', 'A1', 'approved')
    a2 = task(conn, team, 'dev', 'A2')
    a3 = task(conn, team, 'dev', 'A3', priority=1)                 # priority first among the open ones
    runner(conn, team, 'dev', 'dev-laptop')
    got = labels(conn, team)
    assert got[a1] == 'Estimate: Next'
    assert got[a3] == 'Estimate: after T-%d (~20 min)' % a1
    assert got[a2] == 'Estimate: after T-%d (~40 min)' % a3


def test_a_busy_runner_puts_its_task_ahead_and_no_history_means_30_min(conn, team):
    busy = task(conn, team, 'dev', 'Busy', 'approved')
    t = task(conn, team, 'dev', 'Waits')
    runner(conn, team, 'dev', 'dev-laptop', 'building #%d' % busy, busy)
    conn.execute("UPDATE project_task SET status = 'building', claim_id = 'c', claim_runner = 'dev-laptop', heartbeat_at = ?"
                 " WHERE number = ? AND project_id = ?", ('2026-11-23T09:00:00Z', busy, team['alpha']['id']))
    conn.commit()
    got = labels(conn, team)
    assert busy not in got and got[t] == 'Estimate: after T-%d (~30 min)' % busy


def test_limited_weekly_paused_silent_and_no_runner(conn, team):
    team_rows = {}
    lim = task(conn, team, 'dev', 'Limited')
    runner(conn, team, 'dev', 'dev-laptop', 'paused: usage limit', limited_until=EPOCH + 2 * 3600 + 10 * 60)
    team_rows['weekly'] = task(conn, team, 'manager', 'Weekly')
    runner(conn, team, 'manager', 'mgr', usage=json.dumps({'seven_day': {'utilization': 1.0, 'resets_at': EPOCH + 3 * 86400}}))
    got = labels(conn, team)
    assert got[lim] == 'Estimate: after 11:10 (usage limit)'
    assert got[team_rows['weekly']] == 'Estimate: after Thu 09:00 (weekly limit)'


def test_quiet_people_get_their_runners_state(conn, team):
    p = task(conn, team, 'dev', 'Paused one')
    runner(conn, team, 'dev', 'dev-laptop', 'paused')
    s = task(conn, team, 'manager', 'Silent one')
    runner(conn, team, 'manager', 'mgr', moment=START - datetime.timedelta(hours=3))
    o = task(conn, team, 'owner', 'Nobody')
    got = labels(conn, team)
    assert got[p] == 'Estimate: paused' and got[s] == 'Estimate: runner silent' and got[o] == 'Estimate: no runner watching'


def test_a_task_waiting_on_an_unfinished_dependency_is_skipped(conn, team):
    first = task(conn, team, 'dev', 'First')
    later = task(conn, team, 'dev', 'Later', depends_on=[first])
    runner(conn, team, 'dev', 'dev-laptop')
    got = labels(conn, team)
    assert got[first] == 'Estimate: Next' and later not in got


def test_a_pool_task_goes_to_the_earliest_watching_runner_after_its_own(conn, team):
    d1 = task(conn, team, 'dev', 'Dev one')
    m1 = task(conn, team, 'manager', 'Mgr one')
    m2 = task(conn, team, 'manager', 'Mgr two')
    pool = task(conn, team, None, 'Pool one')
    runner(conn, team, 'dev', 'dev-laptop')
    runner(conn, team, 'manager', 'mgr')
    got = labels(conn, team)
    assert got[d1] == 'Estimate: Next' and got[m1] == 'Estimate: Next'
    assert got[m2] == 'Estimate: after T-%d (~30 min)' % m1
    assert got[pool] == 'Estimate: after T-%d (~30 min)' % d1          # dev's lane is free sooner


def test_a_watching_runner_wins_over_a_silent_one(conn, team):
    t = task(conn, team, 'dev', 'Mine')
    runner(conn, team, 'dev', 'old-box', moment=START - datetime.timedelta(hours=5))
    runner(conn, team, 'dev', 'dev-laptop')
    assert labels(conn, team)[t] == 'Estimate: Next'


def test_candidates_is_read_only_and_matches_take_next(conn, team):
    a = task(conn, team, 'dev', 'A', 'approved')
    task(conn, team, 'dev', 'B')
    before = conn.query('SELECT number, status, claim_id FROM project_task ORDER BY number')
    listed = [r['number'] for r, _ in tasks.candidates(conn, team['alpha'], acct(team, 'dev'), 'r', START)]
    assert conn.query('SELECT number, status, claim_id FROM project_task ORDER BY number') == before
    row, _ = tasks.take_next(conn, team['alpha'], acct(team, 'dev'), 'r', START)
    assert listed[0] == a == row['number']


# ---------- J6: the board and the task page ----------

def test_the_board_and_task_page_show_the_estimates(app, conn, team):
    a1 = task(conn, team, 'dev', 'First thing')
    a2 = task(conn, team, 'dev', 'Second thing')
    d = done(conn, team, 'dev', 25)
    runner(conn, team, 'dev', 'dev-laptop')
    board = team['clients']['dev'].get('/projects/alpha/tasks').get_data(as_text=True)
    assert 'Estimate: Next' in board and 'Estimate: after T-%d (~25 min)' % a1 in board
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % a2).get_data(as_text=True)
    assert 'Estimate: after T-%d (~25 min)' % a1 in page
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % d).get_data(as_text=True)
    assert 'Estimate:' not in page
