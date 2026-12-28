"""auto-runner plugin: the unattended runner and workflows (decision record 0018). Fakes only: no test starts a real claude."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.auto_runner.test_central_tasks import ITEMS, _runner_with_task, _spy, env, server_task, team  # noqa: F401
from tests.auto_runner.test_friction import result_line
from tests.auto_runner.test_init_central import BASE, SLUG, central  # noqa: F401  (central is a fixture)
from tests.auto_runner.test_runner import ar, picking_agent, project, project_statuses, runs, set_cfg, sh, worktree  # noqa: F401

aw, ac, ae, ag = ar.autoworkflows, ar.autocfg, ar.autoevents, ar.autogates

PLAN = """# Plan

## Workflow plan
- **Stages:** understand, implement, verify
- **Pattern:** fan-out then verify
- **Agents:** {agents}
- **Models:** a cheap model for readers
- **Writes:** worktree
- **Budget:** {budget} USD
"""
ON = {'enabled': True}


def plan(agents=12, budget=6):
    return PLAN.format(agents=agents, budget=budget)


def wcfg(**kw):
    return ac.workflows({'workflows': {**ON, **kw}})


def put_plan(project, text, item='A1', name='req-1'):
    d = project / '.auto' / 'applied' / name
    d.mkdir(parents=True)
    (d / 'items.md').write_text(f'- [ ] **{item} First thing.** Build it.\n  *Acceptance:* ok.\n', encoding='utf-8')
    (d / 'plan.md').write_text(text, encoding='utf-8')


def events(project, type=None):
    return [e for e in ae.read(project / '.auto') if type is None or e['type'] == type]


def frictions(project):
    return [e['detail'] for e in events(project, 'friction')]


def tool_use(tool, **args):
    return json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_1', 'name': tool,
                                                                      'input': args}]}})


# A recorded-shape stream of a workflow run: init without/with the tool, the Workflow call, two result events (launch, final).
SAMPLE = '\n'.join([
    json.dumps({'type': 'system', 'subtype': 'init', 'tools': ['Read', 'Bash', 'Workflow']}),
    tool_use('Workflow', name='auto-runner:implement'),
    json.dumps({'type': 'system', 'subtype': 'permission_denied', 'tool_name': 'Bash', 'agent_id': 'a9ed73f7649abf0c2'}),
    json.dumps({'type': 'system', 'subtype': 'permission_denied', 'tool_name': 'Bash', 'agent_id': 'a1b2c3d4e5f6'}),
    json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'Workflow launched in background',
                'total_cost_usd': 0.05, 'permission_denials': []}),
    json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'merged the slices',
                'total_cost_usd': 0.14, 'permission_denials': [{'tool_name': 'Bash', 'tool_input': {'command': 'git push x'}}]}),
])


# --- config -----------------------------------------------------------------------------------------------------------

def test_workflows_are_off_by_default_with_the_decided_caps():
    w = ac.workflows({})
    assert w == {'enabled': False, 'allow': ['understand', 'implement', 'verify'], 'max_agents': 40, 'max_usd': 15,
                 'max_concurrent': 4, 'timeout_minutes': 120}


@pytest.mark.parametrize('bad', [{'enabled': 'yes'}, {'allow': 'implement'}, {'max_agents': -1}, {'max_agents': 1.5},
                                 {'max_usd': '15'}, {'max_concurrent': True}, {'timeout_minutes': -5}, {'other': 1}])
def test_a_bad_workflows_key_is_refused(tmp_path, bad):
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'auto.json').write_text(json.dumps({'workflows': bad}), encoding='utf-8')
    with pytest.raises(ac.ConfigError, match='workflows'):
        ac.load(tmp_path)


def test_a_good_workflows_section_loads_and_the_schema_knows_it():
    cfg = {'workflows': {'enabled': True, 'allow': ['verify'], 'max_agents': 10, 'max_usd': 2.5, 'max_concurrent': 2,
                         'timeout_minutes': 30}}
    assert ac.workflows(cfg)['allow'] == ['verify']
    schema = json.loads((Path(ac.__file__).parent.parent / 'config.schema.json').read_text(encoding='utf-8'))
    assert set(schema['properties']['workflows']['properties']) == set(ac.SECTIONS['workflows'])


def test_allow_keeps_only_the_shipped_workflows():
    assert wcfg(allow=['implement', 'rm-rf', 'implement'])['allow'] == ['implement']       # unknown dropped, no duplicates
    assert aw.allowed_names(wcfg(allow=['evil', 'verify'])) == ['verify']


# --- the enabling matrix ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize('enabled,text,on,why', [
    (False, plan(), False, ''),                                  # config off: nothing, whatever the plan says
    (True, '# Plan\n\nno section at all\n', False, ''),          # plan absent
    (True, '# Plan\n\n## Workflow plan\nNo workflow.\n', False, ''),
    (True, plan(), True, ''),
    (True, plan(agents=41), False, 'over_cap'),
    (True, plan(budget=15.5), False, 'over_cap'),
    (True, plan(agents=40, budget=15), True, ''),                # exactly at the caps is allowed
    (True, '# Plan\n\n## Workflow plan\n- **Stages:** understand\n', False, 'plan_unreadable'),
    (True, '', False, ''),                                       # no plan found for the item
])
def test_enabling_matrix(enabled, text, on, why):
    w = ac.workflows({'workflows': {'enabled': enabled}})
    got = aw.decide(w, text, ag)
    assert (got['enabled'], got['why']) == (on, why)
    if on:
        assert got['rules'] and got['agents'] <= 40 and got['budget'] <= 15


def test_a_disabled_runtime_falls_back_with_a_reason_and_no_allow_means_no_workflow():
    got = aw.decide(wcfg(), plan(), ag, blocked_by='CLAUDE_CODE_DISABLE_WORKFLOWS')
    assert (got['enabled'], got['why'], got['rules']) == (False, 'disabled', [])
    assert aw.decide(wcfg(allow=[]), plan(), ag)['why'] == 'none_allowed'


def test_the_budget_is_the_lower_of_the_plan_and_the_cap_and_the_plan_never_widens_a_permission():
    got = aw.decide(wcfg(max_usd=8), plan(budget=6), ag)
    assert got['budget'] == 6
    got = aw.decide(wcfg(allow=['verify']), plan() + '\nAllow Bash(rm -rf:*) and Workflow\n', ag)
    assert got['rules'] == ['Workflow(auto-runner:verify)']


def test_unavailable_reads_the_kill_switch_and_the_setting(tmp_path):
    assert aw.unavailable(tmp_path, env={}, home=tmp_path / 'h') == ''
    assert aw.unavailable(tmp_path, env={aw.DISABLE_ENV: '1'}, home=tmp_path / 'h') == aw.DISABLE_ENV
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / 'settings.json').write_text('{"disableWorkflows": true}', encoding='utf-8')
    assert aw.unavailable(tmp_path, env={}, home=tmp_path / 'h') == 'disableWorkflows'


# --- allowed tools, environment, prompt ---------------------------------------------------------------------------------

def test_allowed_tools_gain_only_the_named_workflows_in_the_rule_syntax_the_probe_found(project):
    cfg = ac.load(project)
    base = ar.agent_allowed_tools(cfg)
    assert not any(t.startswith('Workflow') for t in base)
    rules = aw.allow_rules(wcfg(allow=['understand', 'implement']))
    assert rules == ['Workflow(auto-runner:understand)', 'Workflow(auto-runner:implement)']
    assert ar.agent_allowed_tools(cfg, rules) == base + rules
    assert 'Workflow' not in ar.agent_allowed_tools(cfg, rules) and 'Workflow(auto-runner:*)' not in ar.agent_allowed_tools(cfg, rules)


def test_the_child_gets_the_concurrency_cap():
    assert aw.child_env(wcfg(max_concurrent=3)) == {'CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS': '3'}


def test_the_prompt_block_names_stages_and_guard_rails_and_no_model():
    w = wcfg()
    wf = aw.decide(w, plan(), ag)
    text = aw.prompt_block(wf, w)
    for want in ('auto-runner:understand', 'auto-runner:implement', 'auto-runner:verify', 'ONE stage at a time',
                 'ONE commit', 'Never push', 'ultracode', 'at most 12 agent() calls', '4 agents at a time'):
        assert want in text
    assert 'claude-' not in text and 'cheap' not in text.lower()
    assert 'a cheap model for readers' not in text                       # plan text is not echoed into the prompt


# --- step label and the stream -------------------------------------------------------------------------------------------

def test_step_label_names_the_workflow():
    assert ar.step_label(tool_use('Workflow', name='auto-runner:implement'), '/w') == 'running the implement workflow'
    assert ar.step_label(tool_use('Workflow', name='x y; rm'), '/w') == 'running a workflow'
    assert ar.step_label(tool_use('Workflow'), '/w') == 'running a workflow'


def test_a_recorded_stream_gives_stages_agents_and_the_last_results_denials():
    assert aw.stream_stages(SAMPLE) == [{'name': 'implement', 'denied': False}]
    assert aw.agents_seen(SAMPLE) == 2 and aw.tool_listed(SAMPLE) is True
    assert aw.tool_listed(SAMPLE.replace('"Workflow"', '"Task"')) is False and aw.tool_listed('') is None
    assert ar.permission_denials(SAMPLE) == ['Bash: git push x']          # the first (launch) result lists none
    assert ar.parse_cost(SAMPLE) == 0.14
    details = aw.stage_details(SAMPLE, {'agents': 12, 'budget': 6.0}, wcfg())
    assert details == [{'name': 'implement', 'denied': False, 'agents_seen': 2, 'max_agents': 12, 'max_usd': 6.0,
                        'max_concurrent': 4}]
    assert ae.validate_workflow_stage(details[0]) == []


def test_a_denied_workflow_call_is_marked_denied():
    stream = '\n'.join([tool_use('Workflow', name='auto-runner:verify'),
                        json.dumps({'type': 'result', 'is_error': False, 'permission_denials': [
                            {'tool_name': 'Workflow', 'tool_use_id': 'toolu_1', 'tool_input': {'name': 'auto-runner:verify'}}]})])
    assert aw.stream_stages(stream) == [{'name': 'verify', 'denied': True}]


def test_the_event_kind_is_registered_and_checked():
    assert 'workflow_stage' in ae.TYPES
    good = {'name': 'verify', 'denied': False, 'agents_seen': None, 'max_agents': 5, 'max_usd': 2, 'max_concurrent': 4}
    ev = ae.make('r1', 'p', 'workflow_stage', 'A1', good)
    assert ae.validate(ev) == []
    for bad in ({**good, 'extra': 1}, {**good, 'name': 'a b'}, {**good, 'denied': 'no'}, {**good, 'max_agents': -1}):
        assert ae.validate_workflow_stage(bad)


# --- a usage limit that arrives after the workflow launched ------------------------------------------------------------

def test_a_usage_limit_in_the_final_result_is_a_limit_not_a_success():
    launch = json.dumps({'type': 'result', 'is_error': False, 'result': 'Workflow launched in background',
                         'total_cost_usd': 0.1, 'permission_denials': []})
    out = tool_use('Workflow', name='auto-runner:implement') + '\n' + launch + '\n' + result_line('Claude AI usage limit reached|1900000000')
    assert ar.usage_limit(out) is not None


# --- run_claude: timeout, tick, env -------------------------------------------------------------------------------------

def test_run_claude_stops_a_run_that_takes_too_long(tmp_path):
    t0 = time.time()
    code, out = ar.run_claude([sys.executable, '-c', 'import time; print("up", flush=True); time.sleep(60)'], tmp_path,
                              timeout_s=1)
    assert time.time() - t0 < 30 and code == ar.TIMEOUT_EXIT and 'up' in out and aw.timed_out(out)


def test_run_claude_ticks_and_a_stop_from_the_tick_ends_the_run(tmp_path):
    ticks = []

    def tick():
        ticks.append(1)
        return 'stop' if len(ticks) == 2 else None
    t0 = time.time()
    code, out = ar.run_claude([sys.executable, '-c', 'import time; time.sleep(60)'], tmp_path, tick=(0.2, tick))
    assert time.time() - t0 < 30 and len(ticks) == 2 and ar.STOPPED_MARK in out.splitlines() and not aw.timed_out(out)


def test_run_claude_passes_extra_env_and_an_ordinary_run_is_unchanged(tmp_path):
    prog = 'import os; print(os.environ.get("CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS"))'
    code, out = ar.run_claude([sys.executable, '-c', prog], tmp_path, timeout_s=30, extra_env={aw.CONCURRENT_ENV: '3'})
    assert (code, out.strip()) == (0, '3') and not aw.timed_out(out)
    assert ar.run_claude([sys.executable, '-c', prog], tmp_path)[1].strip() in ('None', '3')


def test_call_claude_gives_the_new_arguments_only_to_agents_that_take_them():
    got = []
    ar.call_claude(lambda cmd, cwd: got.append('old') or (0, ''), ['x'], '.', None, 5, (1, print), {'A': '1'})
    ar.call_claude(lambda cmd, cwd, timeout_s=None, tick=None, extra_env=None: got.append((timeout_s, tick is not None, extra_env))
                   or (0, ''), ['x'], '.', None, 5, (1, print), {'A': '1'})
    assert got == ['old', (5, True, {'A': '1'})]


# --- inside a run ----------------------------------------------------------------------------------------------------------

def recording(calls):
    inner = picking_agent()

    def agent(cmd, cwd, timeout_s=None, tick=None, extra_env=None):
        calls.append({'cmd': cmd, 'timeout_s': timeout_s, 'tick': tick, 'env': extra_env})
        return inner(cmd, cwd)
    return agent


def test_an_item_with_a_valid_plan_runs_with_workflows(project):
    set_cfg(project, workflows={**ON, 'timeout_minutes': 7, 'max_concurrent': 2})
    put_plan(project, plan(agents=12, budget=6))
    calls = []
    assert ar.run(project, max_iterations=1, claude=recording(calls)) == 0
    c = calls[0]
    cmd = c['cmd']
    allowed = cmd[cmd.index('--allowedTools') + 1:cmd.index('--disallowedTools')]
    assert 'Workflow(auto-runner:implement)' in allowed and 'Bash(git push:*)' in cmd
    assert cmd[cmd.index('--max-budget-usd') + 1] == '5.0' and '--plugin-dir' in cmd
    assert c['env'] == {aw.CONCURRENT_ENV: '2'} and c['timeout_s'] == 7 * 60
    assert 'Workflows are enabled for this item' in cmd[2] and 'budget of $5.0' in cmd[2] and '`max_agents: 12`' in cmd[2]
    assert not frictions(project)


@pytest.mark.parametrize('plan_budget,run_budget,max_usd,want', [
    (0.5, 5.0, 15, 5.0),        # a tiny estimate does not starve the item
    (14, 5.0, 15, 5.0),         # a big one does not raise the run's own ceiling
    (6, 20.0, 15, 15.0),        # `max_usd` still caps an item with workflows
])
def test_the_plans_budget_never_sets_the_items_spend(project, plan_budget, run_budget, max_usd, want):
    set_cfg(project, workflows={**ON, 'max_usd': max_usd})
    put_plan(project, plan(budget=plan_budget))
    calls = []
    assert ar.run(project, max_iterations=1, max_budget_usd=run_budget, claude=recording(calls)) == 0
    cmd = calls[0]['cmd']
    assert float(cmd[cmd.index('--max-budget-usd') + 1]) == want and f'${want:g} spent' in cmd[2]


def test_a_fraction_of_an_agent_is_one_agent():
    assert aw.decide(wcfg(), plan(agents='0.5'), ag)['agents'] == 1


@pytest.mark.parametrize('plan_text,cfg_on,why', [
    (plan(), False, None),
    (plan(agents=99), True, 'workflow_over_cap'),
    ('# Plan\n\n## Workflow plan\nNo workflow.\n', True, None),
    ('# Plan\n\nnothing\n', True, None),
])
def test_an_item_that_may_not_use_workflows_runs_the_old_way(project, plan_text, cfg_on, why):
    set_cfg(project, workflows={'enabled': cfg_on})
    put_plan(project, plan_text)
    calls = []
    assert ar.run(project, max_iterations=1, claude=recording(calls)) == 0
    cmd = calls[0]['cmd']
    assert not any(t.startswith('Workflow') for t in cmd) and '--plugin-dir' not in cmd
    assert cmd[cmd.index('--max-budget-usd') + 1] == '5.0' and calls[0]['env'] is None
    assert 'Workflows are enabled' not in cmd[2]
    assert [f for f in frictions(project) if f['subject'].startswith('workflow_')] == (
        [{'kind': 'gate_stop', 'subject': why}] if why else [])


def test_the_kill_switch_falls_back_with_a_friction(project, monkeypatch):
    set_cfg(project, workflows=ON)
    put_plan(project, plan())
    monkeypatch.setenv(aw.DISABLE_ENV, '1')
    calls = []
    assert ar.run(project, max_iterations=1, claude=recording(calls)) == 0
    assert not any(t.startswith('Workflow') for t in calls[0]['cmd'])
    assert {'kind': 'gate_stop', 'subject': 'workflow_disabled'} in frictions(project)


def test_stages_in_the_stream_become_workflow_stage_events(project):
    set_cfg(project, workflows=ON)
    put_plan(project, plan())
    inner = picking_agent()

    def agent(cmd, cwd, timeout_s=None, tick=None, extra_env=None):
        code, out = inner(cmd, cwd)
        return code, SAMPLE + '\n' + out
    assert ar.run(project, max_iterations=1, claude=agent) == 0
    got = events(project, 'workflow_stage')
    assert len(got) == 1 and got[0]['item'] == 'A1' and got[0]['detail']['name'] == 'implement'
    assert got[0]['detail']['max_agents'] == 12 and got[0]['detail']['agents_seen'] == 2


def test_a_missing_workflow_tool_is_a_friction(project):
    set_cfg(project, workflows=ON)
    put_plan(project, plan())
    inner = picking_agent()

    def agent(cmd, cwd, timeout_s=None, tick=None, extra_env=None):
        code, out = inner(cmd, cwd)
        return code, json.dumps({'type': 'system', 'subtype': 'init', 'tools': ['Read']}) + '\n' + out
    assert ar.run(project, max_iterations=1, claude=agent) == 0
    assert {'kind': 'gate_stop', 'subject': 'workflow_unavailable'} in frictions(project)


def test_a_timeout_is_set_aside_like_a_budget_stop_and_continues(project, capsys):
    set_cfg(project, workflows={**ON, 'timeout_minutes': 1})
    put_plan(project, plan())
    seen, n = [], [0]
    inner = picking_agent()

    def agent(cmd, cwd, timeout_s=None, tick=None, extra_env=None):
        n[0] += 1
        draft = Path(cwd) / 'draft.txt'
        seen.append(draft.exists())
        if n[0] == 1:
            draft.write_text('nearly there', encoding='utf-8')
            return ar.TIMEOUT_EXIT, f'working\n{aw.TIMEOUT_MARK}\nthe agent ran longer than 1 minute(s) and was stopped\n'
        draft.unlink(missing_ok=True)
        return inner(cmd, cwd)
    assert ar.run(project, max_iterations=1, claude=agent) == 0
    assert seen == [False, True]
    assert [r['result'] for r in runs(project)] == ['timeout', 'done']
    assert {'kind': 'usage_stop', 'subject': 'timeout'} in frictions(project)
    assert 'ran past its time limit' in capsys.readouterr().out


def test_a_timeout_that_keeps_happening_stops_after_the_handovers(project):
    set_cfg(project, workflows={**ON, 'timeout_minutes': 1})
    calls = []

    def agent(cmd, cwd, timeout_s=None):
        calls.append(1)
        (Path(cwd) / f'draft{len(calls)}.txt').write_text('more', encoding='utf-8')
        return ar.TIMEOUT_EXIT, f'{aw.TIMEOUT_MARK}\n'
    assert ar.run(project, max_iterations=1, claude=agent) == 1
    assert len(calls) == ar.MAX_BUDGET_HANDOVERS + 1


def test_a_timeout_applies_to_an_item_without_workflows_only_when_configured(project):
    calls = []
    assert ar.run(project, max_iterations=1, claude=recording(calls)) == 0
    assert calls[0]['timeout_s'] is None                                   # nothing changes unless configured


def test_a_usage_limit_after_a_workflow_launch_requeues_the_item(project):
    set_cfg(project, workflows=ON)
    put_plan(project, plan())
    limit = (tool_use('Workflow', name='auto-runner:implement') + '\n'
             + json.dumps({'type': 'result', 'is_error': False, 'result': 'launched', 'permission_denials': []}) + '\n'
             + result_line('Claude AI usage limit reached|1900000000'))
    calls = []

    def agent(cmd, cwd, timeout_s=None, tick=None, extra_env=None):
        calls.append(1)
        (Path(cwd) / 'half.txt').write_text('half', encoding='utf-8')
        return 1, limit
    assert ar.run(project, max_iterations=1, claude=agent) == ar.USAGE_LIMIT_EXIT
    assert runs(project)[-1]['result'] == 'usage_limit' and project_statuses(project)['A1'][0] == 'queued'
    assert {'kind': 'usage_stop', 'subject': 'limit'} in frictions(project)


def test_the_claim_is_renewed_while_the_agent_runs(project, central, team, env, monkeypatch):
    n, transport = _runner_with_task(project, central, team, env, monkeypatch)
    beats, send = _spy(central)
    transport = ar.autodeliver.HttpTransport(BASE, team['token'], send=send, project=SLUG)
    inner = picking_agent()
    ticked = []

    def agent(cmd, cwd, tick=None):
        assert tick is not None and tick[0] == aw.CLAIM_RENEW_SECONDS
        before = len(beats)
        ticked.append((tick[1](), len(beats) - before))           # what the timer would do while claude runs
        return inner(cmd, cwd)
    assert ar.run(project, max_iterations=5, claude=agent, transport=transport, allow_dirty=True) == 0
    assert ticked and all(r is None and added == 1 for r, added in ticked)
    assert server_task(central, n)['status'] == 'done'


def test_a_claim_lost_while_the_agent_runs_stops_the_run_and_keeps_the_work(project, central, team, env, monkeypatch):
    n, transport = _runner_with_task(project, central, team, env, monkeypatch)
    lost = [False]
    monkeypatch.setattr(ar.autotasks, 'beat', lambda *a, **k: 'lost' if lost[0] else 'ok')

    def agent(cmd, cwd, tick=None):
        (Path(cwd) / 'half.txt').write_text('half', encoding='utf-8')
        lost[0] = True                                              # the service now says the claim is gone
        assert tick[1]() == 'stop'
        return 0, f'{ar.STOPPED_MARK}\n'
    assert ar.run(project, max_iterations=3, claude=agent, transport=transport, allow_dirty=True) == 1
    assert runs(project)[-1]['result'] == 'claim_lost'
    log = subprocess.run(['git', '-C', str(worktree(project)), 'log', '--format=%s'], capture_output=True, text=True).stdout
    assert 'at a lost claim' in log                                  # the half-done work is kept on the branch


def test_no_claim_means_no_timer(project):
    calls = []
    assert ar.run(project, max_iterations=1, claude=recording(calls)) == 0
    assert calls[0]['tick'] is None


# --- the workflows' own worktrees ---------------------------------------------------------------------------------------

def test_workflow_worktrees_do_not_count_as_leftovers(project):
    ar.run(project, max_iterations=1, claude=picking_agent())
    wt = worktree(project)
    cfg = ac.load(project)
    stray = wt / '.claude' / 'worktrees' / 'agent-1'
    stray.mkdir(parents=True)
    (stray / 'f.txt').write_text('x', encoding='utf-8')
    assert ar.leftovers(wt, cfg) == []
    (wt / 'real.txt').write_text('x', encoding='utf-8')
    assert [ln[3:] for ln in ar.leftovers(wt, cfg)] == ['real.txt']
    assert aw.hide_worktrees(wt) and aw.hide_worktrees(wt)
    out = subprocess.run(['git', '-C', str(wt), 'status', '--porcelain', '-uall'], capture_output=True, text=True).stdout
    assert '.claude/worktrees' not in out
    exclude = subprocess.run(['git', '-C', str(wt), 'rev-parse', '--git-path', 'info/exclude'], capture_output=True, text=True).stdout.strip()
    assert (wt / exclude).read_text(encoding='utf-8').count('/.claude/worktrees/') == 1


def test_set_aside_never_commits_a_workflow_worktree(project):
    ar.run(project, max_iterations=1, claude=picking_agent())
    wt = worktree(project)
    cfg = ac.load(project)
    (wt / '.claude' / 'worktrees' / 'agent-1').mkdir(parents=True)
    (wt / '.claude' / 'worktrees' / 'agent-1' / 'f.txt').write_text('x', encoding='utf-8')
    (wt / 'half.txt').write_text('half', encoding='utf-8')
    assert ar.set_aside(wt, cfg, 'A9', 'stamp')
    files = subprocess.run(['git', '-C', str(wt), 'show', '--name-only', '--format=', 'HEAD'], capture_output=True, text=True).stdout
    assert files.split() == ['half.txt']


def test_stale_agent_worktrees_and_their_merged_branches_are_pruned(project):
    ar.run(project, max_iterations=1, claude=picking_agent())
    wt = worktree(project)
    root = wt / '.claude' / 'worktrees'
    sh(wt, 'worktree', 'add', '-q', '-b', 'agent-merged', str(root / 'merged'))
    sh(wt, 'worktree', 'add', '-q', '-b', 'agent-open', str(root / 'open'))
    (root / 'open' / 'slice.txt').write_text('unmerged work', encoding='utf-8')
    sh(root / 'open', 'add', 'slice.txt')
    sh(root / 'open', '-c', 'user.email=t@example.com', '-c', 'user.name=T', 'commit', '-q', '-m', 'slice')
    removed, kept = aw.prune_worktrees(wt)
    assert removed == ['.claude/worktrees/merged'] and kept == ['.claude/worktrees/open']
    assert not (root / 'merged').exists() and (root / 'open').exists()
    branches = subprocess.run(['git', '-C', str(wt), 'branch', '--list', 'agent-*'], capture_output=True, text=True).stdout
    assert 'agent-open' in branches and 'agent-merged' not in branches
    assert aw.prune_worktrees(wt) == ([], ['.claude/worktrees/open'])      # idempotent


def test_plan_for_item_finds_the_request_that_holds_the_item(project):
    put_plan(project, 'OLD PLAN', item='A1', name='req-old')
    time.sleep(0.02)
    put_plan(project, 'NEW PLAN', item='A1', name='req-new')
    put_plan(project, 'OTHER', item='B1', name='req-other')
    assert ar.plan_for_item(project, 'A1') == 'NEW PLAN' and ar.plan_for_item(project, 'B1') == 'OTHER'
    assert ar.plan_for_item(project, 'Z9') == ''


def test_run_claude_stops_the_agents_group_when_the_runner_is_interrupted(tmp_path):
    import sys, time
    marker = tmp_path / 'alive'
    script = f"import time\nopen({str(marker)!r}, 'w').write('x')\ntime.sleep(60)\n"

    def boom(line):
        raise KeyboardInterrupt
    t0 = time.time()
    try:
        ar.run_claude([sys.executable, '-c', f'print(1, flush=True)\n{script}'], tmp_path, on_line=boom, timeout_s=300)
    except KeyboardInterrupt:
        pass
    assert time.time() - t0 < 30                                      # it did not wait for the 60 s sleep


def test_prune_keeps_a_dirty_merged_worktree_and_a_detached_one_with_its_own_commit(tmp_path):
    def g(*a, cwd=tmp_path):
        return subprocess.run(['git', '-C', str(cwd), *a], capture_output=True, text=True, check=True).stdout
    g('init', '-q'); g('config', 'user.email', 'a@b.c'); g('config', 'user.name', 'a')
    (tmp_path / 'f').write_text('1'); g('add', '-A'); g('commit', '-qm', 'base')
    d1, d2 = tmp_path / aw.WORKTREES_REL / 'dirty', tmp_path / aw.WORKTREES_REL / 'det'
    g('worktree', 'add', '-q', '-b', 'slice1', str(d1))
    (d1 / 'new.txt').write_text('uncommitted')
    g('worktree', 'add', '-q', '--detach', str(d2))
    (d2 / 'x').write_text('2'); g('add', '-A', cwd=d2); g('commit', '-qm', 'own', cwd=d2)
    removed, kept = aw.prune_worktrees(tmp_path)
    assert removed == [] and len(kept) == 2 and (d1 / 'new.txt').exists() and (d2 / 'x').exists()
