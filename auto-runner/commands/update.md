---
description: Update the auto-runner plugin to the newest version from its marketplace (check first, then apply; /auto-runner update does it without a second question)
user-invocable: false
---

Update the installed auto-runner plugin.

1. Run the check. It refreshes the marketplace's catalogue and installs nothing:

   `python "${CLAUDE_PLUGIN_ROOT}/bin/autoupdate.py" check`

2. Tell the user the installed and the available version. If it is up to date, say so and stop. Otherwise summarise the
   changelog entries it printed in plain words (what is new, what is fixed, anything marked breaking).
3. Install it (no second question: the person asked for the update). Run:

   `python "${CLAUDE_PLUGIN_ROOT}/bin/autoupdate.py" apply`

   and report the old and new version it prints.
4. Tell the user to run `/reload-plugins` (or restart Claude) so the new version is loaded; until then this session keeps the old one.
   If a project needs anything new from the update (new deny rules or config keys), `/auto-runner:init` previews it there.
   A project whose watcher runs as a service (`autoservice.py status` says installed) still points at the old version's
   folder: after the restart, run `/auto-runner:setup` there (its "Keep the watcher running" step reinstalls the file).

If either step prints "update not done", show its message; it names the commands to run by hand. Do not edit Claude's plugin
files or settings by hand as part of this command.
