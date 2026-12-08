"""Central service: Claude sees a task's screenshots over MCP. `get_task` and `claim_next` list them, and
`get_attachment` returns one as an MCP image block, to project members only. Upload and delete stay on the web."""
import base64
import json

from central import attachments, mcp, mcp_parity, tasks

from .test_mcp import acct, ok, refused, rpc, token
from .test_mcp_setup import set_up
from .test_repo_url import REPO, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

PNG = b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR' + bytes(range(64))


def task_with_shot(conn, team, who='dev'):
    a = acct(conn, who)
    n = tasks.create(conn, team['alpha'], a, a, 'Fix needed', 'Fix this, check the screenshot below.', START)['number']
    shot = attachments.add(conn, team['alpha'], n, a, 'broken page.png', PNG, START)
    return n, shot['id']


def test_get_task_lists_the_screenshots(team, conn, app):
    n, sid = task_with_shot(conn, team)
    out = ok(app, token(conn, 'viewer'), 'get_task', project='alpha', number=n)
    assert out['attachments'] == [{'attachment_id': sid, 'filename': 'broken page.png', 'type': 'image/png',
                                   'size': len(PNG), 'added_by': 'dev@example.com', 'added_at': out['created_at']}]
    plain = tasks.create(conn, team['alpha'], acct(conn, 'dev'), None, 'No shots', 'x', START)['number']
    assert 'attachments' not in ok(app, token(conn, 'dev'), 'get_task', project='alpha', number=plain)


def test_claim_next_lists_them_too(team, conn, app):
    set_up(conn, team['alpha'])
    n, sid = task_with_shot(conn, team)
    out = ok(app, token(conn, 'dev'), 'claim_next', repo_url=REPO, session='laptop')
    assert out['task']['number'] == n and out['task']['attachments'][0]['attachment_id'] == sid


def test_get_attachment_returns_an_image_block(team, conn, app):
    n, sid = task_with_shot(conn, team)
    resp = rpc(app, token(conn, 'viewer'), 'tools/call',
               {'name': 'get_attachment', 'arguments': {'project': 'alpha', 'number': n, 'attachment_id': sid}})
    result = resp.get_json()['result']
    assert result['isError'] is False and [c['type'] for c in result['content']] == ['text', 'image']
    about, image = json.loads(result['content'][0]['text']), result['content'][1]
    assert about['filename'] == 'broken page.png' and about['number'] == n and about['added_by'] == 'dev@example.com'
    assert image['mimeType'] == 'image/png' and base64.b64decode(image['data']) == PNG


def test_through_run_tool_too(team, conn, app):
    n, sid = task_with_shot(conn, team)
    resp = rpc(app, token(conn, 'dev'), 'tools/call', {'name': 'run_tool', 'arguments': {
        'name': 'get_attachment', 'arguments': {'project': 'alpha', 'number': n, 'attachment_id': sid}}})
    assert resp.get_json()['result']['content'][1]['type'] == 'image'


def test_only_members_and_only_this_tasks_screenshot(team, conn, app):
    n, sid = task_with_shot(conn, team)
    other = tasks.create(conn, team['alpha'], acct(conn, 'dev'), None, 'Other', 'x', START)['number']
    dev = token(conn, 'dev')
    assert 'no screenshot' in refused(app, dev, 'get_attachment', project='alpha', number=other, attachment_id=sid)
    assert 'no screenshot' in refused(app, dev, 'get_attachment', project='alpha', number=n, attachment_id='nope')
    from central import accounts
    accounts.create(conn, 'stranger@example.com', 'x' * 16)
    assert 'member of' in refused(app, token(conn, 'stranger'), 'get_attachment', project='alpha', number=n,
                                  attachment_id=sid)


def test_a_read_token_may_look_and_uploads_stay_on_the_web(team, conn, app):
    n, sid = task_with_shot(conn, team)
    assert mcp.TOOLS['get_attachment']['level'] == 'read'
    resp = rpc(app, token(conn, 'dev', access='read'), 'tools/call',
               {'name': 'get_attachment', 'arguments': {'project': 'alpha', 'number': n, 'attachment_id': sid}})
    assert resp.get_json()['result']['isError'] is False
    assert 'attachments.attachment_upload' in mcp_parity.WEB_ONLY


def test_the_work_rules_say_to_look():
    from central import mcp_runner
    assert 'get_attachment' in mcp_runner.RULES
