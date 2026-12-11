"""Central service: editing a task on its board card (phase 4 of the board redesign). A card its viewer may change has
buttons for the title, priority, due date and assignee; app.js saves them as JSON (`X-Task-Board: 1`) through the
task's edit and release routes, which answer with the old values (for Undo) or, for a reassignment, the question to
ask first."""
import re

from central import audit

from .test_access import token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import add, clock, team  # noqa: F401  (fixtures)
from .test_tasks_board import card

URL = '/projects/alpha/tasks'
BOARD = {'X-Task-Board': '1', 'Accept': 'application/json'}


def send(client, number, path, **fields):
    fields['csrf_token'] = token(client, '/my')
    return client.post('%s/%d/%s' % (URL, number, path), data=fields, headers=BOARD)


def row(conn, number):
    return conn.query_one('SELECT * FROM project_task WHERE number = ?', (number,))


def test_a_card_you_may_change_has_edit_buttons(team):
    n = add(team, title='Edit me', priority='2')
    page = team['clients']['dev'].get(URL + '?view=board').get_data(as_text=True)
    mine = card(page, n)
    for kind in ('title', 'priority', 'due', 'assignee'):
        assert 'data-tchip="%s"' % kind in mine
    assert 'aria-label="Rename T-%d"' % n in mine and 'aria-label="Set a due date"' in mine
    assert re.search(r'data-task="%d" data-can-edit tabindex="0" data-priority="2" data-due-on="" '
                     r'data-assignee="dev@example.com"' % n, page)
    assert '<template data-card-people>' in page and 'data-email="dev@example.com"' in page
    assert 'data-toasts aria-live="polite"' in page
    other = card(team['clients']['viewer'].get(URL + '?view=board').get_data(as_text=True), n)
    assert 'data-tchip' not in other and 'title="Priority 2"' in other


def test_title_priority_and_due_save_with_the_old_values_for_undo(team, conn):
    n = add(team, title='Old title', priority='3')
    c = team['clients']['dev']
    resp = send(c, n, 'edit', title='New title')
    assert resp.status_code == 200 and resp.get_json()['undo'] == {'title': 'Old title'}
    assert row(conn, n)['title'] == 'New title' and row(conn, n)['description'] == 'Export the table as CSV.'
    assert send(c, n, 'edit', due_on='2026-12-31').get_json()['undo'] == {'due_on': None}
    assert send(c, n, 'edit', due_on='').get_json()['undo'] == {'due_on': '2026-12-31'}
    assert row(conn, n)['due_on'] is None
    assert send(c, n, 'edit', **{'title': 'Old title'}).get_json()['title'] == 'Old title'      # Undo posts the old value
    assert len(audit.rows(conn, 'task.edit')) == 4
    same = send(c, n, 'edit', priority='3')                                          # nothing changed: fine, no Undo
    assert same.status_code == 200 and same.get_json()['undo'] == {}


def test_bad_values_and_strangers_get_json_errors(team):
    n = add(team, title='Mine')
    assert send(team['clients']['dev'], n, 'edit', title='  ').status_code == 400
    bad = send(team['clients']['dev'], n, 'edit', due_on='someday')
    assert bad.status_code == 400 and 'error' in bad.get_json()
    no = send(team['clients']['viewer'], n, 'edit', priority='1')
    assert no.status_code == 404 and no.get_json() == {'error': 'you cannot change this task'}
    no = send(team['clients']['viewer'], n, 'release', assignee='pool')
    assert no.status_code == 404 and no.get_json() == {'error': 'you cannot change this task'}


def test_reassigning_from_the_card_asks_first(team, conn):
    n = add(team, title='Give me away')
    c = team['clients']['dev']
    owner = team['accounts']['owner']
    ask = send(c, n, 'release', assignee=owner['id'])
    assert ask.status_code == 409
    body = ask.get_json()
    assert body['confirm'] == 'Give task T-%d to owner@example.com?' % n and body['action'] == 'Give it to them'
    assert 'Work goes back one step' in body['detail']
    assert row(conn, n)['assignee_id'] == team['accounts']['dev']['id']                # nothing yet
    done = send(c, n, 'release', assignee=owner['id'], confirm='1')
    assert done.status_code == 200 and done.get_json() == {'number': n, 'assignee': 'owner@example.com'}
    assert row(conn, n)['assignee_id'] == owner['id'] and audit.rows(conn, 'task.reassign')
    pool = send(team['clients']['owner'], n, 'release', assignee='pool', confirm='1')
    assert pool.get_json() == {'number': n, 'assignee': None} and row(conn, n)['assignee_id'] is None


def test_reassigning_to_someone_who_cannot_run_tasks_is_refused(team):
    n = add(team, title='Not for viewers')
    resp = send(team['clients']['dev'], n, 'release', assignee=team['accounts']['viewer']['id'], confirm='1')
    assert resp.status_code == 400 and resp.get_json() == {'error': 'choose a member who is a developer or above'}


def test_without_the_header_the_routes_keep_their_pages(team):
    n = add(team, title='Plain forms')
    c = team['clients']['dev']
    resp = c.post('%s/%d/release' % (URL, n), data={'csrf_token': token(c, '/my'), 'assignee': 'pool'})
    assert resp.status_code == 200 and 'Put task T-%d back in the pool?' % n in resp.get_data(as_text=True)
    resp = c.post('%s/%d/edit' % (URL, n), data={'csrf_token': token(c, '/my'), 'title': 'Renamed'})
    assert resp.status_code == 302


def test_editing_a_card_in_a_browser(team, conn):
    """In Chromium (tests/central/browser/card_edit.js); skipped where Node, Playwright or Chromium is missing."""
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
    n = add(team, title='Edit me in a browser', priority='3')
    srv = make_server('127.0.0.1', 0, team['clients']['dev'].application, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        script = os.path.join(os.path.dirname(__file__), 'browser', 'card_edit.js')
        run = subprocess.run(['node', script, 'http://127.0.0.1:%d' % srv.server_port, 'dev@example.com', PW, str(n)],
                             capture_output=True, text=True, timeout=120)
    finally:
        srv.shutdown()
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get('ok'), result.get('error') or run.stderr[-2000:]
    assert row(conn, n)['title'] == 'Renamed on the card' and row(conn, n)['assignee_id'] is None
