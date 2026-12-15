---
description: "(Being retired: use /auto-runner) Stop this computer's runner, watcher or supervisor loop cleanly (between steps, nothing is lost)"
user-invocable: false
---

> **Being retired.** The watcher this command drives goes away in a coming release (MCP pivot, phase 3). Work from your own Claude instead: create a Claude token on central (My tokens), connect it once, then run `/loop /mcp__flexsin-central__work` in the project. Tell the person this once, then carry on below.

Create the STOP file in this project: `.auto/STOP` (an empty file; use the Write tool with no content). The runner, the
watcher and `autosupervisor.py watch` started from this folder all check it between steps and stop cleanly; work in
progress stays on its branch, already pushed.

Then say in one line what was stopped and that deleting `.auto/STOP` is needed before `/auto-runner:start` starts again.
If the user runs `/loop 15m /auto-runner:tick`, tell them to end that loop too.
If `python "${CLAUDE_PLUGIN_ROOT}/bin/autoservice.py" status --project "${CLAUDE_PROJECT_DIR}"` says the watch service is
installed, the watcher stops cleanly and the service does not start it again (a clean stop is not a failure); to start
it again later, delete `.auto/STOP` and run `systemctl --user restart <name>` (Linux) or log out and in (macOS), or
`autoservice.py remove --apply` to take the service away for good.
