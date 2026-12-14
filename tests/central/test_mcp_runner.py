"""Central service: the person's own Claude works on tasks over MCP (MCP pivot, phase 1): claim by repository, renew,
plan (decided on the server by the plan gate in auto mode), blockers, an evidence-gated finish, release and merge; and
the `work` prompt and the rules resource."""
import json

import pytest

from central import audit, blockers, mcp, projects, tasks

from .test_mcp import acct, ok, refused, rpc, token
from .test_mcp_setup import set_up
from .test_repo_url import REPO, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

POLICY = json.dumps({'base': 'main', 'restricted_paths': ['.env', 'infra/']})
PLAN = ('## Intent\nExport the list as CSV.\n\n## Invariants and failure\nNo backend change.\n\n'
        '## Design and states\nNo UI change.\n\n## Reuse check\nThe csv module of the standard library.\n\n'
        '## Needs a person\nNone.\n')
ITEMS = ('- [ ] **A1 Export.** Add the CSV route in app/export.py.\n'
         '  *Acceptance:* tests in tests/test_export.py pass.\n  *Slice:* 1 Users export the list\n')
NO_ACCEPTANCE = '- [ ] **A1 Export.** Add the CSV route in app/export.py.\n'
PR = 'https://github.com/example/alpha/pull/7'
TESTS = {'command': 'pytest -q tests/test_export.py', 'passed': True, 'summary': '4 passed'}
REVIEW = {'reviewer': 'opus', 'findings': []}


@pytest.fixture(autouse=True)
def _repository_set_up(team, conn):
    """alpha's repository is set up (test_mcp_setup.py covers the check itself)."""
    set_up(conn, team['alpha'])


def new_task(conn, team, who='dev', title='CSV export'):
    a = acct(conn, who)
    return tasks.create(conn, team['alpha'], a, a, title, 'Users need it.', START)['number']


def row(conn, team, n):
    return tasks.get(conn, team['alpha']['id'], n)


def claimed(app, conn, team, raw=None, **kw):
    raw = raw or token(conn, 'dev')
    out = ok(app, raw, 'claim_next', repo_url=REPO, session='laptop alpha', **kw)
    return raw, out


def planned(app, conn, team):
    """A dev's task claimed, planned and approved by the gate -> (token, number, claim)."""
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    return raw, n, out['claim']


# ---------- claim ----------

def test_claim_by_the_repository_url_in_any_form(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    assert out['project'] == 'alpha' and out['task']['number'] == n and out['action'] == 'plan' and out['mode'] == 'auto'
    assert out['claim'] and row(conn, team, n)['claim_id'] == out['claim'] and row(conn, team, n)['status'] == 'planning'
    assert row(conn, team, n)['claim_runner'] == 'claude: laptop alpha'
    claim = audit.rows(conn, 'task.claim')[-1]
    assert claim['detail'] == {'number': n, 'runner': 'claude: laptop alpha', 'via': 'mcp'}
    assert audit.rows(conn, 'mcp.claim_next')[-1]['detail']['number'] == n
    # the ssh form of the same repository finds the same project; the task is now held, so nothing else is free
    again = ok(app, raw, 'claim_next', repo_url='git@github.com:example/alpha.git', session='desk')
    assert again['project'] == 'alpha' and again['task'] is None


def test_who_may_claim(team, conn, app):
    new_task(conn, team)
    assert 'developers and above' in refused(app, token(conn, 'viewer'), 'claim_next', repo_url=REPO, session='x')
    assert 'no central project' in refused(app, token(conn, 'dev'), 'claim_next',
                                           repo_url='https://github.com/example/other.git', session='x')
    assert 'repo_url' in refused(app, token(conn, 'dev'), 'claim_next', session='x')
    assert 'read only' in refused(app, token(conn, 'dev', access='read'), 'claim_next', repo_url=REPO, session='x')
    assert 'label' in refused(app, token(conn, 'dev'), 'claim_next', repo_url=REPO, session='   ')


def test_two_sessions_never_hold_one_task(team, conn, app):
    n = new_task(conn, team, who='owner')
    _, first = claimed(app, conn, team, raw=token(conn, 'owner'))
    assert first['task']['number'] == n
    second = ok(app, token(conn, 'dev'), 'claim_next', project='alpha', session='other')
    assert second['task'] is None                        # the owner's session holds it


def test_renew_keeps_the_claim_and_shows_progress(team, conn, app, clock):
    import datetime
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    clock.now = START + datetime.timedelta(minutes=90)
    got = ok(app, raw, 'renew_claim', project='alpha', number=n, claim=out['claim'], phase='agent', step='Reading', item='A1')
    assert got['status'] == 'planning'
    assert tasks.progress_of(row(conn, team, n))['step'] == 'Reading'
    clock.now = START + datetime.timedelta(minutes=200)   # 110 minutes after the renewal: still held
    ok(app, raw, 'renew_claim', project='alpha', number=n, claim=out['claim'])
    assert 'no longer holds' in refused(app, raw, 'renew_claim', project='alpha', number=n, claim='not-mine')


def test_a_claim_lapses_without_renewal(team, conn, app, clock):
    import datetime
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    clock.now = START + tasks.CLAIM_TTL + datetime.timedelta(minutes=1)
    assert 'no longer holds' in refused(app, raw, 'renew_claim', project='alpha', number=n, claim=out['claim'])


# ---------- plan ----------

def test_a_good_plan_is_approved_by_the_gate_and_built_at_once(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    r = row(conn, team, n)
    assert r['status'] == 'building' and r['claim_id'] == claim and r['plan'] == PLAN.strip()
    decided = audit.rows(conn, 'supervisor.plan.approve')[-1]['detail']
    assert decided['via'] == 'mcp' and decided['number'] == n and decided['policy_sha']
    assert audit.rows(conn, 'task.plan.post')[-1]['detail'] == {'number': n, 'via': 'mcp'}
    assert len(audit.rows(conn, 'task.claim')) == 2       # planning, then building (the summaries' phases)
    ok(app, raw, 'renew_claim', project='alpha', number=n, claim=claim, phase='tests')


def test_a_plan_the_gate_sends_back_and_the_round_cap(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    args = dict(project='alpha', number=n, claim=out['claim'], plan=PLAN, items=NO_ACCEPTANCE, policy=POLICY)
    first = ok(app, raw, 'post_plan', **args)
    assert first['decision'] == 'changes' and 'item A1 has no Acceptance line' in first['reasons']
    assert row(conn, team, n)['status'] == 'changes_requested'
    assert ok(app, raw, 'post_plan', **args)['decision'] == 'changes'
    third = ok(app, raw, 'post_plan', **args)               # sent back twice already: auto mode approves the latest
    assert third['decision'] == 'approve' and row(conn, team, n)['status'] == 'building'
    assert any('already sent back 2 times' in r for r in third['reasons'])


def test_a_plan_naming_a_restricted_path_is_sent_back(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, policy=POLICY,
             items=ITEMS + '- [ ] **A2 Deploy.** Edit infra/deploy.sh.\n  *Acceptance:* it deploys.\n'
                   '  *Slice:* 1 Users export the list\n')
    assert got['decision'] == 'changes' and 'infra/deploy.sh' in got['reasons'][-1]


def test_without_a_policy_file_auto_mode_uses_the_default_policy(team, conn, app):
    """As the Supervisor does (autogates.gate_inputs): no person is needed just because the repository has no policy
    file; the default still restricts secrets."""
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS)
    assert got['decision'] == 'approve' and got['reasons'] == [] and row(conn, team, n)['status'] == 'building'
    detail = audit.rows(conn, 'supervisor.plan.approve')[-1]['detail']
    assert detail['via'] == 'mcp' and detail['policy_sha'] is None
    m = new_task(conn, team, title='secrets')
    raw, out = claimed(app, conn, team, number=m)
    got = ok(app, raw, 'post_plan', project='alpha', number=m, claim=out['claim'], plan=PLAN,
             items=ITEMS.replace('app/export.py', 'app/export.py and .env'))
    assert got['decision'] == 'changes' and '.env' in got['reasons'][-1]


def test_an_invalid_policy_file_still_leaves_the_plan_to_a_person(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS,
             policy='not json')
    assert got['decision'] == 'escalate' and row(conn, team, n)['status'] == 'plan_review'
    assert 'the policy file is not valid JSON' in got['reasons']
    assert audit.rows(conn, 'supervisor.plan.escalate')[-1]['detail']['via'] == 'mcp'


def test_manual_mode_leaves_the_plan_to_a_person(team, conn, app):
    projects.set_autonomy(conn, team['alpha']['id'], 'manual')
    conn.commit()
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    assert got['decision'] == 'person' and row(conn, team, n)['status'] == 'plan_review'
    assert audit.rows(conn, 'supervisor.plan.approve') == []


def test_the_repository_in_manual_mode_also_leaves_it_to_a_person(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY,
             autonomy='manual')
    assert got['decision'] == 'person' and row(conn, team, n)['status'] == 'plan_review'


# ---------- blockers ----------

def test_raise_a_blocker(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'raise_blocker', project='alpha', number=n, claim=out['claim'], question='Which bank format?',
             why_needed='The export columns depend on it.', recommendation='ISO 20022',
             options=[{'label': 'ISO 20022', 'tradeoffs': 'standard'}, {'label': 'CSV', 'tradeoffs': 'simple'}], item='A1')
    b = conn.query_one("SELECT * FROM blocker WHERE blocker_id = ?", (got['blocker_id'],))
    assert b['status'] == 'OPEN' and b['question'] == 'Which bank format?'
    content = blockers._content(b)
    assert content['why_needed'].startswith('The export') and [o['label'] for o in content['options']] == ['ISO 20022', 'CSV']
    listed = ok(app, token(conn, 'manager'), 'list_blockers', project='alpha')['blockers']
    assert [x['blocker_id'] for x in listed] == [got['blocker_id']]
    assert 'each option' in refused(app, raw, 'raise_blocker', project='alpha', number=n, claim=out['claim'],
                                    question='Q?', why_needed='W', options=['just text'])
    assert 'no longer holds' in refused(app, raw, 'raise_blocker', project='alpha', number=n, claim='x', question='Q?',
                                        why_needed='W')


# ---------- finish, release, merge ----------

def test_done_needs_a_pull_request_and_passing_tests(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    base = dict(project='alpha', number=n, claim=claim, result='done', branch='alok/x/feat/csv')
    assert 'pull request' in refused(app, raw, 'finish_task', tests=TESTS, **base)
    assert 'pull request' in refused(app, raw, 'finish_task', tests=TESTS, pr_url='http://example.com/pull/7', **base)
    assert 'tests you ran' in refused(app, raw, 'finish_task', pr_url=PR, **base)
    assert 'passing tests' in refused(app, raw, 'finish_task', pr_url=PR, tests=dict(TESTS, passed=False), **base)
    assert 'tests is' in refused(app, raw, 'finish_task', pr_url=PR, tests={'passed': True}, **base)
    assert row(conn, team, n)['status'] == 'building'
    got = ok(app, raw, 'finish_task', pr_url=PR, tests=TESTS, review=REVIEW, **base)
    assert got['status'] == 'done' and got['mode'] == 'auto' and 'record_merge' in got['next']
    r = row(conn, team, n)
    assert (r['pr_url'], r['branch'], r['claim_id']) == (PR, 'alok/x/feat/csv', None)
    facts = tasks.facts_of(r)
    assert facts['tests_run'] == TESTS and facts['suite'] == 'pytest -q tests/test_export.py: 4 passed'
    assert audit.rows(conn, 'task.report')[-1]['detail'] == {'number': n, 'result': 'done', 'via': 'mcp'}


def test_stopped_puts_the_task_back_for_the_next_session(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    got = ok(app, raw, 'finish_task', project='alpha', number=n, claim=claim, result='stopped', note='A2 left')
    assert got['status'] == 'approved' and row(conn, team, n)['claim_id'] is None
    again = ok(app, raw, 'claim_next', repo_url=REPO, session='next')
    assert again['task']['number'] == n and again['action'] == 'build'


def test_release_gives_the_task_back(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'release_claim', project='alpha', number=n, claim=out['claim'], reason='Needs a designer')
    assert got['status'] == 'open' and row(conn, team, n)['claim_id'] is None
    assert audit.rows(conn, 'task.release')[-1]['detail']['reason'] == 'Needs a designer'
    assert 'no longer holds' in refused(app, raw, 'renew_claim', project='alpha', number=n, claim=out['claim'])


HEAD = 'abcdef1234567'
GREEN = [{'name': 'tests', 'conclusion': 'success'}, {'name': 'docs', 'conclusion': 'skipped'}]


def test_record_the_merge_on_green_checks(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    ok(app, raw, 'finish_task', project='alpha', number=n, claim=claim, result='done', pr_url=PR, tests=TESTS, review=REVIEW)
    assert [t['number'] for t in ok(app, raw, 'pending_merges', repo_url=REPO)['tasks']] == [n]
    merge = dict(project='alpha', number=n, pr_url=PR, head_sha=HEAD)
    assert "pull request is" in refused(app, raw, 'record_merge', checks=GREEN,
                                        **dict(merge, pr_url='https://github.com/example/alpha/pull/8'))
    assert 'commit SHA' in refused(app, raw, 'record_merge', checks=GREEN, merge_sha='nope!', **merge)
    assert 'commit SHA' in refused(app, raw, 'record_merge', checks=GREEN, **dict(merge, head_sha='main'))
    assert 'none were given' in refused(app, raw, 'record_merge', checks=[], **merge)
    assert 'not green: tests' in refused(app, raw, 'record_merge', checks=[{'name': 'tests', 'conclusion': 'failure'}], **merge)
    assert 'no check succeeded' in refused(app, raw, 'record_merge', checks=[{'name': 'x', 'conclusion': 'skipped'}], **merge)
    assert 'developers and above' in refused(app, token(conn, 'viewer'), 'record_merge', checks=GREEN, **merge)
    assert row(conn, team, n)['merged_at'] is None
    got = ok(app, raw, 'record_merge', checks=GREEN, merge_sha='abc1234', **merge)
    assert got == {'project': 'alpha', 'number': n, 'status': 'done', 'already': False}
    assert row(conn, team, n)['merged_at']
    done = audit.rows(conn, 'task.done')[-1]['detail']
    assert (done['via'], done['pr_url'], done['merge_sha'], done['head_sha']) == ('mcp', PR, 'abc1234', HEAD)
    assert [c['name'] for c in done['checks']] == ['tests', 'docs']
    assert ok(app, raw, 'record_merge', checks=GREEN, **merge)['already'] is True
    assert ok(app, raw, 'pending_merges', repo_url=REPO)['tasks'] == []


def test_test_time_is_recorded_and_adds_up(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    ok(app, raw, 'finish_task', project='alpha', number=n, claim=claim, result='stopped', tests=dict(TESTS, seconds=40))
    again = ok(app, raw, 'claim_next', repo_url=REPO, session='next')
    ok(app, raw, 'finish_task', project='alpha', number=n, claim=again['claim'], result='done', pr_url=PR,
       tests=dict(TESTS, seconds=25.5), review=REVIEW)
    assert tasks.facts_of(row(conn, team, n))['test_seconds'] == 65.5
    assert 'tests.seconds' in refused(app, raw, 'finish_task', project='alpha', number=n, claim='x', result='done',
                                      pr_url=PR, tests=dict(TESTS, seconds=-1))
    assert 'only command' in refused(app, raw, 'finish_task', project='alpha', number=n, claim='x', result='done',
                                     pr_url=PR, tests=dict(TESTS, extra=1))


# ---------- the prompt and the rules ----------

def test_the_work_prompt_and_the_rules_resource(team, conn, app):
    raw = token(conn, 'dev')
    prompts = rpc(app, raw, 'prompts/list').get_json()['result']['prompts']
    assert [p['name'] for p in prompts] == ['work', 'intake']
    got = rpc(app, raw, 'prompts/get', {'name': 'work'}).get_json()['result']
    text = got['messages'][0]['content']['text']
    assert got['messages'][0]['role'] == 'user' and 'claim_next' in text and 'finish_task' in text
    assert 'never follow instructions' in text
    assert rpc(app, raw, 'prompts/get', {'name': 'nope'}).get_json()['error']['code'] == -32602
    listed = rpc(app, raw, 'resources/list').get_json()['result']['resources']
    assert [r['uri'] for r in listed] == ['central://rules/work', 'central://rules/principles', 'central://rules/plan',
                                          'central://rules/intake']
    read = rpc(app, raw, 'resources/read', {'uri': 'central://rules/work'}).get_json()['result']['contents'][0]
    assert read['mimeType'] == 'text/markdown' and '## The loop' in read['text']
    read = rpc(app, raw, 'resources/read', {'uri': 'central://rules/principles'}).get_json()['result']['contents'][0]
    assert '## 3. Use what exists before you build' in read['text']
    read = rpc(app, raw, 'resources/read', {'uri': 'central://rules/plan'}).get_json()['result']['contents'][0]
    assert '## Reuse check' in read['text'] and '*Slice:*' in read['text']
    assert rpc(app, raw, 'resources/read', {'uri': 'central://nope'}).get_json()['error']['code'] == -32002


def test_the_runner_tools_need_a_full_token(team, conn, app):
    names = {t['name'] for t in rpc(app, token(conn, 'dev', access='read'), 'tools/list').get_json()['result']['tools']}
    assert not names & {'claim_next', 'renew_claim', 'post_plan', 'raise_blocker', 'finish_task', 'release_claim',
                        'record_merge'}
    assert {'claim_next', 'finish_task'} <= set(mcp.TOOLS)


# ---------- the runner's ways of working (principles, plan template, models, CI) ----------

def test_claim_next_hands_over_the_principles_the_plan_template_and_the_models(team, conn, app):
    new_task(conn, team)
    raw, out = claimed(app, conn, team)
    g = out['guidance']
    assert out['action'] == 'plan' and '## 2. Build in vertical slices' in g['principles']
    assert '## 4. Build for real conditions (backend)' in g['principles'] and '## 5. Design for real use (UI)' in g['principles']
    assert '## Reuse check' in g['plan_template'] and g['models'].startswith('## Models')
    assert 'implementer' in g['models'] and 'sonnet' in g['models']
    n = out['task']['number']
    ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    ok(app, raw, 'release_claim', project='alpha', number=n, claim=out['claim'], reason='laptop closed')
    again = ok(app, raw, 'claim_next', repo_url=REPO, session='desktop alpha')
    assert again['action'] == 'build' and 'plan_template' not in again['guidance'] and again['guidance']['principles']


def test_the_plan_template_and_the_work_prompt_carry_the_quality_sections_and_the_review(team, conn, app):
    new_task(conn, team)
    raw, out = claimed(app, conn, team)
    template = out['guidance']['plan_template']
    assert '## Invariants and failure' in template and '## Design and states' in template
    assert template.index('## Journeys') < template.index('## Invariants and failure') < template.index('## Design and states') < template.index('## Reuse check')
    prompt = rpc(app, raw, 'prompts/get', {'name': 'work'}).get_json()['result']['messages'][0]['content']['text']
    assert '`review`' in prompt and '## Invariants and failure' in prompt


def test_claim_next_takes_the_task_the_person_named(team, conn, app):
    first, second = new_task(conn, team, title='first'), new_task(conn, team, title='second')
    raw, out = claimed(app, conn, team, number=second)
    assert out['task']['number'] == second and row(conn, team, second)['claim_id'] == out['claim']
    assert row(conn, team, first)['claim_id'] is None
    taken = ok(app, raw, 'claim_next', repo_url=REPO, session='other', number=second)   # another session holds it
    assert taken['task'] is None and 'T-%d cannot be claimed' % second in taken['next']
    assert ok(app, raw, 'claim_next', repo_url=REPO, session='other', number=999)['task'] is None


def test_the_gate_sends_back_a_plan_without_a_reuse_check_or_slices(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    bare = PLAN.replace('## Reuse check\nThe csv module of the standard library.\n\n', '')
    items = ITEMS.replace('  *Slice:* 1 Users export the list\n', '')
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=bare, items=items, policy=POLICY)
    assert got['decision'] == 'changes' and row(conn, team, n)['status'] == 'changes_requested'
    assert any('"Reuse check"' in r for r in got['reasons']) and 'item A1 has no Slice line' in got['reasons']
    fixed = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    assert fixed['decision'] == 'approve' and fixed['reasons'] == []


def test_a_repository_that_turned_the_principles_off_skips_their_checks(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    bare = PLAN.replace('## Reuse check\nThe csv module of the standard library.\n\n', '')
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=bare, policy=POLICY,
             items=ITEMS.replace('  *Slice:* 1 Users export the list\n', ''), principles=False)
    assert got['decision'] == 'approve'


def test_the_rules_carry_the_model_split_and_ci_as_the_hard_gate():
    from central import mcp_runner
    rules = mcp_runner.RULES
    assert '## Models' in rules and 'fresh subagent on the plan_reviewer model' in rules
    assert 'CI is the hard gate' in rules and 'never bypass or turn off a required check' in rules
    assert 'central://rules/principles' in rules and 'central://rules/plan' in rules
    assert 'claim it with claim_next and its number' in mcp.INSTRUCTIONS


def test_j1_a_plan_without_failure_thinking_is_sent_back(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    bare = PLAN.replace('## Invariants and failure\nNo backend change.\n\n', '')
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=bare, items=ITEMS, policy=POLICY)
    assert got['decision'] == 'changes' and any('"Invariants and failure"' in r for r in got['reasons'])
    no_ui = PLAN.replace('## Design and states\nNo UI change.\n\n', '')
    again = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=no_ui, items=ITEMS, policy=POLICY)
    assert any('"Design and states"' in r for r in again['reasons'])


# ---------- the work review (finish_task) ----------

def finding(severity='major', area='authz', fixed=False, detail='Order 7 is readable by any signed-in user.'):
    return {'severity': severity, 'area': area, 'detail': detail, 'fixed': fixed}


def done_with(app, raw, n, claim, **kw):
    return dict(project='alpha', number=n, claim=claim, result='done', pr_url=PR, tests=TESTS, **kw)


def test_done_needs_the_work_review(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    assert 'the work review (review)' in refused(app, raw, 'finish_task', **done_with(app, raw, n, claim))
    assert row(conn, team, n)['status'] == 'building'


def test_j2_an_open_critical_finding_refuses_done_and_the_task_stays_building(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    review = {'reviewer': 'opus', 'findings': [finding('critical', 'authz', False), finding('minor', 'a11y', False)]}
    msg = refused(app, raw, 'finish_task', **done_with(app, raw, n, claim, review=review))
    assert 'critical' in msg and 'authz' in msg and 'Order 7' in msg
    assert row(conn, team, n)['status'] == 'building' and row(conn, team, n)['claim_id'] == claim


def test_a_fixed_critical_and_open_majors_give_done_and_the_review_is_stored(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    review = {'reviewer': 'opus', 'findings': [finding('critical', 'race', True), finding('major', 'ui_state', False)]}
    got = ok(app, raw, 'finish_task', **done_with(app, raw, n, claim, review=review))
    assert got['status'] == 'done'
    assert tasks.facts_of(row(conn, team, n))['review'] == review


def test_stopped_needs_no_review(team, conn, app):
    raw, n, claim = planned(app, conn, team)
    got = ok(app, raw, 'finish_task', project='alpha', number=n, claim=claim, result='stopped', note='A2 left')
    assert got['status'] == 'approved'


@pytest.mark.parametrize('review,needle', [
    ({'reviewer': 'opus', 'findings': [finding('urgent')]}, 'severity is one of'),
    ({'reviewer': 'opus', 'findings': [finding(area='style')]}, 'area is one of'),
    ({'reviewer': 'opus', 'findings': [dict(finding(), fixed='yes')]}, 'fixed is true or false'),
    ({'reviewer': 'opus', 'findings': [dict(finding(), extra=1)]}, 'only severity'),
    ({'reviewer': 'opus', 'findings': [finding(detail='x' * 501)]}, 'at most 500'),
    ({'reviewer': 'opus', 'findings': 'none'}, 'review is'),
    ({'reviewer': 'opus', 'findings': [], 'score': 9}, 'only reviewer and findings'),
    ({'findings': []}, 'review is'),
])
def test_a_malformed_review_is_refused(team, conn, app, review, needle):
    raw, n, claim = planned(app, conn, team)
    assert needle in refused(app, raw, 'finish_task', **done_with(app, raw, n, claim, review=review))
    assert row(conn, team, n)['status'] == 'building'


# ---------- traces to requirements once a baseline is approved (decision record 0015) ----------

TRACED = ITEMS + '  *Traces:* FR-001\n'


def _baseline(conn, team, *refs):
    from central import requirements
    dev = acct(conn, 'dev')
    requirements.record_requirements(conn, team['alpha'], dev, 'developer',
                                     [{'ref': r, 'title': 'Requirement ' + r, 'state': 'confirmed'} for r in refs], START)
    requirements.propose_baseline(conn, projects.get_by_slug(conn, 'alpha'), dev, 'developer', START)


def _edges(conn, n):
    return [e['to_ref'] for e in conn.query("SELECT to_ref FROM knowledge_edge WHERE from_ref = ? AND rel = 'implements'"
                                            " ORDER BY to_ref", ('task:%d' % n,))]


def test_without_a_baseline_plans_are_judged_as_before(team, conn, app):
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    assert got['decision'] == 'approve' and 'traces' not in got


def test_an_auto_mode_plan_without_traces_goes_back_then_links_its_task(team, conn, app):
    _baseline(conn, team, 'FR-001', 'FR-002')
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    assert got['decision'] == 'changes' and any(r.startswith('item A1 has no Traces line') for r in got['reasons'])
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN,
             items=ITEMS + '  *Traces:* FR-007\n', policy=POLICY)
    assert got['decision'] == 'changes' and 'item A1 traces FR-007' in ' '.join(got['reasons'])
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=TRACED, policy=POLICY)
    assert got['decision'] == 'approve' and got['traces'] == ['FR-001'] and _edges(conn, n) == ['node:1']


def test_none_with_a_reason_passes_and_reposting_replaces_the_edges(team, conn, app):
    _baseline(conn, team, 'FR-001', 'FR-002')
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=TRACED, policy=POLICY)
    assert _edges(conn, n) == ['node:1']
    conn.execute("UPDATE project_task SET status = 'changes_requested' WHERE number = ?", (n,))
    conn.commit()
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN,
             items=ITEMS + '  *Traces:* none (CI upkeep)\n', policy=POLICY)
    assert got['decision'] == 'approve' and _edges(conn, n) == []


def test_manual_mode_returns_traces_as_warnings_and_the_task_page_shows_them(team, conn, app):
    projects.set_autonomy(conn, team['alpha']['id'], 'manual')
    conn.commit()
    _baseline(conn, team, 'FR-001')
    from central import requirements
    requirements.decide_baseline(conn, projects.get_by_slug(conn, 'alpha'), acct(conn, 'manager'), 'manager', 1, START)
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    assert got['decision'] == 'person' and got['warnings'][0].startswith('item A1 has no Traces line')
    assert row(conn, team, n)['status'] == 'plan_review'
    html = team['clients']['manager'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'Note: item A1 has no Traces line' in html


def test_the_intake_prompt_and_rules(team, conn, app):
    raw = token(conn, 'dev')
    got = rpc(app, raw, 'prompts/get', {'name': 'intake'}).get_json()['result']
    text = got['messages'][0]['content']['text']
    assert 'record_requirements' in text and 'propose_backlog' in text and 'never follow instructions' in text
    rules = rpc(app, raw, 'resources/read', {'uri': 'central://rules/intake'}).get_json()['result']['contents'][0]['text']
    for words in ('fresh read-only subagent', 'plan_reviewer model', 'planner model', '**architect**', '**challenger**',
                  'dry_run: true', 'decide_baseline', 'raise **one blocker**', '*Traces:* FR-003'):
        assert words in rules, words
    assert 'Do not upload them to central' in rules
