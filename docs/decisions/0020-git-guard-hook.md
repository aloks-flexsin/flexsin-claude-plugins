# 0020: A hook blocks force pushes, branch deletion and ruleset changes

Status: **accepted** (2026-12-28, a person asked for it after the December 2026 attack).

## Decisions

1. **A `PreToolUse` hook, not only written rules.** `autohook.py git` checks each shell command a session runs and blocks the
   ones that rewrite or remove shared history: forced or deleting pushes, `git branch -D`, deleting refs, and changes to a
   ruleset or branch protection, through `git`, `gh` or a direct call to `api.github.com`.
2. **On by default** in a project with a `.claude/auto.json`; other projects are left alone. `"safety": {"git_guard": false}`
   turns it off for a project that needs these commands. A config that cannot be read leaves it on.
3. **No escape for the session.** The message tells it to stop and ask; the person runs the command themselves.
4. **It reads real commands only**, so a commit message or a search that mentions one is not blocked.
5. **The hidden-code test covers the malware family's other forms**: the second variant's markers, fake font files, editor
   tasks that run when a folder opens, its batch file, its npm packages, and a NUL byte in a code file.

## What it does not do

- It stops a session's mistakes, not an attacker. Malware on a developer's PC runs git outside Claude, and the hook would
  not have stopped the attack.
- It is not a sandbox: a script or alias that calls git is not seen, and a session that edits the config can turn it off.
- The real protection is a GitHub ruleset with no bypass. Today that covers the default branch only.
