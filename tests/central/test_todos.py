"""Central service: My to-dos (central task T-41). Private per person; board, list, filters and moves; lifecycle and
repeats; quick add; checklist; output files and links; sending a to-do to a project; due items on My work."""
import datetime
import io
import json
import re

import pytest

from central import accounts, db, todofiles, todoparse, todos

from .test_access import new_client, post, signed_in
from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)

NOW = datetime.datetime(2026, 12, 2, 10, 0, tzinfo=datetime.timezone.utc)      # a Wednesday
TODAY = NOW.date()


def acct(conn, who):
    return accounts.find_by_email(conn, '%s@example.com' % who)


def make(conn, who='owner', title='Thing', **kw):
    return todos.create(conn, acct(conn, who), title, kw.pop('moment', NOW), **kw)


def numbers(conn, who, status):
    return [r['number'] for r in conn.query("SELECT number FROM todo WHERE account_id = ? AND status = ? ORDER BY pos",
                                            (acct(conn, who)['id'], status))]


# ---------- D1: the store ----------

def test_create_list_and_move_keep_positions(conn, world):
    a, b, c = (make(conn, title=t)['number'] for t in ('A', 'B', 'C'))
    assert numbers(conn, 'owner', 'todo') == [c, b, a]                      # new ones on top
    me = acct(conn, 'owner')
    todos.set_status(conn, me, a, 'todo', NOW, position=0)
    assert numbers(conn, 'owner', 'todo') == [a, c, b]
    todos.set_status(conn, me, c, 'doing', NOW, position=0)
    todos.set_status(conn, me, b, 'doing', NOW, position=1)
    assert numbers(conn, 'owner', 'todo') == [a] and numbers(conn, 'owner', 'doing') == [c, b]
    pos = [r['pos'] for r in conn.query("SELECT pos FROM todo WHERE status = 'doing' ORDER BY pos")]
    assert pos == [0, 1]
    with pytest.raises(todos.TodoError):
        todos.set_status(conn, me, a, 'doing', NOW, position=5)


def test_nobody_else_sees_a_todo(conn, world):
    n = make(conn, title='Private')['number']
    admin = acct(conn, 'admin')
    assert todos.get(conn, admin, n) is None and todos.get(conn, acct(conn, 'manager'), n) is None
    sup = accounts.create(conn, 'sup@example.com', PW, role=accounts.SUPERVISOR)
    assert todos.get(conn, sup, n) is None
    assert todos.get(conn, acct(conn, 'owner'), n)['title'] == 'Private'


@pytest.mark.parametrize('kw', [{'title': ''}, {'title': 'x' * 201}, {'priority': 5}, {'priority': 'high'},
                                {'labels': ['bad label!']}, {'labels': ['l%d' % i for i in range(11)]},
                                {'due_on': '2026-13-01'}, {'due_on': None, 'due_time': '10:00'}, {'repeats': 'yearly'}])
def test_bad_fields_are_refused(conn, world, kw):
    kw.setdefault('title', 'ok')
    with pytest.raises(todos.TodoError):
        todos.create(conn, acct(conn, 'owner'), kw.pop('title'), NOW, **kw)


def test_init_db_creates_the_tables(conn, world):
    for table in ('todo', 'todo_check', 'todo_file', 'todo_link'):
        assert table in db.TABLES and conn.query('SELECT * FROM %s' % table) == []


# ---------- D2: the pages ----------

def test_board_groups_by_status_in_order(world, conn):
    me = acct(conn, 'owner')
    a, b = make(conn, title='Alpha card')['number'], make(conn, title='Beta card')['number']
    todos.set_status(conn, me, a, 'waiting', NOW)
    page = world['clients']['owner'].get('/todos').get_data(as_text=True)
    cols = {m.group(1): m.start() for m in re.finditer(r'data-col="(\w+)"', page)}
    assert cols['todo'] < page.index('Beta card') < cols['doing'] < cols['waiting'] < page.index('Alpha card') < cols['done']


def test_list_filters_and_search(world, conn):
    me, now = acct(conn, 'owner'), datetime.datetime.now(datetime.timezone.utc)
    today = now.date()
    make(conn, title='Due today one', due_on=today.isoformat(), priority=1, labels=['sales'], moment=now)
    make(conn, title='Overdue one', due_on=(today - datetime.timedelta(days=2)).isoformat(), moment=now)
    make(conn, title='Later one', due_on=(today + datetime.timedelta(days=20)).isoformat(), project='Side gig',
         notes='mentions ACME', moment=now)
    c = world['clients']['owner']

    def titles(q):
        page = c.get('/todos?view=list&' + q).get_data(as_text=True)
        return {t for t in ('Due today one', 'Overdue one', 'Later one') if t in page}
    assert titles('due=today') == {'Due today one', 'Overdue one'}
    assert titles('due=overdue') == {'Overdue one'}
    assert titles('priority=1') == {'Due today one'}
    assert titles('label=sales') == {'Due today one'}
    assert titles('project=side+gig') == {'Later one'}
    assert titles('q=acme') == {'Later one'}
    assert todos.due_count(conn, me, now) == 2


def test_other_people_get_404_on_every_route(world, conn):
    n = make(conn, title='Mine')['number']
    other = world['clients']['manager']
    assert other.get('/todos/%d' % n).status_code == 404
    for path in ('/todos/%d' % n, '/todos/%d/done' % n, '/todos/%d/move' % n, '/todos/%d/checks' % n,
                 '/todos/%d/links' % n, '/todos/%d/delete' % n, '/todos/%d/files' % n):
        assert post(other, path, title='x', dir='up', text='x', url='https://a.example').status_code == 404, path
    assert todos.get(conn, acct(conn, 'owner'), n)['status'] == 'todo'


def test_a_post_without_csrf_is_refused(world, conn):
    n = make(conn)['number']
    resp = world['clients']['owner'].post('/todos/%d/done' % n, data={})
    assert resp.status_code in (400, 403) and todos.get(conn, acct(conn, 'owner'), n)['status'] == 'todo'


def test_sidebar_counts_due_today_and_overdue(world, conn):
    now = datetime.datetime.now(datetime.timezone.utc)
    make(conn, title='Today', due_on=now.date().isoformat(), moment=now)
    make(conn, title='Past', due_on=(now.date() - datetime.timedelta(days=1)).isoformat(), moment=now)
    make(conn, title='Next week', due_on=(now.date() + datetime.timedelta(days=5)).isoformat(), moment=now)
    page = world['clients']['owner'].get('/todos').get_data(as_text=True)
    assert re.search(r'My to-dos</span><span class="pill attention" title="to-dos due today or overdue">2<', page)


def test_step_buttons_move_cards(world, conn):
    me = acct(conn, 'owner')
    a, b = make(conn, title='A')['number'], make(conn, title='B')['number']
    c = world['clients']['owner']
    assert post(c, '/todos/%d/move' % a, dir='up').status_code == 302
    assert numbers(conn, 'owner', 'todo') == [a, b]
    post(c, '/todos/%d/move' % a, dir='right')
    assert todos.get(conn, me, a)['status'] == 'doing'
    post(c, '/todos/%d/move' % a, dir='left')
    assert todos.get(conn, me, a)['status'] == 'todo'


# ---------- D3: the script's moves ----------

def _csrf(client):
    return re.search(r'name="csrf_token" value="([^"]+)"', client.get('/todos').get_data(as_text=True)).group(1)


def test_json_move(world, conn):
    me = acct(conn, 'owner')
    a, b = make(conn, title='A')['number'], make(conn, title='B')['number']
    c = world['clients']['owner']
    token = _csrf(c)

    def move(n, body, csrf=True):
        return c.post('/todos/%d/move' % n, data=json.dumps(body), content_type='application/json',
                      headers={'X-CSRF-Token': token} if csrf else {})
    resp = move(a, {'status': 'doing', 'position': 0})
    assert resp.status_code == 200 and resp.get_json()['columns']['doing'] == [a]
    assert move(b, {'status': 'doing', 'position': 0}).get_json()['columns']['doing'] == [b, a]
    assert move(b, {'status': 'nowhere', 'position': 0}).status_code == 400
    assert move(b, {'status': 'todo', 'position': 9}).status_code == 400
    assert move(b, {'status': 'todo', 'position': 'x'}).status_code == 400
    assert move(b, {'status': 'todo', 'position': 0}, csrf=False).status_code in (400, 403)
    other = world['clients']['manager']
    resp = other.post('/todos/%d/move' % a, data=json.dumps({'status': 'todo', 'position': 0}),
                      content_type='application/json', headers={'X-CSRF-Token': _csrf(other)})
    assert resp.status_code == 404 and todos.get(conn, me, a)['status'] == 'doing'


# ---------- D4: quick add and the to-do page ----------

@pytest.mark.parametrize('text, want', [
    ('Buy milk', {'title': 'Buy milk'}),
    ('Demo to CEO fri 3pm !1 #sales @CBPP', {'title': 'Demo to CEO', 'priority': 1, 'labels': ['sales'],
                                             'project': 'CBPP', 'due_on': '2026-12-04', 'due_time': '15:00'}),
    ('Call today', {'title': 'Call', 'due_on': '2026-12-02'}),
    ('Call tomorrow at 9am', {'title': 'Call', 'due_on': '2026-12-03', 'due_time': '09:00'}),
    ('Review mon', {'title': 'Review', 'due_on': '2026-12-07'}),                     # past weekday: next week
    ('Review wed', {'title': 'Review', 'due_on': '2026-12-02'}),                     # today's weekday: today
    ('Plan next week', {'title': 'Plan', 'due_on': '2026-12-07'}),
    ('Report 15/01', {'title': 'Report', 'due_on': '2027-01-15'}),                   # dd/mm already past: next year
    ('Report 2026-12-31', {'title': 'Report', 'due_on': '2026-12-31'}),
    ('Sync 15:30', {'title': 'Sync', 'due_on': '2026-12-02', 'due_time': '15:30'}),
    ('Fix C# build !9', {'title': 'Fix C# build !9', 'priority': None, 'labels': []}),  # a # inside a word is text
    ('Email bob@acme.com #a #b #a', {'title': 'Email bob@acme.com', 'labels': ['a', 'b']}),
    ('#only', {'title': '#only', 'labels': ['only']}),
    ('Pay 31/02', {'title': 'Pay 31/02', 'due_on': None}),
])
def test_quick_add_parser(text, want):
    got = todoparse.parse(text, TODAY)
    for k, v in want.items():
        assert got[k] == v, (k, got)


def test_quick_add_page_resolves_a_project_and_keeps_an_unknown_name(world, conn):
    c = world['clients']['owner']
    assert post(c, '/todos', text='Prep @alpha !2', tz_offset='330').status_code == 302
    assert post(c, '/todos', text='Pitch @Nowhere').status_code == 302
    me = acct(conn, 'owner')
    first, second = todos.get(conn, me, 1), todos.get(conn, me, 2)
    assert first['project_id'] == world['alpha']['id'] and first['project_name'] == 'Alpha' and first['priority'] == 2
    assert first['tz_offset'] == 330 and second['tz_offset'] == 330                 # the last one when none is sent
    assert second['project_id'] is None and second['project_name'] == 'Nowhere'


def test_edit_saves_every_field_and_checklist_progress(world, conn):
    n = make(conn)['number']
    c = world['clients']['owner']
    resp = post(c, '/todos/%d' % n, title='New title', notes='Some notes', priority='3', labels='a, b c',
                due_on='2026-12-20', due_time='11:30', project='alpha', repeats='weekly')
    assert resp.status_code == 302
    t = todos.get(conn, acct(conn, 'owner'), n)
    assert (t['title'], t['notes'], t['priority'], t['labels'], t['due_on'], t['due_time'], t['project_name'],
            t['repeats']) == ('New title', 'Some notes', 3, ['a', 'b', 'c'], '2026-12-20', '11:30', 'Alpha', 'weekly')
    for text in ('One', 'Two', 'Three'):
        post(c, '/todos/%d/checks' % n, text=text)
    ids = [r['id'] for r in todos.checks(conn, t['id'])]
    post(c, '/todos/%d/checks/%s/toggle' % (n, ids[0]))
    post(c, '/todos/%d/checks/%s/down' % (n, ids[0]))
    assert [r['text'] for r in todos.checks(conn, t['id'])] == ['Two', 'One', 'Three']
    page = c.get('/todos/%d' % n).get_data(as_text=True)
    assert '1 of 3' in page and 'New title' in page
    resp = post(c, '/todos/%d' % n, priority='7')
    assert resp.status_code == 302 and 'error=' in resp.headers['Location']


# ---------- D5: outputs ----------

PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 20
SAMPLES = {
    'shot.png': (PNG, 'image/png'),
    'photo.jpg': (b'\xff\xd8\xff\xe0' + b'\0' * 20, 'image/jpeg'),
    'pic.webp': (b'RIFF\0\0\0\0WEBPVP8 ', 'image/webp'),
    'spec.pdf': (b'%PDF-1.7\n...', 'application/pdf'),
    'notes.docx': (b'PK\x03\x04' + b'\0' * 20, todofiles.ZIP_KINDS['.docx']),
    'sheet.xlsx': (b'PK\x03\x04' + b'\0' * 20, todofiles.ZIP_KINDS['.xlsx']),
    'bundle.zip': (b'PK\x03\x04' + b'\0' * 20, 'application/zip'),
    'old.doc': (todofiles.OLE + b'\0' * 20, 'application/msword'),
    'readme.txt': ('héllo'.encode(), 'text/plain; charset=utf-8'),
    'data.csv': (b'a,b\n1,2\n', 'text/csv; charset=utf-8'),
}


@pytest.mark.parametrize('name', sorted(SAMPLES))
def test_each_allowed_kind_is_kept(conn, world, name):
    data, kind = SAMPLES[name]
    n = make(conn)['number']
    row, why = todos.add_file(conn, acct(conn, 'owner'), n, name, data, NOW)
    assert why is None and row['content_type'] == kind


@pytest.mark.parametrize('name, data', [
    ('cat.png', b'GIF89a' + b'\0' * 10), ('clip.mp4', b'\0\0\0\x18ftypmp42'), ('song.mp3', b'ID3\x03\0'),
    ('tool.pdf', b'MZ\x90\0'), ('bin.txt', b'abc\x00def'), ('page.html', b'<html>'), ('old.bin', todofiles.OLE),
    ('latin.txt', b'\xe9t\xe9'),
])
def test_refused_kinds(conn, world, name, data):
    n = make(conn)['number']
    row, why = todos.add_file(conn, acct(conn, 'owner'), n, name, data, NOW)
    assert row is None and why


def test_file_limits(conn, world, monkeypatch):
    me = acct(conn, 'owner')
    n = make(conn)['number']
    for i in range(todofiles.MAX_PER_TODO):
        assert todos.add_file(conn, me, n, 'f%d.png' % i, PNG, NOW)[1] is None
    assert 'most' in todos.add_file(conn, me, n, 'one-more.png', PNG, NOW)[1]
    other = make(conn)['number']
    monkeypatch.setattr(todofiles, 'MAX_PER_PERSON', todos.used_bytes(conn, me) + 10)
    assert '200 MB' in todos.add_file(conn, me, other, 'big.png', PNG, NOW)[1]


def test_upload_download_and_headers(world, conn):
    n = make(conn)['number']
    c = world['clients']['owner']
    page = c.get('/todos/%d' % n).get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    resp = c.post('/todos/%d/files' % n, data={'csrf_token': token, 'files': [
        (io.BytesIO(PNG), 'shot.png'), (io.BytesIO(b'a,b\n'), 'report final.csv'), (io.BytesIO(b'GIF89a..'), 'x.gif')]},
        content_type='multipart/form-data')
    assert resp.status_code == 302 and 'GIF' in resp.headers['Location'].replace('%20', ' ')
    files = {f['filename']: f for f in todos.files_of(conn, todos.get(conn, acct(conn, 'owner'), n)['id'])}
    assert set(files) == {'shot.png', 'report final.csv'}
    img = c.get('/todos/%d/files/%s' % (n, files['shot.png']['id']))
    assert img.data == PNG and img.headers['Content-Disposition'].startswith('inline')
    assert img.headers['X-Content-Type-Options'] == 'nosniff' and img.headers['Cache-Control'] == 'private'
    csv = c.get('/todos/%d/files/%s' % (n, files['report final.csv']['id']))
    assert csv.headers['Content-Disposition'].startswith('attachment') and 'report%20final.csv' in csv.headers['Content-Disposition']
    other = world['clients']['manager']
    assert other.get('/todos/%d/files/%s' % (n, files['shot.png']['id'])).status_code == 404
    assert post(other, '/todos/%d/files/%s/delete' % (n, files['shot.png']['id']), confirm='1').status_code == 404
    assert post(c, '/todos/%d/files/%s/delete' % (n, files['shot.png']['id']), confirm='1').status_code == 302
    assert c.get('/todos/%d/files/%s' % (n, files['shot.png']['id'])).status_code == 404


def test_links(world, conn):
    n = make(conn)['number']
    c = world['clients']['owner']
    assert 'error=' in post(c, '/todos/%d/links' % n, url='javascript:alert(1)').headers['Location']
    assert 'error=' in post(c, '/todos/%d/links' % n, url='ftp://x.example/a').headers['Location']
    post(c, '/todos/%d/links' % n, url='https://www.example.com/deck', title='Deck')
    page = c.get('/todos/%d' % n).get_data(as_text=True)
    assert 'href="https://www.example.com/deck"' in page and 'example.com' in page and 'javascript:' not in page


# ---------- D6: lifecycle ----------

def test_drop_reopen_and_archive(world, conn):
    me = acct(conn, 'owner')
    n = make(conn)['number']
    with pytest.raises(todos.TodoError):
        todos.set_status(conn, me, n, 'dropped', NOW, reason='')
    todos.set_status(conn, me, n, 'dropped', NOW, reason='Not needed')
    assert todos.get(conn, me, n)['drop_reason'] == 'Not needed'
    todos.set_status(conn, me, n, 'todo', NOW)
    t = todos.get(conn, me, n)
    assert t['done_at'] is None and t['drop_reason'] is None
    old, recent = make(conn, title='Old')['number'], make(conn, title='Recent')['number']
    todos.set_status(conn, me, old, 'done', NOW - datetime.timedelta(days=31))
    todos.set_status(conn, me, recent, 'done', NOW - datetime.timedelta(days=29))
    rows = {r['number']: r['archived'] for r in todos.all_of(conn, me, NOW)}
    assert rows[old] is True and rows[recent] is False


def test_weekly_and_monthly_repeats(conn, world):
    me = acct(conn, 'owner')
    weekly = make(conn, title='1:1', due_on='2026-11-30', repeats='weekly', labels=['team'])['number']   # a Monday
    todos.add_check(conn, me, weekly, 'Agenda', NOW)
    todos.change_check(conn, me, weekly, todos.checks(conn, todos.get(conn, me, weekly)['id'])[0]['id'], 'toggle', NOW)
    todos.set_status(conn, me, weekly, 'done', NOW)                                                    # a Wednesday
    nxt = todos.get(conn, me, todos.get(conn, me, weekly)['repeat_next'])
    assert nxt['due_on'] == '2026-12-07' and nxt['labels'] == ['team'] and nxt['repeats'] == 'weekly'
    assert [c['done'] for c in todos.checks(conn, nxt['id'])] == [0]
    todos.set_status(conn, me, weekly, 'todo', NOW)
    todos.set_status(conn, me, weekly, 'done', NOW)                                                    # not twice
    assert conn.query_one("SELECT COUNT(*) AS n FROM todo WHERE title = '1:1'")['n'] == 2
    monthly = make(conn, title='Report', due_on='2027-01-31', repeats='monthly')['number']
    todos.set_status(conn, me, monthly, 'done', NOW)
    assert todos.get(conn, me, todos.get(conn, me, monthly)['repeat_next'])['due_on'] == '2027-02-28'
    daily = make(conn, title='Standup', repeats='daily')['number']                                    # no due date
    todos.set_status(conn, me, daily, 'done', NOW)
    assert todos.get(conn, me, todos.get(conn, me, daily)['repeat_next'])['due_on'] == '2026-12-03'


def test_delete_asks_first(world, conn):
    n = make(conn)['number']
    c = world['clients']['owner']
    assert post(c, '/todos/%d/delete' % n).status_code == 200 and todos.get(conn, acct(conn, 'owner'), n)
    assert post(c, '/todos/%d/delete' % n, confirm='1').status_code == 302
    assert todos.get(conn, acct(conn, 'owner'), n) is None


# ---------- D7: send to a project, and My work ----------

def test_send_to_a_project(world, conn):
    me = acct(conn, 'owner')
    n = make(conn, title='Build CSV export', notes='Customers asked for it.')['number']
    c = world['clients']['owner']
    resp = post(c, '/todos/%d/send' % n, project='alpha')
    assert resp.status_code == 302 and '/projects/alpha/tasks/' in resp.headers['Location']
    t = todos.get(conn, me, n)
    task = conn.query_one('SELECT * FROM project_task WHERE project_id = ? AND number = ?', (world['alpha']['id'], t['task_number']))
    assert task['title'] == 'Build CSV export' and task['description'].startswith('Customers asked for it.')
    assert t['project_id'] == world['alpha']['id']
    assert 'error=' in post(c, '/todos/%d/send' % n, project='alpha').headers['Location']              # twice
    v = make(conn, who='viewer', title='Viewer idea')['number']
    resp = post(world['clients']['viewer'], '/todos/%d/send' % v, project='alpha')
    assert 'error=' in resp.headers['Location'] and todos.get(conn, acct(conn, 'viewer'), v)['task_number'] is None


def test_my_work_lists_my_due_todos_only(world, conn):
    now = datetime.datetime.now(datetime.timezone.utc)
    make(conn, title='Owner due today', due_on=now.date().isoformat(), moment=now)
    make(conn, title='Owner later', due_on=(now.date() + datetime.timedelta(days=9)).isoformat(), moment=now)
    make(conn, who='manager', title='Manager due', due_on=now.date().isoformat(), moment=now)
    page = world['clients']['owner'].get('/my').get_data(as_text=True)
    assert 'Owner due today' in page and 'Owner later' not in page and 'Manager due' not in page


def test_pages_work_before_init_db(world, conn):
    conn.execute('DROP TABLE todo_link')
    conn.execute('DROP TABLE todo_file')
    conn.execute('DROP TABLE todo_check')
    conn.execute('DROP TABLE todo')
    conn.commit()
    c = world['clients']['owner']
    assert c.get('/my').status_code == 200
    assert c.get('/projects/alpha/settings/members').status_code == 200
    assert c.get('/todos').status_code == 503


@pytest.mark.parametrize('due_on, due_time, want', [
    ('2026-12-02', '15:00', 'Today 15:00'), ('2026-12-03', None, 'Tomorrow'), ('2026-12-01', None, 'Yesterday'),
    ('2026-12-04', '09:30', 'Fri 4 Dec 09:30'), ('2026-11-20', None, '20 Nov'), ('2027-02-01', None, '1 Feb 2027'),
])
def test_due_in_words(due_on, due_time, want):
    assert todos.due_text({'due_on': due_on, 'due_time': due_time, 'tz_offset': 0}, NOW) == want


def test_due_uses_the_todos_own_offset():
    late = datetime.datetime(2026, 12, 2, 20, 0, tzinfo=datetime.timezone.utc)      # already the 3rd in India
    row = {'due_on': '2026-12-03', 'due_time': None, 'tz_offset': 330, 'status': 'todo'}
    assert todos.due_text(row, late) == 'Today' and todos.due_state(row, late) == 'today'
    assert todos.due_state(dict(row, tz_offset=0), late) == 'week'


# ---------- T-42: repeat on chosen days, done or not ----------

MON = datetime.datetime(2026, 11, 30, 8, 0, tzinfo=datetime.timezone.utc)


def day(n, hour=8):
    """Monday 30 Nov 2026 plus n days."""
    return MON + datetime.timedelta(days=n, hours=hour - 8)


def chain(conn, title):
    return conn.query("SELECT number, status, due_on, repeat_next FROM todo WHERE title = ? ORDER BY number", (title,))


def test_a_weekday_schedule_comes_back_the_next_day_after_it_was_done(conn, world):
    me = acct(conn, 'owner')
    n = todos.create(conn, me, 'Standup', day(0), due_time='10:00', repeat_days='1111100')['number']
    assert todos.get(conn, me, n)['due_on'] == '2026-11-30' and todos.get(conn, me, n)['repeat_label'] == 'weekdays'
    todos.set_status(conn, me, n, 'done', day(0))
    assert todos.run_schedules(conn, me, day(0)) == 0                     # done today: nothing more today
    assert todos.run_schedules(conn, me, day(1)) == 1                     # Tuesday
    assert todos.run_schedules(conn, me, day(1)) == 0                     # once a day
    rows = chain(conn, 'Standup')
    assert [r['due_on'] for r in rows] == ['2026-11-30', '2026-12-01'] and rows[1]['status'] == 'todo'
    assert todos.get(conn, me, rows[1]['number'])['due_time'] == '10:00'


def test_not_on_days_left_out_and_no_back_fill(conn, world):
    me = acct(conn, 'owner')
    n = todos.create(conn, me, 'Report', day(0), repeat_days='1111100')['number']
    todos.set_status(conn, me, n, 'done', day(0))
    assert todos.run_schedules(conn, me, day(5)) == 0                     # Saturday
    assert todos.run_schedules(conn, me, day(7)) == 1                     # next Monday: one, not five
    assert [r['due_on'] for r in chain(conn, 'Report')] == ['2026-11-30', '2026-12-07']


def test_an_open_one_moves_to_today_instead_of_a_copy(conn, world):
    me = acct(conn, 'owner')
    n = todos.create(conn, me, 'Inbox zero', day(0), repeat_days='1111111')['number']
    todos.run_schedules(conn, me, day(2))
    rows = chain(conn, 'Inbox zero')
    assert len(rows) == 1 and rows[0]['due_on'] == '2026-12-02' and rows[0]['number'] == n


def test_a_dropped_one_continues_and_never_stops_it(conn, world):
    me = acct(conn, 'owner')
    n = todos.create(conn, me, 'Gym', day(0), repeat_days='1010100')['number']   # Mon Wed Fri
    assert todos.get(conn, me, n)['repeat_label'] == 'Mon Wed Fri'
    todos.set_status(conn, me, n, 'dropped', day(0), reason='sick')
    todos.run_schedules(conn, me, day(2))
    nxt = chain(conn, 'Gym')[-1]
    assert nxt['due_on'] == '2026-12-02' and nxt['status'] == 'todo'
    todos.update(conn, me, nxt['number'], {'repeats': ''}, day(2))
    todos.set_status(conn, me, nxt['number'], 'done', day(2))
    assert todos.run_schedules(conn, me, day(4)) == 0 and len(chain(conn, 'Gym')) == 2


def test_the_todos_own_offset_decides_the_day(conn, world):
    me = acct(conn, 'owner')
    n = todos.create(conn, me, 'Plan', day(0), repeat_days='0100000', tz_offset=330)['number']   # Tuesdays, India
    assert todos.get(conn, me, n)['due_on'] == '2026-12-01'
    todos.set_status(conn, me, n, 'done', day(1))
    monday_night = datetime.datetime(2026, 12, 7, 19, 0, tzinfo=datetime.timezone.utc)          # Tue 00:30 in India
    assert todos.run_schedules(conn, me, monday_night) == 1
    assert chain(conn, 'Plan')[-1]['due_on'] == '2026-12-08'


@pytest.mark.parametrize('days', ['0000000', '11111', 'abcdefg', ['funday'], []])
def test_bad_chosen_days_are_refused(conn, world, days):
    with pytest.raises(todos.TodoError):
        todos.create(conn, acct(conn, 'owner'), 'x', NOW, repeat_days=days)


def test_after_done_repeats_still_work_alongside(conn, world):
    me = acct(conn, 'owner')
    n = todos.create(conn, me, 'Invoice', NOW, due_on='2026-12-01', repeats='monthly')['number']
    todos.set_status(conn, me, n, 'done', NOW)
    assert todos.get(conn, me, todos.get(conn, me, n)['repeat_next'])['due_on'] == '2027-01-01'
    assert todos.run_schedules(conn, me, NOW + datetime.timedelta(days=3)) == 0


@pytest.mark.parametrize('text, mask', [
    ('Standup every weekday 10am', '1111100'), ('Read every day', '1111111'), ('Chores every weekend', '0000011'),
    ('Gym every mon wed fri', '1010100'), ('Gym every mon,wed,fri 7am', '1010100'), ('Call every one', None),
    ('every', None),
])
def test_quick_add_schedules(text, mask):
    got = todoparse.parse(text, TODAY)
    assert got['repeat_days'] == mask
    if mask:
        assert 'every' not in got['title'] and got['due_on'] is None                  # the first chosen day decides


def test_quick_add_page_and_the_edit_form(world, conn):
    c = world['clients']['owner']
    post(c, '/todos', text='Gym every mon,wed,fri 7am', tz_offset='0')
    me = acct(conn, 'owner')
    t = todos.get(conn, me, 1)
    assert t['repeats'] == 'days' and t['repeat_days'] == '1010100' and t['due_time'] == '07:00'
    assert t['due_on'] >= datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    assert re.search(r'#i-repeat"></use></svg>Mon Wed Fri<', c.get('/todos').get_data(as_text=True))
    c.post('/todos/1', data={'csrf_token': re.search(r'name="csrf_token" value="([^"]+)"', c.get('/todos/1').get_data(as_text=True)).group(1),
                            'title': 'Gym', 'repeats': 'days', 'days': ['1', '3']})
    assert todos.get(conn, me, 1)['repeat_days'] == '0101000'
    page = c.get('/todos/1').get_data(as_text=True)
    assert re.search(r'name="days" value="1" checked', page) and re.search(r'name="days" value="0">', page)
    resp = post(c, '/todos/1', title='Gym', repeats='days')                              # no day ticked
    assert 'error=' in resp.headers['Location'] and todos.get(conn, me, 1)['repeat_days'] == '0101000'
    post(c, '/todos/1', title='Gym', repeats='')
    assert todos.get(conn, me, 1)['repeats'] is None and todos.get(conn, me, 1)['repeat_days'] is None


def test_opening_any_page_adds_todays(world, conn):
    me = acct(conn, 'owner')
    yesterday = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    n = todos.create(conn, me, 'Daily log', yesterday, repeat_days='1111111')['number']
    todos.set_status(conn, me, n, 'done', yesterday)
    world['clients']['owner'].get('/projects/alpha/settings/members')
    assert len(chain(conn, 'Daily log')) == 2


def test_init_db_adds_the_column():
    assert ('todo', 'repeat_days', 'VARCHAR(7)') in db.COLUMNS_ADDED


# ---------- T-43: colours, estimated hours, the 9 h day, split over days ----------

@pytest.mark.parametrize('typed, minutes', [('2', 120), ('1.5', 90), ('2h', 120), ('1h30m', 90), ('1h 30m', 90),
                                            ('90m', 90), ('90 min', 90), ('1,5', 90), ('3hrs', 180), ('', None)])
def test_hours_as_typed(typed, minutes):
    assert todos.parse_hours(typed) == minutes


@pytest.mark.parametrize('typed', ['x', '2h90', '1000', '-1', 'h'])
def test_bad_hours_are_refused(typed):
    with pytest.raises(todos.TodoError):
        todos.parse_hours(typed)


def test_hours_text():
    assert [todos.hours_text(m) for m in (0, 45, 60, 90, 600)] == ['', '45 min', '1 h', '1 h 30 min', '10 h']


def test_quick_add_estimate(world, conn):
    post(world['clients']['owner'], '/todos', text='Proposal ~1.5h !1', tz_offset='0')
    t = todos.get(conn, acct(conn, 'owner'), 1)
    assert t['title'] == 'Proposal' and t['est_minutes'] == 90 and t['est_text'] == '1 h 30 min'
    assert todoparse.parse('Call ~90m', TODAY)['est'] == '90m' and todoparse.parse('About ~ 2h', TODAY)['est'] is None


def test_the_day_load(conn, world):
    me = acct(conn, 'owner')
    yesterday, today, friday = '2026-12-01', '2026-12-02', '2026-12-04'
    make(conn, title='Overdue', due_on=yesterday, est='2')                        # counts today
    make(conn, title='Today', due_on=today, est='4')
    d = make(conn, title='Doing, undated', est='3')['number']                    # In progress: counts today
    todos.set_status(conn, me, d, 'doing', NOW)
    make(conn, title='Undated', est='5')                                        # not scheduled
    make(conn, title='Friday', due_on=friday, est='8')
    make(conn, title='No estimate', due_on=today)
    done = make(conn, title='Done', due_on=today, est='9')['number']
    todos.set_status(conn, me, done, 'done', NOW)
    got = todos.load(todos.all_of(conn, me, NOW), NOW)
    assert got['today']['minutes'] == 9 * 60 and not got['today']['over']        # exactly 9 h is fine
    assert got['total'] == 22 * 60 and got['unscheduled'] == 5 * 60
    assert [x['minutes'] for x in got['days']][:3] == [540, 0, 480] and got['days'][2]['label'] == 'Fri 4'
    make(conn, title='Half more', due_on=today, est='0.5')
    over = todos.load(todos.all_of(conn, me, NOW), NOW)['today']
    assert over['minutes'] == 570 and over['over']


def test_the_board_flags_an_over_full_today_and_my_work_too(world, conn):
    now = datetime.datetime.now(datetime.timezone.utc)
    make(conn, title='Big', due_on=now.date().isoformat(), est='10', moment=now)
    c = world['clients']['owner']
    assert 'over 9 h' in c.get('/todos').get_data(as_text=True)
    assert 'more than 9 h' in c.get('/my').get_data(as_text=True)


def test_cards_carry_status_and_shade_classes(world, conn):
    me = acct(conn, 'owner')
    for p in (1, 2, 3, 4, None):
        make(conn, title='P%s' % p, priority=p)
    doing = make(conn, title='Doing')['number']
    todos.set_status(conn, me, doing, 'doing', NOW)
    waits = {}
    for age in (0, 2, 5):
        n = make(conn, title='Wait %d' % age)['number']
        todos.set_status(conn, me, n, 'waiting', NOW - datetime.timedelta(days=age, hours=1))
        waits[age] = n
    done = make(conn, title='Finished')['number']
    todos.set_status(conn, me, done, 'done', NOW)
    shades = {r['title']: r['shade'] for r in todos.all_of(conn, me, NOW + datetime.timedelta(hours=1))}
    assert [shades['P%s' % p] for p in (1, 2, 3, 4, None)] == ['p1', 'p2', 'p3', 'p4', 'p0']
    assert [shades['Wait %d' % a] for a in (0, 2, 5)] == ['w0', 'w1', 'w2']
    world['clients']['owner'].application.config['CLOCK'] = lambda: NOW + datetime.timedelta(hours=1)      # else the done card is archived once 30 days pass
    page = world['clients']['owner'].get('/todos').get_data(as_text=True)
    assert 'todo-card s-todo p1' in page and 'todo-card s-doing' in page and 'todo-card s-done' in page
    assert 'todo-card s-waiting w' in page and 'todo-col col-waiting' in page
    css = open('auto-runner/central/static/style.css', encoding='utf-8').read()
    for name in ('--td-p1', '--td-doing', '--td-w2', '--td-done'):
        assert css.count(name + ':') == 2                                         # light and dark


def test_split_over_working_days(conn, world):
    me = acct(conn, 'owner')
    n = make(conn, title='Proposal', est='16', priority=1, due_on='2026-12-04')['number']   # a Friday
    todos.add_check(conn, me, n, 'Outline', NOW)
    todos.add_file(conn, me, n, 'brief.pdf', b'%PDF-1.7', NOW)
    parts = todos.split(conn, me, n, '8', '', True, NOW)
    rows = [todos.get(conn, me, p) for p in parts]
    assert [(r['due_on'], r['est_minutes'], r['part'], r['parts'], r['split_of']) for r in rows] == [
        ('2026-12-04', 480, 1, 2, n), ('2026-12-07', 480, 2, 2, n)]
    assert rows[1]['priority'] == 1 and rows[1]['title'] == 'Proposal'
    assert len(todos.checks(conn, rows[0]['id'])) == 1 and todos.checks(conn, rows[1]['id']) == []
    assert len(todos.files_of(conn, rows[0]['id'])) == 1 and todos.files_of(conn, rows[1]['id']) == []
    assert numbers(conn, 'owner', 'todo')[:2] == parts


def test_split_remainder_and_calendar_days(conn, world):
    me = acct(conn, 'owner')
    n = make(conn, title='Report', est='20')['number']
    parts = todos.split(conn, me, n, '8h', '2026-12-05', False, NOW)                     # a Saturday, not skipped
    rows = [todos.get(conn, me, p) for p in parts]
    assert [r['est_minutes'] for r in rows] == [480, 480, 240]
    assert [r['due_on'] for r in rows] == ['2026-12-05', '2026-12-06', '2026-12-07']


@pytest.mark.parametrize('setup, per_day', [
    ('done', '8'), ('repeating', '8'), ('split', '8'), ('no estimate', '8'), ('too many', '0.25'), ('one day', '8'),
    ('bad per day', '0'),
])
def test_split_is_refused(conn, world, setup, per_day):
    me = acct(conn, 'owner')
    kw = {'est': '16'}
    if setup == 'no estimate':
        kw = {}
    if setup == 'one day':
        kw = {'est': '6'}
    if setup == 'repeating':
        kw['repeat_days'] = '1111100'
    n = make(conn, title='X', **kw)['number']
    if setup == 'done':
        todos.set_status(conn, me, n, 'done', NOW)
    if setup == 'split':
        todos.split(conn, me, n, '8', '', True, NOW)
    with pytest.raises(todos.TodoError):
        todos.split(conn, me, n, per_day, '', True, NOW)


def test_split_page_and_privacy(world, conn):
    n = make(conn, title='Long one', est='16')['number']
    c = world['clients']['owner']
    page = c.get('/todos/%d' % n).get_data(as_text=True)
    assert 'Split 16 h' in page and 'longer than a day' in page
    assert post(world['clients']['manager'], '/todos/%d/split' % n, per_day='8').status_code == 404
    assert post(c, '/todos/%d/split' % n, per_day='8', start='2026-12-07', skip_weekends='1').status_code == 302
    assert todos.get(conn, acct(conn, 'owner'), n)['parts'] == 2
    assert 'Part 1/2' in c.get('/todos').get_data(as_text=True)
    assert 'error=' in post(c, '/todos/%d/split' % n, per_day='8').headers['Location']


def test_estimate_on_the_edit_form(world, conn):
    n = make(conn)['number']
    c = world['clients']['owner']
    post(c, '/todos/%d' % n, title='Thing', est='2h30m')
    assert todos.get(conn, acct(conn, 'owner'), n)['est_minutes'] == 150
    assert 'value="2.5"' in c.get('/todos/%d' % n).get_data(as_text=True)
    assert 'error=' in post(c, '/todos/%d' % n, title='Thing', est='lots').headers['Location']


def test_init_db_adds_the_hours_columns():
    for column in ('est_minutes', 'part', 'parts', 'split_of'):
        assert ('todo', column, 'INTEGER') in db.COLUMNS_ADDED


def test_done_cards_are_greener_the_faster_they_were_done(conn, world):
    me = acct(conn, 'owner')
    for title, took in (('Same day', datetime.timedelta(hours=3)), ('Two days', datetime.timedelta(days=2)),
                        ('A week', datetime.timedelta(days=7))):
        n = make(conn, title=title, moment=NOW)['number']
        todos.set_status(conn, me, n, 'done', NOW + took)
    shades = {r['title']: r['shade'] for r in todos.all_of(conn, me, NOW + datetime.timedelta(days=8))}
    assert (shades['Same day'], shades['Two days'], shades['A week']) == ('g0', 'g1', 'g2')
    css = open('auto-runner/central/static/style.css', encoding='utf-8').read()
    for name in ('--td-g0', '--td-g1', '--td-g2'):
        assert css.count(name + ':') == 2                                         # light and dark
    assert 'grayscale' not in css
