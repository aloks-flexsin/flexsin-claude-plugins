"""Central service: the board's toolbar and swimlanes (phase 3 of the board redesign). `?who=` shows chosen people's
tasks, `?group=` splits the board into lanes by assignee, priority or label (remembered in a cookie), and a card dragged
to another priority lane saves its priority through the edit route as JSON."""
import re

from central import accounts, audit, taskplan

from .test_access import post, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import add, clock, team  # noqa: F401  (fixtures)

URL = '/projects/alpha/tasks'


def assign(conn, team, number, who):
    account = accounts.find_by_email(conn, '%s@example.com' % who) if who else None
    conn.execute('UPDATE project_task SET assignee_id = ? WHERE project_id = ? AND number = ?',
                 (account['id'] if account else None, team['alpha']['id'], number))
    conn.commit()


def lanes(page):
    return re.findall(r'<details class="lane" open data-lane-key="([^"]+)">\s*<summary><span class="lane-name">([^<]+)</span> '
                      r'<span class="count">(\d+)</span>', page)


def lane_cards(page, key):
    lane = re.search(r'data-lane-key="%s">(.*?)</details>' % re.escape(key), page, re.S).group(1)
    return [int(n) for n in re.findall(r'data-task="(\d+)"', lane)]


def board(client, query=''):
    return client.get(URL + '?view=board' + query).get_data(as_text=True)


# ---------- lanes ----------

def test_group_by_priority_shows_p1_to_p4_and_no_priority_always(team, conn):
    a = add(team, title='Urgent', priority='1')
    b = add(team, title='Whenever')
    page = board(team['clients']['dev'], '&group=priority')
    assert [(k, label) for k, label, _ in lanes(page)] == [('1', 'P1'), ('2', 'P2'), ('3', 'P3'), ('4', 'P4'), ('none', 'No priority')]
    assert lane_cards(page, '1') == [a] and lane_cards(page, 'none') == [b] and lane_cards(page, '2') == []
    assert '<div class="lane-head">Open <span class="count">2</span></div>' in page
    assert 'data-lanes="priority"' in page and 'class="board"' not in page


def test_group_by_assignee_names_people_with_the_pool_last(team, conn):
    mine = add(team, title='Mine')
    pool = add(team, title='Pool task')
    assign(conn, team, pool, None)
    page = board(team['clients']['dev'], '&group=assignee')
    got = lanes(page)
    assert [label for _, label, _ in got] == ['Dev', 'Unassigned']
    assert lane_cards(page, 'dev@example.com') == [mine] and lane_cards(page, 'none') == [pool]


def test_group_by_label_puts_a_task_in_each_of_its_labels(team, conn):
    both = add(team, title='Two labels', labels='bug, ui')
    bare = add(team, title='No labels')
    page = board(team['clients']['dev'], '&group=label')
    assert [label for _, label, _ in lanes(page)] == ['#bug', '#ui', 'No label']
    assert lane_cards(page, 'bug') == [both] and lane_cards(page, 'ui') == [both] and lane_cards(page, 'none') == [bare]


def test_the_grouping_is_remembered_and_none_forgets_it(team):
    add(team, title='One')
    c = team['clients']['dev']
    board(c, '&group=label')
    assert 'data-lanes="label"' in c.get(URL).get_data(as_text=True)                # the cookie
    assert '<option value="label" selected>Label</option>' in c.get(URL).get_data(as_text=True)
    assert 'data-lanes=' not in board(c, '&group=none') and 'data-lanes=' not in c.get(URL).get_data(as_text=True)
    assert 'data-lanes=' not in board(c, '&group=bogus')


def test_lanes_unit_order_and_counts():
    rows = [{'number': 1, 'assignee_email': 'b@x', 'priority': 2, 'labels': ['z']},
            {'number': 2, 'assignee_email': None, 'priority': None, 'labels': []},
            {'number': 3, 'assignee_email': 'a@x', 'priority': 7, 'labels': ['a', 'z']}]
    columns = [{'key': 'open', 'rows': rows[:2]}, {'key': 'ready', 'rows': rows[2:]}]
    by_who = taskplan.lanes(columns, 'assignee', lambda e: e.split('@')[0].upper())
    assert [(l['key'], l['label'], l['total']) for l in by_who] == [('a@x', 'A', 1), ('b@x', 'B', 1), ('none', 'Unassigned', 1)]
    by_pri = taskplan.lanes(columns, 'priority', str)
    assert [l['label'] for l in by_pri] == ['P1', 'P2', 'P3', 'P4', 'P7', 'No priority']
    assert [[r['number'] for r in c['rows']] for c in by_pri[1]['cells']] == [[1], []]
    by_label = taskplan.lanes(columns, 'label', str)
    assert [(l['label'], l['total']) for l in by_label] == [('#a', 1), ('#z', 2), ('No label', 1)]


# ---------- who and the Filter menu ----------

def test_people_chips_show_only_the_chosen_people(team, conn):
    mine = add(team, title='Mine')
    owners = add(team, title='Owners')
    assign(conn, team, owners, 'owner')
    pool = add(team, title='Pooled')
    assign(conn, team, pool, None)
    c = team['clients']['dev']
    page = board(c)
    assert re.search(r'<input type="checkbox" name="who" value="dev@example.com" data-autosave>', page)   # Me first
    assert page.index('value="dev@example.com"') < page.index('value="owner@example.com"') < page.index('value="none"')
    shown = lambda p: {int(n) for n in re.findall(r'data-task="(\d+)"', p.split('id="lower"')[0])}
    assert shown(board(c, '&who=owner@example.com')) == {owners}
    assert shown(board(c, '&who=owner@example.com&who=none')) == {owners, pool}
    assert shown(board(c, '&who=dev@example.com')) == {mine}
    page = board(c, '&who=owner@example.com')
    assert 'value="owner@example.com" data-autosave checked' in page and 'Clear</a>' in page
    toggle = re.search(r'aria-label="Task view">(.*?)</nav>', page, re.S).group(1)
    assert toggle.count('who=owner@example.com') == 2                               # kept between views


def test_the_filter_button_shows_when_a_filter_is_on(team):
    add(team, title='One', priority='2')
    c = team['clients']['dev']
    assert 'class="btn on"' not in board(c) and 'dot-on' not in board(c)
    assert 'class="btn on"' in board(c, '&priority=2') and 'dot-on' in board(c, '&due=today')


# ---------- drag to another priority lane ----------

def board_post(client, number, priority):
    data = {'csrf_token': token(client, '/my'), 'priority': priority}
    return client.post('%s/%d/edit' % (URL, number), data=data, headers={'X-Task-Board': '1', 'Accept': 'application/json'})


def test_a_dragged_card_saves_its_priority_as_json(team, conn):
    n = add(team, title='Move me', priority='3')
    resp = board_post(team['clients']['dev'], n, '1')
    assert resp.status_code == 200 and resp.get_json() == {'number': n, 'title': 'Move me', 'priority': 1, 'due_on': None,
                                                          'undo': {'priority': 3}}
    assert conn.query_one('SELECT priority FROM project_task WHERE number = ?', (n,))['priority'] == 1
    assert audit.rows(conn, 'task.edit')[-1]['detail']
    resp = board_post(team['clients']['dev'], n, '')                                   # the No priority lane
    assert resp.get_json()['priority'] is None


def test_only_people_who_may_change_the_task_can_drag_it(team, conn):
    n = add(team, title='Not yours')
    resp = board_post(team['clients']['viewer'], n, '1')
    assert resp.status_code == 404 and resp.get_json() == {'error': 'you cannot change this task'}
    page = board(team['clients']['viewer'], '&group=priority')
    assert 'data-task="%d" data-can-edit' % n not in page
    assert 'data-task="%d" data-can-edit' % n in board(team['clients']['dev'], '&group=priority')
    assert board_post(team['clients']['dev'], n, 'high').status_code == 400


# ---------- long columns ----------

def test_a_long_column_links_the_rest_to_the_list(team, conn):
    for i in range(52):
        add(team, title='Task %d' % i)
    page = board(team['clients']['dev'])
    col = re.search(r'aria-labelledby="col-open">(.*?)</section>', page, re.S).group(1)
    assert col.count('data-task="') == 50 and '<span class="count">52</span>' in col
    assert '2 more in the list</a>' in col and 'view=list' in col and 'state=open' in col


def test_dragging_a_card_to_the_p1_lane_in_a_browser(team, conn):
    """In Chromium (tests/central/browser/task_drag.js); skipped where Node, Playwright or Chromium is missing."""
    import json
    import os
    import shutil
    import subprocess
    import threading
    import pytest
    from werkzeug.serving import make_server
    from .test_repo_url import PW
    if not shutil.which('node'):
        pytest.skip('no Node')
    n = add(team, title='Drag me', priority='3')
    srv = make_server('127.0.0.1', 0, team['clients']['dev'].application, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        script = os.path.join(os.path.dirname(__file__), 'browser', 'task_drag.js')
        run = subprocess.run(['node', script, 'http://127.0.0.1:%d' % srv.server_port, 'dev@example.com', PW, str(n)],
                             capture_output=True, text=True, timeout=120)
    finally:
        srv.shutdown()
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get('ok'), result.get('error') or run.stderr[-2000:]
    assert conn.query_one('SELECT priority FROM project_task WHERE number = ?', (n,))['priority'] == 1
