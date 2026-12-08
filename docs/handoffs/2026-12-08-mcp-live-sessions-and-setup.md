# Handoff: MCP live sessions and MCP-driven repo setup (2026-12-08)

Written at the end of a Claude Code cloud session (person `alok`, account `alok-pers`, surface `browser`) so another
Claude account can pick the work up. Nothing in this file is built yet: both pieces below are designs waiting on the
person's answers.

## Where things stand

Merged into `main` today (all green, not yet released; all four are listed under `## [Unreleased]` in `CHANGELOG.md`):

| PR | What |
|---|---|
| aloks-flexsin/flexsin-claude-plugins#145 | Team timesheet for site admins: `/admin/timesheets`, per-member read-only sheet (audited `timesheet.view`), CSV, MCP `team_timesheet` (`mytime.py`, `mcp_admin.py`) |
| aloks-flexsin/flexsin-claude-plugins#144 | Task side panel title no longer collapses (CSS); a changelog line was added for it |
| aloks-flexsin/flexsin-claude-plugins#146 | Site admins add a to-do to any member's list: quick-add "For" choice, MCP `add_todo` with `for`, notes start "Added by ...", audited `todo.add_for`; to-dos stay private (`todos.add_for`) |
| aloks-flexsin/flexsin-claude-plugins#147 | Project cards wrap long names and repo URLs (`min-width:0; overflow-wrap:anywhere`), `%20` shown as a space |

Admins adding *tasks* in any project needed no change: `tasks.can_assign` already lets admins assign to any developer+.

## Direction from the person

**The auto-runner plugin will be removed. Focus on the MCP server** (`auto-runner/central/mcp*.py`, `POST /mcp`).
Do not design features around plugin hooks, slash commands or `bin/` scripts.

## Design 1: live view of what each Claude session is doing (MCP only)

Goal: one live screen of every session (working / needs you / finished, not reviewed), filled in automatically, with
nothing added to prompts. Without hooks the server sees only tool calls, never prompts or reply ends. Today `/mcp` is
stateless (`mcp.py`: only `mcp_token.last_used_at`).

- **Layer 1 (recommended core, zero tokens):** on `initialize` issue an `Mcp-Session-Id` header (MCP Streamable HTTP);
  every later call updates an `mcp_session` row (person, token, clientInfo name/version, started, last call, last tool,
  claimed task). State is derived from central's own data: working on T-n (`claim_next`/`take_task` + recent calls),
  needs you (its plan in `plan_review` or a blocker it raised), finished not reviewed (`finish_task`/`record_merge` with a
  PR waiting), connected idle, stale (30 min quiet or session ended).
- **Layer 2 (optional, later):** a `session_update` tool (state + ~120-char title) and an instructions line asking Claude
  to call it at the start and end of each request. Covers chats outside tasks; costs a tool call per turn; best effort.
- **Gives up vs hooks:** no reply-finished signal for plain chat (without Layer 2), no permission-prompt signal.
- **Timesheet impact of removing the plugin:** the plugin's `usage` hook (`bin/autohook.py usage`) supplies each
  task's Claude hours and tokens. Layer 1 can replace hours (claim -> plan -> finish times per session); tokens cannot
  come from MCP except via Layer 2.
- **Slice 1 (one PR):** `Mcp-Session-Id` + `mcp_session` table (needs `python -m central init-db`; skip tracking
  gracefully until then, like `persontime._guarded`); a "Live sessions" lane on My work (owner only, sorted needs you ->
  finished -> working -> idle, stale hidden) and a site-admin view beside the Team timesheet; MCP tool `my_sessions`;
  tests through `POST /mcp` with fakes.
- **Open question for the person:** build slice 1 now, or first test with a real token whether claude.ai keeps one
  `Mcp-Session-Id` per conversation (decides whether claude.ai chats appear as separate sessions)?

## Design 2: Claude checks whether the repo is set up, then sets it up (MCP only)

Claude never sees the client's `tools/list`; it does see the server's `instructions` (`mcp.INSTRUCTIONS`, loaded once per
session), which already say "Call whoami first".

1. Instructions gain: "In a git repository, call `whoami` with `repo` = `git remote get-url origin`; if it reports setup
   missing, show the person the steps, apply them after one yes, then do what they asked."
2. `whoami` takes optional `repo`; the server matches it with `projects.repo_key` and returns a `setup` block: project,
   `ready`, missing pieces, and each piece as exact file contents or a tool call. Claude writes the files on a branch
   and opens a PR (the server cannot touch the disk).
3. Enforcement: `claim_next`, `post_plan`, `finish_task` for a repo that is not set up answer with the same steps as an
   error, so it works even when Claude skips the instruction.
4. No repo (claude.ai chat, non-git folder): no check. Ask once before writing; read-only checks need no yes.

Proposed MCP-only setup pieces (waiting for the person to confirm, add or drop):

| Piece | Where | Why |
|---|---|---|
| Project on central with this `repo_url` | server (`create_project` / `set_project_repo`) | links tasks and PRs to the repo |
| `.mcp.json` pointing at central, token from an env var | repo | teammates get the tools; no secret committed |
| Short rules section in `CLAUDE.md` (branch names, PR flow, the `work` prompt) | repo | team git rules reach every session |
| `.claude/settings.json`: `autoCompactWindow`, deny rules | repo | same behaviour for everyone |
| `.github/workflows/tests.yml` only if no CI | repo | the Supervisor merges only on a green `tests` check |

First PR once confirmed: `whoami` + `repo` + `setup` block, the instructions line, the guard on the three work tools,
tests through `POST /mcp`.

## Working notes for the next session

- Read `CLAUDE.md` first (team git rules, branch names `<user>/<account>-claude-<surface>/<type>/<brief>`, CHANGELOG
  line for any change under `auto-runner/` except README/docs, update `auto-runner/central/README.md` for central code).
- Always branch from a fresh `origin/main` (`git fetch origin main && git switch -c <branch> origin/main`); a local
  checkout may be stale.
- `gh` porcelain (`gh pr ...`) fails in cloud sessions; use `gh api repos/aloks-flexsin/flexsin-claude-plugins/...`.
- Two open PRs that both add a line under `## [Unreleased]` conflict in `CHANGELOG.md`: merge `origin/main` into the
  later branch and keep both lines.
- Tests: run only the affected files (e.g. `python -m pytest -q tests/central/test_mcp.py`); the full `tests/central`
  suite takes about 8 minutes. MCP test helpers: `tests/central/test_mcp.py` (`token`, `ok`, `refused`).
- Merge a PR you opened once its `tests` and `version` checks are green (decision record 0012); never push to `main`.
