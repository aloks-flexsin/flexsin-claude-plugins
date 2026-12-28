"""auto-runner plugin: Claude Code hooks (registered in ../hooks/hooks.json).

    python autohook.py prompt     # UserPromptSubmit: reads the hook input (JSON) on stdin
    python autohook.py guard      # PreToolUse (Edit, Write, MultiEdit, NotebookEdit)
    python autohook.py git        # PreToolUse (Bash, PowerShell, Monitor): no force push, branch deletion or ruleset change
    python autohook.py allow      # writes .auto/run/allow-<session_id> for the hook input's session
    python autohook.py usage      # PreToolUse (the central service's post_plan and finish_task MCP tools)

`prompt`: in a project whose `.claude/auto.json` has `central.enabled`, prints a one-line reminder (Claude Code adds a
UserPromptSubmit hook's stdout to the conversation) that new work goes through `/auto-runner`, which plans it,
builds it in its own worktree and opens the pull request. Prints nothing for other projects, for prompts that start with `/` (slash commands),
and when the config or the hook input cannot be read. A hook never stops the person's prompt: it always exits 0.
A second line asks the session to offer `/auto-runner setup` when `.claude/settings.json` does not set `autoCompactWindow`
(`autosafe.AUTO_COMPACT_KEY`), so a project onboarded before that setting existed still gets it; an unreadable settings
file says nothing.
A prompt that is `/auto-runner allow edits` (or the old hidden `/auto-runner:allow-edits` / `/auto-runner:manual edits`) instead calls `allow` for the hook input's `session_id` and prints one line.

`guard` (opt-in with `"enforce_runner": true` in `.claude/auto.json`): blocks an edit of a path inside the main checkout
(exit 2 with a message on stderr naming `/auto-runner` and its escape, `/auto-runner allow edits`; Claude Code shows it to the session). Allowed: paths under
`.auto/`, paths outside the project (the runner's worktree sits next to it), every path when the project itself is a
linked git worktree (`.git` is a file, as in the runner's worktree), and a session with a live allow file.
`allow` writes `.auto/run/allow-<session_id>` holding the time; it lets that one session edit until the file is deleted
or ALLOW_HOURS pass. When the config or the hook input cannot be read the guard allows: it is opt-in and a parse error
must never lock a person out of their own checkout.
`git` (on in every project with a `.claude/auto.json`; `"safety": {"git_guard": false}` turns it off): blocks a shell
command that force-pushes, deletes a branch or changes a ruleset (exit 2; `autogitguard.py` decides, decision record 0020).
An auto.json that cannot be read does not turn it off.
`usage` (the timesheet): before a session calls the central service's `post_plan` or `finish_task` tool, it adds a
`usage` argument to the call: `{input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, seconds}` spent
since the session's previous `claim_next`, `post_plan` or `finish_task` call, read from the session transcript
(`transcript_path`). The transcript's format is internal to Claude Code and not documented, so this is best effort:
assistant lines are counted once per message id (each field's largest copy), and anything it cannot read leaves the
call unchanged (the timesheet then says "not recorded"). It only changes the call's input: it never approves the call,
so the normal permission prompt still applies; and in auto permission mode it leaves the call alone, since a changed
input can be denied there.
Standard library only.
"""
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

REMINDER = ('auto-runner: this project is connected to the central service. Do not build a new request in this '
            'checkout: use /auto-runner (or say "pick up a task"); it plans, builds in its own worktree and opens the '
            'pull request.')

COMPACT_REMINDER = ('auto-runner: this project does not set autoCompactWindow in .claude/settings.json, so sessions '
                    'here keep the person\'s own limit. Offer to run /auto-runner setup, which adds 400000 (sessions '
                    'compact near 400k tokens); it is committed with the project.')

ALLOW_COMMAND = '/auto-runner:allow-edits'
ENTRY_COMMAND = '/auto-runner'           # the visible entry skill; `/auto-runner allow edits` reaches this hook
MANUAL_COMMAND = '/auto-runner:manual'       # `/auto-runner:manual edits` is the new name of allow-edits (Phase 7)
ALLOW_HOURS = 12
ALLOW_DIR = Path('.auto') / 'run'
BLOCKED = ('auto-runner: this checkout is guarded ("enforce_runner": true in .claude/auto.json), so {path} is not '
           'edited here. Run it with /auto-runner (it builds in its own worktree), or type '
           '/auto-runner allow edits to let this session edit here for 12 hours.')
ALLOWED = ('auto-runner: edits in this checkout are allowed for this session for 12 hours '
           '(delete .auto/run/allow-{sid} to end it sooner).')


def _load(name, file):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def project_dir(hook_input, env):
    """The project folder: CLAUDE_PROJECT_DIR when Claude Code sets it, else the hook input's cwd, else this folder."""
    return Path(env.get('CLAUDE_PROJECT_DIR') or hook_input.get('cwd') or os.getcwd())


def load_cfg(project):
    """The project's config, or None when it cannot be read."""
    try:
        return _load('autorunner_cfg', 'autocfg.py').load(project)
    except Exception:
        return None


def central_enabled(project):
    """True only when `.claude/auto.json` loads cleanly and its `central` section is enabled; any error -> False."""
    cfg = load_cfg(project)
    central = cfg.get('central') if cfg else None
    return isinstance(central, dict) and central.get('enabled') is True


def prompt_reminder(hook_input, env=None):
    """-> the reminder line, or '' when nothing should be printed."""
    env = os.environ if env is None else env
    if not isinstance(hook_input, dict):
        return ''
    text = hook_input.get('prompt')
    if isinstance(text, str) and text.lstrip().startswith('/'):
        return ''
    project = project_dir(hook_input, env)
    if not central_enabled(project):
        return ''
    return REMINDER + ('' if auto_compact_set(project) else '\n' + COMPACT_REMINDER)


def auto_compact_set(project):
    """True when `.claude/settings.json` sets the auto-compact limit; any error -> True (say nothing when unsure)."""
    try:
        safe = _load('autorunner_safe_hook', 'autosafe.py')
        settings, err = safe.load_settings(project)
        return bool(err) or safe.AUTO_COMPACT_KEY in settings
    except Exception:
        return True


def _session_id(hook_input):
    """The hook input's session_id when it is safe as part of a file name, else None."""
    sid = hook_input.get('session_id') if isinstance(hook_input, dict) else None
    if isinstance(sid, str) and re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}', sid):
        return sid
    return None


def allow_file(project, sid):
    return Path(project) / ALLOW_DIR / f'allow-{sid}'


def allow(hook_input, env=None, now=None):
    """Write the allow file for the hook input's session. -> its path, or None when there is no usable session_id."""
    env = os.environ if env is None else env
    sid = _session_id(hook_input)
    if sid is None:
        return None
    path = allow_file(project_dir(hook_input, env), sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    created = time.time() if now is None else now
    path.write_text(json.dumps({'session_id': sid, 'created': created}) + '\n', encoding='utf-8')
    return path


def allowed_session(project, sid, now=None):
    """True when the session's allow file exists and is younger than ALLOW_HOURS (its stored time, else its mtime)."""
    if sid is None:
        return False
    path = allow_file(project, sid)
    try:
        try:
            created = float(json.loads(path.read_text(encoding='utf-8'))['created'])
        except (ValueError, KeyError, TypeError):
            created = path.stat().st_mtime
    except OSError:
        return False
    now = time.time() if now is None else now
    return 0 <= now - created < ALLOW_HOURS * 3600


def _inside(path, folder):
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def _target(hook_input, base):
    tool_input = hook_input.get('tool_input')
    if not isinstance(tool_input, dict):
        return None
    raw = tool_input.get('file_path') or tool_input.get('notebook_path')
    if not isinstance(raw, str) or not raw:
        return None
    p = Path(raw)
    return Path(os.path.realpath(p if p.is_absolute() else base / p))


def guard(hook_input, env=None, now=None):
    """-> '' to allow the edit, or the message to block it with."""
    env = os.environ if env is None else env
    if not isinstance(hook_input, dict):
        return ''
    project = project_dir(hook_input, env)
    cfg = load_cfg(project)
    if not cfg or cfg.get('enforce_runner') is not True:
        return ''
    if (project / '.git').is_file():                     # a linked worktree, such as the runner's own
        return ''
    root = Path(os.path.realpath(project))
    target = _target(hook_input, Path(hook_input.get('cwd') or project))
    if target is None or not _inside(target, root):
        return ''                                         # outside the project, including the runner's worktree
    worktree = Path(os.path.realpath(project.parent / (project.name + cfg.get('worktree_suffix', '-auto'))))
    if _inside(target, worktree) or _inside(target, root / '.auto'):
        return ''
    if allowed_session(project, _session_id(hook_input), now):
        return ''
    return BLOCKED.format(path=target.relative_to(root).as_posix())


GIT_BLOCKED = ('auto-runner: this command is blocked because {why}. Do not look for another way to do it. If it is really '
               'needed, stop and ask the person to run it themselves in their own terminal.')


def git_guard(hook_input, env=None):
    """-> '' to allow the shell command, or the message to block it with."""
    env = os.environ if env is None else env
    tool_input = hook_input.get('tool_input') if isinstance(hook_input, dict) else None
    why = _load('autorunner_gitguard', 'autogitguard.py').reason(
        tool_input.get('command') if isinstance(tool_input, dict) else None)
    if not why:
        return ''
    project = project_dir(hook_input, env)
    if not (project / '.claude' / 'auto.json').is_file():
        return ''
    safety = (load_cfg(project) or {}).get('safety')      # unreadable config: the guard stays on
    if isinstance(safety, dict) and safety.get('git_guard') is False:
        return ''
    return GIT_BLOCKED.format(why=why)


def is_allow_prompt(hook_input):
    text = hook_input.get('prompt') if isinstance(hook_input, dict) else None
    words = text.strip().split() if isinstance(text, str) else []
    return (words[:1] == [ALLOW_COMMAND] or words[:2] == [MANUAL_COMMAND, 'edits']
            or words[:3] == [ENTRY_COMMAND, 'allow', 'edits'])


USAGE_TOOLS = ('post_plan', 'finish_task')
SPAN_TOOLS = ('claim_next', 'post_plan', 'finish_task')
_USAGE_FIELDS = (('input_tokens', 'input_tokens'), ('output_tokens', 'output_tokens'),
                 ('cache_read_tokens', 'cache_read_input_tokens'), ('cache_write_tokens', 'cache_creation_input_tokens'))
MAX_TRANSCRIPT = 64 * 1024 * 1024        # read at most the last 64 MB of a transcript
MAX_SECONDS = 24 * 3600


def _tool_short(name):
    """'mcp__flexsin-central__finish_task' -> 'finish_task' (only for MCP tool names)."""
    return name.rsplit('__', 1)[-1] if isinstance(name, str) and name.startswith('mcp__') and '__' in name[5:] else ''


def _when(text):
    try:
        from datetime import datetime
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except (AttributeError, TypeError, ValueError):
        return None


def _transcript_lines(path):
    with open(path, 'rb') as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - MAX_TRANSCRIPT))
        data = f.read()
    for raw in data.decode('utf-8', 'replace').splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def span_usage(lines, current_id=None, now=None):
    """The tokens and seconds since the newest SPAN_TOOLS call in transcript `lines` (other than `current_id`) ->
    {input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, seconds}, or None when no such call is found."""
    entries = list(lines)
    start = None
    for i, e in enumerate(entries):
        message = e.get('message') if e.get('type') == 'assistant' else None
        content = message.get('content') if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if (isinstance(block, dict) and block.get('type') == 'tool_use' and block.get('id') != current_id
                    and _tool_short(block.get('name')) in SPAN_TOOLS):
                start = i
    if start is None:
        return None
    started = _when(entries[start].get('timestamp'))
    first = (entries[start].get('message') or {}).get('id')
    per_message = {}
    for e in entries[start + 1:]:
        message = e.get('message') if e.get('type') == 'assistant' else None
        usage = message.get('usage') if isinstance(message, dict) else None
        if not isinstance(usage, dict) or (first and message.get('id') == first):
            continue
        seen = per_message.setdefault(message.get('id') or id(e), {})
        for key, field in _USAGE_FIELDS:
            v = usage.get(field)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                seen[key] = max(seen.get(key, 0), v)
    out = {key: sum(m.get(key, 0) for m in per_message.values()) for key, _ in _USAGE_FIELDS}
    now = time.time() if now is None else now
    out['seconds'] = int(min(MAX_SECONDS, max(0, now - started))) if started is not None else 0
    return out


def usage_input(hook_input, now=None):
    """The PreToolUse output that adds `usage` to a post_plan or finish_task call, or None to leave the call alone."""
    if _tool_short(hook_input.get('tool_name')) not in USAGE_TOOLS or hook_input.get('permission_mode') == 'auto':
        return None
    tool_input = hook_input.get('tool_input')
    path = hook_input.get('transcript_path')
    if not isinstance(tool_input, dict) or 'usage' in tool_input or not isinstance(path, str) or not path:
        return None
    usage = span_usage(_transcript_lines(path), hook_input.get('tool_use_id'), now)
    if usage is None:
        return None
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'updatedInput': dict(tool_input, usage=usage)}}


def _read_input(stream):
    try:
        data = json.loads(stream.read() or '{}')
    except (ValueError, OSError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _allow_line(hook_input, env, now):
    return ALLOWED.format(sid=_session_id(hook_input)) if allow(hook_input, env, now) is not None else ''


def main(argv=None, stdin=None, stdout=None, env=None, stderr=None, now=None):
    argv = sys.argv[1:] if argv is None else argv
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    try:
        cmd = argv[:1]
        if cmd not in (['prompt'], ['guard'], ['git'], ['allow'], ['usage']):
            return 0
        hook_input = _read_input(stdin)
        if hook_input is None:
            return 0
        if cmd == ['usage']:
            out = usage_input(hook_input, now)
            if out:
                stdout.write(json.dumps(out) + '\n')
            return 0
        if cmd in (['guard'], ['git']):
            message = guard(hook_input, env, now) if cmd == ['guard'] else git_guard(hook_input, env)
            if message:
                stderr.write(message + '\n')
                return 2                                  # PreToolUse exit 2: the tool call is blocked
            return 0
        if cmd == ['allow'] or is_allow_prompt(hook_input):
            line = _allow_line(hook_input, env, now)
        else:
            line = prompt_reminder(hook_input, env)
        if line:
            stdout.write(line + '\n')
    except Exception:
        pass        # a hook never blocks the person's prompt; the guard allows when it cannot decide
    return 0


if __name__ == '__main__':
    try:                                                  # the hook always exits 0, even if the console cannot be set up
        _load('autorunner_safe', 'autosafe.py').utf8_console()
    except Exception:
        pass
    sys.exit(main())
