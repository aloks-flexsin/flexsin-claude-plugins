"""Central service: the board's Recent activity never breaks the board. Turning on a project switch (client links,
client cost) writes `to: true`; that once crashed every board of the project because each action's sentence was built
for every row."""
import json

import pytest

from central import shell

from .test_access import post
from .test_repo_url import conn, world  # noqa: F401  (fixtures)


@pytest.mark.parametrize('switch', ['client-links', 'client-shows-cost'])
def test_the_board_opens_after_an_owner_turns_a_switch_on(world, switch):
    owner = world['clients']['owner']
    assert post(owner, '/projects/alpha/%s' % switch, value='1').status_code == 302
    resp = owner.get('/projects/alpha/tasks?view=board')
    assert resp.status_code == 200, resp.get_data(as_text=True)[-2000:]


ACTIONS = ['task.create', 'task.close', 'task.edit', 'task.reassign', 'task.take', 'runner.reassign', 'member.add',
           'member.role', 'project.autonomy', 'supervisor.deploy.done', 'runner.stop', 'project.client_links', 'other']
ODD = [True, 1, None, [], {}, 'x@example.com', {'email': 'y@example.com'}]


@pytest.mark.parametrize('action', ACTIONS)
def test_any_detail_shape_gives_a_sentence_or_nothing(action):
    for value in ODD:
        detail = {'number': 3, 'to': value, 'email': value, 'fields': value, 'reason': value, 'label': 'a/b', 'sha': 'abc'}
        row = {'detail': json.dumps(detail), 'email': 'owner@example.com', 'name': None, 'action': action, 'at': 'now'}
        got = shell._sentence(row, 'alpha')
        assert got is None or isinstance(got['text'], str)
    for raw in ('null', '[1]', 'not json', '"text"'):
        assert shell._sentence({'detail': raw, 'email': None, 'name': None, 'action': 'task.create', 'at': 'now'},
                               'alpha')['text'] == 'Someone added a task'
