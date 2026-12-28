"""Central service: Claude checks whether a repository is set up to work with central, then sets it up (central task
T-58, design 2; MCP only). `whoami` with `repo` gives a `setup` block, `confirm_setup` records it, and `claim_next`,
`post_plan` and `finish_task` refuse until then, with the same block. All through `POST /mcp`."""
import json
from pathlib import Path

import pytest

from central import audit, mcp, mcp_setup, projects, tasks

from .test_mcp import acct, ok, refused, rpc, token
from .test_repo_url import AT, REPO, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

ALL = list(mcp_setup.REPO_PIECES)
POLICY = json.dumps({'base': 'main', 'restricted_paths': ['.env']})
PLAN = ('## Intent\nExport the list as CSV.\n\n## Invariants and failure\nNo backend change.\n\n'
        '## Design and states\nNo UI change.\n\n## Reuse check\nThe csv module of the standard library.\n\n'
        '## Needs a person\nNone.\n')
ITEMS = ('- [ ] **A1 Export.** Add the CSV route in app/export.py.\n'
         '  *Acceptance:* tests in tests/test_export.py pass.\n  *Slice:* 1 Users export the list\n')


def set_up(conn, project, who='owner'):
    """Mark a project's repository set up at the current version, as confirm_setup does (for other tests' fixtures)."""
    audit.record(conn, mcp_setup.ACTION, '2026-01-01T00:00:00Z', account_id=acct(conn, who)['id'],
                 project_id=project['id'], detail={'version': mcp_setup.SETUP_VERSION, 'pieces': ALL})
    conn.commit()


def setup_of(app, raw, repo=REPO):
    return ok(app, raw, 'whoami', repo=repo)['setup']


def pieces(block):
    return {p['id']: p for p in block.get('pieces', [])}


# ---------- whoami with repo ----------

def test_whoami_without_repo_has_no_setup_block(team, conn, app):
    assert 'setup' not in ok(app, token(conn, 'dev'), 'whoami')


def test_the_instructions_ask_for_the_check():
    assert 'whoami with repo' in mcp.INSTRUCTIONS and 'confirm_setup' in mcp.INSTRUCTIONS
    assert 'git remote get-url origin' in mcp.INSTRUCTIONS


def test_a_manual_project_still_asks_once_before_setting_up(team, conn, app):
    conn.execute("UPDATE project SET autonomy = 'manual' WHERE slug = 'alpha'")
    conn.commit()
    block = setup_of(app, token(conn, 'dev'))
    assert 'ask once' in block['steps'] and 'without asking' not in block['steps']


def test_a_project_not_yet_confirmed_lists_every_repository_piece(team, conn, app):
    block = setup_of(app, token(conn, 'dev'), 'git@github.com:example/alpha.git')      # any form of the address
    assert block['repo'] == 'github.com/example/alpha' and block['project'] == 'alpha' and block['ready'] is False
    assert block['missing'] == ALL and 'confirmed' not in block and 'one yes' not in block['steps']
    assert 'without asking' in block['steps'] and 'ask once' not in block['steps'] and 'confirm_setup' in block['steps']
    found = pieces(block)
    assert set(found) == set(ALL) and all(p['status'] == 'check' and p['where'] == 'repo' for p in found.values())
    server = found['mcp_json']['merge']['mcpServers']['flexsin-central']
    assert server == {'type': 'http', 'url': server['url']} and server['url'].endswith('/mcp')       # OAuth: no header
    assert 'no headers' in found['mcp_json']['check'] and 'turns off the OAuth' in found['mcp_json']['note']
    assert 'CENTRAL_MCP_TOKEN' not in json.dumps(block) and 'signs in once' in found['claude_md']['append']
    assert mcp_setup.MARKER in found['claude_md']['append'] and '`alpha`' in found['claude_md']['append']
    assert 'arm_' not in json.dumps(block)                                              # never a real token
    settings = found['settings']['merge']
    assert settings['autoCompactWindow'] == 400000 and 'Bash(git push --force:*)' in settings['permissions']['deny']
    assert not any(r.startswith('Bash(git remote:') for r in settings['permissions']['deny'])   # get-url must work
    assert 'jobs:\n  tests:' in found['ci']['content'] and 'no CI' in found['ci']['note']


def test_no_project_for_the_repository(team, conn, app):
    other = 'https://github.com/example/beta.git'
    block = setup_of(app, token(conn, 'admin'), other)
    project = pieces(block)['project']
    assert block['ready'] is False and block['missing'][0] == 'project' and 'project' not in block
    assert project['status'] == 'missing' and project['tool'] == {
        'name': 'create_project', 'arguments': {'slug': 'beta', 'name': 'beta', 'repo_url': other}}
    # someone who cannot create projects is told whom to ask
    assert 'ask a site admin' in pieces(setup_of(app, token(conn, 'dev'), other))['project']['note']


def test_a_project_the_person_is_not_in_is_not_shown(team, conn, app):
    projects.create(conn, 'gamma', 'Gamma', AT, 'https://github.com/example/gamma.git')
    block = setup_of(app, token(conn, 'dev'), 'https://github.com/example/gamma.git')
    assert 'project' not in block and pieces(block)['project']['status'] == 'missing'


def test_a_bad_address_is_refused(team, conn, app):
    assert 'git remote get-url origin' in refused(app, token(conn, 'dev'), 'whoami', repo='not a url')


def test_a_read_token_can_check(team, conn, app):
    assert setup_of(app, token(conn, 'dev', access='read'))['ready'] is False


# ---------- confirm_setup ----------

def test_confirm_makes_the_repository_ready(team, conn, app):
    raw = token(conn, 'dev')
    out = ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL, pr_url='https://github.com/example/alpha/pull/3')
    assert out['ready'] is True and 'missing' not in out
    assert out['confirmed']['by'] == 'dev@example.com' and out['confirmed']['pr_url'].endswith('/pull/3')
    assert 'pieces' not in out and 'nothing to do' in out['next']
    row = audit.rows(conn, mcp_setup.ACTION)[-1]
    assert row['detail'] == {'version': mcp_setup.SETUP_VERSION, 'pieces': ALL, 'pr_url': 'https://github.com/example/alpha/pull/3',
                             'repo': 'github.com/example/alpha', 'via': 'mcp'}
    assert audit.rows(conn, 'mcp.confirm_setup')[-1]['detail']['version'] == mcp_setup.SETUP_VERSION
    assert setup_of(app, token(conn, 'viewer'))['ready'] is True                        # for everyone in the project


def test_confirm_needs_every_piece_and_a_developer(team, conn, app):
    dev = token(conn, 'dev')
    assert 'ci is still missing' in refused(app, dev, 'confirm_setup', repo_url=REPO, pieces=ALL[:-1])
    assert 'unknown pieces: nope' in refused(app, dev, 'confirm_setup', repo_url=REPO, pieces=ALL + ['nope'])
    assert 'developers and above' in refused(app, token(conn, 'viewer'), 'confirm_setup', repo_url=REPO, pieces=ALL)
    assert 'read only' in refused(app, token(conn, 'dev', access='read'), 'confirm_setup', repo_url=REPO, pieces=ALL)
    assert 'no central project' in refused(app, dev, 'confirm_setup', repo_url='https://github.com/example/beta.git',
                                           pieces=ALL)
    assert audit.rows(conn, mcp_setup.ACTION) == []


def test_version_2_signs_in_with_oauth_so_a_version_1_confirmation_asks_again(team, conn, app):
    assert mcp_setup.MARKER == '<!-- flexsin-central setup v3 -->'      # the CLAUDE.md section is version 3's (workflow bullet)
    audit.record(conn, mcp_setup.ACTION, '2026-01-01T00:00:00Z', account_id=acct(conn, 'owner')['id'],
                 project_id=team['alpha']['id'], detail={'version': 1, 'pieces': ALL})
    conn.commit()
    block = setup_of(app, token(conn, 'dev'))
    assert block['ready'] is False and 'replace an older' in pieces(block)['claude_md']['note']


def test_settings_lists_the_blanket_denies_that_block_the_work_flow(team, conn, app):
    settings = pieces(setup_of(app, token(conn, 'dev')))['settings']
    remove = settings['remove']['permissions']['deny']
    assert 'Bash(git push:*)' in remove and 'PowerShell(git push:*)' in remove and 'Bash(gh pr create:*)' in remove
    assert 'Bash(git remote:*)' in remove and 'Bash(git remote add:*)' in settings['merge']['permissions']['deny']
    assert not set(remove) & set(settings['merge']['permissions']['deny'])      # never both added and removed
    assert all(r.startswith(('Bash(git push --force', 'Bash(git push -f', 'Bash(git push origin main'))
               for r in settings['merge']['permissions']['deny'] if r.startswith('Bash(git push'))
    assert 'none of the rules under remove' in settings['check'] and 'pull request' in settings['note']


@pytest.mark.parametrize('older', [2, 3])
def test_version_4_asks_an_older_repository_again_for_the_blocking_rules(team, conn, app, older):
    assert mcp_setup.SETUP_VERSION == 4
    audit.record(conn, mcp_setup.ACTION, '2026-01-01T00:00:00Z', account_id=acct(conn, 'owner')['id'],
                 project_id=team['alpha']['id'], detail={'version': older, 'pieces': ALL})
    conn.commit()
    block = setup_of(app, token(conn, 'dev'))
    assert block['ready'] is False and 'settings' in block['missing']
    remove = pieces(block)['settings']['remove']['permissions']['deny']
    assert 'Bash(git push:*)' in remove and 'Bash(git remote:*)' in remove
    confirmed = ok(app, token(conn, 'dev'), 'confirm_setup', repo_url=REPO, pieces=ALL)
    assert confirmed['ready'] is True


def test_an_older_version_does_not_count(team, conn, app, monkeypatch):
    set_up(conn, team['alpha'])
    assert setup_of(app, token(conn, 'dev'))['ready'] is True
    monkeypatch.setattr(mcp_setup, 'SETUP_VERSION', mcp_setup.SETUP_VERSION + 1)
    assert setup_of(app, token(conn, 'dev'))['ready'] is False


# ---------- the guard on the work tools ----------

def new_task(conn, team):
    a = acct(conn, 'dev')
    return tasks.create(conn, team['alpha'], a, a, 'CSV export', 'Users need it.', START)['number']


def test_claim_next_waits_for_setup_and_shows_the_steps(team, conn, app):
    new_task(conn, team)
    raw = token(conn, 'dev')
    message = refused(app, raw, 'claim_next', repo_url=REPO, session='laptop')
    assert 'not set up to work with central' in message
    block = json.loads(message.split('call this again: ', 1)[1])
    assert block['missing'] == ALL and block['project'] == 'alpha'
    assert refused(app, raw, 'claim_next', project='alpha', session='laptop') == message      # by slug too
    ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL)
    assert ok(app, raw, 'claim_next', repo_url=REPO, session='laptop')['task'] is not None


def test_post_plan_and_finish_done_wait_but_a_stopped_report_goes_through(team, conn, app):
    n = new_task(conn, team)
    raw = token(conn, 'dev')
    set_up(conn, team['alpha'])
    claim = ok(app, raw, 'claim_next', repo_url=REPO, session='laptop')['claim']
    ok(app, raw, 'post_plan', project='alpha', number=n, claim=claim, plan=PLAN, items=ITEMS,
       policy=POLICY)                                                                  # the gate approves
    assert tasks.get(conn, team['alpha']['id'], n)['status'] == 'building'
    conn.execute("DELETE FROM audit WHERE action = ?", (mcp_setup.ACTION,))             # setup not confirmed after all
    conn.commit()
    assert 'not set up' in refused(app, raw, 'post_plan', project='alpha', number=n, claim=claim, plan=PLAN, items=ITEMS)
    assert 'not set up' in refused(app, raw, 'finish_task', project='alpha', number=n, claim=claim, result='done',
                                   pr_url='https://github.com/example/alpha/pull/7',
                                   tests={'command': 'pytest', 'passed': True, 'summary': '1 passed'})
    ok(app, raw, 'finish_task', project='alpha', number=n, claim=claim, result='stopped', note='handing back')
    assert tasks.get(conn, team['alpha']['id'], n)['status'] == 'approved'


def test_a_project_without_a_repository_is_never_checked(team, conn, app):
    conn.execute("UPDATE project SET repo_url = NULL, repo_key = NULL WHERE id = ?", (team['alpha']['id'],))
    conn.commit()
    new_task(conn, team)
    assert ok(app, token(conn, 'dev'), 'claim_next', project='alpha', session='laptop')['task'] is not None


def test_confirm_setup_is_listed_in_core_and_work(team, conn, app):
    names = {t['name'] for t in rpc(app, token(conn, 'dev'), 'tools/list', headers=None).get_json()['result']['tools']}
    assert 'confirm_setup' in names
    assert 'confirm_setup' in mcp.TOOLSETS['core'] and 'confirm_setup' in mcp.TOOLSETS['work']


# ---------- the recommended model-routing subagents ----------

def test_the_block_recommends_the_model_routing_agents_and_they_never_block(team, conn, app):
    block = setup_of(app, token(conn, 'dev'))
    assert 'agents' not in block['missing'] and mcp_setup.SETUP_VERSION == 4
    agents = block['recommended'][0]
    assert agents['id'] == 'agents' and agents['optional'] is True and agents['where'] == 'repo'
    files = {f['path']: f['content'] for f in agents['files']}
    assert set(files) == {'.claude/agents/developer.md', '.claude/agents/docs-researcher.md', '.claude/agents/Explore.md'}
    assert 'model: sonnet' in files['.claude/agents/developer.md']
    assert 'model: haiku' in files['.claude/agents/docs-researcher.md']
    explore = files['.claude/agents/Explore.md']
    assert 'name: Explore' in explore and 'model: haiku' in explore and 'tools: Read, Grep, Glob\n' in explore
    assert 'Edit' not in explore and 'Bash' not in explore                              # read-only
    assert 'CLAUDE_CODE_SUBAGENT_MODEL_FORCE' in agents['note']


def test_work_is_not_refused_over_the_recommended_agents(team, conn, app):
    set_up(conn, team['alpha'])
    block = setup_of(app, token(conn, 'dev'))
    assert block['ready'] is True and 'missing' not in block and [p['id'] for p in block['recommended']] == ['agents', 'plugin']
    assert 'recommended pieces' in block['next']
    ok(app, token(conn, 'dev'), 'claim_next', repo_url=REPO, session='x')                # no refusal


def test_confirming_the_agents_stops_the_offer_and_a_later_confirm_keeps_it(team, conn, app):
    raw = token(conn, 'dev')
    got = ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL, recommended=['agents', 'plugin'])
    assert got['ready'] is True and 'recommended' not in got and got['confirmed']['recommended'] == ['agents', 'plugin']
    again = ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL)                    # later, without it
    assert 'recommended' not in again


def test_confirming_without_the_agents_keeps_offering_them(team, conn, app):
    got = ok(app, token(conn, 'dev'), 'confirm_setup', repo_url=REPO, pieces=ALL)
    assert [p['id'] for p in got['recommended']] == ['agents', 'plugin']


def test_an_unknown_recommended_piece_is_refused(team, conn, app):
    assert 'unknown recommended' in refused(app, token(conn, 'dev'), 'confirm_setup', repo_url=REPO, pieces=ALL,
                                            recommended=['telepathy'])
    assert 'unknown recommended' in refused(app, token(conn, 'dev'), 'confirm_setup', repo_url=REPO, pieces=ALL,
                                            declined=['telepathy'])
    assert 'not both' in refused(app, token(conn, 'dev'), 'confirm_setup', repo_url=REPO, pieces=ALL,
                                 recommended=['agents'], declined=['agents'])


def test_a_declined_piece_is_not_offered_again(team, conn, app):
    raw = token(conn, 'dev')
    got = ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL, declined=['agents', 'plugin'])
    assert 'recommended' not in got and got['confirmed']['declined'] == ['agents', 'plugin']
    assert 'recommended' not in setup_of(app, raw)                                     # the next session's whoami
    ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL)                           # a later confirm keeps the no
    assert 'recommended' not in setup_of(app, raw)
    later = ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL, recommended=['agents', 'plugin'])   # added after all
    assert later['confirmed']['recommended'] == ['agents', 'plugin'] and 'declined' not in later['confirmed']


def test_the_answers_survive_many_later_confirmations(team, conn, app):
    raw = token(conn, 'dev')
    ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL, recommended=['agents', 'plugin'])
    for _ in range(7):                                                                  # more than the 5 rows read
        ok(app, raw, 'confirm_setup', repo_url=REPO, pieces=ALL)
    assert 'recommended' not in setup_of(app, raw)


def test_the_plugin_piece_merges_the_marketplace_with_auto_update_and_never_blocks(team, conn, app):
    set_up(conn, team['alpha'])
    block = setup_of(app, token(conn, 'dev'))
    plugin = {p['id']: p for p in block['recommended']}['plugin']
    assert plugin['optional'] is True and plugin['file'] == '.claude/settings.json'
    market = plugin['merge']['extraKnownMarketplaces']['flexsin-claude-plugins']
    assert market == {'source': {'source': 'github', 'repo': 'aloks-flexsin/flexsin-claude-plugins'}, 'autoUpdate': True}
    assert plugin['merge']['enabledPlugins'] == {'auto-runner@flexsin-claude-plugins': True}
    assert 'plugin' not in block.get('missing', []) and mcp_setup.SETUP_VERSION == 4
    ok(app, token(conn, 'dev'), 'claim_next', repo_url=REPO, session='x')                # no refusal


def test_a_ready_auto_project_applies_the_recommended_pieces_without_asking(team, conn, app):
    set_up(conn, team['alpha'])
    nxt = setup_of(app, token(conn, 'dev'))['next']
    assert 'without asking' in nxt and 'offer them once' not in nxt


def test_a_ready_manual_project_offers_the_recommended_pieces_once(team, conn, app):
    set_up(conn, team['alpha'])
    conn.execute("UPDATE project SET autonomy = 'manual' WHERE slug = 'alpha'")
    conn.commit()
    assert 'offer them once' in setup_of(app, token(conn, 'dev'))['next']


def test_this_repositorys_claude_md_carries_the_setup_block_as_the_code_writes_it():
    text = (Path(__file__).resolve().parents[2] / 'CLAUDE.md').read_text(encoding='utf-8')
    assert mcp_setup.CLAUDE_MD.format(slug='flexsin-claude-plugins').strip() in text
    assert 'Workflow plan' in mcp_setup.CLAUDE_MD


def test_the_work_rules_have_the_workflow_block_and_the_template_the_section():
    root = Path(__file__).resolve().parents[2] / 'auto-runner'
    rules = (root / 'central' / 'work-rules.md').read_text(encoding='utf-8')
    assert '## Workflows' in rules and 'Never approve or merge' in rules and 'isolation: \'worktree\'' in rules
    assert 'Never start or suggest one yourself' in rules
    for name in ('central/plan-template.md', 'docs/planner-prompt.md'):
        assert '## Workflow plan' in (root / name).read_text(encoding='utf-8'), name
