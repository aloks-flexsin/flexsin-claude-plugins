"""Central service: dragging a to-do card in a real browser (central task T-41, D3). Runs the app on a local port and
drives Chromium with Node's Playwright (`browser/todo_drag.js`); skipped where Node, Playwright or Chromium is missing
(the CI image has none of them)."""
import datetime
import json
import os
import shutil
import subprocess
import threading

import pytest

from central import accounts, todos

from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)

SCRIPT = os.path.join(os.path.dirname(__file__), 'browser', 'todo_drag.js')


@pytest.fixture
def server(world):
    from werkzeug.serving import make_server
    srv = make_server('127.0.0.1', 0, world['clients']['owner'].application, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % srv.server_port
    srv.shutdown()


def test_drag_a_card_to_in_progress_and_it_stays_after_a_reload(server, conn):
    if not shutil.which('node'):
        pytest.skip('no Node')
    me = accounts.find_by_email(conn, 'owner@example.com')
    now = datetime.datetime.now(datetime.timezone.utc)
    first = todos.create(conn, me, 'Prepare demo', now)['number']
    second = todos.create(conn, me, 'Call prospect', now)['number']
    run = subprocess.run(['node', SCRIPT, server, 'owner@example.com', PW, str(first), str(second)],
                         capture_output=True, text=True, timeout=120)
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get('ok'), result.get('error') or run.stderr[-2000:]
    assert todos.get(conn, me, first)['status'] == 'doing'
    assert todos.get(conn, me, second)['status'] == 'doing'                 # Alt+ArrowRight from To do


PANEL = os.path.join(os.path.dirname(__file__), 'browser', 'todo_panel.js')


def test_edit_on_the_board_panel_chips_rename_and_done(server, conn):
    """Central task T-44: the side panel, autosave, Esc and ?open=, rename by double-click, a chip, done on the card."""
    if not shutil.which('node'):
        pytest.skip('no Node')
    me = accounts.find_by_email(conn, 'owner@example.com')
    n = todos.create(conn, me, 'Board edit', datetime.datetime.now(datetime.timezone.utc))['number']
    run = subprocess.run(['node', PANEL, server, 'owner@example.com', PW, str(n)], capture_output=True, text=True,
                         timeout=120)
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get('ok'), result.get('error') or run.stderr[-2000:]
    t = todos.get(conn, me, n)
    assert (t['title'], t['priority'], t['est_minutes'], t['status']) == ('Renamed on the board', 1, 180, 'done')
