"""Central service: Claude usage on the runner's beat (central task #34). J1: the beat stores `usage`, `usage_at`,
`limited_until` and `stop_at_percent` and refuses bad values. J2: the Runners panel, Runs and My work show each window's
share and reset, how old the figure is, amber at the stop threshold, red when full, and the resume time while limited."""
import datetime

from central import db, runners

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_runner_pages import page, runner
from .test_runners import beat
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

EPOCH = int(START.timestamp())                     # 2026-11-23 09:00 UTC, a Monday
FIVE = {'utilization': 0.72, 'resets_at': EPOCH + 6 * 3600 + 40 * 60}            # 15:40 today
WEEK = {'utilization': 0.41, 'resets_at': EPOCH + 7 * 86400}                      # next Monday 09:00
USAGE = {'five_hour': FIVE, 'seven_day': WEEK}
PAGES = ('/projects/alpha/tasks', '/projects/alpha/runs', '/my')


def test_the_beat_stores_usage_and_keeps_it_when_a_beat_leaves_it_out(app, team, conn, clock):
    resp = beat(app, team, usage=USAGE, usage_at='2026-11-23T08:48:00+00:00', limited_until=None, stop_at_percent=80)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    out = resp.get_json()['runner']
    assert out['usage'] == USAGE and out['usage_at'] == '2026-11-23T08:48:00Z' and out['stop_at_percent'] == 80
    row = runner(conn, team)
    assert runners.stored_usage(row) == USAGE and row['limited_until'] is None
    assert beat(app, team, state='building #3', task=3).status_code == 200        # an older plugin: no usage keys
    row = runner(conn, team)
    assert runners.stored_usage(row) == USAGE and row['stop_at_percent'] == 80
    assert beat(app, team, limited_until=EPOCH + 600).status_code == 200
    assert runner(conn, team)['limited_until'] == EPOCH + 600


def test_bad_usage_is_refused_and_nothing_is_stored(app, team, conn):
    bad = [{'usage': {'five_hour': {'utilization': 2, 'resets_at': EPOCH}}},
           {'usage': {'five_hour': {'utilization': 0.5, 'resets_at': 1.5}}},
           {'usage': {'five_hour': {'utilization': 0.5, 'resets_at': '1800000000'}}},
           {'usage': {'five_hour': {'utilization': True, 'resets_at': EPOCH}}},
           {'usage': ['five_hour']},
           {'usage_at': 'yesterday'},
           {'limited_until': 'soon'},
           {'limited_until': 1.5},
           {'stop_at_percent': 0},
           {'stop_at_percent': 101}]
    for body in bad:
        assert beat(app, team, **body).status_code == 400, body
    assert runners.for_project(conn, team['alpha']['id']) == []


def test_init_db_adds_the_four_columns():
    for column in ('usage', 'usage_at', 'limited_until', 'stop_at_percent'):
        assert ('runner', column) in [(t, c) for t, c, _ in db.COLUMNS_ADDED]


def test_init_db_adds_them_to_an_older_database(db_url):
    db.init_db(db_url)
    conn = db.connect(db_url)
    for column in ('usage', 'usage_at', 'limited_until', 'stop_at_percent'):
        conn.execute('ALTER TABLE runner DROP COLUMN %s' % column)
    conn.commit()
    conn.close()
    added = db.init_db(db_url)
    assert {'runner.usage', 'runner.usage_at', 'runner.limited_until', 'runner.stop_at_percent'} <= set(added)


def test_the_pages_show_both_windows_their_resets_and_age(app, team, conn, clock):
    beat(app, team, usage=USAGE, usage_at='2026-11-23T08:48:00Z', stop_at_percent=90)
    for path in PAGES:
        text = page(team, 'dev', path)
        assert '5-hour 72% (resets <time datetime="2026-11-23T15:40:00Z" data-clock="time">15:40</time>)' in text, path
        assert 'weekly 41% (resets <time datetime="2026-11-30T09:00:00Z" data-clock="day">Mon 09:00</time>)' in text
        assert 'as of <time datetime="2026-11-23T08:48:00Z"' in text and '12 min ago' in text
        assert 'data-usage="ok"' in text and 'Paused: usage limit' not in text


def test_warn_at_the_threshold_and_full_at_100(app, team, conn, clock):
    beat(app, team, usage={'five_hour': {**FIVE, 'utilization': 0.91}}, usage_at='2026-11-23T08:59:00Z')
    assert 'data-usage="warn"' in page(team, 'dev', '/projects/alpha/runs')        # no threshold sent: 90
    beat(app, team, usage={'five_hour': {**FIVE, 'utilization': 0.75}}, stop_at_percent=70)
    assert 'data-usage="warn"' in page(team, 'dev', '/projects/alpha/runs')        # the runner's own threshold
    beat(app, team, usage={'five_hour': {**FIVE, 'utilization': 1.0}})
    text = page(team, 'dev', '/projects/alpha/runs')
    assert 'data-usage="full"' in text and 'usage-full' in text


def test_a_limit_ahead_shows_the_resume_time_and_a_passed_one_does_not(app, team, conn, clock):
    beat(app, team, state='paused: usage limit', usage=USAGE, usage_at='2026-11-23T08:59:00Z',
         limited_until=EPOCH + 3600 + 40 * 60)
    text = page(team, 'dev', '/projects/alpha/runs')
    assert 'Paused: usage limit, resumes <time datetime="2026-11-23T10:40:00Z" data-clock="time">10:40</time>' in text
    clock.now = START + datetime.timedelta(hours=1, minutes=45)
    beat(app, team, state='watching')
    assert 'Paused: usage limit' not in page(team, 'dev', '/projects/alpha/runs')


def test_a_runner_without_usage_shows_nothing(app, team, conn, clock):
    beat(app, team)
    for path in PAGES:
        assert 'data-usage=' not in page(team, 'dev', path)
    assert runners.usage_view(runner(conn, team), START) is None
