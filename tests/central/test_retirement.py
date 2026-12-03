"""Watcher retirement readiness (MCP pivot, phase 3): the gate "every active developer has worked through MCP for two
weeks", measured from audit and runner rows, shown to site admins on a page and through an MCP tool."""
import datetime
import uuid

from central import accounts, audit, mcp, projects, retirement, sessions

from .test_mcp import ok, refused, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

PW = 'violet-anchor-58-tide'
NOW = START + datetime.timedelta(days=60)


def at(days_ago):
    return sessions.iso(NOW - datetime.timedelta(days=days_ago))


def person(conn, project, who, role='developer'):
    a = accounts.create(conn, '%s@example.org' % who, PW)
    projects.add_member(conn, project['id'], '%s@example.org' % who, role, at(90))
    return a


def work(conn, a, days_ago, action='mcp.claim_next'):
    audit.record(conn, action, at(days_ago), account_id=a['id'])
    conn.commit()


def beat(conn, project, a, days_ago, label=None):
    label = label or 'laptop of ' + a['email']
    conn.execute("INSERT INTO runner (id, project_id, account_id, label, state, beat_at, created_at)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?)", (str(uuid.uuid4()), project['id'], a['id'], label, 'watching',
                                                    at(days_ago), at(days_ago)))
    conn.commit()


def by_email(result):
    return {p['email'].split('@')[0]: p for p in result['people']}


def test_the_gate_counts_active_developers_only_and_names_what_is_missing(conn):
    p = projects.create(conn, 'beta', 'Beta', at(90), 'https://github.com/example/beta.git')
    ready = person(conn, p, 'ready')
    work(conn, ready, 20)
    work(conn, ready, 2, 'mcp.finish_task')
    beat(conn, p, ready, 3, label='claude: laptop repo')      # an MCP session's runner row is not a watcher
    beat(conn, p, ready, 40)                                   # an old watcher beat is fine
    new = person(conn, p, 'new')
    work(conn, new, 5)
    watcher = person(conn, p, 'watcher')
    work(conn, watcher, 20)
    work(conn, watcher, 1)
    beat(conn, p, watcher, 1)
    never = person(conn, p, 'never')
    work(conn, never, 1, 'task.create')                        # active, but no MCP work
    lapsed = person(conn, p, 'lapsed')
    work(conn, lapsed, 25)
    work(conn, lapsed, 10)
    viewer = person(conn, p, 'viewer', role='viewer')          # not a developer
    work(conn, viewer, 1)
    gone = person(conn, p, 'gone')                             # inactive for over 30 days
    work(conn, gone, 45)
    off = person(conn, p, 'off')
    work(conn, off, 1)
    accounts.set_disabled(conn, off['id'], True)
    conn.commit()

    r = retirement.readiness(conn, NOW)
    people = by_email(r)
    assert set(people) == {'ready', 'new', 'watcher', 'never', 'lapsed'}
    assert people['ready']['ready'] is True and people['ready']['missing'] == []
    assert people['ready']['first_mcp'] == at(20) and people['ready']['last_watcher_beat'] == at(40)
    assert 'under 14 days old' in people['new']['missing'][0]
    assert people['watcher']['missing'] == ['a watcher beat in the last 14 days']
    assert people['never']['missing'] == ['has not worked through MCP yet']
    assert people['lapsed']['missing'] == ['no MCP work in the last 7 days']
    assert r['counts'] == {'active_developers': 5, 'ready': 1, 'not_ready': 4} and r['ready'] is False
    assert r['loop'] == '/loop /mcp__flexsin-central__work'


def test_the_gate_is_met_when_everyone_is_ready_and_not_when_nobody_is_active(conn):
    assert retirement.readiness(conn, NOW)['ready'] is False
    p = projects.create(conn, 'beta', 'Beta', at(90), 'https://github.com/example/beta.git')
    for who in ('a', 'b'):
        a = person(conn, p, who, role='owner' if who == 'a' else 'developer')
        work(conn, a, 15)
        work(conn, a, 0, 'mcp.record_merge')
    r = retirement.readiness(conn, NOW)
    assert r['ready'] is True and r['counts']['ready'] == 2


def test_site_admins_see_the_page_and_others_get_404(world):
    page = world['clients']['admin'].get('/admin/retirement')
    assert page.status_code == 200
    body = page.get_data(as_text=True)
    assert 'Watcher retirement' in body and '/loop /mcp__flexsin-central__work' in body
    assert world['clients']['owner'].get('/admin/retirement').status_code == 404


def test_the_mcp_tool_is_for_site_admins_in_the_site_admin_toolset(team, conn, app):
    out = ok(app, token(conn, 'admin'), 'watcher_retirement')
    assert set(out) >= {'ready', 'people', 'counts', 'rule'} and out['rule']['mcp_days'] == 14
    assert 'site admins' in refused(app, token(conn, 'owner'), 'watcher_retirement')
    assert 'site_admin' in mcp.toolsets_of('watcher_retirement')
    assert mcp.TOOLS['watcher_retirement']['level'] == 'read'


def test_my_tokens_and_a_new_claude_token_show_the_work_loop(world):
    page = world['clients']['owner'].get('/account/tokens').get_data(as_text=True)
    assert 'Computer sign-in is being retired' in page and '/loop /mcp__flexsin-central__work' in page
