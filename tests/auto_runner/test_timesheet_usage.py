"""auto-runner plugin: the timesheet's tokens and time. The runner reads each `claude -p` call's tokens from the CLI's
result line and sums them into the task's facts; a /loop session's `post_plan` and `finish_task` calls get a `usage`
argument from the `usage` hook (autohook.py), read from the session transcript."""
import importlib.util
import io
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parents[2] / 'auto-runner' / 'bin'


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, BIN / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


at = _load('autorunner_tasks_ts', 'autotasks.py')
ah = _load('autorunner_hook_ts', 'autohook.py')

RESULT = json.dumps({'type': 'result', 'total_cost_usd': 0.5, 'usage': {
    'input_tokens': 10, 'output_tokens': 200, 'cache_read_input_tokens': 3000, 'cache_creation_input_tokens': 400}})


def test_tokens_come_from_the_result_line():
    out = 'noise\n{"type": "assistant"}\n' + RESULT + '\n'
    assert at.parse_tokens(out) == {'input_tokens': 10, 'output_tokens': 200, 'cache_read_tokens': 3000,
                                    'cache_write_tokens': 400}
    assert at.parse_tokens(json.dumps({'type': 'result', 'total_cost_usd': 0.5})) is None
    assert at.parse_tokens('') is None and at.parse_tokens('{"total_cost_usd": bad') is None


def test_cost_facts_sum_the_tokens_and_leave_them_out_when_none_were_sent():
    t = at.parse_tokens(RESULT)
    facts = at.cost_facts([{'cost_usd': 0.5, 'duration_s': 60, 'tokens': t},
                           {'cost_usd': 0.25, 'duration_s': 30, 'tokens': t}, {'cost_usd': 0.1, 'duration_s': 5}])
    assert (facts['input_tokens'], facts['output_tokens'], facts['cache_read_tokens'], facts['cache_write_tokens']) == (
        20, 400, 6000, 800)
    assert 'input_tokens' not in at.cost_facts([{'cost_usd': 0.5, 'duration_s': 60}])


T0 = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


def stamp(minutes):
    return (T0.replace(minute=minutes)).isoformat().replace('+00:00', 'Z')


def assistant(mid, minutes, usage, tool=None, tool_id=None):
    content = [{'type': 'tool_use', 'id': tool_id, 'name': tool, 'input': {}}] if tool else [{'type': 'text', 'text': 'x'}]
    return {'type': 'assistant', 'timestamp': stamp(minutes),
            'message': {'id': mid, 'usage': usage, 'content': content}}


def u(i, o, r=0, w=0):
    return {'input_tokens': i, 'output_tokens': o, 'cache_read_input_tokens': r, 'cache_creation_input_tokens': w}


TRANSCRIPT = [
    assistant('m0', 0, u(999, 999), 'mcp__flexsin-central__claim_next', 'old'),
    assistant('m1', 1, u(5, 50, 1000, 100), 'mcp__flexsin-central__claim_next', 'c1'),     # the span starts here
    {'type': 'user', 'timestamp': stamp(2), 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'c1'}]}},
    assistant('m2', 3, u(3, 1, 2000, 10)),
    assistant('m2', 3, u(3, 40, 2000, 10)),            # the same message again: counted once, its largest copy
    assistant('m3', 9, u(2, 30, 2500, 0), 'Bash', 'b1'),
    'not json',
]


def write(tmp_path, entries):
    path = tmp_path / 'session.jsonl'
    path.write_text('\n'.join(e if isinstance(e, str) else json.dumps(e) for e in entries) + '\n', encoding='utf-8')
    return path


def test_span_usage_counts_each_message_once_since_the_last_claim(tmp_path):
    lines = ah._transcript_lines(write(tmp_path, TRANSCRIPT))
    got = ah.span_usage(lines, current_id='f1', now=T0.replace(minute=10).timestamp())
    assert got == {'input_tokens': 5, 'output_tokens': 70, 'cache_read_tokens': 4500, 'cache_write_tokens': 10,
                   'seconds': 540}


def test_a_later_plan_post_starts_the_next_span(tmp_path):
    entries = TRANSCRIPT[:-1] + [assistant('m4', 12, u(1, 1), 'mcp__flexsin-central__post_plan', 'p1'),
                                 assistant('m5', 20, u(7, 8, 9, 10))]
    got = ah.span_usage(ah._transcript_lines(write(tmp_path, entries)), 'f1', T0.replace(minute=30).timestamp())
    assert got == {'input_tokens': 7, 'output_tokens': 8, 'cache_read_tokens': 9, 'cache_write_tokens': 10, 'seconds': 1080}


def hook_input(path, tool='mcp__flexsin-central__finish_task', mode='default', **extra):
    return dict({'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_use_id': 'f1', 'permission_mode': mode,
                 'transcript_path': str(path), 'tool_input': {'project': 'alpha', 'number': 3, 'claim': 'c',
                                                              'result': 'done'}}, **extra)


def test_the_hook_adds_usage_and_keeps_the_rest_of_the_input(tmp_path):
    out = ah.usage_input(hook_input(write(tmp_path, TRANSCRIPT)), now=T0.replace(minute=10).timestamp())
    spec = out['hookSpecificOutput']
    assert spec['hookEventName'] == 'PreToolUse' and 'permissionDecision' not in spec      # never approves the call
    assert spec['updatedInput']['result'] == 'done' and spec['updatedInput']['usage']['output_tokens'] == 70


def test_the_hook_leaves_other_calls_alone(tmp_path):
    path = write(tmp_path, TRANSCRIPT)
    assert ah.usage_input(hook_input(path, mode='auto')) is None
    assert ah.usage_input(hook_input(path, tool='mcp__flexsin-central__claim_next')) is None
    assert ah.usage_input(hook_input(path, tool='Bash')) is None
    with_usage = hook_input(path)
    with_usage['tool_input']['usage'] = {}
    assert ah.usage_input(with_usage) is None
    assert ah.usage_input(hook_input(write(tmp_path, TRANSCRIPT[-2:]))) is None             # no claim in the transcript


def test_the_hook_command_prints_json_and_never_fails(tmp_path):
    body = json.dumps(hook_input(write(tmp_path, TRANSCRIPT)))
    r = subprocess.run([sys.executable, str(BIN / 'autohook.py'), 'usage'], input=body, capture_output=True, text=True)
    assert r.returncode == 0 and json.loads(r.stdout)['hookSpecificOutput']['updatedInput']['usage']['input_tokens'] == 5
    missing = json.dumps(hook_input(tmp_path / 'gone.jsonl'))
    out = io.StringIO()
    assert ah.main(['usage'], stdin=io.StringIO(missing), stdout=out) == 0 and out.getvalue() == ''
