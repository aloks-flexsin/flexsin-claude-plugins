"""Record 0016: adding an email to your own workspace must never hand you a sign-in link for a person who belongs to
another workspace (a pending invitee could otherwise be taken over), and refusals must not name foreign projects."""
import re

from central import accounts, invites, projects

from .test_workspaces import REPO, person, world, conn, AT          # noqa: F401  (fixtures)

LINK = re.compile(r'/invite/[\w-]+')


def _pending_in_b(world):
    resp = world.post('b_owner', '/projects/pb/members', email='newhire@example.com', role='developer')
    assert resp.status_code == 200 and LINK.search(resp.get_data(as_text=True))        # B's own owner gets the link
    return accounts.find_by_email(world['conn'], 'newhire@example.com')


def _no_link(resp):
    return not LINK.search(resp.get_data(as_text=True))


def test_a_project_owner_of_a_cannot_take_over_a_pending_invitee_of_b(world):
    victim = _pending_in_b(world)
    resp = world.post('a_owner', '/projects/pa/members', email='newhire@example.com', role='developer')
    assert _no_link(resp)
    assert accounts.get(world['conn'], victim['id'])['password_hash'] == '!'


def test_a_workspace_admin_of_a_cannot_take_over_a_pending_invitee_of_b(world):
    _pending_in_b(world)
    resp = world.post('a_wsadmin', '/workspaces/acme/members', email='newhire@example.com', role='member')
    assert _no_link(resp)


def test_reinvite_is_refused_once_the_person_belongs_to_two_workspaces(world):
    victim = _pending_in_b(world)
    world.post('a_owner', '/projects/pa/members', email='newhire@example.com', role='developer')
    resp = world.post('a_owner', '/projects/pa/members/%s/invite' % victim['id'])
    assert resp.status_code == 400 and _no_link(resp)
    resp = world.post('a_wsadmin', '/workspaces/acme/members/%s/invite' % victim['id'])
    assert resp.status_code == 400 and _no_link(resp)


def test_the_platform_admin_and_the_inviting_workspace_still_get_the_link(world):
    victim = _pending_in_b(world)
    resp = world.post('b_owner', '/projects/pb/members/%s/invite' % victim['id'])
    assert resp.status_code == 200 and LINK.search(resp.get_data(as_text=True))
    resp = world.post('root', '/projects/pb/members/%s/invite' % victim['id'])
    assert resp.status_code == 200 and LINK.search(resp.get_data(as_text=True))


def test_a_pending_site_admin_cannot_be_taken_over_by_a_workspace_owner(world):
    conn = world['conn']
    boss = accounts.create(conn, 'boss@example.com', accounts.INVITE_PLACEHOLDER if hasattr(accounts, 'INVITE_PLACEHOLDER') else 'x' * 12,
                           role='admin', join_default=False)
    conn.execute("UPDATE account SET password_hash = '!' WHERE id = ?", (boss['id'],))
    conn.commit()
    resp = world.post('a_wsadmin', '/workspaces/acme/members', email='boss@example.com', role='member')
    assert _no_link(resp)


def test_a_repository_clash_does_not_name_a_project_of_another_workspace(world):
    conn = world['conn']
    taken = projects.get_by_slug(conn, 'pb')['repo_url']
    resp = world.post('a_wsadmin', '/projects', slug='mine', name='Mine', repo_url=taken, workspace='acme')
    text = resp.get_data(as_text=True)
    assert resp.status_code == 400 and 'already belongs to another project' in text and '"pb"' not in text
