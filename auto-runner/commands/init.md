---
description: "(Old name, kept one release: use /auto-runner:setup) Set this project up for unattended runs (preview first, then apply after you agree)"
argument-hint: "[--central-url URL | --local] [--central-project SLUG] [--token-env NAME] [--with-rules]"
user-invocable: false
---

Set up the auto-runner for this project. The central service is the default: blockers are raised and answered there.

1. Unless `$ARGUMENTS` already holds `--central-url` or `--local`, ask the user for:
   - the central service's address (for Flexsin: `https://auto-runner-central.vercel.app`). Do not ask for the project's
     slug: init reads it from this folder's `origin`, and the service confirms it. Only pass `--central-project` when the
     user gives one; or
   - whether to keep this project local instead (`--local`: blockers are answered on this machine only).
   Do not pick for them. Never ask for the token itself and never put a token on a command line or in a file.
2. Run the preview. It writes nothing:

   `python "${CLAUDE_PLUGIN_ROOT}/bin/auto_init.py" --project "${CLAUDE_PROJECT_DIR}" <the central options or --local> $ARGUMENTS`

3. Show the user the preview in plain words: the test command it detected (or that none was found, which means every result will be
   marked "unverified: no tests"), the deny rules, the auto-compact limit (`autoCompactWindow`) and the plugin entries (`extraKnownMarketplaces`, `enabledPlugins`) it would add to `.claude/settings.json`, the files it would create, the `central`
   section, and anything it found and will leave alone. For the token, people sign in with `/auto-runner:central` (a
   personal token; nothing to copy); the project-token variable it names (default `AUTO_RUNNER_TOKEN_<SLUG>`) is only for
   machines nobody signs in on.
   When it lists steps to connect to the central service, give them to the user as they are: what to create on the site, and the
   PowerShell line that stores the token without echoing it. The user runs that line themselves, then restarts Claude Code.
   When it says `AUTO_RUNNER_USER` or `AUTO_RUNNER_ACCOUNT` is not set, explain that run branches are
   `<user>/<account>-claude-auto-runner/<type>/<brief>` and ask the user to set both (their username and the Claude account they
   run it with) with the PowerShell line shown; never set or guess them for the user.
4. If the preview says REFUSED, explain why (for example: this folder's `origin` is not the project's repository, or the token is
   another project's) and stop. Do not work around it.
5. Ask whether to apply. Only after a clear yes, run the same command with `--apply` added (and `--surface desktop` or
   `--surface browser` when this session is not the CLI), and report what was written. `--apply` then commits exactly the
   files setup wrote (never `.auto/` files or anything else that was uncommitted): on the base branch it first creates
   `<user>/<account>-claude-<surface>/chore/auto-runner-setup` (with `-YYYYMMDD` when that name is taken), on another
   branch it commits there. Tell the user to push that branch and open a pull request to the base branch (it never pushes
   itself). When it prints "Not committed" (no identity, a target file already had uncommitted edits, no commits yet,
   detached HEAD, or `--no-commit`), show the reason and the commands it printed; never commit the person's own edits.
6. Tell the user that `--remove` previews what init added and `--remove --apply` takes away only that.

Do not edit `.claude/settings.json` or any other file by hand as part of this command.
