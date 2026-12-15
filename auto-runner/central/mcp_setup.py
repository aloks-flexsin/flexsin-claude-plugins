"""Is this repository set up to work with central? Claude checks through MCP, then sets it up (central task T-58,
design 2 of the 2026-12-08 handoff; no plugin, no hooks).

The server's instructions ask Claude, in a git repository, to call `whoami` with `repo` (the output of
`git remote get-url origin`). `whoami` then adds a `setup` block: the central project matched by `projects.repo_key`,
whether the repository is `ready`, what is `missing`, and each piece as an exact tool call (on the server) or exact
file contents (in the repository). The server cannot see the checkout, so a repository piece is `ok` only once someone
confirmed it with `confirm_setup` at the current SETUP_VERSION; until then it is `check`: Claude looks at its checkout
with the piece's `check` and writes what is missing, on a branch with a pull request, after one yes from the person.

The pieces (SETUP_VERSION 4; version 1 put an `Authorization: Bearer ${CENTRAL_MCP_TOKEN}` header in `.mcp.json`, which
turns off the OAuth sign-in and fails wherever the variable is not set; version 2 did not look for deny rules that block
the work flow, such as the blanket `Bash(git push:*)` the runner's own setup wrote before 0.14.0; version 3 did not look
for a blanket `git remote` deny, which blocks `git remote get-url origin`, the way a session finds its central project):

| id | where | what |
|---|---|---|
| project | server | a central project with this repository address (`create_project` / `set_project_repo`) |
| mcp_json | repo | `.mcp.json` names the `flexsin-central` server by URL only: each person signs in once through central's OAuth (`oauth.py`), so no token or variable is needed |
| claude_md | repo | a short rules section in `CLAUDE.md` (branch names, pull request flow, the `work` prompt) |
| settings | repo | `.claude/settings.json` sets `autoCompactWindow` and the deny rules (merged into what is there), and has none of the BLOCKING rules (a blanket deny of `git push`, `gh` or `git remote`), which stop a session from finding its central project, pushing its branch or opening its pull request |
| ci | repo | `.github/workflows/tests.yml` with a job named `tests`, only when the repository has no CI |

One more piece is recommended, not required (it never blocks `claim_next`, so SETUP_VERSION stays 4):

| id | where | what |
|---|---|---|
| agents | repo | `.claude/agents/developer.md` (Sonnet, writes the code), `docs-researcher.md` (Haiku, looks up docs) and `Explore.md` (Haiku, read-only search, overriding the built-in Explore that would run on the main model): the main session on Opus plans and delegates, the cheaper models do the bulk work. A subagent's own `model` field wins over the main session's model, unless `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` is set |
| plugin | repo | `.claude/settings.json` declares the `flexsin-claude-plugins` marketplace with `autoUpdate: true` and enables `auto-runner@flexsin-claude-plugins`, so the plugin is installed for everyone who opens the project and updated at each release |

Each is listed in the block's `recommended` until `confirm_setup` is called with `recommended: ["agents"]` (or `"plugin"`) (present in the
checkout or in the pull request) or `declined: ["agents"]` (the person said no; nothing is written). Each confirmation
carries the earlier answers forward, so the latest one holds them all. In an auto-mode project the
recommended pieces are applied without asking (also when the project is already set up); in a manual one they are
offered once.

`confirm_setup` records an audit row `project.setup` (version, pieces, pull request; no new table, so nothing waits
for `init-db`). `claim_next`, `post_plan` and `finish_task` (except a `stopped` report, so work can always be handed
back) refuse in a project with a repository address that is not confirmed at SETUP_VERSION, with the same setup
block, so the check holds even when Claude skips the instruction. A project without a repository address, and a chat
outside any repository, are never checked.
"""
import json

from . import audit, projects, sessions, tasks
from .mcp import ToolError, _audit, _compact, endpoint_url, tool

SETUP_VERSION = 4          # 4: no blanket git remote deny; 3: settings has no BLOCKING rule; 2: .mcp.json signs in
                           # through OAuth (1 had a token header)
CLAUDE_MD_VERSION = 3      # 3 adds the workflow bullet; setup versions 3 and 4 did not change the section
ACTION = "project.setup"
SERVER = "flexsin-central"
MARKER = "<!-- flexsin-central setup v%d -->" % CLAUDE_MD_VERSION
AUTO_COMPACT = 400_000
DENY = ["Bash(git push --force:*)", "Bash(git push -f:*)", "Bash(git push --force-with-lease:*)",
        "Bash(git push origin main:*)", "Bash(git reset --hard:*)", "Bash(git clean:*)",
        "Bash(git remote add:*)", "Bash(git remote set-url:*)", "Bash(git remote remove:*)",
        "Read(./.env)", "Read(./.env.*)"]
# Deny rules that block the work flow: reading the origin URL (`git remote get-url origin`, how a session finds its
# central project), pushing the session's branch and opening its pull request. The runner blocks push for its own
# agents with --disallowedTools whatever the settings say (0.14.0), so none of these protects anything the runner needs;
# DENY keeps the narrow rules (no force push, no push to main, no remote changes).
BLOCKING = ["Bash(git push:*)", "Bash(git push)", "Bash(git push *)", "PowerShell(git push:*)", "Bash(git:*)",
            "Bash(gh:*)", "Bash(gh pr:*)", "Bash(gh pr create:*)", "Bash(git remote:*)", "Bash(git remote)",
            "Bash(git remote *)", "PowerShell(git remote:*)"]
REPO_PIECES = ("mcp_json", "claude_md", "settings", "ci")
PIECES = ("project",) + REPO_PIECES
MAX_PR = 500

_APPLY = ("run each server piece's tool call; for each repository piece whose check fails, write its contents on a "
          "new branch from the latest base (merge into a file that exists, never drop what is there), commit, push "
          "and open a pull request. %d. Call confirm_setup with repo_url, the ids of the pieces now present (in the "
          "checkout or that pull request) and pr_url. %d. Then do what the person asked.")
STEPS = ("1. Show the person what is missing (each piece below) and ask once whether to set it up; read-only checks "
         "need no yes. 2. After a yes: " + _APPLY % (3, 4))
STEPS_AUTO = ("1. Apply the missing pieces without asking (decision record 0012): read-only checks need no yes, and "
              "repository pieces go through a pull request, which is the review. 2. " + _APPLY % (3, 4))


def steps_for(project):
    """What a client does with the missing pieces: apply them in an auto-mode project, ask once in a manual one."""
    return STEPS_AUTO if projects.autonomy(project) == "auto" else STEPS


CLAUDE_MD = MARKER + """
## Working with Flexsin central

Tasks for this repository live on Flexsin central (project `{slug}`), through the `flexsin-central` MCP server in
`.mcp.json`. Each person signs in once with their central account when Claude asks (OAuth); no token goes in the
repository or the environment.

- Branch names: `<user>/<account>-claude-<surface>/<type>/<brief>`, type one of feat, fix, hot-fix, chore, docs,
  refactor, test (surface: browser, desktop or cli).
- Every request gets a new branch from the latest base: `git fetch origin main`, then `git switch -c <branch> origin/main`.
- Commit, push and open a pull request to `main`. Never push to `main`, never force-push.
- A pull request is merged once its `tests` check is green, unless the project or the task is in manual mode (then a
  person merges).
- To work on central tasks, follow the `work` prompt (`/mcp__flexsin-central__work`): claim_next, post_plan,
  renew_claim, finish_task.
- A workflow (Claude Code's Workflow tool) is only for a plan with a `## Workflow plan`: subagents never push, merge or
  call central's tools, writing stages use worktree isolation, and you renew the claim between stages.
"""

AGENTS = "agents"
PLUGIN = "plugin"
RECOMMENDED = (AGENTS, PLUGIN)
PLUGIN_SETTINGS = {
    "extraKnownMarketplaces": {"flexsin-claude-plugins": {
        "source": {"source": "github", "repo": "aloks-flexsin/flexsin-claude-plugins"}, "autoUpdate": True}},
    "enabledPlugins": {"auto-runner@flexsin-claude-plugins": True}}
AGENT_FILES = {
    ".claude/agents/developer.md": """---
name: developer
description: Implements code changes from a clear plan. Use proactively for writing, editing and refactoring code once the approach is decided.
model: sonnet
---
You are the implementation engineer. Follow the plan you are given exactly, make the edits, run the tests the change
can affect, and report what changed and anything that failed. Never push, merge or call central's tools.
""",
    ".claude/agents/docs-researcher.md": """---
name: docs-researcher
description: Looks up library and API documentation and returns a concise summary. Use proactively for any docs lookup.
tools: Read, Grep, Glob, WebFetch, WebSearch
model: haiku
---
Find the relevant docs, then return only the facts, signatures and examples needed. Keep it short. Say what you could
not verify.
""",
    ".claude/agents/Explore.md": """---
name: Explore
description: Read-only search of the codebase: finds files, symbols and usages and reports where things are. Use proactively for any broad search.
tools: Read, Grep, Glob
model: haiku
---
Search the code for what you are asked and report file paths with line numbers and a one-line reason each. Change
nothing. Keep the report short.
""",
}

CI = """name: tests
on:
  pull_request:
  push:
    branches: [main]
jobs:
  tests:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      # set up the repository's language here, then run its tests:
      - name: Run the tests
        run: <the repository's test command>
"""


def confirmation(db, project):
    """The latest `confirm_setup` of the project at SETUP_VERSION -> {at, by, pr_url, pieces, recommended, declined},
    or None. Each confirmation carries forward the recommended pieces confirmed or declined before it, so the latest
    one holds them all."""
    for row in db.query("SELECT a.at, a.detail, c.email FROM audit a LEFT JOIN account c ON c.id = a.account_id"
                        " WHERE a.project_id = ? AND a.action = ? ORDER BY a.at DESC, a.id DESC LIMIT 5",
                        (project["id"], ACTION)):
        try:
            detail = json.loads(row["detail"] or "{}")
        except ValueError:
            continue
        if detail.get("version") == SETUP_VERSION:
            return _compact({"at": row["at"], "by": row["email"], "pr_url": detail.get("pr_url"),
                             "pieces": detail.get("pieces"),
                             "recommended": sorted(r for r in detail.get("recommended") or [] if r in RECOMMENDED),
                             "declined": sorted(r for r in detail.get("declined") or [] if r in RECOMMENDED)})
    return None


def _recommended_pieces(confirmed):
    """The recommended pieces neither confirmed nor declined (all of them when the repository is not confirmed)."""
    done = set((confirmed or {}).get("recommended") or []) | set((confirmed or {}).get("declined") or [])
    out = []
    if AGENTS not in done:
        out.append({"id": AGENTS, "where": "repo", "status": "check", "optional": True,
                    "check": "each file under files exists in .claude/agents/ (a project may keep its own versions: "
                             "then this piece is present and nothing is written)",
                    "files": [{"path": path, "content": text} for path, text in AGENT_FILES.items()],
                    "note": "recommended, not required: ask the person once; on a no, write nothing and call "
                            "confirm_setup with declined: [\"agents\"] so it is not offered again. The main session plans on its own model (Opus) and delegates to these "
                            "subagents, which run on cheaper models; never set CLAUDE_CODE_SUBAGENT_MODEL_FORCE "
                            "(it makes Claude Code ignore their model field). Add them in the same pull request as "
                            "the required pieces, or in their own"})
    if PLUGIN not in done:
        out.append({"id": PLUGIN, "where": "repo", "status": "check", "optional": True,
                    "check": ".claude/settings.json has extraKnownMarketplaces.flexsin-claude-plugins with "
                             "autoUpdate true and enabledPlugins[\"auto-runner@flexsin-claude-plugins\"] true",
                    "file": ".claude/settings.json", "merge": PLUGIN_SETTINGS,
                    "note": "recommended, not required: it installs the auto-runner plugin for everyone who opens the "
                            "project and keeps it up to date at each release. Merge into the file (never drop what is "
                            "there). In an auto-mode project apply it with the other pieces, without asking; in a "
                            "manual one ask once, and on a no write nothing and call confirm_setup with declined: "
                            "[\"plugin\"]"})
    return out


def _project_piece(ctx, key, url, project):
    piece = {"id": "project", "where": "server"}
    if project is not None:
        return dict(piece, status="ok", project=project["slug"])
    slug = projects.slug_from_repo(url) or "project"
    if projects.creates_projects(ctx.db, ctx.account):
        return dict(piece, status="missing",
                    tool={"name": "create_project", "arguments": {"slug": slug, "name": slug, "repo_url": url}},
                    note="or, when the project already exists on central without this address, set_project_repo "
                         "with its slug (project owners)")
    return dict(piece, status="missing",
                note="no central project for %s that you are a member of: ask a site admin or a Delivery Manager to "
                     "create one with repo_url %s, or a project owner to add you or to set this address with "
                     "set_project_repo" % (key, url))


def _repo_pieces(slug, ok):
    status = "ok" if ok else "check"
    mcp_json = {"mcpServers": {SERVER: {"type": "http", "url": endpoint_url()}}}
    return [
        {"id": "mcp_json", "where": "repo", "status": status, "path": ".mcp.json",
         "check": "the file's mcpServers has %r with this url and no headers" % SERVER,
         "merge": mcp_json,
         "note": "keep the other servers; remove any headers from %r (an Authorization header turns off the OAuth "
                 "sign-in); never write a token into the file" % SERVER},
        {"id": "claude_md", "where": "repo", "status": status, "path": "CLAUDE.md",
         "check": "the file contains the line " + MARKER,
         "append": CLAUDE_MD.format(slug=slug or "<project>"),
         "note": "replace an older '<!-- flexsin-central setup v...' section with this one, or add it at the end "
                 "(create the file if there is none); use the repository's default branch in place of main"},
        {"id": "settings", "where": "repo", "status": status, "path": ".claude/settings.json",
         "check": "the file sets autoCompactWindow, permissions.deny has every rule below, and permissions.deny has "
                  "none of the rules under remove",
         "merge": {"autoCompactWindow": AUTO_COMPACT, "permissions": {"deny": DENY}},
         "remove": {"permissions": {"deny": BLOCKING}},
         "note": "keep every other key and rule already there; add only what is missing; a different autoCompactWindow "
                 "stays. Take out each rule under remove: it blocks reading the origin URL, pushing the branch or opening the pull request (the runner blocks push for its own agents itself, and the narrow rules "
                 "above still refuse force pushes, pushes to main and changing remotes). Say which you took out in the "
                 "pull request"},
        {"id": "ci", "where": "repo", "status": status, "path": ".github/workflows/tests.yml",
         "check": "the repository already runs its tests in CI (.github/workflows, .gitlab-ci.yml, "
                  "bitbucket-pipelines.yml, ...): then this piece is present and nothing is written",
         "content": CI,
         "note": "only when the repository has no CI; replace the run line with its real test command and set up its "
                 "language; keep the job name tests (the merge waits for that check)"},
    ]


def _find(ctx, url):
    """-> (repo key, the project the person is a member of or None); ToolError when `url` is not a repository address."""
    key = projects.repo_key(url or "")
    if key is None:
        raise ToolError("repo must be a repository address: the output of `git remote get-url origin`")
    project = projects.get_by_repo_key(ctx.db, key)
    if project is not None and projects.effective_role(ctx.db, project, ctx.account) is None:
        project = None
    return key, project


def block(ctx, url, key=None, project=None):
    """The `setup` block whoami adds for the repository at `url`."""
    if key is None:
        key, project = _find(ctx, url)
    confirmed = confirmation(ctx.db, project) if project is not None else None
    pieces = [_project_piece(ctx, key, url, project)] + _repo_pieces(project and project["slug"], confirmed is not None)
    missing = [p["id"] for p in pieces if p["status"] != "ok"]
    out = {"repo": key, "version": SETUP_VERSION, "project": project and project["slug"], "ready": not missing,
           "missing": missing, "confirmed": confirmed, "recommended": _recommended_pieces(confirmed)}
    if missing:
        out.update(steps=steps_for(project), pieces=[p for p in pieces if p["status"] != "ok"])
    else:
        out["next"] = "set up: nothing to do; carry on with what the person asked"
        if out["recommended"]:
            out["next"] += (" (apply the recommended pieces in their own pull request without asking, then call "
                            "confirm_setup with recommended)" if projects.autonomy(project) == "auto" else
                            " (the recommended pieces are optional: offer them once)")
    return _compact(out)


def require_ready(ctx, project):
    """Refuse a work tool in a project whose repository is not confirmed set up (no check without a repository)."""
    if not project.get("repo_key") or confirmation(ctx.db, project) is not None:
        return
    found = block(ctx, project["repo_url"] or project["repo_key"], project["repo_key"], project)
    raise ToolError("this repository is not set up to work with central yet (setup version %d). Set it up first, then "
                    "call this again: %s" % (SETUP_VERSION, json.dumps(found, ensure_ascii=False, separators=(",", ":"))))


@tool("confirm_setup", "Record that this repository is set up to work with central, once the pieces whoami's setup "
      "block listed are present in the checkout or in an open pull request. Developers and above.",
      {"repo_url": {"type": "string", "description": "the output of `git remote get-url origin`"},
       "pieces": {"type": "array", "items": {"type": "string", "enum": list(REPO_PIECES)},
                  "description": "the repository pieces now present: %s" % ", ".join(REPO_PIECES)},
       "recommended": {"type": "array", "items": {"type": "string", "enum": list(RECOMMENDED)},
                       "description": "the recommended pieces now present (%s)" % ", ".join(RECOMMENDED)},
       "declined": {"type": "array", "items": {"type": "string", "enum": list(RECOMMENDED)},
                    "description": "the recommended pieces the person said no to: they are not offered again"},
       "pr_url": {"type": "string", "description": "the pull request that adds them, when there is one"}},
      ["repo_url", "pieces"], level="write")
def t_confirm_setup(ctx, args):
    key, project = _find(ctx, args["repo_url"])
    if project is None:
        raise ToolError("no central project for %s that you are a member of: set up the project piece first "
                        "(whoami with repo shows how)" % key)
    if not tasks._can_run(ctx.db, project, ctx.account):
        raise ToolError("only developers and above set up a repository in this project")
    given = args["pieces"]
    unknown = sorted({p for p in given if p not in REPO_PIECES}, key=str)
    if unknown:
        raise ToolError("unknown pieces: %s (the pieces are %s)" % (", ".join(map(str, unknown)), ", ".join(REPO_PIECES)))
    absent = [p for p in REPO_PIECES if p not in given]
    if absent:
        raise ToolError("not set up yet: %s is still missing; add it, then confirm again" % ", ".join(absent))
    extra, declined = args.get("recommended") or [], args.get("declined") or []
    bad = sorted({r for r in extra + declined if r not in RECOMMENDED}, key=str)
    if bad:
        raise ToolError("unknown recommended pieces: %s (they are %s)" % (", ".join(map(str, bad)), ", ".join(RECOMMENDED)))
    if set(extra) & set(declined):
        raise ToolError("a recommended piece is either present (recommended) or declined, not both")
    # carry the earlier answers forward, so the latest confirmation holds them all; a piece added later wins over a no
    before = confirmation(ctx.db, project) or {}
    extra = set(extra) | set(before.get("recommended") or [])
    declined = (set(declined) | set(before.get("declined") or [])) - extra
    pr_url = (args.get("pr_url") or "").strip()[:MAX_PR] or None
    audit.record(ctx.db, ACTION, sessions.iso(ctx.moment), account_id=ctx.account["id"], project_id=project["id"],
                 detail=_compact({"version": SETUP_VERSION, "pieces": list(REPO_PIECES), "pr_url": pr_url,
                                  "recommended": sorted(extra), "declined": sorted(declined), "repo": key,
                                  "via": "mcp"}))
    ctx.db.commit()
    _audit(ctx, "confirm_setup", project=project, version=SETUP_VERSION)
    return block(ctx, args["repo_url"], key, project)

