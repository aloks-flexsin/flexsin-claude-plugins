"""Central's copy of the plan gate (MCP pivot, phase 1) gives the same verdicts as the plugin's bin/autogates.py, so a
plan posted through MCP is judged exactly as the Supervisor judges it."""
import json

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


def test_an_oversized_policy_is_refused():
    assert plangate.parse_policy(' ' * (plangate.MAX_POLICY + 1))[0] is None


def test_items_parse_as_the_plugins_queue_does():
    text = ITEMS + "## Heading\n- [x] **AB12 Done one.** text\n  more\n"
    assert plangate.parse_items(text) == ar.queue.parse_items(text)
