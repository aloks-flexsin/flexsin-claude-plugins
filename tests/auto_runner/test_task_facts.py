"""auto-runner plugin: the facts a finished task keeps on central (central task #35, Y1 and Y2), gathered from git, the
ledger and the plan by `autopr.task_facts`. A scratch git repository, a fake ledger and a stored blocker."""
import importlib.util
import json
import subprocess
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / 'auto-runner'


def _mod(name, file):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / 'bin' / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pr = _mod('autopr_facts_t', 'autopr.py')
ab = _mod('autoblock_facts_t', 'autoblock.py')

QUEUE = ('# Queue\n\n'
         '- [x] **A1 Export as CSV.** Add the export.\n  *Acceptance:* tests/test_export.py passes.\n  *Kind:* feature\n'
         '- [ ] **A2 Email the file.** Send it.\n  *Acceptance:* it arrives.\n  *Kind:* feature\n'
         '  *Status:* blocked: needs the mail server name\n\n## Needs a person\n- nothing\n')
PLAN = ('# CSV export\n\n## Intent\nPeople export the table as CSV.\n\n'
        '## Scope\n- Out of scope: Excel files and scheduled exports.\n')


def git(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), '-c', 'user.email=t@e.com', '-c', 'user.name=T', *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def repo(tmp_path):
    root = tmp_path / 'proj'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    write(root, '.auto/queue.md', '# Queue\n\n## Needs a person\n- nothing\n')
    write(root, 'CHANGELOG.md', '# Changelog\n\n## [Unreleased]\n\n## [0.3.0] - x\n\n## [0.10.1] - y\n')
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'base')
    start = git(root, 'rev-parse', 'HEAD')
    git(root, 'switch', '-q', '-c', 'work')
    write(root, '.auto/queue.md', QUEUE)
    write(root, 'docs/plans/csv.md', PLAN)
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'Queue: CSV export')
    write(root, 'app/export.py', 'def export():\n    # TODO: stream big tables\n    return ""\n')
    write(root, 'tests/test_export.py', 'def test_export():\n    pass\n')
    write(root, 'db/migrations/001_add.sql', 'create table t (id int);\n')
    write(root, 'app/auth/session.py', 'x = 1\n')
    write(root, 'package.json', '{"name": "a"}\n')
    write(root, '.claude/auto.json', '{"test_command": "pytest"}\n')
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'A1 export\n\nAuto-Runner-Done: A1')
    write(root, 'app/mail.py', 'def send():\n    pass  # FIXME pick the server\n')
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'A2 partial')
    return root, start


def ledger(root, *events):
    write(root, '.auto/events.jsonl', ''.join(json.dumps(e) + '\n' for e in events))


def facts(root, start, **kw):
    return pr.task_facts(root, root, {}, 'main', 'work', start, **kw)


def test_files_get_their_flags_and_tests_are_listed_under_their_item(tmp_path):
    root, start = repo(tmp_path)
    f = facts(root, start)
    flags = {x['path']: x['flags'] for x in f['files']}
    assert flags['db/migrations/001_add.sql'] == ['migration']
    assert flags['app/auth/session.py'] == ['auth_security']
    assert flags['package.json'] == ['dependency'] and flags['.claude/auto.json'] == ['config']
    assert flags['app/export.py'] == []
    items = {i['id']: i for i in f['items']}
    assert items['A1']['tests_added'] == ['tests/test_export.py'] and items['A2']['tests_added'] == []
    assert len(f['commits']) == 3 and f['commits'][0].endswith('A2 partial')


def test_todo_and_fixme_lines_are_follow_ups_up_to_twenty(tmp_path):
    root, start = repo(tmp_path)
    assert facts(root, start)['follow_ups'] == ['app/export.py:2 # TODO: stream big tables',
                                                 'app/mail.py:2 pass  # FIXME pick the server']
    write(root, 'notes.py', ''.join('x = %d  # TODO %d\n' % (i, i) for i in range(30)))
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'many')
    assert len(facts(root, start)['follow_ups']) == 20


def test_items_plan_release_and_set_aside(tmp_path):
    root, start = repo(tmp_path)
    f = facts(root, start, suite='12 passed')
    a1, a2 = f['items']
    assert (a1['id'], a1['state'], a1['kind'], a1['acceptance']) == ('A1', 'done', 'feature', 'tests/test_export.py passes.')
    assert a2['state'] == 'blocked' and f['set_aside'] == [{'id': 'A2', 'title': 'Email the file',
                                                            'detail': 'needs the mail server name'}]
    assert f['problem'] == 'People export the table as CSV.'
    assert f['out_of_scope'] == 'Out of scope: Excel files and scheduled exports.'
    assert f['release'] == '0.10.1' and f['suite'] == '12 passed'


def test_ledger_facts_blocker_answers_and_browser_captions(tmp_path):
    root, start = repo(tmp_path)
    store = ab.Store(root / '.auto')
    store.create(ab.new_blocker(id='B-mail1', project='demo', task='A1', run='r', agent_role='implementer', stage='G1',
                                question='Which delimiter?', why_needed='x', prevents='x', impact_if_delayed='x',
                                impact_if_wrong='x', owner_role='product owner',
                                options=[{'label': 'Comma', 'tradeoffs': 'x'}]))
    store.answer('B-mail1', 'pm@example.com', 'product owner', option='Comma', text='Excel opens it.')
    ledger(root,
           {'type': 'tests', 'item': 'A1', 'detail': {'scope': 'item', 'result': 'pass'}},
           {'type': 'blocker', 'item': 'A1', 'detail': {'action': 'resumed', 'id': 'B-mail1'}},
           {'type': 'browser', 'item': 'A1', 'detail': {'result': 'pass', 'evidence': ['.auto/evidence/a1.png']}},
           {'type': 'browser', 'item': 'A2', 'detail': {'result': 'fail', 'evidence': '.auto/evidence/a2.png'}},
           {'type': 'browser', 'item': 'Z9', 'detail': {'result': 'pass', 'evidence': 'other.png'}})
    f = facts(root, start)
    assert f['tests'] == [{'item': 'A1', 'scope': 'item', 'result': 'pass'}]
    assert f['blocker_answers'] == [{'item': 'A1', 'question': 'Which delimiter?', 'answer': 'Comma - Excel opens it.'}]
    assert f['browser_evidence'] == [{'path': '.auto/evidence/a1.png', 'caption': 'A1 browser acceptance pass'},
                                     {'path': '.auto/evidence/a2.png', 'caption': 'A2 browser acceptance fail'}]


def test_nothing_recorded_gives_empty_facts(tmp_path):
    root, start = repo(tmp_path)
    f = facts(root, start)
    assert f['blocker_answers'] == [] and f['browser_evidence'] == [] and f['tests'] == []


# ---------- Y3: the facts reach central with the report, cut to 64 KB ----------

def test_oversized_facts_are_cut_in_the_stated_order():
    big = {'follow_ups': ['x' * 100] * 20,
           'files': [{'status': 'M', 'path': 'f%d.py' % i, 'flags': ['config'] * 50} for i in range(200)],
           'items': [{'id': 'A%d' % i, 'tests_added': ['tests/t%d_%d.py' % (i, j) for j in range(150)]} for i in range(30)],
           'commits': ['abc commit'] * 10, 'cost_usd': 1.5}
    assert pr._size(big) > 64 * 1024
    cut = pr.cut_facts(big)
    assert pr._size(cut) <= 64 * 1024 and 'follow_ups' not in cut
    assert all('flags' not in f for f in cut['files']) and all('tests_added' not in i for i in cut['items'])
    assert cut['files'] and cut['commits'] and cut['cost_usd'] == 1.5
    small = {'follow_ups': ['a'], 'files': [{'path': 'x', 'flags': []}]}
    assert pr.cut_facts(small) == small
    no_follow_ups = {k: v for k, v in big.items() if k != 'follow_ups'}
    cut = pr.cut_facts(no_follow_ups, limit=pr._size(no_follow_ups) - 10)   # flags go first when there are no follow-ups
    assert all('flags' not in f for f in cut['files']) and all('tests_added' in i for i in cut['items'])
