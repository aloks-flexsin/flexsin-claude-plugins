"""Central's copy of the plan gate (MCP pivot, phase 1) gives the same verdicts as the plugin's bin/autogates.py, so a
plan posted through MCP is judged exactly as the Supervisor judges it."""
import json
from pathlib import Path

import pytest

from central import plangate
from tests.auto_runner.test_runner import ar

g = ar._load('autorunner_gates', 'autogates.py')

POLICY = dict(base='main', restricted_paths=['.github/', 'migrations/**', '*.env', 'CLAUDE.md'])
ITEMS = "- [ ] **X1 Add thing.** Add app/thing.py.\n  *Acceptance:* tests/test_thing.py passes.\n"
PLAN = "# Plan\n\n## Intent\nA thing.\n\n## Needs a person\nNone.\n"

CASES = {
    'clean': dict(status='plan_review', plan=PLAN, items=ITEMS),
    'no items': dict(status='plan_review', plan=PLAN, items='nothing here'),
    'no acceptance': dict(status='plan_review', plan=PLAN, items="- [ ] **X1 Add thing.** Add app/thing.py.\n"),
    'restricted': dict(status='plan_review', plan=PLAN, items=ITEMS + "- [ ] **X2 CI.** Edit .github/workflows/ci.yml.\n"
                                                                      "  *Acceptance:* the check runs.\n"),
    'needs a person': dict(status='plan_review', plan=PLAN.replace('None.', '- Which bank?'), items=ITEMS),
    'no section': dict(status='plan_review', plan='# Plan\n', items=ITEMS),
    'wrong status': dict(status='building', plan=PLAN, items=ITEMS),
}


@pytest.mark.parametrize('name', sorted(CASES))
@pytest.mark.parametrize('autonomy', ['auto', 'manual'])
def test_central_and_the_plugin_agree(name, autonomy):
    task = CASES[name]
    assert plangate.plan_gate(task, POLICY, autonomy) == g.plan_gate(task, POLICY, autonomy)


GOOD_PLAN = PLAN.replace('## Needs a person', '## Invariants and failure\nNo backend change.\n\n'
                         '## Design and states\nNo UI change.\n\n## Reuse check\nThe existing router.\n\n## Needs a person')
SLICED = ITEMS + '  *Slice:* 1 Users see the thing\n'
PRINCIPLE_CASES = {
    'all there': dict(status='plan_review', plan=GOOD_PLAN, items=SLICED),
    'no reuse check': dict(status='plan_review', plan=GOOD_PLAN.replace('## Reuse check\nThe existing router.\n\n', ''),
                           items=SLICED),
    'no invariants section': dict(status='plan_review', plan=GOOD_PLAN.replace('## Invariants and failure\nNo backend change.\n\n', ''),
                                  items=SLICED),
    'empty invariants section': dict(status='plan_review', plan=GOOD_PLAN.replace('No backend change.\n', ''), items=SLICED),
    'no design section': dict(status='plan_review', plan=GOOD_PLAN.replace('## Design and states\nNo UI change.\n\n', ''),
                              items=SLICED),
    'empty design section': dict(status='plan_review', plan=GOOD_PLAN.replace('No UI change.\n', ''), items=SLICED),
    'real sections': dict(status='plan_review', items=SLICED, plan=GOOD_PLAN.replace('No backend change.', 'Only the owner may export; '
                          'a repeated request returns the same file.').replace('No UI change.', '| empty | message |')),
    'empty reuse check': dict(status='plan_review', plan=GOOD_PLAN.replace("The existing router.\n", ''), items=SLICED),
    'no slice line': dict(status='plan_review', plan=GOOD_PLAN, items=ITEMS),
    'slices backwards': dict(status='plan_review', plan=GOOD_PLAN,
                             items=ITEMS + '  *Slice:* 2 Later\n- [ ] **X2 Next.** More.\n  *Acceptance:* t.\n'
                                           '  *Slice:* 1 First\n'),
    'slice without a number': dict(status='plan_review', plan=GOOD_PLAN, items=ITEMS + '  *Slice:* Users see it\n'),
}


@pytest.mark.parametrize('name', sorted(PRINCIPLE_CASES))
@pytest.mark.parametrize('principles', [True, False])
def test_central_and_the_plugin_agree_on_the_principles(name, principles):
    task = PRINCIPLE_CASES[name]
    assert (plangate.plan_gate(task, POLICY, 'auto', principles=principles)
            == g.plan_gate(task, POLICY, 'auto', principles=principles))


def test_the_principles_verdicts():
    def gate(name):
        return plangate.plan_gate(PRINCIPLE_CASES[name], POLICY, 'auto', principles=True)
    assert gate('all there') == {'verdict': 'approve', 'reasons': []}
    assert gate('no reuse check')['verdict'] == 'changes' and '"Reuse check"' in gate('no reuse check')['reasons'][0]
    assert gate('empty reuse check')['verdict'] == 'changes'
    assert gate('real sections') == {'verdict': 'approve', 'reasons': []}
    for name, heading in [('no invariants section', 'Invariants and failure'), ('empty invariants section', 'Invariants and failure'),
                          ('no design section', 'Design and states'), ('empty design section', 'Design and states')]:
        got = gate(name)
        assert got['verdict'] == 'changes' and len(got['reasons']) == 1 and '"%s"' % heading in got['reasons'][0], name
    assert gate('no slice line')['reasons'] == ['item X1 has no Slice line']
    assert gate('slices backwards')['reasons'] == ['item X2: slice 1 comes after slice 2']
    assert 'slice number' in gate('slice without a number')['reasons'][0]
    # off (the Supervisor's pass), the same plans are judged as before
    for name in ['no reuse check', 'no invariants section', 'no design section']:
        assert plangate.plan_gate(PRINCIPLE_CASES[name], POLICY, 'auto')['verdict'] == 'approve'
    # a plan with no items is sent back for that alone, not for slices it cannot have
    assert plangate.plan_gate(dict(CASES['no items'], plan=GOOD_PLAN), POLICY, 'auto', principles=True)['reasons'] == [
        'the plan has no queue items']


def test_central_serves_the_plugins_engineering_principles():
    root = Path(__file__).resolve().parents[2] / 'auto-runner'
    assert ((root / 'central' / 'engineering-principles.md').read_text(encoding='utf-8')
            == (root / 'docs' / 'engineering-principles.md').read_text(encoding='utf-8'))


def test_the_verdicts():
    assert plangate.plan_gate(CASES['clean'], POLICY, 'auto')['verdict'] == 'approve'
    assert plangate.plan_gate(CASES['no acceptance'], POLICY, 'auto')['verdict'] == 'changes'
    hit = plangate.plan_gate(CASES['restricted'], POLICY, 'auto')
    assert hit['verdict'] == 'changes' and '.github/workflows/ci.yml' in hit['reasons'][-1]
    assert plangate.plan_gate(CASES['needs a person'], POLICY, 'manual')['verdict'] == 'person'
    assert plangate.plan_gate(CASES['needs a person'], POLICY, 'auto')['verdict'] == 'approve'
    assert plangate.plan_gate(CASES['clean'], None, 'auto')['verdict'] == 'person'


@pytest.mark.parametrize('text', [
    json.dumps(POLICY), json.dumps(dict(POLICY, merge={'review': 'none', 'method': 'squash'})), 'not json', '[]',
    json.dumps({'base': 'main'}), json.dumps(dict(POLICY, extra=1)), json.dumps(dict(POLICY, merge={'review': 'maybe'})),
])
def test_policies_parse_the_same(text):
    assert plangate.parse_policy(text) == g.parse_policy(text)


@pytest.mark.parametrize('base', ['main', 'origin/main', 'origin/develop', '', None])
def test_the_default_policy_is_the_plugins(base):
    assert plangate.default_policy(base) == g.default_policy(base)


def test_an_oversized_policy_is_refused():
    assert plangate.parse_policy(' ' * (plangate.MAX_POLICY + 1))[0] is None


def test_items_parse_as_the_plugins_queue_does():
    text = ITEMS + "## Heading\n- [x] **AB12 Done one.** text\n  more\n"
    assert plangate.parse_items(text) == ar.queue.parse_items(text)


# ---------- central only: traces to requirements (decision record 0015) ----------

def _traced(*lines):
    return plangate.parse_items(''.join('- [ ] **A%d Thing.** Do it.\n  *Acceptance:* ok.\n%s' % (i + 1, line)
                                        for i, line in enumerate(lines)))


def test_traces_reasons():
    known = {'FR-001', 'NFR-002'}
    assert plangate.traces_reasons(_traced('  *Traces:* FR-001, NFR-002\n', '  *Traces:* none (CI upkeep)\n'), known) == []
    reasons = plangate.traces_reasons(_traced('', '  *Traces:* FR-009\n', '  *Traces:* none\n', '  *Traces:* soon\n'),
                                      known)
    assert reasons[0].startswith('item A1 has no Traces line')
    assert reasons[1] == 'item A2 traces FR-009, not a confirmed requirement of this project'
    assert reasons[2].startswith('item A3: its Traces line names no requirement')
    assert reasons[3].startswith('item A4: its Traces line names no requirement')


def test_traces_are_not_part_of_the_plugins_gate():
    assert not hasattr(g, 'traces_reasons')


# ---------- workflows (decision record 0017) ----------

WORKFLOW = ('## Workflow plan\n'
            'Stages: understand, change, verify (each its own workflow)\n'
            'Pattern per stage: understand fan-out audit; change parallel migration; verify adversarial review\n'
            'Agents: 24 agent() calls at most\n'
            'Models per role: readers haiku, implementers sonnet, reviewers opus\n'
            'Writes: change (worktree isolation)\n'
            'Budget: 8 USD\n\n')
WF_CASES = {
    'absent': GOOD_PLAN,
    'none': GOOD_PLAN.replace('## Needs a person', '## Workflow plan\nNo workflow.\n\n## Needs a person'),
    'good': GOOD_PLAN.replace('## Needs a person', WORKFLOW + '## Needs a person'),
    'bold labels': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('Stages:', '- **Stages:**') + '## Needs a person'),
    'empty': GOOD_PLAN.replace('## Needs a person', '## Workflow plan\n\n## Needs a person'),
    'missing lines': GOOD_PLAN.replace('## Needs a person', '## Workflow plan\nStages: one\n\n## Needs a person'),
    'no agent number': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('24 agent() calls at most', 'many')
                                         + '## Needs a person'),
    'no budget number': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('8 USD', 'cheap') + '## Needs a person'),
    'too many agents': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('24', '41') + '## Needs a person'),
    'hidden big number': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('24 agent() calls at most', '16 at once, max 60')
                                           + '## Needs a person'),
    'at the agent cap': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('24', '40') + '## Needs a person'),
    'too expensive': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('8 USD', '$15.50') + '## Needs a person'),
    'write without worktree': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace(' (worktree isolation)', '')
                                                + '## Needs a person'),
    'read only': GOOD_PLAN.replace('## Needs a person', WORKFLOW.replace('change (worktree isolation)', 'None.')
                                   + '## Needs a person'),
}


@pytest.mark.parametrize('text,want', [
    ('24 agent() calls', 24), ('16 at once, max 60', 60), ('$15.50', 15.5), ('1,000', 1000), ('$1,500', 1500),
    ('1,00,000', 100000), ('1 000 calls', 1000), ('1_000', 1000), ('1.000', 1000), ('1k', 1000), ('1.5k', 1500),
    ('$1,500.50', 1500.5), ('1000000', 1000000), ('10, 20', 20), ('16 KB', 16), ('$.5', 5), ('0', 0), ('many', None), ('', None)])
def test_a_figure_reads_the_way_people_write_it(text, want):
    assert plangate._biggest(text) == g._biggest(text) == want


@pytest.mark.parametrize('agents', ['1,000', '1 000', '1k', '1.000'])
def test_a_thousands_separator_does_not_slip_under_the_cap(agents):
    plan = WF_CASES['good'].replace('24 agent() calls at most', agents)
    for gate in (plangate, g):
        got = gate.plan_gate(dict(status='plan_review', plan=plan, items=SLICED), POLICY, 'auto')
        assert got['verdict'] == 'person' and '1000 agents' in got['reasons'][0]


def _wf_gate(name, autonomy='auto'):
    return plangate.plan_gate(dict(status='plan_review', plan=WF_CASES[name], items=SLICED), POLICY, autonomy)


@pytest.mark.parametrize('name', sorted(WF_CASES))
@pytest.mark.parametrize('autonomy', ['auto', 'manual'])
def test_central_and_the_plugin_agree_on_workflow_plans(name, autonomy):
    task = dict(status='plan_review', plan=WF_CASES[name], items=SLICED)
    assert plangate.plan_gate(task, POLICY, autonomy) == g.plan_gate(task, POLICY, autonomy)
    assert plangate.plan_gate(task, POLICY, autonomy, principles=True) == g.plan_gate(task, POLICY, autonomy, principles=True)


def test_the_workflow_caps_are_the_same_in_both_copies():
    assert (plangate.WORKFLOW_MAX_AGENTS, plangate.WORKFLOW_MAX_USD) == (g.WORKFLOW_MAX_AGENTS, g.WORKFLOW_MAX_USD) == (40, 15)


def test_a_plan_without_a_workflow_section_or_with_no_workflow_is_unchanged():
    for name in ('absent', 'none', 'good', 'bold labels', 'read only', 'at the agent cap'):
        assert _wf_gate(name) == {'verdict': 'approve', 'reasons': []}, name


def test_an_incomplete_workflow_plan_goes_back():
    got = _wf_gate('empty')
    assert got['verdict'] == 'changes' and 'is empty' in got['reasons'][0]
    got = _wf_gate('missing lines')
    assert got['verdict'] == 'changes' and 'Pattern, Agents, Models, Writes, Budget' in got['reasons'][0]
    assert 'Agents line needs a number' in _wf_gate('no agent number')['reasons'][0]
    assert 'Budget line needs a USD figure' in _wf_gate('no budget number')['reasons'][0]
    assert _wf_gate('no agent number')['verdict'] == 'changes' == _wf_gate('no budget number')['verdict']


def test_a_writing_stage_needs_worktree_isolation():
    for autonomy in ('auto', 'manual'):
        got = _wf_gate('write without worktree', autonomy)
        assert got['verdict'] == 'changes' and 'without worktree isolation' in got['reasons'][0]


def test_auto_mode_leaves_a_plan_above_the_caps_for_a_person():
    got = _wf_gate('too many agents')
    assert got['verdict'] == 'person' and '41 agents, over the auto-mode cap of 40' in got['reasons'][0]
    got = _wf_gate('too expensive')
    assert got['verdict'] == 'person' and '15.5 USD, over the auto-mode cap of 15 USD' in got['reasons'][0]
    # manual mode: a person reads every plan anyway, so the caps add nothing
    assert _wf_gate('too many agents', 'manual') == {'verdict': 'approve', 'reasons': []}


def test_the_largest_number_on_a_line_counts_so_a_cap_cannot_hide_behind_a_small_one():
    got = _wf_gate('hidden big number')
    assert got['verdict'] == 'person' and '60 agents' in got['reasons'][0]
    assert _wf_gate('hidden big number', 'manual') == {'verdict': 'approve', 'reasons': []}
