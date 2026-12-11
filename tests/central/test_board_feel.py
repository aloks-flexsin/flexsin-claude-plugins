"""Central service: the board's feel (phase 4b of the board redesign): empty columns say what goes there, the waiting
note says once what "Estimate: no runner watching" said on every card, cards can all take focus (j/k), the shortcut list, and the
filter form that app.js reloads in place."""
from central import picktime

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import add, clock, team  # noqa: F401  (fixtures)
from .test_tasks_board import card, set_status

URL = '/projects/alpha/tasks'


def board(client, query=''):
    return client.get(URL + '?view=board' + query).get_data(as_text=True)


def test_empty_columns_say_what_goes_there(team, conn):
    n = add(team, title='Finished')
    set_status(conn, team, n, 'done')
    page = board(team['clients']['dev'])
    for hint in ('No open tasks. Press c to add one.', 'Runners plan tasks here.', 'Plans waiting for a decision show here.',
                 'Approved tasks wait here for a runner.', 'Nothing is being built.'):
        assert hint in page
    assert 'No open tasks.</p>' in board(team['clients']['viewer'])                  # viewers cannot add: no hint


def test_the_waiting_note_replaces_the_estimate_on_each_card(team):
    a = add(team, title='Waiting one')
    add(team, title='Waiting two')
    page = board(team['clients']['dev'])
    assert 'data-board-note' in page and 'No runner is watching here, so 2 waiting tasks will start when one checks in.' in page
    one = card(page, a)
    assert 'Estimate: no runner watching' not in one and 'class="row-sub muted estimate"' not in one
    listing = team['clients']['dev'].get(URL + '?view=list&state=open').get_data(as_text=True)
    assert 'data-board-note' not in listing


def test_quiet_reads_only_the_labels_that_predict_nothing():
    assert picktime.quiet({'text': 'Estimate: paused', 'time': None}) == 'paused'
    assert picktime.quiet({'text': 'Estimate: no runner watching'}) == 'no runner watching'
    assert picktime.quiet({'text': 'Estimate: Next'}) is None and picktime.quiet(None) is None


def test_every_card_takes_focus_and_the_board_lists_its_shortcuts(team):
    n = add(team, title='Focus me')
    page = board(team['clients']['viewer'])
    assert 'data-task="%d" tabindex="-1"' % n in page
    assert '<dialog class="keys" data-keys' in page and '<kbd>j</kbd>' in page and 'Add a task</dd>' not in page
    assert 'Add a task</dd>' in board(team['clients']['dev'])
    assert 'data-board-filters' in page
    listing = team['clients']['viewer'].get(URL + '?view=list').get_data(as_text=True)
    assert 'data-keys' not in listing and 'data-board-filters' not in listing


def test_keys_and_reloading_in_place_in_a_browser(team):
    """In Chromium (tests/central/browser/keys.js); skipped where Node, Playwright or Chromium is missing."""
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
    add(team, title='Press j')
    srv = make_server('127.0.0.1', 0, team['clients']['dev'].application, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        script = os.path.join(os.path.dirname(__file__), 'browser', 'keys.js')
        run = subprocess.run(['node', script, 'http://127.0.0.1:%d' % srv.server_port, 'dev@example.com', PW],
                             capture_output=True, text=True, timeout=120)
    finally:
        srv.shutdown()
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get('ok'), result.get('error') or run.stderr[-2000:]
