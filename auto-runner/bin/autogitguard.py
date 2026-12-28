"""auto-runner plugin: which shell commands rewrite or remove shared git history (decision record 0020).

`reason(command)` -> why a session must not run it, or ''. Used by the `git` hook (autohook.py), which is there to stop a
session's own mistakes. It is not a sandbox: a script file, an alias or a program that calls git itself is not seen.
GitHub's own rules (a ruleset with no bypass) are the real protection.

Blocked: a push that forces or deletes (`--force`, `-f`, `-uf`, `--force-with-lease`, `--delete`, `--mirror`, `--prune`,
`+branch`, `:branch`), `git branch -D`, `gh pr merge --delete-branch`, `gh repo delete`, and writes through `gh api` or a
direct call to api.github.com that change a ruleset or branch protection, delete a ref or force one.
Only real commands count, so a commit message, a search or a heredoc that mentions one passes. Standard library only.
"""
import re
import shlex

QUICK = re.compile(r'\bgit\b|\bgh\b|api\.github\.com', re.I)
_HEREDOC = re.compile(r'<<-?[ \t]*(["\']?)([A-Za-z_]\w*)\1([^\n]*)\n(.*?)(?:^[ \t]*\2[ \t]*$|\Z)', re.S | re.M)
_ASSIGN = re.compile(r'[A-Za-z_]\w*\+?=')
_PREFIXES = {'sudo', 'env', 'command', 'exec', 'time', 'nohup', 'nice', 'xargs', 'timeout', 'then', 'do', 'else', 'if',
             'while', 'until', '!', '{', '$'}
_SHELLS = {'bash', 'sh', 'zsh', 'dash', 'pwsh', 'powershell'}
_WEB = {'curl', 'wget', 'invoke-restmethod', 'invoke-webrequest', 'irm', 'iwr'}
_GIT_VALUES = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--config-env'}
_PUSH_VALUES = {'-o', '--push-option', '--repo', '--receive-pack', '--exec'}
_MERGE_VALUES = {'-b', '--body', '-F', '--body-file', '-t', '--subject', '-A', '--author-email', '-R', '--repo',
                 '--match-head-commit'}
_API_VALUES = {'-X', '--method', '-f', '--raw-field', '-F', '--field', '-H', '--header', '--input', '-q', '--jq', '-t',
               '--template', '--hostname', '-p', '--preview', '--cache'}
_API_BODY = {'-f', '--raw-field', '-F', '--field', '--input'}
_WEB_VALUES = {'-X', '--request', '-Method', '-d', '--data', '--data-raw', '--data-binary', '--json', '-Body', '-H',
               '--header', '-Headers', '-o', '--output', '-u', '--user', '--method', '--body-data', '--post-data'}
_WEB_BODY = {'-d', '--data', '--data-raw', '--data-binary', '--json', '-Body', '--body-data', '--post-data'}
_RULES_PATH = re.compile(r'(^|/)rulesets(/|\?|$)|/branches/.+/protection(/|\?|$)', re.I)
_REF_PATH = re.compile(r'(^|/)git/refs?/', re.I)
_FORCE_FIELD = re.compile(r'^force=true$|"force"\s*:\s*true', re.I)
_MUTATION = re.compile(r'\b(deleteRef|updateRefs?|(?:create|update|delete)(?:BranchProtectionRule|RepositoryRuleset))\b')

FORCE = 'a force push replaces history that other people have'
DELETE = 'it deletes a branch or ref on the remote'
RULES = 'it changes a ruleset or branch protection'
LOCAL = '`git branch -D` drops commits that may not be merged anywhere (`-d` is allowed: it refuses those)'


def reason(command, depth=0):
    """-> why this shell command is blocked, or ''."""
    if not isinstance(command, str) or depth > 3 or not QUICK.search(command):
        return ''
    text = re.sub(r'[\\`]\r?\n', ' ', command)
    inner = []

    def drop(m):                                          # a heredoc is data, unless a shell reads it
        line = text[text.rfind('\n', 0, m.start()) + 1:m.start()]
        words = re.split(r'[\s;|&(]+', line.strip())
        if any(_name(w) in _SHELLS for w in words):
            inner.append(m.group(4))
        return m.group(3) + '\n'

    text = _HEREDOC.sub(drop, text)
    for words in _commands(text):
        why = _one(words, depth)
        if why:
            return why
    return next((w for w in (reason(b, depth + 1) for b in inner) if w), '')


def _commands(text):
    """-> the word lists of the simple commands in a shell line."""
    try:
        words = _split(text)
    except ValueError:                                    # an unbalanced quote, such as an apostrophe in a comment
        words = []
        for line in text.splitlines():
            try:
                words += _split(line) + ['\n']
            except ValueError:
                words += line.split() + ['\n']
    out = [[]]
    for w in words:
        if w and all(c in '();|&\n' for c in w):
            out.append([])
        else:
            out[-1].append(w)
    return [c for c in out if c]


def _split(text):
    lex = shlex.shlex(text, posix=True, punctuation_chars='();<>|&\n')
    lex.whitespace = ' \t\r'
    lex.whitespace_split = True
    lex.commenters = ''
    return list(lex)


def _name(word):
    name = re.split(r'[/\\]', word)[-1].lower()
    name = name[:-4] if name.endswith('.exe') else name
    return 'git' if name.endswith('filesgitcmdgit') or name.endswith('filesgitbingit') else name


def _one(words, depth):
    i = 0
    wrapped = False
    while i < len(words):                                 # skip VAR=x, sudo, env, timeout 60 ...
        w = words[i]
        if _name(w) in _PREFIXES:
            wrapped = True
        elif not (_ASSIGN.match(w) or (wrapped and (w.startswith('-') or re.fullmatch(r'\d+[smhd]?', w)))):
            break
        i += 1
    if i >= len(words):
        return ''
    name, args = _name(words[i]), words[i + 1:]
    if name == 'git':
        return _git(args)
    if name == 'gh':
        return _gh(args)
    if name in _WEB:
        return _web(args)
    if name == 'eval':
        return reason(' '.join(args), depth + 1)
    if name in _SHELLS:
        for n, a in enumerate(args[:-1]):
            if re.fullmatch(r'-[a-z]*c|-command', a, re.I):
                return reason(' '.join(args[n + 1:]) if name in ('pwsh', 'powershell') else args[n + 1], depth + 1)
    return ''


def _parse(args, values):
    """-> ([(option, value or None)], [positional]). A short bundle (`-uf`) is split into its letters."""
    opts, rest, i = [], [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == '--':
            rest += args[i:]
            break
        if not a.startswith('-') or a == '-':
            rest.append(a)
            continue
        if a in values:
            opts.append((a, args[i] if i < len(args) else ''))
            i += 1
        elif a.startswith('--'):
            key, eq, value = a.partition('=')
            opts.append((key, value if eq else None))
        else:
            for n, c in enumerate(a[1:], 2):
                if '-' + c in values:                     # the rest of the bundle, or the next word, is its value
                    value = a[n:]
                    if not value and i < len(args):
                        value = args[i]
                        i += 1
                    opts.append(('-' + c, value.lstrip('=')))
                    break
                opts.append(('-' + c, None))
    return opts, rest


def _is(key, full, least):
    """git accepts any clear start of a long option (`--del`)."""
    return key.startswith(least) and full.startswith(key)


def _git(args):
    i = 0
    while i < len(args) and args[i].startswith('-'):
        i += 2 if args[i] in _GIT_VALUES else 1
    sub, args = (args[i], args[i + 1:]) if i < len(args) else ('', [])
    if sub == 'push':
        opts, rest = _parse(args, _PUSH_VALUES)
        keys = [k for k, _ in opts]
        if any(k == '-f' or _is(k, '--force', '--for') or _is(k, '--force-with-lease', '--force-w') or _is(k, '--mirror', '--m')
               for k in keys) or any(r.startswith('+') for r in rest):
            return FORCE
        if any(k == '-d' or _is(k, '--delete', '--de') or _is(k, '--prune', '--pru') for k in keys) \
                or any(len(r) > 1 and r.startswith(':') for r in rest):
            return DELETE
    if sub == 'branch':
        keys = [k for k, _ in _parse(args, set())[0]]
        delete = any(k == '-d' or _is(k, '--delete', '--d') for k in keys)
        if '-D' in keys or (delete and any(k == '-f' or _is(k, '--force', '--forc') for k in keys)):
            return LOCAL
    return ''


def _gh(args):
    if args[:2] == ['repo', 'delete']:
        return 'it deletes the repository'
    if args[:2] == ['pr', 'merge']:
        opts = _parse(args[2:], _MERGE_VALUES)[0]
        return DELETE if any(k in ('-d', '--delete-branch') and v != 'false' for k, v in opts) else ''
    if args[:1] != ['api']:
        return ''
    opts, rest = _parse(args[1:], _API_VALUES)
    fields = [v or '' for k, v in opts if k in _API_BODY]
    if any(r.strip('/') == 'graphql' for r in rest):
        return _mutation(' '.join(fields))
    return _write(_method(opts, ('-X', '--method'), _API_BODY), rest, fields)


def _web(args):
    if not any('api.github.com' in a.lower() for a in args):
        return ''
    if any(a.startswith('-Method') or a.startswith('-Uri') or a.startswith('-Body') for a in args):   # PowerShell options
        args = ['--request' if a == '-Method' else '--data' if a == '-Body' else a for a in args if a != '-Uri']
    opts, rest = _parse(args, _WEB_VALUES)
    fields = [v or '' for k, v in opts if k in _WEB_BODY]
    urls = [r for r in rest if 'api.github.com' in r.lower()] + [v for k, v in opts if k == '--url' and v]
    if any(u.rstrip('/').endswith('/graphql') for u in urls):
        return _mutation(' '.join(fields))
    return _write(_method(opts, ('-X', '--request', '--method'), _WEB_BODY), urls, fields)


def _method(opts, names, body):
    given = [v for k, v in opts if k in names and v]
    return given[-1].upper() if given else 'POST' if any(k in body for k, _ in opts) else 'GET'


def _mutation(query):
    m = _MUTATION.search(query)
    if not m:
        return ''
    name = m.group(1)
    if 'Rule' in name:
        return RULES
    if name == 'deleteRef':
        return DELETE
    return FORCE if re.search(r'force"?\s*[:=]\s*true', query) else ''


def _write(method, paths, fields):
    if method in ('GET', 'HEAD'):
        return ''
    if any(_RULES_PATH.search(p) for p in paths):
        return RULES
    if any(_REF_PATH.search(p) for p in paths):
        if method == 'DELETE':
            return DELETE
        if any(_FORCE_FIELD.search(f) for f in fields):
            return FORCE
    return ''
