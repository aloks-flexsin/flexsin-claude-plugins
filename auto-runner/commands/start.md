---
description: "(Being retired: use /auto-runner) The one command once you are set up - make sure this computer's runner is working (setting up first if needed), and add a task if you give one"
argument-hint: "[\"what you want built, in plain words\"]"
user-invocable: false
---

> **Being retired.** The watcher this command drives goes away in a coming release (MCP pivot, phase 3). Work from your own Claude instead: create a Claude token on central (My tokens), connect it once, then run `/loop /mcp__flexsin-central__work` in the project. Tell the person this once, then carry on below.

One command for anyone already set up on this project, or bringing an ongoing project in (central task T-39). After it,
this computer runs one always-on watcher that plans and builds tasks and also supervises (approves plans in auto mode,
merges green pull requests, deploys), so the person only uses the central site. Arguments: **$ARGUMENTS**

**Exactly `supervisor`** (kept for one release): start the supervisor-only loop in the background (Bash tool with
`run_in_background: true`): `python "${CLAUDE_PLUGIN_ROOT}/bin/autosupervisor.py" watch`, and say that the watcher now
supervises by itself, so this is no longer needed. Stop there.

Otherwise do these in order, saying one line per step; skip a step that is already done and say so.

1. **Set up first when needed.** Run `python "${CLAUDE_PLUGIN_ROOT}/bin/autocentral.py" status --project "${CLAUDE_PROJECT_DIR}"`.
   When it reports a missing connection, sign-in or project config (or `.claude/auto.json` has no `central` section),
   read `${CLAUDE_PLUGIN_ROOT}/commands/setup.md` and follow its steps 1 to 5 here, keeping every existing setting and
   workflow, then come back to step 2. When it says everything is connected, go on.
2. **Identity.** Run `python "${CLAUDE_PLUGIN_ROOT}/bin/autocentral.py" identity`. When it says there is none yet, ask
   the person once for their name and the Claude account they use (lower case, e.g. `alok` and `bhawish`), then run
   `python "${CLAUDE_PLUGIN_ROOT}/bin/autocentral.py" identity --user <name> --account <account>`. It is kept on this
   computer, so the service and new shells have it.
3. **Keep the runner working.** Run `python "${CLAUDE_PLUGIN_ROOT}/bin/autoservice.py" status --project "${CLAUDE_PROJECT_DIR}"`.
   - Running: say "the runner is already working on this computer" and start nothing else (never a second watcher).
   - Not installed or out of date (Linux, macOS, Windows): show the preview
     (`... autoservice.py install --project "${CLAUDE_PROJECT_DIR}"`) and, after one clear yes, run it again with
     `--apply`. It starts the watcher now, at sign-in and after a failure. On Linux mention once that
     `loginctl enable-linger $USER` (run by the person) keeps it going while signed out.
   - No service possible (status says "no service definition for this operating system"): start the watcher in the
     background instead (Bash tool with `run_in_background: true`):
     `python "${CLAUDE_PLUGIN_ROOT}/bin/autowatch.py" --project "${CLAUDE_PROJECT_DIR}"`, and say it stops when this
     session ends.
4. **Add the task, when one was given.** Turn the arguments into a one-line title and a short description (what, why,
   how we know it is done), write the description to `.auto/run/add-description.md`, then run
   `python "${CLAUDE_PLUGIN_ROOT}/bin/autotasks.py" add --title "<title>" --description-file .auto/run/add-description.md --project "${CLAUDE_PROJECT_DIR}"`.
   The running watcher takes it at its next poll (a few minutes at most). With no arguments, skip this step: the watcher
   takes the person's tasks and the pool's from central.
5. **Finish** in at most three lines: the runner is working (service or background), what was added (its T-N), and that
   everything else happens on the central site (My work, the board); `/auto-runner:stop` stops it cleanly and
   `/auto-runner:status` shows where things stand.

The watcher supervises every `watch.supervise_minutes` (default 15): there is no separate supervisor to start.
Without a service and without a background process, `/loop 15m /auto-runner:tick` keeps work moving from this session.
Never print or ask for a token.
