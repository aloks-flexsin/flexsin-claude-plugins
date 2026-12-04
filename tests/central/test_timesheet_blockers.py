"""Central service: person time on a blocker (persontime.py): from opening the answer page to answering it."""
import datetime

from .test_blockers import START, answer, w  # noqa: F401  (fixtures)
from .test_ingest import conn  # noqa: F401  (fixture)


def test_answering_a_blocker_counts_the_time_since_the_page_opened(w):
    w['clients']['viewer'].get('/projects/alpha/blockers/B-colour')            # a viewer cannot answer: no row
    assert w['clients']['manager'].get('/projects/alpha/blockers/B-colour').status_code == 200
    w['app'].config['CLOCK'] = lambda: START + datetime.timedelta(minutes=7)
    assert answer(w, 'manager', option='Orange').status_code == 302
    [row] = w['conn'].query('SELECT * FROM person_time')
    assert (row['kind'], row['ref'], row['seconds'], row['action'], row['task_number']) == (
        'blocker', 'blocker:B-colour', 420, 'blocker.answer', None)
    w['clients']['manager'].get('/projects/alpha/blockers/B-colour')            # answered: no new row
    assert len(w['conn'].query('SELECT * FROM person_time')) == 1


def test_a_blocker_is_answered_before_init_db_adds_person_time(w):
    w['conn'].execute('DROP TABLE person_time')
    w['conn'].commit()
    assert w['clients']['manager'].get('/projects/alpha/blockers/B-colour').status_code == 200
    assert answer(w, 'manager', option='Orange').status_code == 302
    assert w['conn'].query_one("SELECT status FROM blocker WHERE blocker_id = 'B-colour'")['status'] != 'OPEN'
