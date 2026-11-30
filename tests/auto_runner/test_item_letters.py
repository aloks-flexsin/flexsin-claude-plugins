"""auto-runner plugin: the tooling assigns item letters (central task T-36, Y8). A request whose letter the queue or another
waiting request already uses is moved to the next free letter (A-Z, then AA, AB, ...), with every reference to its IDs,
so two requests never share a letter; a request that is already queued keeps its IDs and resumes."""
import importlib.util
import sys
from pathlib import Path

from tests.auto_runner.test_runner import ar, fake_agent, project  # noqa: F401  (project is a fixture)

BIN = Path(__file__).resolve().parent.parent.parent / 'auto-runner' / 'bin'
spec = importlib.util.spec_from_file_location('autorunner_queue_letters_t', BIN / 'queue.py')
q = importlib.util.module_from_spec(spec)
sys.modules['autorunner_queue_letters_t'] = q
spec.loader.exec_module(q)

LONG = 'Build it in a small file, with enough words to pass any length rule we might have here.'


def items(letter, n=2, extra=''):
    out = ''
    for i in range(1, n + 1):
        out += f'- [ ] **{letter}{i} Thing {i}.** {LONG}{extra}\n  *Acceptance:* the file exists.\n  *Slice:* 1 Things\n'
    return out


def request(project, name, text, plan=None, journeys=None):
    d = project / '.auto' / 'pending' / name
    d.mkdir(parents=True, exist_ok=True)
    (d / 'items.md').write_text(text, encoding='utf-8')
    if plan is not None:
        (d / 'plan.md').write_text(plan, encoding='utf-8')
    if journeys is not None:
        (d / 'journeys.md').write_text(journeys, encoding='utf-8')
    return d


# --- the queue helpers ---------------------------------------------------------------------------------------------------

def test_next_letter_is_the_first_free_one_and_after_z_comes_aa():
    assert q.next_letter(['']) == 'A'
    assert q.next_letter([items('A'), items('B')]) == 'C'
    every = ''.join(f'- [x] **{chr(65 + i)}1 Done.** x\n' for i in range(26))
    assert q.next_letter([every]) == 'AA'
    assert q.next_letter([every, '- [ ] **AA1 Next.** x\n']) == 'AB'


def test_reletter_moves_the_ids_and_their_references_as_whole_words():
    text = '- [ ] **B1 One.** see B2\n  *Depends on:* B2\n- [ ] **B2 Two.** not T3, not B12x, not AB1, not B9\n'
    out = q.reletter(text, 'AA', ['B1', 'B2'])
    assert '**AA1 One.** see AA2' in out and '*Depends on:* AA2' in out and '**AA2 Two.**' in out
    assert 'not T3, not B12x, not AB1, not B9' in out                    # other IDs and longer words stay


def test_assign_letter_only_when_the_letter_is_taken_and_never_for_mixed_letters():
    taken = q.assign_letter(items('B'), [items('B', 1)])
    assert taken[1:3] == ('B', 'A') and '**A1 Thing 1.**' in taken[0] and '**B1' not in taken[0]
    free = q.assign_letter(items('C'), [items('B')])
    assert free[0] == items('C') and free[2] is None
    mixed = '- [ ] **B1 x.** y\n- [ ] **C1 x.** y\n'
    assert q.assign_letter(mixed, [items('B')])[2] is None


# --- the runner -------------------------------------------------------------------------------------------------------------

def test_a_request_using_a_taken_letter_is_relettered_when_queued(project, capsys):
    # the project's queue uses A; this request asks for A too, and refers to its own IDs in the plan and the depends line
    text = items('A', 2) + '  *Depends on:* A1\n'
    d = request(project, 'more', text, plan='# More\nA1 first, then A2.\n')
    assert ar.run(project, max_iterations=1, claude=fake_agent(), enqueue='more', allow_dirty=True) == 0
    queue_text = (project / '.auto' / 'queue.md').read_text(encoding='utf-8')
    new = next(letter for letter in ('B', 'C', 'D') if f'**{letter}1 Thing 1.**' in queue_text)
    assert f'**{new}2 Thing 2.**' in queue_text and f'*Depends on:* {new}1' in queue_text
    assert queue_text.count('**A1 ') == 1                                # the queue's own A1 only
    out = capsys.readouterr().out
    assert 'its items used the letter A' in out and f'A1 -> {new}1' in out
    applied = next((project / '.auto' / 'applied').iterdir())
    assert (applied / 'plan.md').read_text(encoding='utf-8') == f'# More\n{new}1 first, then {new}2.\n'
    assert not d.exists()


def test_two_waiting_requests_never_share_a_letter(project):
    request(project, 'one', items('B'))
    two = request(project, 'two', items('B'))
    a = ar.relettered_request(project, project / '.auto' / 'pending' / 'one', (project / '.auto' / 'queue.md').read_text())
    b = ar.relettered_request(project, two, (project / '.auto' / 'queue.md').read_text())
    assert a[2] and b[2]                                                 # each sees the other's B as taken
    ar.reletter_request(project, two, (project / '.auto' / 'queue.md').read_text())
    left = ar.relettered_request(project, project / '.auto' / 'pending' / 'one', (project / '.auto' / 'queue.md').read_text())
    assert left[2] is None                                               # once two moved, one's B is free
    assert q.used_letters([(two / 'items.md').read_text()]) != {'B'}


def test_an_already_queued_request_keeps_its_ids_and_resumes(project):
    queued = (project / '.auto' / 'queue.md').read_text(encoding='utf-8')
    same = ('- [ ] **A1 First thing.** Build the first thing in a small file, with enough words to pass any length rule '
            'we might have.\n  *Acceptance:* the file exists.\n')
    assert same in queued
    d = request(project, 'again', same)
    itext, old, new, _ = ar.relettered_request(project, d, queued)
    assert new is None and itext == same


def test_the_check_reads_the_request_as_it_would_be_queued(project):
    d = request(project, 'taken', items('A'))                            # A is the queue's letter
    _, errors = ar.request_errors(d, (project / '.auto' / 'queue.md').read_text(), {'test_command': 'x',
                                  'changelog': {'enabled': False}, 'principles': {'require_slices': True}}, project)
    assert not any('already used' in e for e in errors)
    assert (d / 'items.md').read_text() == items('A')                    # the check writes nothing


def test_a_changed_or_partial_copy_of_queued_work_is_never_relettered(project):
    queued = (project / '.auto' / 'queue.md').read_text(encoding='utf-8')
    copy = ('- [ ] **A1 First thing.** Build the first thing in a small file, now with a different description of it.\n'
            '  *Acceptance:* the file exists.\n')
    d = request(project, 'copy', copy + items('A', 1).replace('A1 Thing 1', 'A9 New thing'))
    assert ar.overlaps_queue(queued, copy)
    assert ar.relettered_request(project, d, queued)[2] is None        # refused by its check, as before Y8
