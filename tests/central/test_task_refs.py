"""Central service: tasks are named "T-N" for people (task #36, Y5). URLs, the API and slugs keep the bare number."""
import pytest

from central import tasks

from .test_tasks import add, api, clock, post, team  # noqa: F401  (fixtures)
from .test_repo_url import conn, world  # noqa: F401  (fixtures)


def test_task_ref_and_parse_task_ref():
    assert tasks.task_ref(31) == 'T-31'
    for text in ('T-31', 't-31', ' #31 ', '31', 31, 'T- 31'):
        assert tasks.parse_task_ref(text) == 31, text
    for text in ('', 'T-', 'x31', '3.1', '-3', 'T-T-3', None, True, 1.5, ['3']):
        assert tasks.parse_task_ref(text) is None, text


def test_every_form_resolves_in_depends_on_and_the_link_fields(app, team):
    first = add(team, title='First')
    second = add(team, title='Second', depends_on='T-%d, #%d, %d, t-%d' % (first, first, first, first))
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % second).get_data(as_text=True)
    assert 'T-%d First' % first in page and page.count('T-%d First' % first) == 1
    assert tasks.parse_depends('T-3 #4, 5') == [3, 4, 5] and tasks.parse_depends(['t-2', 7]) == [2, 7]
    assert tasks.parse_link('T-3', 'follow_up_of') == 3 and tasks.parse_link('#3', 'x') == 3 and tasks.parse_link('', 'x') is None
    with pytest.raises(tasks.TaskError):
        tasks.parse_link('task three', 'duplicate_of')
    with pytest.raises(tasks.TaskError):
        tasks.parse_depends('T-3, nope')


def test_the_list_and_the_task_page_say_t_n_while_urls_keep_the_number(app, team):
    n = add(team, title='CSV export')
    c = team['clients']['dev']
    page = c.get('/projects/alpha/tasks?view=list').get_data(as_text=True)
    assert 'T-%d' % n in page and 'href="/projects/alpha/tasks/%d"' % n in page
    one = c.get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'T-%d CSV export' % n in one and '#%d CSV export' % n not in one
