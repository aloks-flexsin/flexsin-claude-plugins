---
description: "Set up or check everything auto-runner needs here: sign-in, config, identity, sandbox, CI, deploy (preview first)"
argument-hint: "[check] | [<slug> to clone a project]"
user-invocable: false
---

One guided setup (decision record 0012). It replaces `init`, `setup` (capabilities), `central`, `join` and `doctor`;
each part previews first and changes nothing until the user agrees. Arguments: **$ARGUMENTS**

**`check`**: read-only. Run each check below, change nothing, and finish with one list: what is ready, what is missing
and the command that fixes it.
**A project slug** (for example `acme-web`): clone that project and set it up: read
`${CLAUDE_PLUGIN_ROOT}/commands/join.md` and follow it with these arguments, then continue at step 3.
**Nothing**: go through the steps in order. Skip a step that is already done, and say so in one line.

1. **Sign-in and the central service.** Read `${CLAUDE_PLUGIN_ROOT}/commands/central.md` and follow it (status check,
   device sign-in, connect this project). Stop before its optional watch-mode step: step 6 below starts the runner.
   With `check`: run only `python "${CLAUDE_PLUGIN_ROOT}/bin/autocentral.py" status --project "${CLAUDE_PROJECT_DIR}"`.
2. **This project's config.** Read `${CLAUDE_PLUGIN_ROOT}/commands/init.md` and follow it. Its preview includes the deny
   rules, `.claude/auto.json` (a new one turns the changelog on), the queue and, when the project has no CI workflow,
   `.github/workflows/tests.yml`. With `check`: run the preview only, never `--apply`. After `--apply`, setup's files are
   committed on its own branch (`<user>/<account>-claude-<surface>/chore/auto-runner-setup` when on the base branch):
   push that branch and open the pull request to the base branch (or ask the person to); it is never pushed for you.
3. **Identity.** Run `python "${CLAUDE_PLUGIN_ROOT}/bin/autocentral.py" identity`. When there is none (neither
   `AUTO_RUNNER_USER` and `AUTO_RUNNER_ACCOUNT` nor a saved one), ask the person once for their name and the Claude
   account they use (lower case, e.g. `alok` and `bhawish`) and run `... autocentral.py identity --user <name> --account
   <account>`: it is kept on this computer (`identity.json` beside the sign-in), so branches, commits and the service
   have it. Never guess a value.
4. **Capabilities** (browser acceptance, changelog, doc checks): run
   `python "${CLAUDE_PLUGIN_ROOT}/bin/autosetup.py" doctor --project "${CLAUDE_PROJECT_DIR}"`. If something is missing
   and this is not `check`, read `${CLAUDE_PLUGIN_ROOT}/docs/steps/capabilities.md` and follow it.
5. **Sandbox.** Run `python "${CLAUDE_PLUGIN_ROOT}/bin/auto_run.py" --project "${CLAUDE_PROJECT_DIR}" --dry-run` and
   report its sandbox line. Item agents run in Claude Code's sandbox where it works (macOS, Linux, WSL2); on native
   Windows say that WSL is needed for it.
6. **Start the runner** (Linux, macOS and Windows). Run
   `python "${CLAUDE_PLUGIN_ROOT}/bin/autoservice.py" status --project "${CLAUDE_PROJECT_DIR}"`. When it says "not
   installed" or "out of date" and this is not `check`, show the preview (`... install --project "${CLAUDE_PROJECT_DIR}"`)
   and, after one clear yes, run it again with `--apply`: it starts the watcher now, at sign-in and again after a failure
   (never after a clean stop). The watcher plans and builds tasks and also supervises (decides plans in auto mode, merges
   green pull requests, deploys) every `watch.supervise_minutes`, so nothing else needs starting. Mention
   `loginctl enable-linger $USER` (Linux, run by the person) to keep it running while signed out. On Windows it is a
   scheduled task (no WSL needed for the watcher): say that it starts when the person signs in to Windows and runs only
   while they are signed in.
7. **Deploy.** Say whether `.claude/auto.json` has a `deploy` section. Without one, nothing is deployed after a merge;
   offer to add `command`, `smoke_url` and `rollback_command` (never a secret: those come from the environment) and add
   them only after a clear yes, on a branch, like any change.
8. Finish in at most three lines: the runner is working on this computer (or what is still missing, with the one
   command that fixes it); add work on the central site or with `/auto-runner:start "what you want"`; `/auto-runner:stop`
   stops it cleanly.

Never print or ask for a token, and never remove a deny rule.
