# Changelog

All notable changes to this project are written here (Keep a Changelog).

## [Unreleased]
### Changed
- The product is now called "Central: Auto-Runner" (decision record 0021), with a new logo, a new public website and 3D scene, and navy and blue colours in the signed-in app. Commands, the `flexsin-central` MCP key, addresses and settings are unchanged; a connected app may show the old name until it is reconnected.
### Fixed
- Central: the Gemini app could not connect to the MCP server ("The Google redirect URL was rejected"), because it registers six redirect addresses at once and central took at most five; it now takes ten.
- Central: Allow on the "Connect an app" page did nothing for the Gemini app, because the browser blocked the second redirect after the form; the answer is now a page that goes back to the app.

## [0.51.0] - 2026-12-29
### Changed
- Workflows and ultracode mode are never suggested any more (decision records 0017 and 0018, amended): the work rules, plan template, planner prompt and `/auto-runner:auto` tell a session to use one only when the person asked for it in their own words, and the shipped workflows refuse to start when a run needs more than 40 agents.
### Fixed
- The plan gate read `1,000` agents as 1 and let the plan under the auto-mode cap; figures with a thousands separator or a `k` now count in full.
- The unattended runner: a plan's workflow Budget no longer raises or lowers what an item may spend; the run's own `--max-budget-usd` applies, never above `workflows.max_usd`.
- Central: a note (such as a pasted requirements document) was invisible on the project's Knowledge page, in "Brief as markdown" and in `project_brief`; they now show a Notes section with each note's title and a one-line snippet, newest first, and `get_knowledge` or the entry page still gives the whole text.
- Central: `whoami` (and `list_workspaces`, the workspace admin pages) failed with "internal error" for site admins on Postgres, because the workspace project count put a placeholder inside `GROUP BY`; the count now groups by the column.
### Added
- A hook stops sessions from force-pushing, deleting branches or changing GitHub rulesets (decision record 0020). On in every project with a `.claude/auto.json`; `"safety": {"git_guard": false}` turns it off. A person can still run the command themselves.
- Central: invite links are also emailed to the person when an SMTP server is set up (`CENTRAL_SMTP_*`, decision record 0019); off by default, and the link is still shown once.
- The unattended runner can run the shipped workflows (decision record 0018), off by default: a `workflows` config section, used per item only when its approved plan has a real `## Workflow plan` within the caps; allow rules `Workflow(auto-runner:<name>)`, a wall-clock timeout handled like a budget stop, the central claim renewed while the agent runs, and a `workflow_stage` event.
- Workflows for central tasks (decision record 0017): a plan may carry an optional `## Workflow plan` section (`No workflow.` or Stages, Pattern, Agents, Models, Writes, Budget); the plan gate checks it (a writing stage needs worktree isolation; in auto mode more than 40 agents or 15 USD waits for a person), the work rules gain a "Workflows" block and the CLAUDE.md setup block (now version 3) a bullet; the unattended runner is unchanged.
- Three vetted workflows ship in `auto-runner/workflows/` (`/auto-runner:understand`, `implement`, `verify`): read-only fan-out into a map, each approved slice built in its own worktree, and read-only adversarial review of the diff, each prompt carrying the guard rails (no push, no merge, no central tools).
### Fixed
- Central: a project owner or workspace admin can no longer take over a pending invitee of another workspace by adding the same email (only the platform admin, or a workspace holding the person alone, gets a link); a repository clash no longer names another workspace's project; the timesheet, live sessions and push notifications now respect a left or disabled workspace.

## [0.50.0] - 2026-12-15
### Added
- Central: invite requests (decision record 0016): a public `/request-invite` form (honeypot, rate limit, one generic thank-you) and `/admin/invite-requests` where a platform admin approves into a workspace or as a personal account, or declines, plus `list_invite_requests` and `decide_invite_request`; approving an existing account never resets its password.
- Central: workspaces (decision record 0016): every project belongs to a workspace and people see only the projects of their own, with `/admin/workspaces` and `/workspaces/<slug>` to manage them, admin-created personal accounts with a personal workspace (`create_personal_account`), and `list_workspaces`; run `python -m central init-db` to create the default workspace.
- Central: the public Cairnwright website (decision record 0016): `/` shows a night-trail page with a three.js scene (five stations, real HTML, inline-SVG fallback, reduced-motion still frames) to anyone not signed in, with its own stylesheet, a year-long cache for its versioned files and `robots.txt`; the build is in `auto-runner/central/site-src`.
- One entry point: `/auto-runner <anything>` (or just "pick up a task") routes a task, a status question, a blocker or a stop through central, builds each task in its own git worktree and asks for no approval on routine steps; the other 18 commands are hidden from the `/` menu, the hook points to `/auto-runner` (and `/auto-runner allow edits` is the edit-guard escape), plugin updates are automatic (`autoUpdate` on the marketplace here, and a recommended `plugin` setup piece for every project set up through central), and in an auto-mode project central's setup block tells clients to apply the missing pieces instead of asking first.
- Central: the MCP setup block recommends project subagents for model routing (`developer` on Sonnet, `docs-researcher` and a read-only `Explore` on Haiku), so an Opus session delegates the bulk work to cheaper models; optional, never blocks work, and a person's no is remembered.
### Changed
- Central: the product is now called Cairnwright in what people see (page titles, the top-bar wordmark, the OAuth consent page, the MCP `serverInfo.title`, the push default title) and has a new logo; the plugin id `auto-runner`, the `/auto-runner:*` commands, the MCP key `flexsin-central`, cookies, variables and the deploy host are unchanged (decision record 0016).

## [0.49.0] - 2026-12-14
### Added
- Central: an intake stage (decision record 0015): the `intake` prompt audits a project's requirements and specifications into a register with IDs and findings, open questions become blockers, a baseline is approved (at once in auto mode, by a manager in manual mode) with change requests for later edits, plans then trace each item to requirements, a new Requirements tab shows the register, baselines and coverage, and `propose_backlog` turns the baseline into traced, ordered tasks.
- Central: sessions are guided and held to engineering quality: new principles for backend conditions and UI use, two new plan sections the plan gate requires, new spec-reviewer findings, and `finish_task` needs a work review and refuses `done` over an open critical finding.

## [0.48.0] - 2026-12-11
### Added
- Central: My work, Now and My to-dos use the board's icons and sizes: icons in section headings and before priorities, and sprite icons instead of emoji for estimates, repeats, checklists, outputs and the drag handle.
### Fixed
- Central: accessibility and phone pass: a skip link on every page, focus rings on menus, Tab stays in the open phone menu, text colours meet WCAG AA in both themes, the task page's steps wrap on a phone and the Now chip menus stay on screen.

## [0.47.0] - 2026-12-11
### Added
- Central: the board reloads in place when you filter, group or search (grey placeholder cards meanwhile), has keyboard shortcuts (c, /, j, k, Enter, ?), says what goes in each empty column, and shows "no runner watching" once above the columns instead of on every card.

## [0.46.0] - 2026-12-11
### Added
- Central: edit a task from its board card: rename it with the pencil, or change its priority, due date or assignee from small pickers. A message offers Undo for the title, priority and due date; giving a task to someone else asks first.

## [0.45.0] - 2026-12-11
### Added
- Central: the board's toolbar is one row (search, people as avatar chips, a Filter menu, Group by), the board can be split into swimlanes by assignee, priority or label (remembered), a card dragged to another priority lane (or moved with Alt+Up/Down) saves its new priority, and a column with more than 50 cards links the rest to the list.

## [0.44.0] - 2026-12-11
### Fixed
- When the suite stays red after the automatic fix rounds, the blocker quotes the test output as plain text without terminal colour codes, and central shows such questions cleanly (including ones already stored); a long question wraps and is cut to three lines on My work.
### Added
- Central: every project page has the same head and a row of tabs (Board, Blockers, Runs, Knowledge, Report, Timesheet for managers, Settings) with counts of open tasks, waiting blockers and live runs, in place of the row of buttons. A menu button folds the sidebar to a strip of icons (remembered across visits) and opens it as a slide-in menu on a phone.

## [0.43.0] - 2026-12-11
### Added
- Central: the Now page has a Full screen mode (day bar button or the F key): no menus, the day fills the window, Esc leaves it.
- Central: compact task cards on the project board: the title (two lines at most), labels and estimate, then a footer with the number, a priority icon, the status, the run's PR and runner as icons, and the assignee's avatar. Columns scroll on their own under a sticky heading. The avatar's tooltip names the assignee and their email.

### Fixed
- Central: Groq's reasoning models (such as `openai/gpt-oss-20b`) no longer fail with `json_validate_failed`: the reply limit is raised so the JSON is not cut off, and their reasoning effort is set to low. A failed call now keeps more of Groq's error text. The default `CENTRAL_GROQ_MODEL` is `openai/gpt-oss-20b`, since `llama-3.1-8b-instant` is not available to every account.
### Fixed
- Central: Groq calls from `python -m central autofill-eval` and the Now page now send a User-Agent (Groq's front end refuses Python's default one with a 403), and a failed call keeps the reason Groq gave. `autofill-eval` prints each distinct failure under its table, instead of only an error percentage.

## [0.42.0] - 2026-12-10
### Added
- Central: the Now page can fill in a slot's project, priority and labels with a free Groq LLM as well as the rules (decision record 0014). Set `CENTRAL_AUTOFILL` to `groq`, or to `compare` to run both side by side, and add `GROQ_API_KEY`. Only the note (with secret-looking text redacted), project names and your labels go to Groq, and any failure falls back to the rules. **Admin > Autofill**, `python -m central autofill-report` and `python -m central autofill-eval --email <someone>` show which guesser is more often right, so you can keep the better one. Run `python -m central init-db` to add the new `error` column.

## [0.41.0] - 2026-12-10
### Added
- Central: **Now**, the new home page (decision record 0014). It is a live day calendar of your own to-dos: what to do this minute, what's next, and the day as a timeline with a line at the present time. Type only a time slot and a note (`3-4pm call the vendor about the invoice`), or drag down the day to pick the slot. Central fills in the project, priority and labels from your projects and past to-dos; a guess it is unsure of shows a `?` chip that one click corrects, and corrections improve later guesses. Quick add also reads slots such as `3-4pm` and `15:00 45m`. Run `python -m central init-db` to add the `todo_guess` table.
- Central: the repository setup check (`whoami` with `repo`) now lists blanket deny rules that stop a Claude session from pushing its branch or opening its pull request, such as the `Bash(git push:*)` the runner's setup wrote before 0.14.0, and asks for them to be taken out in the setup pull request. Setup version 3: every repository confirmed at version 2 is asked once more before `claim_next`, `post_plan` and `finish_task` work there.
- Central: project memory (decision record 0013). Each project can now keep its decisions and the reasons for them, its systems, client commitments, incidents and an access inventory (who holds what and where the secret is kept; secrets themselves are refused), all related to tasks and people and never deleted (edits keep history, old entries are superseded). People record and search them through their Claude with the new `knowledge` MCP tools. Run `python -m central init-db` to add the three new tables.
- Central: project memory phases 2 to 5. Central now remembers plan decisions, blocker answers, failed deploys and stopped runs by itself (`python -m central knowledge-backfill` adds the past); sessions send their key decisions with `post_plan` and `finish_task`; a project brief (`project_brief`, and the new Knowledge page with search and forms) shows commitments, recent decisions, systems, who holds which access, incidents and gaps such as things only one person holds; disabling an account or removing a member opens a handover for what only they held, which managers give to someone or accept; commitments and access rotations that fall due remind their owner; `sync_decisions` keeps a repository's decision records in the memory. Run `python -m central init-db` again to add the `knowledge_handover` table.

### Changed
- Runner safety: init now denies only changes to git remotes (`git remote add`, `set-url`, `remove`) instead of every `git remote` command, so a Claude session can read `git remote get-url origin` to find its central project. Preflight still accepts the old blanket rule; delete `Bash(git remote:*)` from `.claude/settings.json` to get the same in an existing project.
- Central: the repository setup check now also asks for a blanket `git remote` deny (`Bash(git remote:*)` and similar) to be taken out in the setup pull request, because it blocks `git remote get-url origin`, which a Claude session uses to find its central project. Setup version 4: every repository confirmed at an earlier version is asked once more before `claim_next`, `post_plan` and `finish_task` work there.

### Fixed
- Central (security): `python -m central init-db` turns on row-level security, with no policies, on every central table on Postgres, so Supabase's REST Data API can no longer read or change them (Supabase's "Table publicly accessible" warning). Central keeps working because it connects as the tables' owner. Run `python -m central init-db` against the live database.
- Central: in auto mode, a plan posted over MCP from a repository without `.claude/supervisor-policy.json` is now decided by the plan gate with the Supervisor's default policy (only secrets restricted) instead of waiting for a person; an invalid policy file still goes to a person.

## [0.40.0] - 2026-12-08
### Changed
- Central: a person's own Claude working on tasks over MCP now plans and builds the way the runner did. `claim_next` hands it the engineering principles, the plan template (Slices, Journeys, Reuse check) and the models per role (plan on opus, review the plan in a fresh read-only subagent, build each item on sonnet); they are also the resources `central://rules/principles` and `central://rules/plan`. `claim_next` takes a `number` to claim the task the person named. In auto mode the plan gate sends back a plan with no Reuse check or an item with no Slice line, and the work rules make CI the hard gate before a merge.
- Central: the repository setup Claude hands out (setup version 2) puts only central's address in `.mcp.json`, so each person signs in once with their central account instead of setting `CENTRAL_MCP_TOKEN`; repositories set up with version 1 are asked to update.
### Added
- Central: Claude can see a task's screenshots over MCP: `get_task` and `claim_next` list them, and the new read tool `get_attachment` returns one as an image; the work rules ask Claude to look at them before planning.
- Central: **Live sessions**: every Claude session connected over MCP gets an `Mcp-Session-Id`, and what each is doing (needs you, finished and not merged, working on a task, idle) is shown on My work, on Admin > Live sessions and through the MCP tool `my_sessions`. Run `python -m central init-db` for the new `mcp_session` table; until then nothing is tracked.
- Central: Claude checks whether a repository is set up to work with central (MCP `whoami` with `repo`) and gets the exact missing pieces (the project, `.mcp.json`, a `CLAUDE.md` rules section, `.claude/settings.json`, a `tests` workflow when there is no CI); `confirm_setup` records it, and `claim_next`, `post_plan` and `finish_task` wait until a repository is set up.
- Central: site admins can add a to-do to any member's list (the **For** choice on the to-do quick-add line, or MCP `add_todo` with `for`); the to-do says who added it, the action is audited, and the member's to-dos stay private.
- Central: site admins get a **Team timesheet** (Admin > Team timesheet): every member's finished work and hours for a date range, busiest first, each member's sheet read only, a CSV of everyone's entries and the MCP tool `team_timesheet`. Opening a member's sheet is audited.
### Fixed
- Central: project cards wrap long project names and repository URLs instead of spilling past the card, and show `%20` in a repository URL as a space.
- Central: the task side panel's title no longer collapses to one letter per line.

## [0.39.1] - 2026-12-07
### Fixed
- The Supervisor makes automatic releases again after a release task was closed or done elsewhere; before, such a task blocked every later release.

## [0.39.0] - 2026-12-07
### Fixed
- Central: rate limits now hold across every server instance (counted in the new `rate_hit` table), database connections work through the Supabase transaction pooler (`prepare_threshold=None`), and every dependency is pinned to an exact version. Run `python -m central init-db` for `rate_hit`, and point `DATABASE_URL` at the pooler (port 6543).
### Added
- Central: everyone gets **My timesheet**, a private record of the to-dos and project tasks they finished, filled in automatically, with hours they can correct, a date range, CSV and the MCP tools `my_timesheet` and `set_timesheet_hours`. Run `python -m central init-db` for the new `time_entry` table.
- Central: project tasks get due dates (due and overdue tasks at the top of My work), labels, estimated hours with each person's daily workload (flagged above 9 h), filters and sorting, one-line quick add, and a side panel that opens a task on the board. Run `python -m central init-db` for the new `project_task` columns.
- Central: site admins can delete a project for every member (Settings › Repository › Delete project: type its slug, then confirm). It cannot be undone; accounts stay.
- Central: the Flexsin logo as the site icon and as the MCP connector's icon (`serverInfo.icons`), with `python -m central brand --logo` to remake it, and `python -m central mcp-smoke --url` to check a deployed `/mcp` end to end with a real token.
- `/auto-runner:init` sets `autoCompactWindow` to 400000 in the project's `.claude/settings.json`, so every session there compacts near 400k tokens (a value already there is kept); `/auto-runner:doctor` reports projects without it. In a project connected to central that does not have it, the prompt hook asks the session to offer `/auto-runner:init`, so projects set up earlier are picked up by themselves.
- `/auto-runner:init` writes the plugin's own entries (`extraKnownMarketplaces`, `enabledPlugins`) into the project's `.claude/settings.json`, so anyone who clones a set-up project loads the auto-runner there without installing it by hand. Entries already there are kept, and `--remove` takes away only what init wrote.

## [0.38.0] - 2026-12-04
### Added
- Central: MCP `add_task` takes an `assignee` (a member's email, or `pool`), so Project Managers, Delivery Managers and admins can give a task to someone else from Claude, as on the New task page.

## [0.37.0] - 2026-12-04
### Added
- Central: Project Managers and a department's Delivery Managers can now add a task for any member who runs runners, as admins already could (the "For" list on New task shows each person's designation; admins also see the role).

## [0.36.1] - 2026-12-04
### Fixed
- Central: the OAuth consent page's Allow button no longer hangs. The page's security policy now lets its form go on to the connecting app's callback, so the browser stops blocking the 302 (other pages keep `form-action 'self'`).
### Changed
- Central: roles are now shown to site admins only, Project Managers and Delivery Managers included. They add people without choosing a role (each joins as a developer); only admins pick or change roles, on the page and over MCP (`set_member_role` is now a site-admin tool).

## [0.36.0] - 2026-12-04

### Added
- Central: departments, Delivery Managers and designations. Admins create departments and designations (Admin › Organisation), make Delivery Managers (who see only their departments' projects, create projects there and manage their members) and give each person a designation. The project owner role is now called Project Manager. Roles are internal: people see each other's designation, and only admins (and, on Members, the people who manage a project's members) see roles, on the pages and over MCP. Run `python -m central init-db` for the new tables and columns.

## [0.35.2] - 2026-12-04

### Fixed
- The runner's per-item test run no longer hands doc, data or source files named on an item's acceptance line (for example `docs/x.md`) to the test runner, which made pytest fail with "not found" on a finished item; with no test files it runs the full suite.

## [0.35.1] - 2026-12-04

### Fixed
- Central: deployed before `python -m central init-db`, the timesheet's person-time measuring is skipped instead of failing, so plan approvals, blocker answers and the Timesheet keep working (the Timesheet says person hours are not measured yet).

## [0.35.0] - 2026-12-04

### Added
- Central: a timesheet per project (managers and above): each delivered task's Claude hours, person hours (time spent reviewing its plan and answering its blockers, measured on the page), tokens and cost, as a page, a CSV and a client copy to print or save as PDF. The runner now records each task's tokens; a `/loop` session's `post_plan` and `finish_task` calls carry its tokens and time through a new plugin hook (best effort). Tokens and cost show on the client copy only when an owner turns them on. Run `python -m central init-db` for the new `person_time` table and `project.client_shows_tokens` column, and deploy central before people update the plugin.

## [0.34.0] - 2026-12-04

### Added
- Central: agent accounts (MCP pivot, phase 4). A site admin makes an agent on Admin › Agents (or the `create_agent` tool) with a responsible owner, and its MCP token; an owner adds it to a project as a developer; a manager gives it tasks. It never signs in, works only on tasks given to it (never the pool), never approves plans and gets no notifications. Run `python -m central init-db` for the new `account.owner_id` column.

## [0.33.0] - 2026-12-04

### Added
- Central: claude.ai and Claude Desktop connect to `/mcp` with OAuth (MCP pivot, phase 4): add a custom connector with central's address, sign in and allow it; no token to paste. PKCE, rotating refresh tokens, and the token shows on My tokens where it can be revoked. Run `python -m central init-db` for the three new tables.

## [0.32.0] - 2026-12-03

### Added
- The watcher, its service installers and computer sign-in are being retired (MCP pivot, phase 3): `/auto-runner:start`, `stop` and `tick` say so first, the scripts print a note (hide it with `AUTO_RUNNER_QUIET_RETIREMENT=1`), My tokens gives the `/loop /mcp__flexsin-central__work` line to use instead, and site admins see on Admin › Watcher retirement (or the `watcher_retirement` tool) when every active developer works through MCP; they are removed in a later release.

## [0.31.0] - 2026-12-03

### Added
- Central: **work over MCP** (MCP pivot, phase 1). A person's own Claude session works on central tasks with no runner
  or watcher: `/mcp__flexsin-central__work` claims the repository's next task, plans it (decided at once on the server
  by the same plan gate as the Supervisor in auto mode), builds it in the session's own checkout, reports it with its
  pull request and test evidence, and records the merge. New tools `claim_next`, `renew_claim`, `post_plan`,
  `raise_blocker`, `finish_task`, `release_claim` and `record_merge`, the `work` prompt and the rules resource.
  Unverified against the live service.
- Central: **MCP safety and scale** (MCP pivot, phase 2). Rejecting a plan, closing a task, removing a member,
  disabling an account and revoking an account's tokens through Claude need a second, confirmed call (kept in the
  database, used once, 10 minutes). A connection can ask for some toolsets only (`/mcp?toolsets=work`) and reach the
  rest with `search_tools` and `run_tool`. A merge is recorded only with green checks, after GitHub's auto-merge; test
  time is recorded per task. A gate test keeps every page action matched by a tool or listed as web-only. Needs
  `python -m central init-db` (adds `mcp_confirm`). Unverified against the live service.

## [0.30.0] - 2026-12-03

### Added
- Bitbucket Cloud repositories work end to end (central task T-40): the runner opens or reuses its pull request on
  Bitbucket, the Supervisor reads its checks and approvals, merges it at the head it checked and deletes the merged
  runner branch, and setup adds a `bitbucket-pipelines.yml` test check. Needs a Bitbucket app password, API token or
  access token in the runner's environment. Unverified against Bitbucket itself.
- Central: **My to-dos** (central task T-41), each person's private kanban for work outside central's projects. Quick
  add (`Demo to CEO fri 3pm !1 #sales @CBPP`), drag and drop (mouse, touch and keyboard), To do, In progress, Waiting
  and Done, close, drop and reopen with an archive, checklists, repeating to-dos, outputs (images, PDF, Office, text,
  ZIP and links, checked by their first bytes; 4 MB per upload, 200 MB per person), "Send to a project" to make a
  central task, and due items on My work. Needs `python -m central init-db`. Unverified against the live service.
- Central: to-dos can repeat **on chosen days, done or not** (central task T-42): every day, weekdays, weekends or
  chosen weekdays, from the to-do page or quick add (`Standup every weekday 10am`). On each chosen day a new one is in
  To do when you open central, even if yesterday's was done; an open one moves to today instead of piling up. Needs
  `python -m central init-db` (adds `todo.repeat_days`).
- Central: My to-dos in colour, with hours (central task T-43). To do in reds by priority, In progress in yellow,
  Waiting in dashed reds that darken the longer it waits, Done in greens (brightest when done the same day). Each to-do can have an estimate
  (`~2h` in quick add); the board counts open hours and the next 7 days and flags a day over 9 hours (My work flags
  today). A long to-do splits over days (16 h at 8 h a day makes two parts on two working days). Needs
  `python -m central init-db`.
- Central: edit to-dos on the board (central task T-44). A card opens in a side panel (a bottom sheet on phones) with
  everything its page has; fields save as you leave them and the board updates in place. On the cards: double-click
  to rename, chips for priority, estimate and due date, and ✓ to mark done. `/todos?open=<n>` links to one; Esc
  closes. Without JavaScript the to-do page works as before.
- Central: **each person's Claude can use central through MCP** (central tasks T-53 and T-54), so nothing needs a browser.
  One token per person (Settings > My tokens > Connect Claude), not per project: it works in every project they are in,
  with exactly their rights there (a site admin has an admin's), full or read-only, expiring and revocable. About 55
  tools cover to-dos, tasks and plan decisions, blockers, runners, notifications, reports, members, project settings and
  site administration, each running the page's own role check. Nothing deletes, and passwords, machine tokens and
  uploads stay on the web. Changes show in the activity as "through Claude". Needs `python -m central init-db`.
  Unverified against the live service and a real MCP client.
- New autoservice.py run command keeps the watcher running: it restarts it a minute after a failure and gives up after five failures in ten minutes. _(AA1 A restart loop the Windows task can run; commit 2c592a1; acceptance: `python -m pytest -q tests/auto_runner/test_autoservice.py` passes, including new tests with a fake `spawn`, `sleep` and `clock`: exit 0 stops after one start; exit 2 stops after one start; exits 1,1,0 start three times and sleep twice with 60; six failures inside 600 s stop after the fifth start; failures spread over more than 600 s keep restarting; `main(['run', '--project', p], platform='win32', ...)` calls the fake `spawn` and does not return 2; tests: pass)_
- On Windows the watcher can now be installed as a scheduled task that starts when you sign in and restarts after a failure, with no WSL needed. _(AA2 Install, check and remove the watcher as a Windows scheduled task; commit 6a91b77e45; acceptance: `python -m pytest -q tests/auto_runner/test_autoservice.py` passes, including new tests with `platform='win32'`, a temp `home` and a fake runner: the plan's path ends in `AppData/Local/auto-runner/<name>.xml`; the XML parses with `xml.etree.ElementTree`, has the `LogonTrigger` with `<UserId>` `DOM\\me` from a fake env (`USERDOMAIN=DOM`, `USERNAME=me`), `IgnoreNew`, `PT0S` and an action whose arguments contain `run --project`; `install` writes the file and runs `/Create` then `/Run`; `status` reports running from a fake `Status: Running` output and not running otherwise; `remove` runs `/End` and `/Delete` and deletes the file even when `/End` fails; a foreign file at the path is not overwritten; with a temp folder holding a fake `python.exe` and `pythonw.exe`, the action uses `pythonw.exe`, and without it the given Python; `plan(platform='sunos5')` raises the new message; tests: pass)_
- Projects whose test command runs pytest now test only each item's own test files after it by default; set item_test_command to off to keep running the whole suite after every item. _(AB1 Per-item tests by default for pytest projects; commit 0428654b34; acceptance: `python -m pytest -q tests/auto_runner/test_runner.py tests/auto_runner/test_config.py tests/auto_runner/test_docs_check.py` passes, with new tests: `test_command` `python -m pytest -q` and empty `item_test_command` → `python -m pytest -q {tests}`; `.venv/Scripts/python.exe -m pytest -q` → that plus ` {tests}`; `pytest -x` → `pytest -x {tests}`; `npm test` → ''; explicit `runitem {tests}` wins; `off` → '' and `item_test_cmd` returns None; and a `run()` with a fake `claude` on a pytest project whose item names `tests/test_a.py` gets a `tests` event with `scope: "item"` with no `item_test_command` set; tests: pass)_
- The runner now runs the whole test suite once before pushing when items used only their own tests; a red suite stops the run and pushes only a draft. _(AB2 One full suite before the push; red stops the run; commit 9dd9bf4; acceptance: `python -m pytest -q tests/auto_runner/test_runner.py tests/auto_runner/test_docs_check.py` passes, with new tests driving `run()` with fakes: per-item gates then a green final run → `tests` events with `scope` item then `final`, publish called once and not as a draft; a red final run → exit 1, reason `suite_red`, only the draft publish, output names the command; a run whose items all used the full suite → no final run; `ui.REASONS['suite_red']` and `ui.NEXT_STEP['suite_red']` exist; tests: pass)_

### Fixed
- Central: a project's Tasks board no longer fails with a server error after an owner turns on client links or client
  cost; Recent activity words only each row's own action and skips details it cannot read.
- The runner no longer stops with a false leftovers error when the queue file is the first changed file in the work tree, and it reports other leftover files with their full path. _(X1 Dirty-tree check keeps the first status line intact; commit a5e18dc1c7; acceptance: `python -m pytest -q tests/auto_runner/test_runner.py` passes, including the new tests `test_leftovers_ignores_queue_file_on_first_status_line` and `test_leftovers_keeps_full_path_of_first_line`; tests: pass)_
- Setting up a project with --apply now commits the files it wrote on a setup branch, so you only push it and open a pull request; your other uncommitted files are left alone. _(J1 Setup commits the files it wrote; commit 15480ab; acceptance: `python -m pytest -q tests/auto_runner/test_init.py tests/auto_runner/test_init_rule.py tests/auto_runner/test_init_central.py tests/auto_runner/test_release.py tests/auto_runner/test_central_status.py` passes, including new tests: on the base branch `--apply` creates `<user>/<account>-claude-cli/chore/auto-runner-setup`, commits exactly setup's files, and `auto_run.leftovers(project, cfg)` is then `[]`; an unrelated dirty file stays uncommitted; a `.gitignore` already dirty before setup means no commit and a printed reason; the test repos set a local git user.email; on a feature branch it commits there; `--no-commit` and missing identity leave the files uncommitted and print the commands; nothing is pushed (no remote call); tests: pass)_
- Setup now finds tests in more layouts (nested folders, *_test.py, tests/run_all.py) and runs them with the project's own venv, which it links into each run. _(O1 Setup finds tests in more layouts and uses the project's venv; commit 62c2d65; acceptance: `python -m pytest -q tests/auto_runner/test_init.py` passes, with `test_test_command_detection` extended by cases: `tests/unit/test_a.py` → `python -m pytest -q`; `tests/a_test.py` → `python -m pytest -q`; `tests/run_all.py` with `tests/test_a.py` → `python tests/run_all.py`; `.venv/Scripts/python.exe` with `tests/test_a.py` → `.venv/Scripts/python.exe -m pytest -q`; `.venv/bin/python` with `tests/run_all.py` → `.venv/bin/python tests/run_all.py`; `package.json` with a test script → `npm test`; empty → `''`; and applying setup on a repo with `.venv/bin/python` and `tests/test_a.py` writes `"share_dirs": [".venv"]` and `"test_command": ".venv/bin/python -m pytest -q"` in `.claude/auto.json`; `ci_workflow('.venv/bin/python -m pytest -q')` ends with `- run: python -m pytest -q` and has the setup-python step; `ci_workflow('.venv/Scripts/python.exe tests/run_all.py')` ends with `- run: python tests/run_all.py`; tests: pass)_
- On Windows the runner's own test run now works when the test command starts with a virtual environment path such as .venv/Scripts/python.exe. _(Z1 The runner's own test run works with a venv path on Windows; commit 0eb234360b; acceptance: `python -m pytest -q tests/auto_runner/test_windows_commands.py` passes (new file): `shell_command('.venv/Scripts/python.exe tests/run_all.py', windows=True)` == `'".venv\\Scripts\\python.exe" tests/run_all.py'`; `'python -m pytest -q'` unchanged on Windows; an already quoted first token unchanged; any command unchanged with `windows=False`; and `run_tests` passes the converted command to `subprocess.run` (monkeypatched `os.name`/`subprocess.run`); tests: pass)_
- The unattended agent may now run the per-item test command, and its instructions tell it to run test commands on their own without chaining, so its test runs are no longer refused. _(Z2 The agent may run per-item tests and is told not to chain commands; commit 1371cebc29; acceptance: `python -m pytest -q tests/auto_runner/test_windows_commands.py tests/auto_runner/test_runner.py` passes, including new tests: with `item_test_command` `python -m pytest -q {tests}` and `test_command` `python tests/run_all.py`, the agent's `--allowedTools` holds both `Bash(python tests/run_all.py:*)` and `Bash(python -m pytest -q:*)` once each; with them equal only one entry; the prompt contains the no-chaining sentence when a test command is set and not when the project is check-only; tests: pass)_
- A refused changelog sentence no longer stops the run: the agent is told the rules and gets a round to rewrite just the sentence. _(AC1 The agent is told the changelog rules and gets a rewrite round; commit fe8bd0d913; acceptance: `python -m pytest -q tests/auto_runner/test_runner.py tests/auto_runner/test_changelog.py tests/auto_runner/test_docs_check.py` passes, with new tests driving `run()` with a fake `claude`: the prompt contains "10 to 200 characters"; a first attempt writing a 250-character sentence and a second writing a valid one ends with exit 0, one changelog entry that cites the first attempt's commit, and the item done, and the second prompt contains the rewrite note naming the error; a sentence still invalid after the rounds stops with reason `changelog` as today. If `tests/auto_runner/test_changelog.py` does not exist, leave it out of the command; tests: pass)_

## [0.29.1] - 2026-11-30

### Fixed
- In auto mode a plan is approved right after the runner posts it, instead of waiting up to 15 minutes for the next
  Supervisor pass; and a runner always supervises its own project, even when `AUTO_SUPERVISOR_*` variables set for a
  separate supervisor loop point at another project.

## [0.29.0] - 2026-11-30

### Added
- One command to start, and every developer fully autonomous (central task T-39): `/auto-runner:setup <project>` joins
  a project and ends with the runner working; `/auto-runner:start ["what you want"]` sets up what is missing, keeps the
  runner working and adds the task. Each developer's always-on runner now also supervises (approves plans in auto mode,
  merges green pull requests, deploys) every 15 minutes, and the central service makes sure each of those happens once
  however many runners there are. Your name and Claude account are asked once and kept on the computer. Unverified
  against the live service.

## [0.28.0] - 2026-11-30

### Added
- You can now edit a task's title and description on its page (or through the API) after it has been added. _(Y1 Edit a task's title and description; commit 23e64e1850; acceptance: `python -m pytest -q tests/central/test_task_edit.py` passes (new file: the assignee edits title and description from the page and the API; a manager may; a viewer gets 404 on the page and another developer 403 on the API; the audit row and the activity sentence exist); tests: pass)_
- A task can now be ended as "Done elsewhere" (with a link to the pull request) or as "Closed, not done" (with a reason), and each is counted correctly in the task lists, History and My work. _(Y2 Done elsewhere and Closed, not done; commit f30059718e; acceptance: `python -m pytest -q tests/central/test_task_close_states.py tests/central/test_tasks.py tests/central/test_tasks_board.py tests/central/test_my_work.py tests/central/test_friction_loop.py` passes, including new tests that Done elsewhere needs a PR link, Closed needs a reason, a plan reject is still `rejected`, and History and My work count each correctly; tests: pass)_
- Task titles are now tidied up whichever way a task is added: stray punctuation is trimmed, long or chatty titles are refused with a reason, and short or vague ones get a note. _(Y3 One title rule for every way of adding a task; commit f73ca2ac6e; acceptance: `python -m pytest -q tests/central/test_task_titles.py tests/central/test_friction_drafts.py tests/central/test_supervisor_api.py tests/auto_runner/test_central_tasks.py` passes, including new tests feeding `"#14 : Approve�"`, `"#19 �0010)\""`, a 71-character title, `"UI UX"` and a chatter sentence through the page, the API, the supervisor route and `autotasks.add`; tests: pass)_
- Tasks can now be linked as a follow-up of, a duplicate of (which closes the task) or waiting for other tasks, and each task's page shows its links and the tasks that point back to it. _(Y4 Follow-up and duplicate links; commit 6813eec08a; acceptance: `python -m pytest -q tests/central/test_task_links.py tests/central/test_repo_url.py tests/central/test_repo_projects.py tests/central/test_personal.py tests/central/test_frictions.py tests/central/test_supervisor_api.py tests/central/test_autonomy.py tests/auto_runner/test_central_tasks.py tests/auto_runner/test_docs_check.py` passes, including new tests that a link shows on both tasks, a duplicate closes, a link to another project's task or to itself is refused, and `autotasks.py add --follow-up-of 3 --depends-on 4,5` sends the fields; tests: pass)_
- Tasks are now called "T-31" instead of "#31" on every page, notification and confirm question, and a task can be referred to as T-31, #31 or 31 in the depends-on and link fields. _(Y5 T-N in the central service; commit 62889eafa4; acceptance: `python -m pytest -q tests/central/test_task_refs.py tests/central/test_notifications.py tests/central/test_tasks_pages.py tests/central/test_my_work.py` passes, including new tests that notifications, the task list and the activity say "T-N", and that "#N" and "T-N" both resolve in a depends-on field; tests: pass)_
- Pull requests, commit messages, changelog entries and the task command line now call a task T-N, and the command line accepts T-N, #N or N. _(Y6 T-N in what the runner writes; commit 78b305f0b0; acceptance: `python -m pytest -q tests/auto_runner/test_autopr.py tests/auto_runner/test_team_rules.py tests/auto_runner/test_changelog.py tests/auto_runner/test_central_tasks.py tests/auto_runner/test_docs_check.py` passes, including new tests for the PR title and body, the queue commit message, a changelog entry and `autotasks list` output saying "T-N", and `autotasks.py decide '#12' approve` resolving task 12; tests: pass)_
- The tooling now gives each task's items a free letter: when a planned task's letter is already used by the queue or another waiting task, its items (and every reference to them) move to the next free one (A-Z, then AA, AB, ...), so two tasks never share a letter. _(Y8 The tooling assigns item letters; acceptance: `python -m pytest -q tests/auto_runner/test_item_letters.py tests/auto_runner/test_runner.py tests/auto_runner/test_run_scope.py tests/auto_runner/test_docs_check.py` passes; tests: pass)_
- A runner's branch no longer piles up once its pull request is merged: the Supervisor deletes it on GitHub right after the merge (never a person's branch, the base or a protected one), and the runner drops its merged local branch when it starts the next one. _(Y9 Delete a runner branch once it is merged; acceptance: `python -m pytest -q tests/auto_runner/test_autoforge.py tests/auto_runner/test_supervisor_pass.py tests/central/test_supervisor_e2e.py tests/auto_runner/test_runner.py tests/auto_runner/test_docs_check.py` passes; tests: pass)_

### Fixed
- Branch names and task request names now end on a whole word instead of being cut in the middle of one. _(Y7 Slugs end on a whole word; commit b9ba096ddf; acceptance: `python -m pytest -q tests/auto_runner/test_slugs.py tests/auto_runner/test_team_rules.py tests/auto_runner/test_central_tasks.py tests/auto_runner/test_docs_check.py` passes, including new tests that "PR description rules fro autorunner" and "Supervisor P0 – P1 (decision record 0010)" give slugs and branch names that end on a whole word; tests: pass)_
- The central sidebar lists each project once, in a stable order by name, with its marker (waits for you, running,
  blocked) and a legend of only the markers shown; My work's per-project filter is now a row of chips on the page.

## [0.27.0] - 2026-11-30

### Added
- What a finished task did (central task #35): a done task's page has Developer, Project, Product and Client tabs
  made only from recorded facts (tests per item, flagged files, where the time went, cost, what users get, pass or
  fail per item, status for the client); the client summary can be copied or downloaded, owners can show cost to
  clients, managers can share a task's Client view by a revocable link, and each project has a Report page (tasks per
  week, cycle time and its phases, cost by size, rework rate, blocker answer time). Needs `python -m central init-db`.
  Unverified against the live service.

### Fixed
- Azure DevOps repositories can be added: a repository URL may now hold percent-encoded characters, such as the
  space in `ssh://git@vs-ssh.visualstudio.com/v3/Org/My%20Project/repo`, on the central service and in the plugin.

## [0.26.0] - 2026-11-30

### Added
- Live progress of a task being built (central task #37): the runner sends its latest step with the task heartbeat
  (the phase: starting, agent, tests, checks, push, pull request; and what the agent is doing, read from its stream as
  labels without contents or arguments), and the task page updates the bar in place every 8 seconds instead of
  reloading. Needs `python -m central init-db` (two columns).
- Claude usage, task cost and pick times (central task #34): runners send their Claude usage with each beat, and the
  Runners panel, Runs and My work show each window's share and reset time ("5-hour 72% (resets 15:40)"), amber at the
  stop threshold and red when full; each task records what it cost (dollars, minutes, attempts, points of the 5-hour
  window) and its page compares it with similar tasks; board cards and task pages say when a waiting task will
  probably be picked ("Estimate: Next", "Estimate: after #12 (~40 min)"); the optional `usage_limit.headroom_percent`
  keeps room for your own Claude use. Needs `python -m central init-db` (five columns). Unverified against the live
  service.
- What a finished task did (central task #35, first part): the runner now sends the facts behind a task's summary
  with its report: each item's tests, the changed files flagged as migration, auth or security, dependency or
  config, the blockers answered, items set aside, browser evidence, TODO and FIXME lines added, and the release.
  The summary views on the task page come in a later change.

## [0.25.0] - 2026-11-30

### Added
- Versioned releases for the projects auto-runner builds (central task #33): in auto mode the Supervisor adds a
  "Release x.y.z" task at most once a day (`release.auto`, `release.every_hours`) when the Unreleased entries call for
  one; the runner makes that release itself (an item with `*Release:* next`, no agent) and opens its pull request; init
  gives each project a `release` workflow that tags the merged version and publishes a GitHub release, and a `version`
  check on every pull request (versions agree, a changelog line per change, never back).
- The watcher as a service (central task #31): `bin/autoservice.py` installs a systemd user unit (Linux) or a launchd
  agent (macOS) that starts the watcher at sign-in and again after a failure, never after a clean stop. No secret goes
  in the file. `/auto-runner:setup` offers it; `setup check`, `start`, `stop` and `update` read its status.
- Failure alerts on the central service: `run_stopped` (a run ended non-zero for a reason someone must act on, to the
  task's assignee, with the next step) and `runner_silent` (a runner sent nothing for two hours without a clean stop, to
  its person, once per silence), through the bell and browser push. No schema change.

### Changed
- The watcher sends a last `stopped` beat when it stops cleanly, so the service no longer takes it for silent.

### Fixed
- A usage-limit reset given as a clock time ("resets 3pm (Asia/Kolkata)") is read in the zone the message names, not
  in the computer's own; an unknown zone falls back to local time as before. The shown reset time and the wait are right
  on a computer in another zone.

## [0.24.0] - 2026-11-26

### Added
- Pull requests the runner opens follow the team's description template (central task #25): a header, sections 1 to
  10 and an AI self-assessment (`auto-runner/docs/pr-template.md`), filled only from the run's facts by
  `bin/autopr.py`; a box is ticked only from evidence and a missing part says "None recorded by this run.". A pull
  request reused from an earlier run gets the new description too.
- The Supervise stage under your own sign-in (autonomy Phase 8): the supervisor API also accepts a developer-or-above
  member's personal token (audited `"as": "supervise stage"`); `autosupervisor.py` and its `watch` need no setup: the
  central URL, project and token come from the project's config and your sign-in, the repository from `origin`, the
  GitHub token from `GITHUB_TOKEN`/`GH_TOKEN`/`gh auth token`, and the merging identity from that token. The
  `AUTO_SUPERVISOR_*` variables become overrides. A pause made by the stage can be undone by it, never a person's
  (`runner.control_source`, added by `python -m central init-db`).
- Fewer, clearer commands (autonomy Phase 7): `/auto-runner:setup` (one guided setup; `setup check` reads only),
  `start` (the watcher, or `start supervisor`), `stop`, `add <what>` (an open task for you or the pool), `status`,
  `manual on|off [task N]` (and `manual edits`, the old allow-edits) and `tick`, one lifecycle step for
  `/loop 15m /auto-runner:tick`. The old names keep working for one release. New: `autotasks.py add` and `manual`,
  `autowatch.py --once`, and on central `"approval": "open"` and `POST /api/v1/tasks/<n>/manual`.
- Releases (autonomy Phase 5): `autochange.py release --apply` moves the Unreleased entries under the new version and
  bumps the project's version files (`package.json`, `pyproject.toml`, `.claude-plugin/plugin.json`, `VERSION`, or the
  `release.version_files`), so a release lands through a pull request; `release.tag_format` (default `v{version}`)
  names the tag. The proposal now reads the last version from those files too when the changelog has no version heading.
  Init turns the changelog on in every new `.claude/auto.json`.
- Supervisor `watch` (autonomy Phase 5): `autosupervisor.py watch [--every SECONDS]` runs a pass every 15 minutes
  for every project in `AUTO_SUPERVISOR_PROJECTS` (`slug=clone dir,...`), each with its own clone's policy and
  settings and its own GitHub repository, until `.auto/STOP`. One project's error does not stop the others.
- Init adds `.github/workflows/tests.yml` (runs the detected test command on every pull request) when a project has no
  CI workflow, so the Supervisor has a check to wait for.
- Supervisor deploy step (autonomy Phase 5): a `deploy` section in `.claude/auto.json` (`command`, `smoke_url`,
  `rollback_command`, `smoke_tries`, `timeout_s`). In auto mode, after merges, the Supervisor deploys each new base head
  once in a separate worktree, checks the smoke URL, and on failure rolls back and adds a fix task to the pool. Central
  records every deploy (`POST /api/v1/supervisor/deploys`, audit `supervisor.deploy.*`, `last_deploy` in the state).
  Nothing is deployed without a `deploy.command`; no project sets one yet. Unverified against a live deploy.
- Central: autonomy switch per project (Settings › Repository, owners and admins, audited; default auto) and a per-task
  "manual" flag on the task page. In auto mode the supervisor decides plans without a manager membership, also on tasks
  it added, and approves the latest plan after two rounds of changes instead of escalating; a manual task or project
  keeps the old escalations. The Supervisor pass decides each task in auto mode only when the repository, the central
  project and the task all say auto. Needs `python -m central init-db` (two columns). Unverified against the live service.

### Changed
- Rules (autonomy Phase 6, decision record 0012): autonomy is the default. CLAUDE.md now lets the Supervisor or the
  opening session merge a pull request once its `tests` check is green, deploys run only through the Supervisor's
  deploy step, and a session takes its identity from the environment and asks only when a part is missing. Decision
  records 0009 and 0010 are amended; `.claude/supervisor-policy.json` allows self-merge explicitly and keeps its
  restricted paths.

### Fixed
- Watch mode no longer retries a broken setup forever (from task #20): before each claim it checks that the base branch
  can be told and exists on origin; if not, it claims and spends nothing, says why once and waits as `setup_error` until
  it is restarted. The base branch is also found from `git ls-remote --symref origin HEAD` when the clone has no
  `origin/HEAD`.
- Runner: a run on a central task works only that task's items. The shared queue can hold another task's open items
  (still being built on another branch); the runner used to take the first ready one, so one account's run started
  another account's work. The request's item IDs are now kept with the current task, the run picks only among them,
  ends once they are ticked (saying how many other items it left untouched) and reports the task done. Runs without a
  central task are unchanged.
- Watch mode: while a task request waits for an earlier branch to be merged, planning goes on. After a resumed build
  that only waited, the same step claims the next task: a plan task is planned (a posted plan is reported as waiting,
  a failed one as failed), and a build task only gets its own pending folder and is built later, once it is first in
  line. A build task that cannot be started is reopened. Unverified against the live service.
- Runner: re-enqueuing a request that is already queued (every item ID present with the same text) resumes it instead of
  refusing it, so a central task stopped after its first item and taken again by watch mode works its remaining items
  on the same branch and reports with its new claim. The pending folder is removed and its `task.json` adopted; while
  another run holds the lock the request only waits, untouched. The test fake `FakeTasks` now hands out build tasks
  with a fresh claim and takes `POST /api/v1/tasks/N/report`. Unverified against the live service.
- Central: before `init-db` adds the runner-friction tables, event pushes with friction events, task reports, plan
  decisions and closing a task failed with 503; the friction bookkeeping is now skipped (in a savepoint, with a
  warning) until the migration runs, and everything else works.

### Added
- Supervisor adds tasks (decision record 0010, 6a): `POST /api/v1/supervisor/tasks` and `autosupervisor.py add`. Each task must say what it comes from (`--from`), goes to a member who can run runners, and may carry a plan; a person decides plans on tasks the supervisor added, since the supervisor's approve or changes there becomes escalate. Unverified against the live service.
- Runner: `autotasks.py attachments N` downloads task N's screenshots again and prints the "Screenshots" block, without
  claiming the task (the same block as `next`; an unknown task prints `Not done: ...`, exit 1).
- Runner: the headless planner downloads a task's screenshots and lists them in its prompt (a SCREENSHOTS section,
  with any that failed to download named), and `docs/planner-prompt.md` tells it to read them first.
- Central: runner frictions close the loop (decision record 0011). Rejecting a drafted friction task (rejecting its plan
  or closing it) mutes the signature with "task #N rejected"; a task reported done marks it `fixed`. A fixed signature
  counts only days after the fix, and reaching the threshold again drafts "Runner friction came back: <signature>",
  linking the earlier task (`previous_task_number`); the Frictions page shows Fixed and the earlier task's link.
  Unverified on the live service.

## [0.23.0] - 2026-11-25

### Added
- Runner self-reflection, first slice (decision record 0011): the runner records what got in its way as `friction`
  events in event.v1, with one of eight closed kinds and a fixed-vocabulary subject, never project content; the central
  service accepts and validates the same type. Recorded at most once per signature per item per run:
  `permission_denied` (`Bash:<executable>` or the tool name), `gate_stop` (docs, changelog, browser, journey, suite,
  stale), `fix_round` (suite, journey), `retry` (`exit_<code>`), `usage_stop` (limit, budget, threshold),
  `refused_start` (`newer_installed` or the failed preflight group, from the new `autosafe.preflight_groups`) and
  `central_error` (`http_<status>:<route>`, e.g. `http_409:/api/v1/tasks/N/heartbeat` for a lost claim, or
  `unreachable`) for failed heartbeats, reports, wait notes and event pushes. `autotasks.beat`, `finish` and
  `wait_note` take an optional `on_error(status, route)`; `autodeliver.push` also returns `skipped_status` and
  `error_status`. Counting and drafting on the central side come in later items.
- Central: a "turn on push" bar under the top bar of every signed-in page (not the Account page) when push is set up,
  shown once per browser: only when push is supported, not blocked, not yet subscribed here and not answered before
  (`localStorage["push-ask"]`). Turn on uses the same `enablePush` steps as the Account page; Not now hides it for
  good in this browser. Unverified in a real browser.

## [0.22.0] - 2026-11-25

### Fixed
- Runner publishing: when `gh pr create` fails because GraphQL is blocked (as behind the cloud-session proxy), the runner
  opens the pull request with the REST API (`gh api repos/<owner>/<repo>/pulls -X POST`), owner and repository taken from
  the push remote's URL; the `publish` event records the REST URL, or both errors when that fails too.
- Central service: a page that needs a table or column `init-db` has not added yet answers 503 "This page needs a
  database update" with the command to run, instead of crashing (the live site broke this way after the runner table).
- Every plugin command writes UTF-8 to its console (`autosafe.utf8_console()`), so a task, plan or log with characters
  such as "→" no longer crashes on a Windows cp1252 console.
- Tests: `test_init_rule.py` runs on Python 3.12 (it used a 3.13-only `read_text(newline=)`), and the service worker
  test compares bytes, so it passes on a Windows checkout with CRLF line endings.

### Added
- Central **Tasks** page opens as a Kanban **board** with six columns (Open, Planning, Needs approval, Ready, Building,
  Done) and a Board | List toggle; the list stays as it was. The choice is kept in the `task_view` cookie, "Mine only"
  and the search work on both, and the Done column shows the 20 most recent with a link to all of them. Read-only cards.
- Runner usage stop: after each item the runner reads the Claude plan's usage from the agent's output (`rate_limit_event`:
  5-hour and 7-day windows) and stops before the next item once either window reaches `usage_limit.stop_at_percent`
  (default 90; `100` turns it off), exit code 75 with reason `usage_threshold`. With `usage_limit.wait` it waits for that
  window's reset instead, when the reset is within `max_wait_minutes`. `/auto-runner:status` shows the last plan usage, and
  the central Runs page shows "Stopped at N% of the 5-hour limit (resets HH:MM UTC)". Unverified until a real run nears the limit.
- Claude identities carry their surface (`auto-runner`, `cli`, `desktop`, `browser`; today the runner reports
  `auto-runner`), shown on the Account and Members pages. `init-db` rebuilds an older `claude_identity` table to add it.
- The runner checks which Claude account the CLI is signed in to (`claude auth status --json`) against the optional
  `AUTO_RUNNER_ACCOUNT_EMAIL`: a mismatch prints a warning and the run continues. `run_start` carries only
  `account_check` (`match`, `mismatch`, `not_set`, `unknown`), never the email. `/auto-runner:central` status shows it,
  and the Runs page marks a mismatched run "Claude account not confirmed".
- Central tasks: a task that waits in a runner's queue shows **Queued** and keeps its claim until its run starts (then
  Building). Heartbeats take `state` (`queued` | `building`) and a `note` (at most 300 characters) that the task page shows
  as the reason it waits; the runner sends them when a request waits for a branch and when its run starts. An admin
  release moves a queued task back to approved.
- Close a task from its page: the assignee, a manager, owner or admin closes an open, planning, approved, queued or
  changes-requested task with a reason (`POST /projects/<slug>/tasks/<n>/close`, confirm step, audited as `task.close`);
  it becomes rejected and no runner takes it. A task being built is refused ("stop its runner first").
- Continuous integration: `.github/workflows/tests.yml` runs `python -m pytest -q` on Python 3.12 for every pull request
  to `main` and every push to `main` (read-only permissions, no secrets).
- Decide a waiting plan from the terminal: `autotasks.py decide N approve|changes|reject [--comment TEXT]` calls
  `POST /api/v1/tasks/<N>/decide` (personal token; the task page's rules, recorded "through the API") and prints
  "Task N: approved" / "changes requested" / "rejected", or "Not done: <reason>". Unverified until used against the
  live service.
- The runner gets a task's screenshots: `GET /api/v1/tasks/<N>` lists `attachments` (id, filename, content type,
  size) and `GET /api/v1/tasks/<N>/attachments/<id>` returns the bytes (personal token, same project rules as the task
  API). `autotasks.py next` downloads them to `.auto/run/tasks/<N>/attachments/<id>-<safe name>` (once; a name can
  never leave the folder) and prints their paths under "Screenshots"; `/auto-runner:auto` opens them before planning.
  Unverified until used against the live service.
- Central notifications: each notification on `/notifications` says how it was delivered ("in-app", "push sent",
  "push failed: <reason>", "push off"), and admins get a **Notification log** (`GET /admin/notifications`, linked from
  Accounts) of recent notifications across everyone with recipient, project, kind, delivery and time, filterable by
  `?account=` and `?kind=`. The central guide gains a "Notifications" section. Unverified against a live push service.
- Central pages: a dark mode toggle in the top bar ("Dark mode" / "Light mode", signed in and signed out). It posts to
  `POST /theme`, which takes `light` or `dark` (anything else is 400), keeps the choice in the `theme` cookie for a
  year and returns to the page it came from (same-site paths only, else `/my`). Light stays the default.
- Propose a terminal plan for approval on the page: `POST /api/v1/tasks` accepts `"approval": "page"` and stores the
  task as `plan_review` (plan and items kept, claim held by the runner) instead of `building`; the default is unchanged.
  `autotasks.py propose --title T --plan FILE --items FILE` uses it, and `autotasks.py list` shows such a task as
  "waiting for approval". Unverified against the live service.
- Auto-runner watch mode from setup: `/auto-runner:central` offers to start the watcher as its optional last step once
  the checkout is connected and signed in; the central guide gains a "Hands-free work" section (starting it, limits,
  runners on the pages, Pause, Resume and Stop), and the plugin and central READMEs say so. Unverified against the live
  service.
- Auto-runner watch mode reports and obeys: the watcher beats the central service (`runners/beat`) with what it is
  doing (watching, planning #N, building #N, paused) and its spend, and between steps obeys Pause (waits without taking
  work) and Stop (ends cleanly) pressed on the pages. Unverified against the live service.
- Auto-runner watch mode guardrails and command: `/auto-runner:auto watch` starts the watcher (`bin/autowatch.py`). Every
  `claude -p` it starts (plans, spec checks, builds) adds its reported cost to `.auto/run/spend-<local date>.json`; at
  `watch.daily_budget_usd` (default 20 USD) it pauses until local midnight. At Claude's usage limit it waits for the
  reset; only one watcher (so one build) runs per checkout (`.auto/run/watch.lock`). Unverified against the live CLI.
- Central service, sign-in and account (UX audit PR 6): a focused **sign-in** with Show and a lockout explanation that
  never reveals whether an email exists; **invite** links ask for your name and show a live password checklist; the
  **device** page shows the code large with a countdown; **Account** (was Password) sets your name and password, and
  admins can set anyone's name. Every page checked at phone width.
- Central service, people and access (UX audit PR 5): **Members** shows when each person was last active, a role select
  that saves itself, Remove under "⋯", an **Invite people** form whose link comes in a copy field, and **Pending
  invites** with expiry, New invite link and **Cancel invite**. **Machine tokens** and **My tokens** get copy fields,
  relative times and confirmations; **Admin › Accounts** gets search, project counts, last active and a "⋯" menu.
- Central service, Runs and Blockers (UX audit PR 4): **Runs** shows live runs as cards with progress and how long they
  have run, then a history with outcome chips, reasons in words, durations and the next step for a stopped or silent run.
  **Blockers** list the question first with how long each has waited; the **answer page** names the task and the waiting
  runner, offers the options as cards with the recommended one marked and chosen in advance, and folds the context away.
- Central service, My work and tasks (UX audit PR 3): **My work** shows what waits for you as cards (short plans are
  approved right there), one In progress list (yours first, then the team's, with quiet-runner warnings), recently done
  with `PR #n`, and project chips. The **Tasks** tab has state tabs with counts, "Mine only" and a search; tasks are
  added on their own **New task** page (with "How we know it's done"). The **task page** shows a step tracker, a decision
  bar, the plan rendered, items as a checklist with their live state, a side panel, admin actions under More, and an
  Activity history (plan posts and runner reports are now audited).
- Central service, new frame (UX audit PR 2): sign-in lands on **My work**; a top bar with the number of decisions
  waiting for you and an account menu; one header and tab bar (Overview · Tasks · Runs · Blockers · Settings, with
  counts) on every project page; a project now opens on its **Overview** (needs attention, working now, recent activity);
  members, repository and machine tokens move under **Settings** (old token URL redirects); projects list as cards.
- Central service, UX foundations (from the UX audit): one status vocabulary with tone and shape, relative times,
  readable names and runners, runner reasons in words, a safe Markdown renderer for plans, copy buttons, live times and
  auto-refresh (`static/app.js`), and **a confirmation before every action that cannot be undone** (a dialog with
  JavaScript, a confirm page without). Needs `init-db` (column `account.name`).

## [0.21.0] - 2026-11-24

### Added
- Central service: **My work** (`/my`, first in the top bar): across all your projects, plans waiting for your approval,
  blockers you can answer, your tasks with build progress, every task a runner is working on now, and recently finished
  tasks with their pull requests. Admins see every project.
- The **task page shows its build live**: items done out of the task's own items, the item in progress, the latest run's
  state and tests, blocked items and every run of the task. The runs page links each run to its task. No migration.

### Changed
- The runner's `run_start` and `run_end` events name the central task the run builds (`task`).

## [0.20.0] - 2026-11-23

### Added
- **One-command setup** (decision record 0007, step 5). `/auto-runner:central` in a folder that is not a checkout signs
  you in, lists **your projects** from the central service (`autocentral.py projects`, `GET /api/v1/projects`) and clones the
  one you pick; in a checkout it also syncs (`autocentral.py sync`: fetch origin, fast-forward the base branch only when it
  is checked out, clean and has no commits of its own; anything else is reported and left alone).

## [0.19.0] - 2026-11-23

### Added
- **Central tasks** (decision record 0007, step 4; unverified against the live service). A project's **Tasks** page lists
  every task, who it is assigned to, its state and the runner working on it. People add tasks for themselves; admins for
  anyone who can run runners. `/auto-runner:auto` with no task takes your next one: a new task is planned and its plan
  **waits for approval on the task page** (assignee, manager, owner or admin: approve, request changes, reject) while the
  runner moves on; an approved one is built on its own branch and reported done with its pull request. Terminal tasks are
  recorded there too. **Claims** keep two runners off one task, expire after 2 hours without a sign of life (never while a
  plan waits for a person), and admins can release or reassign them; the runner then stops that task (`claim_lost`).
  Needs `init-db` (table `project_task`). `bin/autotasks.py`.

## [0.18.0] - 2026-11-23

### Added
- **Sign in from Claude** (decision record 0008, second part). `/auto-runner:central` signs a computer in: it shows an
  address and a short code, the person approves it on the central site (which names the computer and repository), and the
  plugin stores a **personal token** without printing it: the user variable `AUTO_RUNNER_TOKEN` on Windows,
  `~/.config/auto-runner/credentials` (mode 600) on macOS and Linux. `autocentral.py login start` / `login wait`.
- Central service: personal tokens work for every project where the account is a developer or above, checked on every
  call (`?project=<slug>`), stop after 90 days unused, and are listed and revoked on **My tokens**; admins can revoke all of
  an account's. Events sent with one are stamped with the account, and the runs page shows "signed in as". Needs `init-db`
  (tables `device_login`, `personal_token`, column `event.account_id`).

### Changed
- The plugin finds the central token in this order: `AUTO_RUNNER_TOKEN`, the credentials file, then the project token in
  `central.token_env`. Every call to the service names the project. Project tokens keep working, for machines.

### Added
- Central service: **invites** instead of shared passwords (decision record 0008, first part). Owners and admins invite
  an email with a role from a project's members page; someone new gets an account with no password and the inviter
  gets a one-time link (single use, 72 hours, only its hash stored) to send them, with which they set their own
  password. Admin password resets now make the same kind of link and stop the old password at once. Needs `init-db`
  (new table `invite`).

## [0.17.0] - 2026-11-23

### Added
- Central service: a **Runs** page per project (`/projects/<slug>/runs`, any member) showing who is running what: the
  person and Claude account, branch, state (running, finished, stopped with its reason, or silent after 2 hours without an
  event), the item in progress, items done and blocked, the last test result and the pull request. Built from the events
  the runners already send; no migration.

### Changed
- The runner's `run_start` event names who ran it (`user`, `account`), and run ids are unique across people and machines
  (`<YYYYMMDD-HHMM>-<6 hex>`), so two runs started in the same minute stay apart.

## [0.16.0] - 2026-11-23

### Changed
- One project per repository (decision record 0007). The central service fills a new project's slug and name in from its
  repository URL (the repository's name; `<owner>-<repo>` when taken) and refuses a second project for the same repository
  in any URL form; `init-db` adds and fills `project.repo_key` with a unique index, and stops before any change, listing
  them, when two projects already share a repository.
- Nobody types a slug: `/auto-runner:init` and `/auto-runner:central` read the project from the folder's `origin`, and the
  service's own slug for that repository wins once the token is set. `--central-project` is optional.
- Init, `/auto-runner:central` and the runner refuse in a linked git worktree (such as `.claude/worktrees/...`) and name
  the main checkout to use instead.

## [0.15.0] - 2026-11-23

### Added
- `/auto-runner:central`: checks whether the project is connected to the central service (the `central` section, the token
  variable without showing it, the service's answer and the repository check, the runner identity, events not sent yet,
  waiting blockers with their page links) and explains how the page is used. It then walks through what is missing,
  changing anything only after you agree: connect this checkout (init) or clone from the service (join), and set
  `AUTO_RUNNER_USER` / `AUTO_RUNNER_ACCOUNT`. The token is always stored by the person with a hidden prompt. The check
  itself (`bin/autocentral.py status`) is read-only and never pulls answers. Tested against the real central app through
  its test client; unverified against the live service.
- `docs/central-guide.md`: how admins set a project up on the central service and how teammates join it, the role table,
  answering a blocker, and troubleshooting.

## [0.14.0] - 2026-11-23

### Changed
- The runner follows the team git rules (decision record 0006; unverified beyond fakes). Every run needs
  `AUTO_RUNNER_USER` (the person) and `AUTO_RUNNER_ACCOUNT` (the Claude account in use) in the environment, and run
  branches are `<user>/<account>-claude-auto-runner/<type>/<brief>`, the type from the request's `*Kind:*` lines and the
  brief from its slug. `branch_prefix` is ignored.
- Each run fetches the base from the remote and starts from `<remote>/<base>`; a failed fetch stops the run.
- One request per branch: a new branch takes only the oldest pending request, and later requests wait until that branch
  is merged instead of joining it between iterations.
- Publishing (push, then a pull request titled `<type>: <brief> (<user> via <account>-claude-auto-runner)`) is on by
  default; `"publish": {"push": false}` or `"pull_request": false` turns it off.
- The runner starts every agent with `--disallowedTools Bash(git push:*) PowerShell(git push:*)`, so
  `.claude/settings.json` no longer needs a `git push` deny rule and `auto_init` stops adding one.

## [0.13.0] - 2026-11-19

### Added
- Journey deck: after every journey check the runner keeps `.auto/journeys/deck.html`, a slide deck of the app's user
  journeys built from the check's own screenshots (a cover slide per journey, one slide per step with expected and seen).
  A journey's slides are replaced only when it passes; a journey that fails now keeps its last passing slides under a red
  "Failing since" banner with the failed step, so old screenshots never pass for the app as it is.
- Central service: one shared stylesheet, a top bar with navigation and sign-out, status badges and cards on every page.

## [0.12.3] - 2026-11-19

### Added
- `path_prepend` in `.claude/auto.json`: project folders (such as `tools/bin` with tool shims) put first on PATH for the
  agent, the suite, the fast checks and the journey check's app, so a tool the project's permissions allow is found
  instead of a fallback they do not allow. It lives in the committed config, so every lane and restart gets it.

### Changed
- An item the agent could not finish because a tool call was refused for lack of permission now says which call and how
  to allow it, instead of a bare "blocked".

## [0.12.2] - 2026-11-18

### Fixed
- The journey check's click-through agent and the exploratory browser agent now run on `models.tester` instead of always
  the CLI's default model, so a project that sets Sonnet for its hands no longer pays Opus prices for its browser checks.

## [0.12.1] - 2026-11-18

### Fixed
- A soft cut-off at the usage limit (a result with a limit message but no error flag, and nothing committed) is treated as
  a usage limit, not as a red suite.
- While waiting for a usage limit to reset, the runner tries again after at most 25 minutes instead of trusting a late
  stated reset, and at once when another lane on the same Claude account gets an attempt through.
- An attempt that runs out of its budget hands its uncommitted work to the item's next attempt (at most twice) instead of
  losing it; the prompt now tells the agent its budget and to commit before about nine tenths of it.
- A lock left by a run that crashed or was killed is cleared automatically.

## [0.12.0] - 2026-11-18

### Changed
- A red suite no longer stops a lane at once: the item is reopened (unticked, so a red commit is never left marked done)
  and gets up to `review.max_fix_rounds` (default 2) fix rounds with the end of the failing output in its prompt. After the
  last round the runner raises a blocker, which shows on the central service, and stops.
- Before committing, the agent runs the project's fast checks (new `check_command`, for example lint and type checks, or
  else the project's own lint and type checks), the tests covering its change and the end-to-end tests of what it changed.
  This restores checks that 0.8.1's "related tests only" dropped.

### Fixed
- A handover stash (`auto-runner: <ITEM> unfinished ...`) is now restored by the runner itself before the item's next
  attempt, instead of relying on the agent to read a note; only the agent's files are restored.

## [0.11.1] - 2026-11-13

### Changed
- Reuse before building, made stricter: the engineering principles now also cover hosted APIs and services (what they
  really cost beyond a free tier, self-hosting, lock-in), extending a package that covers most of a need, not adding
  dependencies for trivial tasks, and never inventing a package, link, price or licence. `/auto-runner:auto` plans carry a
  **Reuse check** table for each significant new capability, and the spec check reports items that hand-build what a
  package already in the project, or the plan's Reuse check, provides (`reinvents`).

## [0.11.0] - 2026-11-13

### Added
- Journey check after each slice: with `acceptance.journeys` on, the runner starts the app after a slice's last item and
  an independent agent clicks through the slice's user journeys (and earlier slices') with screenshots per step. A failed
  journey becomes a fix item in the same slice and the slice is checked again; after `max_fix_rounds` a blocker is raised.
  `/auto-runner:auto` plans now include a **Journeys** section.

## [0.10.0] - 2026-11-13

### Added
- Spec check before queuing: `/auto-runner:auto` has a separate, read-only reviewer check the plan's queue items against
  the code before you see the plan (missing pieces, wrong order, untestable acceptance lines, open product decisions,
  items too big, slices without a journey), fixes what it finds and lists it in a **Spec check** section.
  `/auto-runner:spec <plan file>` runs the same check on its own.

## [0.9.0] - 2026-11-13

### Added
- Usage limits: when Claude's usage limit stops an item, the runner recognises it (instead of reporting a red suite,
  leftovers or no progress), stashes the item's unfinished changes, puts the item back in the queue and stops with exit
  code 75. With `"usage_limit": {"wait": true}` it waits for the reset (up to `max_wait_minutes`) and carries on.
- The end of a run prints the suite's totals line from the last independent test run.

### Fixed
- A reused worktree whose branch was already merged is moved up to the base branch at the start, so a run no longer
  builds on old code; a branch with unmerged work gets a warning.
- A runner started from an older copy than the installed auto-runner refuses to start and names the installed one.

## [0.8.1] - 2026-11-12

### Changed
- The agent runs only the tests that cover its change (the whole suite once if it touched shared code or setup); the
  runner's independent full-suite run after each item stays the gate. This stops the suite running twice per item.
- Iteration logs keep the agent's full `stream-json` transcript (every tool call and result) instead of only the final
  summary, so it shows which tests ran, whether subagents were used and where an item's time went.

## [0.8.0] - 2026-11-06

### Added
- A third engineering principle, first in the file: think like a senior technical manager. Start from the intent, own
  the outcome end to end (data, security, deployment, rollback, monitoring, docs), decide technical choices yourself with
  the reasons written down, and ask a person only about product, cost or anything hard to undo. Plans now open with an
  **Intent** section and a **Key decisions** section.

## [0.7.1] - 2026-11-05

### Fixed
- On Windows the runner read the agent's, the test command's and git's output in the ANSI code page, so UTF-8 text such
  as `₹` or `ā` raised `UnicodeDecodeError` and the iteration lost its cost figure. Every child's output is now read as
  UTF-8 (an invalid byte is replaced, never fatal) and Python children are asked to write UTF-8.

## [0.7.0] - 2026-11-05

### Added
- `/auto-runner:update`: checks the marketplace for a newer auto-runner, shows the changelog entries since the installed
  version and, after you agree, installs it; restart Claude to load it.

## [0.6.0] - 2026-11-03

### Added
- Engineering principles ship with the plugin (`docs/engineering-principles.md`): build in vertical slices that are each
  usable on their own, and use the project's components and established open-source libraries before building from
  scratch. Planning follows them and every iteration's prompt carries them. A project can use its own file or turn them off.
- Queue items take a `*Slice:*` line; new requests without one are refused while the principles are on.
- Decision record `docs/decisions/0005-engineering-principles.md`.

## [0.5.0] - 2026-11-02

### Added
- `publish` in `.claude/auto.json`: after a clean run the runner (never the agent) pushes its own run branch to the remote,
  without force and never the base or a `lanes.protected` branch, and with `pull_request` opens a pull request with `gh`.
  The outcome is a `publish` event, which the central service also accepts. Off by default; merging stays with a person.
- Decision record `docs/decisions/0004-runner-publishes-its-branch.md`.

## [0.4.0] - 2026-11-02

### Added
- `env_files` in `.claude/auto.json`: gitignored files such as `.env` are copied into each run's worktree, so tests and the
  app use the real configuration; their values are redacted from logs and events, and a file git would commit is refused.
  Init proposes `.env` when it is ignored.
- `"safety": {"allow_env_read": true}` (init: `--allow-env-read`) lets the agent read `.env` files: init leaves out the
  `Read(./.env)` deny rules and preflight stops demanding them. Off by default.
- Decision record `docs/decisions/0003-env-files.md`.

## [0.3.0] - 2026-11-02

### Added
- Central projects have a repository URL (`repo_url`): required when a project is created, changed by owners and admins on
  the project page and audited. Only https, ssh and `user@host:owner/repo` forms are taken, never with credentials.
  `python -m central init-db` adds the column to an existing database.
- `GET /api/v1/project` answers the token's project (slug, name, repository URL) for a token with any scope.
- `/auto-runner:init` connects a project to the central service: `--central-url` and `--central-project` write the
  `central` section with its own token variable (`AUTO_RUNNER_TOKEN_<SLUG>`), the preview says what to create on the site
  and how to store the token, and once the token is set init refuses unless this folder's `origin` is the project's repository.
- `/auto-runner:join <slug>` clones a project's repository from its central record with your own git credentials and
  shows init's preview there.
- Decision record `docs/decisions/0002-central-first-setup.md`.

### Changed
- `/auto-runner:init` needs `--central-url` and `--central-project`, or `--local` to keep answers on this machine; a
  project that already has a `central` section needs neither.

## [0.2.2] - 2026-11-02

### Added
- `central.token_env` in `.claude/auto.json` names the environment variable that holds a project's central token, so
  several projects can each keep their own token set at once (default stays `AUTO_RUNNER_CENTRAL_TOKEN`).

## [0.2.1] - 2026-11-02

### Fixed
- Event pushes to the central service send at most 20 events a request and wait up to 30 seconds, so a backlog no
  longer times out against the live service.

## [0.2.0] - 2026-11-02

### Added
- Central service (`auto-runner/central/`): a Flask app with its own accounts, project access, per-project API tokens,
  `event.v1` ingest and the delivery endpoints. Deployment is unverified.
- `HttpTransport` in `autodeliver.py`; the runner uses the central service when `central` is enabled in `.claude/auto.json`
  and `AUTO_RUNNER_CENTRAL_TOKEN` is set.
- Decision record `docs/decisions/0001-central-service.md`.
- The runner sends its event ledger to the central service when `central` is on, and `raised` blocker events carry the
  question and options; the service has blocker pages where owners, managers and admins answer them.
