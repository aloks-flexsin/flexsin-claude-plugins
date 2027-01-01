# Central: Auto-Runner (the central service)

Central: Auto-Runner is the product name (decision record 0021; before that it was called something else, see 0016), "Central" for short: the page titles, the top-bar wordmark, the OAuth consent page, the MCP `serverInfo.title` and the push default title say it. Only display strings changed. These stay, because installed plugins, permission lists and client configs depend on them: the plugin id `auto-runner` and the `/auto-runner:*` commands, the `AUTO_RUNNER_*` and `CENTRAL_*` variables, the Python package `central`, the MCP server key and `serverInfo.name` `flexsin-central`, the `central://` resource scheme, the CLAUDE.md setup marker prefix `<!-- flexsin-central setup v` (the version is 3 since decision record 0017 added the workflow bullet; a repository set up earlier is offered the newer block), the cookies and the deploy host.

A small Flask service where an unattended run's blockers can be seen and answered away from the terminal, and where the
runner picks up the answers. It implements `auto-runner/docs/delivery-contract.md` over HTTP; the runner's side is
`HttpTransport` in `auto-runner/bin/autodeliver.py`. Why it is built this way: `docs/decisions/0001-central-service.md`.

**Status: unverified.** Everything below is proven only by tests on SQLite through the Flask test client. Nothing has run on
Vercel, against a real Postgres, or with a real runner talking to a deployed service.

The runner sends its events here when `central` is on in its project's `.claude/auto.json` (see the plugin README,
"Delivery contract"); a blocker it raises then shows on the project's **Blockers** page with its question and options,
and an owner, manager or admin answers it there.

## Layout

| File | What it does |
| --- | --- |
| `__init__.py` | `create_app(config=None)`, security headers (strict CSP, nosniff, no-referrer), `GET /healthz` |
| `config.py` | Reads the environment variables below; the production check |
| `db.py`, `schema.sql` | DB-API layer (sqlite3 for `sqlite:` URLs, psycopg for `postgres:` URLs) and the ANSI SQL schema; `lock_tables` turns on row-level security on Postgres (`tests/central/test_rls.py`) |
| `passwords.py`, `accounts.py` | scrypt hashing, password policy, account store |
| `auth.py`, `sessions.py` | Sign-in and sign-out, lockout, server-side sessions, CSRF |
| `admin.py` | Account administration and own password change |
| `access.py`, `projects.py` | Projects, members, the access guard, token pages |
| `workspaces.py`, `workspace_pages.py`, `templates/admin_workspaces.html`, `templates/workspace.html` | Workspaces, the tenants (decision record 0016): the `workspace` and `workspace_member` tables, the access rule every project check goes through (`standing`), the init-db backfill of the default workspace, the guard `require_admin` for `/workspaces/<slug>` and the pages `/admin/workspaces` and `/workspaces/<slug>` |
| `invite_requests.py`, `templates/request_invite.html`, `templates/_request_invite_form.html`, `templates/admin_invite_requests.html` | Public invite requests (decision record 0016): `/request-invite` and its thank-you, the honeypot, rate limit and pending cap, the `invite_request` table, and the platform admin's `/admin/invite-requests` with approve and decline |
| `org.py` | The organisation: departments, Delivery Managers, designations; roles kept internal (only admins see them) |
| `tokens.py` | Per-project API tokens and the `bearer_token(scope)` guard |
| `ingest.py` | `POST /api/v1/events` |
| `blockers.py` | Blocker list, blocker page and the answer form |
| `deliveries.py` | Decisions and the delivery endpoints |
| `identities.py` | Claude identities (`claude_identity`): the username and Claude account a signed-in person's runners report in `run_start` events; project-token events record nothing; first sighting audited as `identity_seen`; each row also has a surface (`auto-runner`, `cli`, `desktop` or `browser`; today every caller records `auto-runner`), and `init_db` rebuilds an older table without `surface` once, copying its rows as `auto-runner` (unverified in production) |
| `audit.py` | The audit log |
| `runners.py` | Runner presence: `POST /api/v1/runners/beat`, silent after 2 hours, pause/stop returned; Pause, Resume and Stop on the pages |
| `notifications.py` | In-app notifications: `notify` (members only, no duplicates), `resolve`, `unread_count`, `for_account`, `delivery`, `recent`; the Notifications page, open and read-all (the admins' log is in `admin.py`) |
| `push.py` | Browser push subscriptions: `POST /push/subscribe`, `POST /push/unsubscribe`, the Account page's push section |
| `attachments.py` | Task screenshots (`task_attachment`): `add`, `for_task`, `get`, `delete`; upload, view and delete routes; the 4 MB request cap and its 413 page |
| `taskplan.py` | Project tasks' due dates, labels and estimates, the board's filters, quick add and workload (central task T-55) |
| `todos.py`, `todoparse.py`, `todofiles.py` | My to-dos (central task T-41): each person's private to-dos, the quick-add parser and the output-file rules |
| `now.py`, `autofill.py`, `templates/now.html` | Now (decision record 0014): the home page, a live day calendar of the person's to-dos; a time slot and a note in, the project, priority and labels guessed by rules or Groq (`CENTRAL_AUTOFILL`), `todo_guess` keeping each guess and the person's corrections; Admin > Autofill and `autofill-report` / `autofill-eval` compare the guessers |
| `mcp.py`, `mcp_work.py`, `mcp_admin.py` | Each person's Claude through MCP (central tasks T-53, T-54): the `arm_` token, `POST /mcp`, and the tools for to-dos, projects, tasks, blockers, runners, notifications, members and administration |
| `knowledge.py`, `mcp_knowledge.py` | Project memory (decision record 0013): decisions and why, systems, client commitments, incidents and the access inventory (who holds what, where it is kept, never the secret), with relations, history and supersede; the MCP tools `search_knowledge`, `get_knowledge`, `record_knowledge`, `edit_knowledge`, `link_knowledge`, `supersede_knowledge` |
| `knowledge_derive.py` | Project memory that fills itself (record 0013, phase 2): plan decisions, blocker answers, failed deploys and stopped runs become entries inside the action's transaction; `python -m central knowledge-backfill`; decisions an agent sends with `post_plan` and `finish_task` |
| `knowledge_brief.py` | The project brief (record 0013, phase 3): state, commitments (overdue first), recent decisions, systems, access holders, incidents, notes (title and one-line snippet), gaps and the open handover; markdown; the MCP tool `project_brief` |
| `knowledge_handover.py` | Departures and obligations (record 0013, phase 4): what a disabled or removed person held, the handover a manager resolves, and `due` reminders for commitments and access rotations |
| `knowledge_pages.py`, `templates/knowledge*.html` | The Knowledge pages: brief and search, one entry, the record, edit, relate and supersede forms, the handover section and `brief.md` |
| `requirements.py`, `intake-rules.md`, `templates/requirements.html` | The intake stage (decision record 0015): requirements with IDs and audit findings, baselines and change requests, traces from plans, coverage and the backlog; the `intake` prompt and the Requirements tab |
| `mcp_setup.py` | Repository setup over MCP (central task T-58): `whoami` with `repo` says whether a repository is set up to work with central and gives the missing pieces; `confirm_setup`; the guard on `claim_next`, `post_plan` and `finish_task` |
| `mcp_sessions.py`, `templates/live_sessions.html` | Live sessions (central task T-58): the `Mcp-Session-Id` each MCP connection gets, the `mcp_session` table, the state of each session read from central's data, the Live sessions lane on My work, Admin > Live sessions and the `my_sessions` tool |
| `mcp_parity.py` | Every page action and its MCP tool, or why it is web-only (MCP pivot, phase 2; a gate test reads it) |
| `mcp_runner.py`, `plangate.py`, `work-rules.md`, `engineering-principles.md`, `plan-template.md` | Work over MCP (MCP pivot, phase 1): the person's own Claude claims, plans, builds, reports and merges a task with no runner; the plan gate on the server (with the principles' checks); the `work` prompt and the rules, principles and plan-template resources |
| `oauth.py` | OAuth 2.1 for hosted MCP connectors (MCP pivot, phase 4): discovery metadata, client registration, the consent page and the token endpoint, so claude.ai and Claude Desktop connect without a pasted token |
| `ratelimit.py` | Rate limits shared by every instance: counts per scope, key and minute in the `rate_hit` table |
| `mcpsmoke.py` | `python -m central mcp-smoke`: the end-to-end check of a deployed `/mcp` with a real token |
| `brand.py`, `static/brand/` | The logo (lanes that meet in one orange tile, `icon.svg`; the public page's header shows it through the `brand_mark` global, and `BRAND_NAME` and `BRAND_TAGLINE` are globals of every template, `ui.py`): `/favicon.ico`, `/icon.png`, `/icon.svg`, `/apple-touch-icon.png` and the MCP `serverInfo.icons` |
| `site.py`, `templates/site_base.html`, `templates/landing.html` | The public website (decision record 0016, section 5): `/` (`auth.home`) shows the landing page to someone who is not signed in and redirects a signed-in person to Now; the anonymous page reads no database. `site_asset(name)` is a file of `static/site/` with `?v=<hash of its bytes>`; `/static/site/*` is cached for a year when asked for with `v` and revalidated without it; `GET /robots.txt`; canonical and Open Graph links only when `PUBLIC_URL` is set |
| `static/site/`, `site-src/` | The page's own stylesheet (`site.css`, its own colour tokens, WCAG AA checked by `tests/central/test_site.py`), the built scene `scene.js` (three.js 0.170.0, procedural geometry only, no textures, models, workers or WASM), the licence note `THIRD-PARTY.txt` and the social card `og.png`; the scene's source and build are in `site-src/` (see "The website scene" below) |
| `retirement.py` | Watcher retirement readiness (MCP pivot, phase 3): the admin page and the `watcher_retirement` tool measure whether every active developer works through MCP |
| `cli.py` | `python -m central init-db`, `create-admin --email X`, `supervisor-create X`, `knowledge-backfill [--project slug]`, `mcp-smoke --url U [--write]` and `brand --logo PNG` |
| `api/index.py`, `vercel.json` | Vercel entry point; every route is rewritten to it |
| `templates/`, `static/style.css` | The pages (`base.html` holds the top bar) and their one stylesheet, served by Flask at `/static/style.css` because the CSP allows only same-origin styles; no inline styles or scripts |

## Environment variables

Listed in `.env.example`; no value is ever kept in the repo.

| Name | Meaning |
| --- | --- |
| `SECRET_KEY` | Random key, at least 32 characters in production. The service refuses to start without it. |
| `DATABASE_URL` | `sqlite:///path/to/central.db` locally, the Supabase `postgres://...` connection string in production. |
| `CENTRAL_ENV` | `production` turns on the production check (so does Vercel's `VERCEL_ENV=production`). |
| `PUBLIC_URL` | The service's `https://` address; required in production. |
| `CENTRAL_VAPID_PUBLIC_KEY` | VAPID public key for browser push (shown to the page). Optional: push is off unless all three VAPID settings are set. |
| `CENTRAL_VAPID_PRIVATE_KEY` | VAPID private key that signs pushes; never shown on a page. |
| `CENTRAL_VAPID_SUBJECT` | Contact for push services, `mailto:...` or an `https://` address. |
| `CENTRAL_REFLECTION_PROJECT` | Slug of the project that gets tasks drafted from runner frictions (usually the auto-runner project). Unset: drafting is off (see Runner frictions). |
| `CENTRAL_REFLECTION_ASSIGNEE` | E-mail of the account drafted tasks go to, when it is an enabled developer or above in that project; otherwise the project's first owner. |
| `CENTRAL_REFLECTION_MIN_COUNT` | Occurrences in 30 days that draft a task (default 3). |
| `CENTRAL_REFLECTION_MIN_PROJECTS` | Projects in 30 days that draft a task (default 2). |
| `CENTRAL_REFLECTION_DAILY` | At most this many drafts a UTC day (default 3). A missing or unusable number takes the default. |
| `CENTRAL_AUTOFILL` | Which guesser fills a Now slot's project, priority and labels (decision record 0014): `rules` (default), `groq`, or `compare` (both, the shown one alternating). `groq` and `compare` without `GROQ_API_KEY` are `rules`. |
| `GROQ_API_KEY` | Groq API key for `groq` and `compare`. A person adds it: notes then go to Groq (secret-looking text redacted, with project names and the person's labels). Never shown on a page. |
| `CENTRAL_GROQ_MODEL` | Groq model (default `openai/gpt-oss-20b`). |

## Local run and tests

From the repository root:

```bash
pip install -r requirements-dev.txt
python -m pytest -q tests/central tests/auto_runner/test_delivery_contract.py
```

To run it locally (from `auto-runner/`, with `SECRET_KEY` and `DATABASE_URL=sqlite:///central.db` set):

```bash
python -m central init-db
python -m central create-admin --email you@example.com
flask --app "central:create_app()" run
```

The session cookie is `__Host-` and Secure; browsers that do not treat `http://localhost` as secure will drop it, so sign-in
may not stick over plain http. The API endpoints do not use the cookie.

## The website scene (decision record 0016, section 5; `site-src/`)

The landing page tells one story over five steps (queue, worktree, tests, questions, merge) and ends on a wide view of the whole line.
All of it is real HTML; the three.js scene behind it is decoration (`aria-hidden`) and only follows the scroll position.
It needs no CSP change: one same-origin script, no inline code, no `data:` or `blob:` images.

- **Build.** The committed bundle `static/site/scene.js` is built from `site-src/` (Node 20 or newer):
  `cd auto-runner/central/site-src && npm ci && npm run build`. The versions are pinned (`three` 0.170.0, `esbuild` 0.28.2,
  `package-lock.json` committed, `node_modules/` never committed). The build is deterministic: one `iife`, `es2020`,
  minified, no `eval`, no dynamic import. It prints the size (about 354 KB, 102 KB gzipped). The Python tests do not need
  Node; they check the committed bundle.
- **Trimmed shader library.** The scene uses only its own shaders (`src/shaders.js`, no `#include`), so the build drops three's
  built-in `ShaderChunk`, `UniformsLib` and `ShaderLib` except the colour-space chunk every program needs. Adding a three
  material that uses `#include` needs that list extended in `build.mjs`.
- **Cache.** The page links `site.css` and the bundle through `site_asset`, so a changed file has a new `?v=` and the
  one-year `immutable` cache can never serve an old one. Rebuild, commit the bundle, done.
- **Fallbacks.** `<html>` gets the class `webgl` or `no-webgl`. With no WebGL, with the `Save-Data` hint, or with JavaScript
  off, the inline-SVG figures of each step show instead (`.fb-art`). `prefers-reduced-motion` draws one still frame per
  step and runs no animation loop. The loop is one `requestAnimationFrame`, paused while the tab is hidden or the scene is
  off screen; the pixel ratio is capped at 2 (1.5 on narrow screens) and phones get fewer waiting blocks and simpler shapes.
- **Look at it.** Run the service locally (above) and open `/` signed out. `tests/central/test_site.py` covers the markup,
  headers, cache rule, licence file, bundle contents and contrast; a real-browser check (frame times, screenshots per
  step, reduced motion, no WebGL, no JavaScript, keyboard) is not part of the suite and needs a browser with WebGL.

## Sign-in and access

- **No shared passwords** (decision record 0008, `invites.py`). Nobody types a password for someone else:
  - On a project's members page an owner or admin **invites** an email with a role. An existing account is added; an
    email without one gets an account with **no password** (it cannot sign in), the membership, and a **one-time link**
    shown once on the page, which the inviter sends on. "New invite link" makes a fresh one for a member still marked
    *invited*. Admins can also add an account on `/admin/accounts` (a link, no password).
  - An admin's **Send reset link** takes the current password away at once, ends every session and makes a link. An
    admin changes their own password on the Account page, not here.
  - A link (`/invite/<token>`) works **once**, **expires after 72 hours**, and a newer link for the same account ends the
    older one; a disabled account's link does not work. Only its SHA-256 is stored (table `invite`), it is never in the
    audit log, and setting a password with it follows the password policy, ends every session and signs the person in.
    **Email (optional, decision record 0019, `mailer.py`):** with `CENTRAL_SMTP_HOST`, `CENTRAL_SMTP_USER`,
    `CENTRAL_SMTP_PASSWORD` and `PUBLIC_URL` set (`CENTRAL_SMTP_PORT` 587 or 465, `CENTRAL_SMTP_FROM` defaults to the user)
    an invite link is also mailed to the person, from every page and MCP tool that makes one. The link is still shown
    once and the page says whether the mail went out. Reset links are never mailed. Audited: `invite.create`, `invite.accept`, `account.password_reset`, `reset.accept`.
- There is no self sign-up; a visitor may only *ask* for an invite (see Invite requests below). Five failed sign-ins lock an account for 15 minutes.
- Sessions expire after 12 hours, or 2 hours idle. A password change or reset signs the person out everywhere.
- Global roles `admin`, `delivery_manager` and `user`; project roles `owner` (shown as **Project Manager**), `manager`,
  `developer`, `viewer`. Non-members, and members of another workspace, get 404 (see Workspaces below). See "Departments, Delivery Managers and designations" below.
- A third global role, `supervisor`, is for the supervisor account (it reviews and merges; see decision 0010). Create it with
  `python -m central supervisor-create <email>` (asks for the password twice, like `create-admin`). Add it to a project as a
  **manager** member. It is never an assignee and never creates tasks (`tasks._can_run` and `tasks.create` refuse it).
  Invites and the add-account form do not offer or accept it (`accounts.INVITE_ROLES`), and `/admin/accounts` shows the role
  but refuses to give it to anyone or take it away (the command line is the only way in). Existing roles and routes are unchanged.
- Every sign-in (success and failure, never the password) and every account, token, membership and decision action is audited.
- **One project per repository.** On the create form the admin pastes the repository URL; the slug and name may be left
  empty and are then filled in from it (`projects.slug_from_repo`: the repository's name, lower case, other characters as
  `-`; `<owner>-<repo>` when that slug is taken). Every URL form of one repository has one `repo_key` (`host/owner/repo`,
  lower case, no user, port or `.git`; `projects.repo_key`, kept equal to the plugin's `autocentral.repo_key` by a test),
  and a unique index refuses a second project for it, on create and on a repository URL change.
- A project has a repository URL (`repo_url`), required when an admin creates it and changed by owners and admins on the project
  page (audited as `project.repo_url` with the old and new value; a refusal as `project.repo_url.refused`, without the value).
  Only `https://host/owner/repo`, `ssh://[user@]host[:port]/owner/repo` and `user@host:owner/repo` are taken; a password, any
  user in an https URL, queries, fragments, other schemes and local paths are refused. The service never holds git credentials.
  The path may have more than two parts and percent-encoded bytes, as Azure DevOps uses
  (`ssh://git@vs-ssh.visualstudio.com/v3/Org/My%20Project/repo`); a part that decodes to `..`, `.`, a slash, a
  backslash or a control character is refused.

### Workspaces (decision record 0016; `workspaces.py`, `workspace_pages.py`)
A workspace is the tenant: a person sees and reaches only the projects of the workspaces they belong to. Accounts stay
global (one email, one account) and membership is per workspace.
- **Access rule.** Every project check (`projects.effective_role`, `visible_to`, `project_access`, the `arp_`, `arm_` and
  `art_` token guards, notifications, share links) also asks `workspaces.standing`. A project member keeps their project
  role only while they belong to the project's workspace; a person outside it gets **404, never 403**, on every page,
  `/api/` route and MCP tool, with the same words as for a project that does not exist. The site admin passes everywhere.
  An owner or admin of a workspace is the **Project Manager** of every project in that workspace and in no other. A
  Delivery Manager keeps the shortcut to their departments' projects only in workspaces they belong to.
- **Default workspace.** `wks_default` (slug `default`) holds every project that had none. A project whose
  `workspace_id` is NULL is the default workspace's, so code deployed before init-db keeps working: with the workspace
  tables missing every enabled account counts as a member of the default workspace and nothing is disabled. Emails,
  project slugs and repository keys stay unique across all workspaces.
- **Postgres.** SQLite accepts SQL that Postgres rejects (a `?` inside `GROUP BY` is a different parameter from the one
  in the select list), so `tests/central/test_postgres_sql.py` checks for that statically; run new SQL against a real
  Postgres before relying on it.
- **Set-password links.** Adding an email to a project or workspace shows a link only when the account was just made,
  or belongs to no workspace but this one, or the caller is the site admin (`workspaces.may_issue_link`); a pending
  invitee of another workspace is added without a link, so nobody can sign in as them. A repository clash names the
  other project only when the caller can see it.
- **Making and managing.** The site admin makes a team workspace and disables or enables one on `/admin/workspaces`
  (disabling asks first: its members get 404, its `art_` tokens stop, `arp_` and `arm_` tokens can no longer reach its projects, and its client links 404; nothing is
  deleted). The workspace page `/workspaces/<slug>` (owner, admin of that workspace, or the site admin; 404 for anyone
  else) adds a member by email (an existing account at once; a new email gets an account without a password and a link
  shown once), changes member and admin roles (the owner role only by an owner or the site admin), takes a person out
  (asks first; they also leave the workspace's projects and their open handover items are opened; the last owner or admin
  cannot go) and re-issues a link. Adding a person to a project adds them to the project's workspace when they are not in
  it (audited `workspace.member.add`). Everything is audited: `workspace.create`, `workspace.disable`,
  `workspace.enable`, `workspace.member.add`, `workspace.member.role`, `workspace.member.remove`, each refusal with
  `.refused`.
- **Projects.** The create form and the `create_project` tool take a workspace: the site admin any, an owner or admin of
  a workspace their own (without a department), a Delivery Manager the workspaces they belong to (in the departments they
  manage). A person in two or more workspaces sees a small workspace label on project lists and pages.
- **Personal accounts.** A site admin makes one on Admin > Accounts ("Add personal account") or with the
  `create_personal_account` tool: a person with no password (a one-time link comes back once, never stored or audited)
  and a **personal workspace** they own alone. No one else can join it and its owner cannot add anyone or leave it.
  Self-service sign-up does not exist. Audited as `account.create` (`kind: personal`), `workspace.create` and
  `invite.create`.
- **MCP.** `list_workspaces` (every person's workspaces; the site admin sees all with counts), `whoami.workspaces`,
  `list_projects.workspace` (only for a person in more than one workspace) and `create_personal_account` (site admins).
- **init-db** (a person runs `python -m central init-db`; this change was not run on production): creates the tables and
  the column, the default workspace, gives it every project without a workspace, gives every non-agent account that belongs
  to no workspace a membership (an admin as owner, others as members), gives each agent its owner's workspaces (default
  when it has none), and adds the workspace membership a project member lacks. Idempotent; a second run changes nothing
  and does not pull a person of another workspace or a personal account into the default workspace. The counts are printed.
- **Limits.** An agent cannot join a personal workspace (it would be a second member). The supervisor and agent accounts
  join a workspace only by the site admin. Admin pages (accounts, org, frictions, retirement, live sessions), `todos.people`
  and the team timesheet are the site admin's and stay platform-wide, as does the supervisor's `acts_as_supervisor` (a
  platform service account). Event ids sent to `/api/v1/events` are unique across projects and a clash answers the same
  whatever the other project is. Accounts created by library code (`accounts.create`, `invites.create_account`) join the
  default workspace unless the caller passes `join_default=False`.
- **Tests:** `tests/central/test_workspaces.py` (the world: workspaces A and B, a project each, a workspace admin, the site
  admin; isolation through pages, API tokens, MCP tools and tokens; the backfill; disabled workspaces; pre-init-db) and
  `tests/central/test_personal_accounts.py`. Unverified on Postgres and against production data.

### Invite requests (decision record 0016, section 4; `invite_requests.py`)
Anyone may ask a platform admin for an invite. It is a request, never a sign-up: **no account is created until an admin
approves**.
- **Public pages (no sign-in).** `GET /request-invite` (endpoint `invite_requests.page`) shows the form;
  `POST /request-invite` (`invite_requests.submit`) takes `name`, `email`, optional `company` and `note`, and the
  honeypot `website`, then redirects (303) to `GET /request-invite/thanks` (`invite_requests.thanks`), so the back button
  and a reload are safe. The form is the partial `templates/_request_invite_form.html` (it uses only classes in
  `static/style.css` and takes optional `invite_form`, `invite_errors`, `invite_error`, `invite_thanks`), which the
  marketing page includes too; `request_invite.html` is the standalone page. The sign-in page links to it.
- **One answer.** The visitor sees the same thank-you whether the email has an account, already has a pending request,
  the queue is full or the honeypot was filled; those store nothing. Only a field that is empty, too long or not an email
  address comes back with its error (name 100, company 200, note 1000 characters; control and bidi characters are
  removed first); an error never depends on whether the email exists. Timing is not equalised, so the per-address limit
  is part of the protection.
- **Flood guard.** At most 5 posts a minute per address (`ratelimit.allow`, scope `invite-request`, with an in-memory
  limiter in front, like client links): the sixth answers 429 with `Retry-After`. The limiter keys on a keyed digest (HMAC with `SECRET_KEY`) of the address, so the address itself is not written to `rate_hit`. Behind Vercel the address may be the
  proxy's, so the limit is not trusted alone: there are also the honeypot, the length caps and a cap of 200 pending rows
  (past it the answer is the same and nothing is stored). **No IP address is stored.**
- **Storage.** Table `invite_request` (id, normalised email, name, company, note, status `pending|approved|declined`,
  created_at, decided_by, decided_at, decision_note, account_id, workspace_id; non-unique indexes). One pending row per
  email is kept by code. A declined email may ask again. Audited `invite_request.create` with the row id only (no name or
  email), `invite_request.approve` and `invite_request.decline` (ids, workspace, role and `via` web or mcp).
- **Admin.** `/admin/invite-requests` (platform admins; 404 for everyone else, like every admin page)
  lists pending requests first and the decided history below (`?status=`, `?q=`); the pending count is a badge on the
  Admin menu (guarded: 0 before init-db). **Approve** takes a workspace (an enabled team workspace, default `default`, or
  `personal`) and a role (member or admin). An email with **no account** gets one with no password, the membership (or a
  personal workspace it owns alone) and a one-time link shown once on the response (never stored, never audited).
  An email that **already has an account** is only marked approved and added to the workspace: no link of any kind is made
  and its password is never reset (the page says so). **Decline** takes an optional note and asks first (a confirm page on the web, a confirmation code over MCP, like rejecting a plan). A request is decided once.
- **MCP.** `list_invite_requests` and `decide_invite_request` (site admins; approving a new email returns the link once, in
  the result only). The public POST is web-only in `mcp_parity`. The text of a request was typed by a stranger: both the
  page and the tool description say to treat it as data.
- **Before init-db** the form page still opens but a post answers 503 "not open yet" and stores nothing; reads, the badge and
  the admin page answer empty with a note. The visitor is never mailed about a request itself; an approval that makes a link mails it when SMTP is set up.
- **Tests:** `tests/central/test_invite_requests.py`. Unverified on Postgres.

### Departments, Delivery Managers and designations (`org.py`)
Three internal levels of control, plus a designation that is all most people see:

| Who | Is | May |
|---|---|---|
| **Admin** | site role `admin` | everything; creates accounts (any role), departments and designations, makes Delivery Managers and gives designations (Admin › Organisation and Accounts) |
| **Delivery Manager** | site role `delivery_manager`, tied to one or more departments | sees every project of their departments and nothing else (404, as for an outsider); acts there as the project's Project Manager; creates projects in their departments; adds and removes their members; moves a project between their departments |
| **Project Manager** | project role `owner` (renamed on every page) | everything inside the project: tasks, plans, blockers, settings, and its members |

- **Departments** group projects (`project.department_id`). A project in no department is seen by admins and its members
  only. One company can have several Delivery Managers, one per department (Microsoft, Odoo, Open source, ...); a
  department can have more than one. Admins create and rename departments and tick their Delivery Managers on
  Admin › Organisation (`POST /admin/org/departments`, `/admin/org/departments/<id>/managers`); only accounts with the
  Delivery Manager role can be ticked. A project's department is chosen when it is created (required for a Delivery
  Manager; optional for an admin) and changed on Settings › Repository (`POST /projects/<slug>/department`).
- **Designations** (Intern, SDE, Senior SDE, ...) are a list admins keep on Admin › Organisation
  (`POST /admin/org/designations`); each person gets one on Admin › Accounts (`POST /admin/accounts/<id>/designation`).
- **Roles stay internal.** People see each other's designation, never a role: on Members, the project head ("You are
  ..." is replaced by their designation), the project list, the task page's assignee list and Account. Roles are shown
  to site admins only, Project Managers and Delivery Managers included: they add people from Members without a role
  (each joins as a developer), and only admins pick or change a role (the role form and `POST
  .../members/<id>/role` answer 404 to anyone else). Over MCP, `whoami` gives `site_role` only to admins (and the
  supervisor and agent accounts), with `designation` and `can_create_projects` for everyone; `list_projects` gives
  `can_add_tasks`, `can_approve_plans` and `can_manage_members` instead of a role (admins also get `role`);
  `list_members` gives designations, and roles only to admins; `add_member` takes `role` from admins only (anyone
  else's member joins as a developer); `set_member_role` is a site-admin tool. The REST API (`/api/v1/whoami`) still
  answers the role: the plugin's Supervisor reads it to know a supervisor token.
- **Assigning tasks.** Admins, a project's Project Managers and its department's Delivery Managers add a task for
  any member who can run runners (`tasks.can_assign`, role `owner` and above); others add for themselves or the pool.
  The New task "For" list shows each person's designation (and their role to admins); MCP `add_task` takes the same
  choice as `assignee` (a member's email, or `pool`).
- **MCP tools:** `create_project` (admins; Delivery Managers with `department`), `set_project_department` (admins, and
  the project's Delivery Managers within theirs), and for admins `list_org`, `save_department`,
  `set_department_managers`, `save_designation`, `set_account_designation` (and `team_timesheet`, see My timesheet).
- **Audited:** `department.save`, `department.managers`, `designation.save`, `account.designation`, `project.department`,
  and `project.create` with its `department_id`.
- **Database:** tables `department`, `designation`, `department_manager`; columns `project.department_id`,
  `account.designation_id`. Run `python -m central init-db`; until then the pages work and the organisation reads empty.
- **Tests:** `tests/central/test_org.py`.

## Tasks (decision record 0007, step 4; `tasks.py`)

- **`T-N` names a task for people.** Pages, confirm questions, notifications, the activity and error messages say
  "T-31" (`tasks.task_ref(31)`); URLs (`/tasks/31`), the API and slugs keep the bare number. Every task-number input
  (`depends_on`, `follow_up_of`, `duplicate_of`) is read by `tasks.parse_task_ref`, which accepts "T-31", "t-31", "#31"
  and "31".
- `/projects/<slug>/tasks` (any member): the project's tasks under state tabs with counts (`?state=approval|progress|open|done`;
  with none chosen, the first tab that has tasks), "Mine only" (`?mine=1`) and a title search (`?q=`); each row shows the
  person, state, runner, build progress, pull request and when it last changed.
  The board is the default view (`?view=board`): six columns (Open, Planning, Needs approval, Ready, Building, Done),
  newest change first, with a Board | List toggle that keeps `mine` and `q`; `?view=list` or a `?state=` gives the list.
  A `?view=board|list` sets the `task_view` cookie (one year, `path=/`, Secure, HttpOnly, SameSite=Lax); with no `view`
  or `state` the cookie is used when it is exactly `board` or `list`, else the board (unverified). The Done column shows
  the 20 most recently updated tasks after the `mine`/`q` filters, its heading count is the filtered total, and a
  "Show all N in the list" link goes to `?view=list&state=done`.
  The board page is wider (`main.wide`, 1440 px) and the board scrolls sideways by itself, so the page never does;
  long titles wrap, and a card shows its runner and pull request on their own lines (unverified for looks).
  Marked **unverified** until used live.
  Labels that say what is true (unverified for looks): an item no run has touched reads "Not started"; on a done task an
  item with no run state shows no badge; a rejected task's note sits under "Why it was closed" with who closed it and
  when (from its `task.close` audit row); the screenshot upload form is hidden on done and rejected tasks; the runner
  line reads "No runner has taken it yet"; the Tasks tab count is labelled "open tasks" and the attention pill reads "N to approve".
- `/projects/<slug>/tasks/new`: people who can run runners (developer and above) add a task for themselves or for the
  project's **pool** ("For: The pool"); admins for any such member. "How we know it's done" is stored as a `Done when:` section of the description (no column of its own).
- `/projects/<slug>/tasks/<N>`: a step tracker (Open → Planned → Approval → Building → Done), the decision bar while the
  plan waits (Approve; Request changes opens the required comment; Reject asks first), the build's progress, the plan
  rendered as Markdown (escaped), the items as a checklist with each item's live state and acceptance line, a side panel
  (person or "The pool", runner, branch, pull request), **Take it** and **Reassign or release** (see Task pool), the runs and an **Activity**
  history (from the audit log: added, claimed, taken, plan posted, decisions, released, reassigned, reported, done on
  merge; plus run starts and ends).
  Pages showing work in progress reload every 30 seconds while nobody is typing.
- States: `open` → `planning` (a runner claimed it) → `plan_review` → `approved` → `building` → `done`; or
  `changes_requested` (back to the runner with a comment) and `rejected`. A task typed in the terminal is recorded as
  `queued` (its plan was approved there; shown as "Queued" under In progress). Its claim stays alive while it is
  queued, like a plan waiting for approval. A heartbeat with no state, or `"state": "building"`, moves `queued` to
  `building`; `"state": "queued"` moves an approved or building task back to `queued`. `report` accepts a queued task, the
  next-task call never takes one, and a release moves it to `approved`. `report` with `result: stopped` ends the claim
  too: the task goes back to `approved` with its branch, pull request and note kept, so it returns to the pool.
  A queued task's heartbeat may carry a `note` (at most 300 characters) saying why it waits, such as "waits:
  <branch> is not merged into origin/main yet"; the task page shows it under the Queued line. The note is cleared when
  the task moves to `building` (a heartbeat or the next-task call) or is released (unverified until seen live).
- **End a task without the runner: two honest states** (unverified until used live): `POST /projects/<slug>/tasks/<n>/close`
  (and `POST /api/v1/tasks/<n>/close`, `{"as", "reason", "pr_url"}`) with `as` = `closed` (default) or `done_elsewhere`,
  by the assignee or a project manager, owner or admin, after a confirm step on the page. **Done elsewhere** needs an
  `https://` pull request link (stored in `pr_url`; an optional note goes in `note`) and counts as done: it sits on the
  Done tab, in My work "Recently done" and satisfies a dependency, and a friction task it came from is marked fixed.
  **Closed, not done** needs a `reason` (at most 500 characters, stored in `note`) and is counted apart: it has its own
  Closed tab (with `rejected`), is counted separately in the board's History line, never satisfies a dependency, and mutes
  a friction task. Both work for `open`, `planning`, `changes_requested`, `approved` and `queued` tasks, end the claim and
  audit `task.close` with `{"as": ...}`. A `building` task is refused ("stop its runner first"); final states are
  refused too. A plan Reject (from plan review) stays `rejected`. The task page shows both forms for those states and
  roles only, "Done elsewhere" with the link or "Closed" with the reason, and its Activity says who did it.
- **Plan approval** on the task page: Approve, Request changes (a comment is required) or Reject, by the assignee or a
  project manager, owner or admin. Audited.
- **Claims:** only the runner holding a task's claim may post its plan, beat or report. A claim lives while its runner
  beats (any task call) within 2 hours, and for as long as its plan waits for a person. A silent claim expires and the task
  can be taken again. A release or reassign (see Task pool) ends the claim: the runner gets 409 on its next call and
  stops that task. Work goes back one step (planning → open, building → approved); a new assignee plans it afresh.
- **Task pool** (autonomy plan, phase 2; tests `tests/central/test_task_pool.py`): `project_task.assignee_id` may be NULL
  (a pool task). `POST /api/v1/tasks/next` takes the account's own tasks first, then the pool, in the same order:
  unassigned tasks, and other members' tasks whose person has **no active runner** (no runner of theirs beat within
  `runners.SILENT_AFTER`, 2 hours, or every such runner is asked to stop) or whose **claim expired**. A live claim is never
  taken. Taking one makes the account its assignee and writes `task.take` (number, from, to, reason `unassigned` | `no
  active runner` | `claim expired`, runner, `via: runner`). Only a developer or above takes from the pool (never a viewer
  or the supervisor). On the task page, **Take it** (`POST /projects/<slug>/tasks/<n>/take`, asks first) lets a developer
  or above make a task theirs when no runner holds it (409 otherwise; `task.take` with `via: page`). **Editing**: the
  assignee, a manager or above and admins change a task's title and description (`tasks.edit`) from **Edit title and
  description** on the task page (`POST /projects/<slug>/tasks/<n>/edit`; 404 for anyone else) or with
  `PATCH /api/v1/tasks/<n>` (`{"title", "description"}`, either; 403 for others, 400 when nothing changes). Nothing else
  on the task changes; each edit writes `task.edit` with `{"number", "fields", "from", "to"}` (`via: api` for the API)
  and shows in Recent activity. **Title rules**: every way of adding or editing a task (the page, `POST /api/v1/tasks`,
  `PATCH /api/v1/tasks/<n>`, the supervisor's add, `autotasks.py add`, the friction drafts) goes through
  `tasks.clean_title`. It trims spaces, stray punctuation (`# : ; , - | / * _`, a trailing full stop or `!`), replacement
  characters and unbalanced quotes or brackets at both ends, and capitalises the first letter. It **refuses** (400, with
  the reason) a title over 70 characters ("put the detail in the description") and agent chatter: starting with "I ",
  "I'm", "Let me", "Now I", "Sure" or "Okay", or six or more words ending in a full stop. It **warns** (the task is still
  saved) on fewer than three words or only generic words ("UI UX", "fix", "update"): the API reply carries
  `"warnings": [...]`, and the page sends the browser on to the task page with the notes shown at the top. A drafted
  "Runner friction[ came back]: <signature>" title is cut at a word boundary to fit 70; the full signature stays in the
  description. **Reassign or
  release** (`POST /projects/<slug>/tasks/<n>/release`, `assignee` = a member's account id, `pool`, or empty to keep the
  person and only end the claim) is for the assignee, a manager or above and admins (404 for anyone else; a pool task is
  managed by managers and above); it writes `task.release` or `task.reassign` (from, to, pool).
- **API** (personal tokens only, the project named as for every call): `GET /api/v1/tasks` (every task, with the runner
  working on each, never a claim id), `GET /api/v1/tasks/<N>`, `POST /api/v1/tasks/next` (`{runner}` → claims the account's
  next task: approved, building, changes requested, planning, then open; returns the task, the claim and `action`
  plan|build), `POST /api/v1/tasks` (record a terminal task as `queued`; with `"approval": "page"`
  it is proposed instead: stored as `plan_review` with its plan and items, claimed by the runner, approved on the page), `POST /api/v1/tasks/<N>/plan` (`{claim, plan, items}`),
  `.../heartbeat` (`{claim, state?: queued|building, note?, progress?}`; `progress` is the live step, see "My work and task progress"), `.../report` (`{claim, result: done|stopped, branch, pr_url, note}`). 409 = this runner no
  longer holds the task.
  `POST /api/v1/tasks/<N>/decide` (`{decision: approve|changes|reject, comment}`) decides on a waiting plan as the
  token's person, with the same rules as the task page (assignee or manager and above; `changes` needs a comment; 409
  when no plan waits; 404 for an unknown task); it records `task.plan.<decision>` with `"via": "api"`, so the Activity
  line ends "(through the API)", and returns `{task}`.
- Table `project_task` (init-db creates it). **Migration (task pool):** `python -m central init-db` makes
  `assignee_id` nullable in an existing database (`db.task_assignee_optional`: Postgres `ALTER COLUMN ... DROP NOT NULL`;
  SQLite rebuilds the table from its own CREATE statement and copies every row). Until it runs, adding a pool task fails;
  everything else works. **Rollback:** deploy the previous code after giving every pool task an assignee (the previous
  code's joins skip tasks without one).
- **The Supervise stage** (decision record 0012, Phase 8): every `/api/v1/supervisor/*` route below that says
  "supervisor role only" also accepts the personal token of a **developer or above** in the project, acting as the
  Supervise stage under their own sign-in; a `supervisor` account still works (back-compat). Anyone else gets 403, both
  for a project they are below developer in and for an unknown slug (only a supervisor account gets 404 for an unknown
  project, so a slug's existence is not revealed). Plan decisions by the stage follow the same auto/manual rules as the
  supervisor's (`tasks.can_decide(..., as_stage=True)`), and a task it adds needs `from` like the supervisor's. Every
  `supervisor.*` audit row written by a member carries `"as": "supervise stage"`. A runner pause or resume by the stage
  sets `runner.control_source = 'supervise'`, so the stage can undo its own pause but never a person's
  (`runners.paused_by_supervisor`); `init-db` adds that column. Tests: `tests/central/test_autonomy.py`.
- **Supervisor read API** (`supervisor.py`, personal tokens; these two routes are read-only): `GET /api/v1/supervisor/whoami` returns
  `{role, email}` for any valid token (role is `null` for a project token). `GET /api/v1/supervisor/state?project=<slug>`
  needs the `supervisor` account role (403 for any other role, 401 without a token, 404 only for an unknown project once the
  role is accepted). It returns `{project, tasks, runners, blockers}`: each task has the `/api/v1/tasks/<N>` fields plus
  `plan_rounds` (the count of the task's `supervisor.plan.changes` audit rows), `plan_decided` (the supervisor's decision
  on the task's current plan post, or null; a new plan post starts afresh) and `merged_at`; runners use the runner API
  shape plus `id` (what the runner-control route takes) and `paused_by_supervisor` (a pause the supervisor made, so
  the control step resumes only those); blockers are the open ones (`OPEN`, `ESCALATED`). No claim ids appear and nothing is written.
- **Add a task** `POST /api/v1/supervisor/tasks?project=<slug>` with `{"title", "description", "from", "assignee", "plan",
  "items", "priority", "depends_on"}` (the last two as on any task) (decision record 0010, 6a: the supervisor adds tasks that trace to work already asked for). Supervisor role
  only (403 otherwise, 401 without a token, 404 for an unknown project). `from` says what the task comes from and is
  required (400 without it); it is appended to the description as "From: ...". `assignee` is the email of a member who can
  run runners (developer or above; 400 otherwise, and never the supervisor itself), and that person's runner takes it;
  left out or null, the task goes to the pool.
  Without a plan the task is `open`; with `plan` and `items` (both or neither) it is `plan_review` with no claim and the
  usual "plan waiting" notification. Answers 201 with `{task}` and writes `task.create` (via `supervisor`) and
  `supervisor.task.add` (number, from, assignee, with_plan) audit rows. **A person decides plans on tasks the supervisor
  added (manual mode only):** on such a task the plan-decision route turns approve and changes into escalate
  (`"converted": true`). In auto mode (see **Autonomy** below) the supervisor decides them like any other. Tests: `tests/central/test_supervisor_api.py`.
- **Open tasks and the manual flag from the plugin** (decision record 0012, Phase 7): `POST /api/v1/tasks` takes
  `"approval": "open"` for a task to plan later, assigned to the caller or, with `"pool": true`, to nobody (the pool);
  no claim is taken (`task.create` with approval `open`). `POST /api/v1/tasks/<n>/manual` with `{"manual": true|false}`
  sets the manual flag for the task's assignee, a manager or above, an admin or the supervisor (404 otherwise; 400
  without a boolean), audited as `task.manual` via api. `/auto-runner:add` and `/auto-runner:manual` use them.
  Tests: `tests/auto_runner/test_central_tasks.py`, `tests/central/test_autonomy.py`.
- **Autonomy** (decision record 0012, Phase 3b): `project.autonomy` is `auto` (the default) or `manual`; owners and admins
  switch it on Settings › Repository (`POST /projects/<slug>/autonomy`, audited as `project.autonomy` with from and to).
  `project_task.manual` (0/1) is set on the task page by the assignee, a manager or above, or the supervisor
  (`POST /projects/<slug>/tasks/<n>/manual` with `manual=1|0`, audited as `task.manual`); the task page says who decides
  ("The supervisor (auto mode)" or "A person"). A task is decided in **auto mode** when its project is auto, it is not
  manual, and the plan-decision body's optional `autonomy` (the caller's repository setting) is not `"manual"`
  (`tasks.auto_mode`). On a manual task in an auto project the supervisor's approve and changes become `escalate`.
  `GET /api/v1/supervisor/state` answers `autonomy` and each task's `manual`; the task API shows `manual` too. Two
  columns are added by `python -m central init-db`. Tests: `tests/central/test_autonomy.py`.
- **Plan decision** `POST /api/v1/supervisor/tasks/<n>/plan-decision?project=<slug>` with
  `{"decision": "approve" | "changes" | "escalate", "reasons": [...], "policy_sha": "...", "comment": "..."}`. Needs the
  `supervisor` account role (403 otherwise, 401 without a token) and, for approve and changes, membership as manager (it
  calls `tasks.decide`, so the same rules apply: the plan must be waiting, else 409). `changes` without a comment uses the
  reasons as the comment. **Round cap:** the round count is the number of `supervisor.plan.changes` audit rows for the task
  (no column); a `changes` when it is already 2 becomes `escalate` (`"converted": true`). On a task the supervisor added itself, approve and changes also become `escalate`. Those two rules and the manager membership apply in
  manual mode only; in **auto mode** the supervisor decides without a membership, decides tasks it added, and a third
  `changes` becomes `approve` of the latest plan with the reason "the plan was already sent back N times: the supervisor
  approves the latest plan (auto mode)". `escalate` does not call
  `tasks.decide`: the plan stays in review, the managers are notified (the usual "plan waiting" notification) and a person
  decides. Every call writes one `supervisor.plan.<decision>` audit row (detail: number, policy_sha, reasons, round,
  converted). **Re-running is safe:** when the current plan post already has a supervisor decision the call changes
  nothing and answers 200 with `"already": true`. Tests: `tests/central/test_supervisor_api.py`,
  `tests/central/test_supervisor_e2e.py`.
- **Merge record** `POST /api/v1/supervisor/tasks/<n>/merge?project=<slug>` with
  `{"phase": "decided" | "done" | "failed" | "refused", "sha": "...", "method": "...", "reasons": [...], "evidence": {...},
  "merge_sha": "..."}`. Supervisor role only (403 otherwise, 401 without a token). It merges nothing: the supervisor's pass
  calls the forge between `decided` and `done` / `failed`. Each call writes one `supervisor.merge.<phase>` audit row (detail:
  number, sha, method, reasons, evidence, merge_sha, and on `done` the merged branch's fate when the pass sends it:
  `branch: {branch, outcome: deleted | gone | kept | failed, reason}`, T-36 Y9, unverified against the live service); `done` also sets `project_task.merged_at` and makes the task
  `done` (claim ended, drafted friction fixed, a `task.done` audit row with `via: merge`) unless it is already done or
  rejected. `sha` is required except for
  `refused`. `decided` for a merged task answers 409; `done` and `failed` need an earlier `decided` for the same SHA (else
  409). **Re-running is safe:** a `refused` that repeats the task's previous row (same SHA and reasons) and a `done` for a
  merged task change nothing and answer 200 with `"already": true`. The task page and the task list show "Merged <time>"
  once `merged_at` is set. Tests: `tests/central/test_supervisor_e2e.py`, `tests/central/test_tasks_pages.py`.
- **Release and reassign** `POST /api/v1/supervisor/tasks/<n>/release?project=<slug>` (`{"reason"}`) ends the claim
  (assignee, branch and pull request kept; `changed: false` when there is no claim) and
  `POST /api/v1/supervisor/tasks/<n>/reassign?project=<slug>` (`{"assignee": email or null, "reason"}`; null = the pool;
  400 without `assignee` or for a member below developer) gives the task to someone else. Supervisor role only (403), 404
  for an unknown project or task, 409 for a done or rejected task. Each change writes `task.release` / `task.reassign` and
  `supervisor.task.release` / `supervisor.task.reassign` (from, to, reason). Tests: `tests/central/test_task_pool.py`.
- **Deploy record** `POST /api/v1/supervisor/deploys?project=<slug>` with `{"phase": "started" | "done" | "failed" |
  "rolled_back", "sha", "reasons", "output", "task"}` (decision record 0012, Phase 5). Supervisor role only. It deploys
  nothing itself; the pass runs the project's deploy command between `started` and the result. One
  `supervisor.deploy.<phase>` audit row per call, `output` cut to its last 2000 characters; `done`, `failed` and
  `rolled_back` need an earlier `started` for the same SHA (409). `GET /api/v1/supervisor/state` answers `last_deploy`
  (`{sha, phase, at}` of the latest row, or null), so a pass deploys each base head once. Recent activity says
  "deployed", "deploy failed" and "rolled back". Tests: `tests/central/test_supervisor_e2e.py`.
- **Queue order** `PUT /api/v1/supervisor/order?project=<slug>` with `{"orders": [{"number", "rank", "reason"}]}`. Supervisor
  role only (403 otherwise, 401 without a token). Every number must be a task of the project (404) and every rank a whole
  number of 1 or more, with no number twice (400); on any error nothing is written. A rank equal to the stored `rank` is
  skipped; each changed rank is written and gets one `supervisor.order` audit row (detail: number, from, to, reason).
  Answers `{"changed": [numbers]}`. The state's task objects now carry `created_at`. No schema change (the `rank` column
  is from the priority item). Tests: `tests/central/test_supervisor_e2e.py`.
- Column `project_task.merged_at` (nullable; written by the merge route's `done` phase). **Migration:** run `python -m central init-db` once
  (it adds the column to an existing database and keeps all data); until then the new routes answer with the
  "database update needed" error. **Rollback:** deploy the previous code; the unused nullable column is harmless and may stay
  (to remove it: `ALTER TABLE project_task DROP COLUMN merged_at`).
- **Task priority and dependencies** (`project_task.priority`, `depends_on`, `rank`; all nullable). `priority` is an integer,
  lower is more urgent, NULL sorts last. `depends_on` is a list of task numbers of the same project (stored as JSON text,
  returned by the task API as a list). `rank` is the queue position within a priority; the supervisor's order step
  writes it (see **Queue order** below), and NULL sorts last. `priority` and `depends_on` are optional when a task is created: the
  "Priority" and "Waits for tasks" fields of the new-task form (numbers separated by commas, `#3, 4` also works) and the
  `priority` / `depends_on` keys of `POST /api/v1/tasks`. Create answers 400 for a priority that is not a whole number,
  a `depends_on` that is not a list of task numbers, a number that is no task of the project, or the task's own number.
  `POST /api/v1/tasks/next` keeps the status order (approved, building, changes requested, planning, open) and orders by
  priority, then rank, then number within each status; it skips a task while any task in its `depends_on` is not `done`
  (a rejected task never counts as done, so a person closes or edits the dependency). With none of the three set, the
  order is the old one (by number). The task API's task objects now carry `priority`, `depends_on` and `rank`.
  Tests: `tests/central/test_tasks.py`. **Migration:** run `python -m central init-db` once (it adds the three columns to
  an existing database and keeps all data); until then task queries answer with the "database update needed" error.
  **Rollback:** deploy the previous code; the unused nullable columns are harmless and may stay (to remove them:
  `ALTER TABLE project_task DROP COLUMN priority`, and the same for `depends_on` and `rank`).
- **Links between tasks** (`project_task.follow_up_of`, `duplicate_of`; nullable integers, a task number of the same
  project). A task can follow up another one, duplicate one, and `depends_on` one or more (as above). All three are
  accepted when a task is created (new-task form, `POST /api/v1/tasks`) and edited (the page's edit form, `PATCH
  /api/v1/tasks/<n>`; an empty value or `null` clears a link, a key left out keeps it). A number that is no task of the
  project, or the task itself, answers 400. Setting `duplicate_of` closes the task as `closed` with the reason
  "Duplicate of T-N" (audited as `task.edit` and `task.close`; a task that is building or already finished answers 409,
  and only an open task is created as a duplicate). The task page lists "Follow-up of", "Duplicate of" and "Depends
  on" and, looked up the other way, "Follow-ups", "Duplicates" and "Needed by". The task API's task objects carry
  `follow_up_of` and `duplicate_of`. Tests: `tests/central/test_task_links.py`. **Migration:** run `python -m central
  init-db` once (it adds the two columns). **Rollback:** deploy the previous code; the unused nullable columns are
  harmless and may stay (to remove them: `ALTER TABLE project_task DROP COLUMN follow_up_of`, and the same for
  `duplicate_of`).

### What a task cost and when it will be picked (central task #34)

- **Facts:** a plan post and a report may carry `facts`, an object of at most 64 KB (else 400 and nothing stored).
  They are merged into `project_task.facts` (JSON; init-db adds the column): `cost_usd`, `duration_s`, `attempts` and
  `window_points` add up across posts and reports, `runs` counts them, other keys are replaced by the newest. A plan
  post also stores `size`: S for 1-2 queue items, M for 3-5, L for 6 or more. `GET /api/v1/tasks/<N>` shows `facts`.
  The task page shows "What it cost: $1.20 · 14 min · 6 points of the 5-hour window · 2 attempts · size M" and
  "Similar tasks (size M) took ~X min and ~Y% of a 5-hour window": the medians over the project's other done tasks of
  the same size ("Not enough done tasks of size M yet to compare" under three).
- **Headroom:** `POST /api/v1/tasks/next` with `"plans_only": true` takes only a task to plan (changes requested,
  planning, open), for a runner keeping headroom for its person's own Claude use.
- **Pick-time estimates** (`picktime.py`): `tasks.candidates(db, project, account, runner, moment)` is the read-only
  order and skip rules of `take_next` (which now claims the first of them it can). `picktime.labels(db, project,
  moment)` walks each person's candidates on their watching runner with the earliest estimate: "Next" (an idle
  runner), "after #N (~M min)" (M = the person's median task time over their last 10 done tasks with a recorded
  duration, else 30 min, per task ahead; a runner building #N puts #N ahead), "after HH:MM (usage limit)" (while
  `limited_until` is ahead), "after Day HH:MM (weekly limit)" (a stored weekly utilization of 1); with no watching
  runner, "paused", "runner silent" or "no runner watching". A pool task goes to the watching runner with the earliest
  estimate, after that runner's own tasks, in take_next's order; a task waiting on an unfinished task or held by a live
  claim gets none. Every label starts with "Estimate: ". The board (cards and list) computes them once per page, and a
  waiting task's page shows its label under the status. They are estimates from the last beats only: a runner that
  stops, a task added ahead or a priority change moves them. Unverified on the live service.

### What a finished task did (central task #35; `summary.py`, `reports.py`)

- **Facts:** the runner's report carries what `autopr.task_facts` gathered (items with their tests, flagged files,
  commits, blocker answers, items set aside, browser evidence, follow-ups, the release); they are kept in
  `project_task.facts` with the cost (#34), the newest run's replacing the older.
- **Phases** (`summary.phases`), from the task's audit rows in order, adding up to the total: waiting to be picked
  (`task.create` to the first claim), planning (a claim that leads to a plan, and each `task.plan.changes`, to the next
  `task.plan.post`), waiting for approval (each post to the next approve or changes; the Supervisor's
  `supervisor.plan.*` count too), waiting to build (approve to the next claim), building (that claim to `task.report`
  done), waiting for merge (that report to `task.done`) and waiting for deploy (`task.done` to the first
  `supervisor.deploy.done` after it, else "not deployed"). A gap counts in the phase before it.
- **The views** (`summary.views`), as tabs on a done task's page (`?view=developer|project|product|client`, plain
  links): **Developer** (pull request and the merge record's evidence, commits, flagged files, tests per item, blocker
  answers, how to verify = each acceptance line, follow-ups); **Project** (the phases, attempts, retries = stopped
  reports, plan rounds = changes requested, cost, runner time, 5-hour points, size, who approved and who merged);
  **Product** (intent, out of scope, the change sentences of feature, fix and breaking items, pass or fail per item,
  browser evidence, the task's screenshots, decisions, release, live or not, limitations = items set aside,
  follow-ups); **Client** (an allow-list: title, the user-facing sentences, browser evidence captions, status, delivery
  date, what the client needs to do). Client status, the first that applies: an item set aside: "waiting for you"; a
  deploy after the merge: "live"; else "in testing". Every client sentence goes through `clean_for_client`, which drops
  anything with a path, link, email address, branch name or `$`. A fact nobody recorded reads "not recorded".
- **Client summary:** the Client tab has the same text in a read-only field with a Copy button (`_ui.copy_area`), and
  `GET /projects/<slug>/tasks/<n>/client-summary.md` (viewers, done tasks) serves it as text/markdown. Owners and admins
  switch `project.client_shows_cost` (Settings › Repository, `POST /projects/<slug>/client-shows-cost`, audited
  `project.client_shows_cost`); when on, the Client view adds the time taken and the cost.
- **Client links:** owners and admins switch `project.client_links` (`POST /projects/<slug>/client-links`, audited).
  On a done task, managers and above make a link (`POST .../tasks/<n>/share`, asks first, audited `task.share`; 403
  while client links are off, 404 for viewers), shown once in a copy field; only its SHA-256 is kept (table
  `task_share`). `POST .../share/revoke` (asks first, audited `task.share.revoke`) ends every live link of the task.
  `GET /share/<token>` needs no sign-in, shows only the Client view (`no-store`, `no-referrer`, `noindex`), answers 404
  for an unknown or revoked link or a project with client links off, and 429 beyond 30 requests a minute from one address
  (`ratelimit.allow`, shared across instances).
- **Report** (`GET /projects/<slug>/report`, viewers; the Report button on the board): tasks done per ISO week over 12
  weeks, the median cycle time and the median of each phase, the median cost and runner time per size (S, M, L), the
  rework rate (done tasks with a changes round or a stopped run) and the blockers' median answer time (`created_at` to
  `updated_at` of blockers past OPEN and ESCALATED). From stored rows only.
- init-db adds `project.client_shows_cost`, `project.client_links` and the `task_share` table. Unverified on the live
  service.

### Each Supervisor decision once (central task T-39)

Every developer's watcher runs a Supervisor pass, so two may act on the same thing at once; the first to record it wins:
- a merge `decided` answers **409** ("another supervisor is merging task N") while that task's latest merge row is a
  `decided` younger than 15 minutes (`supervisor.MERGE_LEASE`): a `done` or `failed`, or the time running out, ends it;
- a deploy `started` answers **409** ("another supervisor is deploying") while the project's latest deploy row is a
  `started` younger than 20 minutes (`DEPLOY_LEASE`), ended by `done`, `failed` or `rolled_back`;
- `POST /api/v1/supervisor/tasks` answers **409** while a task of the project that is not finished has the same title
  (case and spaces ignored), so a release is not added twice.
A plan decision was already once-only (`already: true`). The pass treats these 409s as skipped, not as errors.
Unverified on the live service.

### Bitbucket pull requests (central task T-40)

A Bitbucket Cloud pull request link (`https://bitbucket.org/<workspace>/<repo>/pull-requests/<n>`) is stored like a
GitHub one; `ui.pr_label` shows `#<n>` for both shapes. The service itself calls neither forge.

## Task screenshots (`attachments.py`)

- Images attached to a task, stored in the database (table `task_attachment`, data as `BYTEA`; init-db adds the table to
  an existing database). Only **PNG, JPEG, GIF and WebP** are kept, recognised by their first bytes (never by the name or
  the type the browser sends); at most **4 MB** each and **10 per task**. The name is kept as shown (last path part only).
- `POST /projects/<slug>/tasks/<N>/attachments` (multipart `file`, one or more; members except viewers, so developer and
  up; CSRF as every form): each good image is stored and audited (`task.attachment.add`); refused files are named with the
  reason on the task page (status 400) while the good ones are kept. Viewers get 403, non-members 404.
- `GET /projects/<slug>/tasks/<N>/attachments/<id>` (any member): the bytes with the stored content type,
  `X-Content-Type-Options: nosniff`, `Content-Disposition: inline` and `Cache-Control: private`.
- `POST .../attachments/<id>/delete`: the uploader or an admin, after a confirm step; audited (`task.attachment.delete`).
- **For the runner** (task API, personal tokens of a developer or above, the project named as for every call):
  `GET /api/v1/tasks/<N>` lists `attachments` (`id`, `filename`, `content_type`, `size`; no bytes), and
  `GET /api/v1/tasks/<N>/attachments/<id>` returns the bytes with the same headers as the page route. A project token gets
  403, a screenshot of another project's task (or an unknown id) 404. `autotasks.py next` downloads them (see the plugin
  README). Unverified until used against the live service.
- **Every request is capped at 4 MB** (`MAX_CONTENT_LENGTH`): a larger one gets 413 with a page (JSON under `/api/`)
  that names the limit. So one upload request carries at most 4 MB of files in total.
- The task page has a **Screenshots** section: a thumbnail of each image (the image itself, sized by CSS in
  `static/style.css`) linking to the full image, its filename, uploader and time, and a delete button under "⋯" for the
  uploader and admins (confirm step). Members except viewers get an upload form (`multipart/form-data`, `multiple`,
  `accept` limited to the four types) with the limits in words; viewers see the screenshots but no form. A refused file
  shows the reason above the page, which stays usable.
- **While adding a task**: the New task form (`multipart/form-data`) has the same file input for members except viewers.
  `tasks.task_add` creates the task first, then stores the files (`attachments.store_files`, audited as above), so a
  refused file never loses the task. The browser is sent on to the task page with the refusals in `?refused=`, signed
  with `SECRET_KEY` and bound to that task (itsdangerous, which ships with Flask), and the page names each refused file
  and why; a tampered value or one from another task shows nothing. The 4 MB request cap covers the whole form.
- **Paste and drag-and-drop** (`static/app.js`): forms with `data-paste-images` (the New task form and the task page's
  upload form) take pasted or dropped PNG/JPEG/GIF/WebP images into their file input through `DataTransfer` (pasted
  images are named `pasted-<n>.<ext>`), list the chosen files with their sizes, and warn when together they are over
  `data-max-bytes`. Text pastes are left alone; on a page with one such form a paste anywhere goes to it. Without
  JavaScript the plain file input still works. The browser behaviour is unverified until tried live (tests check the
  HTML and that the handlers exist).
- Postgres storage is unverified until used live (tests run on SQLite).

## Runner presence (decision record 0009; `runners.py`)

- `POST /api/v1/runners/beat?project=<slug>` (personal tokens only, developer or above) with
  `{label, state, task: N|null, spend_usd}`, sent by a watching runner each step and when idle. The first beat for a
  label creates the runner, owned by that person; a label belongs to one person per project, so another person's token
  gets 403 until the label is handed over: **Give runner** on the runner lists (`POST
  /projects/<slug>/runners/<id>/hand-over`, `account` = a developer or above, asks first) by the runner's person, a manager
  or above, admins or the supervisor (`runners.hand_over`; 404 for anyone else, 400 for a member below developer). It
  clears any pause or stop and writes `runner.reassign` (label, from, to). Returns `{runner, control}`, where `control` is `null`, `"pause"` (wait without claiming), `"stop"` (end
  cleanly) or `"wake"` (see Supervisor control below).
- **Supervisor control:** `POST /api/v1/supervisor/runners/<id>/<pause|resume|wake>?project=<slug>` (personal token of a
  `supervisor` account; anyone else gets 403, an unknown runner or action 404). The supervisor account also counts in
  `runners.can_control`. Pause sets `control` to `"pause"` (409 on a runner asked to stop). **Resume** works only when the
  pause was made by the supervisor (`control_by`); a person's pause or stop gets 403, nothing to resume 409. **`wake`** is a
  new `control` value: the next beat returns `"wake"` ("look for work now") and clears it, so it is said once; it is refused
  (409) while a pause or stop is pending. Repeating a call changes nothing (`changed: false`). Each change writes a
  `supervisor.runner.pause`, `.resume` or `.wake` audit row. The board and Runs pages show **"Paused by the
  Supervisor"** for a supervisor pause; what people do (Pause, Resume, Stop) is unchanged, and a person may resume the
  supervisor's pause. Unverified on the live service.
- **Claude usage on the beat** (central task #34): a beat may also carry `usage` (`{window: {"utilization": 0..1,
  "resets_at": epoch}}`, at most 8 windows), `usage_at` (an ISO time), `limited_until` (an epoch while a usage limit
  holds, or null) and `stop_at_percent` (1 to 100, or null); anything else answers 400 and stores nothing. A beat without
  those keys (an older plugin) leaves the stored values as they are. They are kept on the runner row (columns `usage`,
  `usage_at`, `limited_until`, `stop_at_percent`; init-db adds them) and the API's runner shows them. The runner lists
  (Runners panel, Runs, My work) show "5-hour 72% (resets 15:40) · weekly 41% (resets Mon 09:00)" with "as of ... ago"
  (the times in the viewer's zone: `<time data-clock>` in `app.js`), amber (`usage-warn`) at or above the runner's
  `stop_at_percent` (else 90), red (`usage-full`) at 100% or while limited, and "Paused: usage limit, resumes 15:40"
  while `limited_until` is ahead (`runners.usage_view`). Unverified on the live service.
- A runner whose last beat is 2 hours old or more is **silent** (`silent: true`); its next beat brings it back.
- Audit: `runner.start` (first beat of a label) and `runner.back` (a beat after silence); ordinary beats are not audited.
- Table `runner` (init-db adds it to an existing database). The task API is unchanged. Unverified on the live service.
- **On the pages** (`templates/_runners.html`): the board and Runs list the project's runners to every member, My work
  lists **Your runners** (your own; every runner for an admin). Each shows the person, the label, the state in words
  (*Watching for work*, *Building · task T-3*, *Planning*, *Paused*, *Silent*), the last beat, today's spend and a pending
  request ("Asked to pause", "Asked to stop").
- **Pause, Resume, Stop:** `POST /projects/<slug>/runners/<id>/<pause|resume|stop>`, for the runner's own person and
  admins only (anyone else gets 404, as for every hidden thing). Each asks first (the `data-confirm` dialog, or the
  confirm page without JavaScript; nothing changes without `confirm=1`), sets `control` (Resume clears it), and writes
  `runner.pause`, `runner.resume` or `runner.stop` to the audit (shown in Recent activity). Pause and Stop take effect at
  the runner's next beat; the watch loop obeys them from H12. Unverified on the live service.
- **Starting a watcher:** `/auto-runner:central` offers watch mode (`/auto-runner:auto watch`) as its optional last
  step once a checkout is connected and signed in; people read about it in `docs/central-guide.md` ("Hands-free work").
  The service needs nothing for it beyond `runners/beat` and the task API. Unverified on the live service.

## Notifications (`notifications.py`)

A `notification` row is kept per person for each thing that waits on them. Only enabled **members** of the project
get one: a site admin who is not a member gets none (they still see everything on My work). While a person has an
unresolved notification with the same key, the same event again adds nothing; once the thing no longer waits, every
notification with its key is marked resolved. Each new notification is also pushed to the person's browsers (see
"Sending pushes" below).

| Kind | When | Who | Text and link | Resolved when |
|------|------|-----|---------------|---------------|
| `plan` | a plan is posted (`tasks.post_plan`) or proposed for page approval (`POST /api/v1/tasks` with `"approval": "page"`) | the assignee, managers and owners | "Plan waiting: T-N title" → the task page | any decision on the plan; a reassignment |
| `changes` | a plan is sent back with changes | the assignee | "Changes asked on T-N title" → the task page | the next plan is posted; a reassignment |
| `assigned` | a Project Manager, Delivery Manager or admin adds a task for someone else, or gives a task to a new person (release with an assignee) | the new assignee | "Assigned to you: T-N title" → the task page | not resolved |
| `blocker` | a new raised blocker arrives through ingest | managers and owners | "Blocker waiting: question" → `/projects/<slug>/blockers/<id>` | the blocker is answered (`deliveries.record_decision`) |
| `run_stopped` | a `run_end` arrives with a non-zero exit and a reason someone must act on (not `usage_limit`, `usage_threshold`, `stop_file`, `claim_lost`, `queue_empty`, `max_iterations`) | the task's assignee, else the person whose token sent the events | "Run stopped on T-N title: <reason in words>. Next: <next step>" → the task page (a run without a task → `/projects/<slug>/runs`) | a new run starts on the task (`run_start` with that task) |
| `runner_silent` | a runner sent no beat for `runners.SILENT_AFTER` (2 h), its last state is not `stopped` and nobody asked it to stop | the runner's person | "Runner silent: <runner> has sent nothing since <time>" → `/projects/<slug>/runs#runners` | the runner beats again |
| `handover` | an account is disabled or a member removed while they own access items, systems or open commitments, or hold unfinished tasks (`knowledge_handover.departure`) | managers and owners | "<email> can no longer sign in (was removed from the project) and held N things only they knew: give each to someone or accept it." → `/projects/<slug>/knowledge#handover` | the person's last open handover item is given to someone or accepted |
| `due` | an open commitment is due within 7 days or overdue, or an access item is past its `rotate_on` (`knowledge_handover.remind_due`, at each contact) | the entry's owner, else managers and owners | "Due <date>: title", "Overdue since <date>: title" or "Rotate access title (rotation was due <date>)" → `/projects/<slug>/knowledge/<n>` | a new key each day; nothing resolves it |

**When a silence is noticed** (task #31). The service has no scheduler, so `runners.notify_silent` runs at each contact
with the project: any runner's beat, the Supervisor's `GET /api/v1/supervisor/state` (every 15 minutes while it
watches), and anyone opening the board, Runs or My work. A runner that dies while nobody touches the project is noticed
at the next contact. A watcher that stops cleanly (`.auto/STOP` or Stop on the page) sends a last `stopped` beat, so it
is never reported as silent. Neither kind needs a schema change.

Taking a task back without a new person leaves a plan that still waits for approval (and its notification) as it is.
`python -m central init-db` adds the table to an existing database.

**Bell and Notifications page.** Signed in, the top bar shows a bell linking to `/notifications`, with a count of the
person's notifications that are unread and still waiting (`notifications.unread_count`, from `shell`'s context
processor); the count is hidden at zero. The page lists only the person's own notifications (`for_account`): waiting ones
first, newest first, each with its project and time, and below them the resolved ones marked "Done" (never counted).
Each notification is a small form: `POST /notifications/<id>/open` marks it read and redirects to its link, only when
the link is a same-site path (`ui.safe_next`; otherwise back to the page); another person's id gets 404.
`POST /notifications/read-all` ("Mark all as read") clears the count. Both carry the CSRF token like every form; no
inline styles or scripts.

**Push subscriptions (`push.py`).** A `push_subscription` row (account, endpoint (unique), `p256dh`, `auth`, user agent,
`created_at`, `last_ok_at`, `failures`) records each browser where a person turned push on; `init-db` adds the table to
an existing database. `POST /push/subscribe` takes the browser's `PushSubscription` JSON (`endpoint`, `keys.p256dh`,
`keys.auth`) and `POST /push/unsubscribe` takes `{"endpoint": ...}`; both need a signed-in session (401 otherwise) and
the page's CSRF token in the `X-CSRF-Token` header (`auth._check_csrf` accepts the header when the form field is
missing; a missing or wrong token gets 400). The endpoint must be `https://` (400 otherwise). One row per endpoint:
subscribing again updates the keys, and if another person turns push on in the same browser the row becomes theirs.
Unsubscribe deletes the endpoint only when it is your own. Without all three `CENTRAL_VAPID_*` settings, subscribe
answers 409 and the Account page's "Notifications on this browser" section says push is not set up on this service.
With them, the section carries the public key, the CSRF token and both URLs as `data-` attributes, says in how many
browsers the account has it on, and holds the Turn on / Turn off buttons, hidden until the browser script (N4) finds
push support.

**Service worker and the browser side.** `GET /sw.js` serves `static/sw.js` from the site root as `text/javascript`
with `Service-Worker-Allowed: /` and `Cache-Control: no-cache`, so it can control scope `/`. On `push` it shows a
notification from the JSON payload `{"title", "body", "link"}` (title defaults to "auto-runner"); on
`notificationclick` it focuses a tab already showing the link or opens one. Links are same-origin only: any other
link opens `/notifications`. In `static/app.js`, when the Account page has the push section and the browser supports
service workers, `PushManager` and `Notification`, the script registers `/sw.js`, shows Turn on or Turn off for this
browser's state, and: Turn on asks permission, subscribes with the VAPID public key from `data-vapid-public-key`
(`userVisibleOnly`) and posts the subscription to the subscribe URL with `X-CSRF-Token`; Turn off unsubscribes the
browser and posts its endpoint to the unsubscribe URL. Requests go only to same-origin URLs; no inline script, so it
works under the CSP (`default-src 'self'` covers the worker and `fetch`). Not yet tried in a real browser
(**unverified**); the tests check the headers and that the handlers exist.

**Ask once per browser.** When push is set up (all three VAPID settings), every signed-in page except the Account page
(which has its own section) carries a hidden bar under the top bar, `<div class="push-ask" data-push-ask>` with the
public key, the CSRF token and the subscribe URL, the text "Get a notification when a plan or blocker waits for you."
and the buttons **Turn on** and **Not now** (`shell.py` adds `push_ask_key` to the page context; `base.html` renders
it). `static/app.js` shares `enablePush(box)` (permission, register `/sw.js`, subscribe, post) between the Account page
and the bar, and shows the bar only when the browser supports push, `Notification.permission` is not `denied`, this
browser has no subscription yet and `localStorage["push-ask"]` is unset (storage errors keep the bar hidden). Turn on
subscribes, hides the bar and stores `done`; a refusal shows the same "blocked" message in the bar; Not now hides it
and stores `dismissed`. Not yet tried in a real browser (**unverified**).

**Sending pushes.** `notifications.notify` pushes each notification it adds to every subscription of its recipient
(`push.send_to_account`), with the payload `{"title": project name, "body": text, "link": link, "tag": key}`, through
`push_sender(subscription, payload, vapid, timeout=5)`: in production `push.push_sender`, which uses `pywebpush` (in
`requirements.txt`) with the VAPID private key and `CENTRAL_VAPID_SUBJECT` as the `sub` claim; tests set
`app.config["PUSH_SENDER"]` to a fake. The notification row records `push_state`: `off` (with the reason in
`push_detail`) when the VAPID settings are missing or the person has no subscription, `sent` when at least one browser
took it, or `failed` with the reason in `push_detail`. A 404 or 410 from the push service deletes that subscription
(the browser dropped it); any other failure adds one to its `failures`, and a success sets `last_ok_at` and resets
`failures`. Pushing never raises into the caller: the request that caused the notification still succeeds. A repeated
event that adds no notification sends no push. The push goes out before the caller commits, so if the caller's
change is then rolled back, the person may already have been pushed about it. Each request waits at most 5 seconds,
in the request that caused the notification. Not yet tried against a real push service (**unverified**); the tests use
a fake sender.

**Delivery and the notification log.** Each row on `/notifications` says how it reached the person
(`notifications.delivery`): "push sent", "push failed: <reason>" (the reason from `push_detail`), "push off" (no VAPID
keys or no browser with push turned on), or "in-app" for rows where no push was tried (made before pushing existed).
Admins also have `GET /admin/notifications` ("Notification log", linked from Accounts): the newest 200 notifications
across everyone (`notifications.recent`), each with its recipient, project, kind, delivery and time, newest first.
`?account=` (an account id or email) and `?kind=` (`plan`, `changes`, `assigned`, `blocker`) narrow it, together or
alone; an unknown account or kind lists nothing. Anyone else, signed out included, gets 404, like every admin page.
Delivery words for real pushes are **unverified** until push is tried live.

## Presentation (UX audit foundations)

- The CSP allows styles and scripts only from the app's own files, so no template has an inline `style=` or inline
  script (a test enforces it): looks live in `static/style.css`, behaviour in `static/app.js`, and every page works
  without JavaScript.
- `ui.py` gives every page one way to show things: `ago` / `when_abs` (relative and absolute time, from the injectable
  clock), one status vocabulary with tone and shape (`STATUS`), runner reasons in words (`reason_text`, `next_step`;
  for example `suite_red`: "stopped: the full suite was red before the push", next "Read the run log and fix the failing tests."),
  people (`display_name`, `initials`; `account.name` when set, else the email's local part), runners
  (`runner_label`), `plain` (text a runner sent without terminal colour codes or control characters; ingest applies it to
  new blocker questions and the pages to stored ones), and `md`, an escape-first Markdown subset for plans: headings, lists, bold, italic, code, fenced code blocks, pipe tables (in a sideways-scrolling `.table-wrap`) and `http(s)` links (`rel="noopener noreferrer"`; other URLs stay text); no HTML. `templates/_ui.html` holds
  the matching macros (status chip, person, runner, time, progress, copy field, empty state, danger form).
- **Actions that cannot be undone ask first:** remove a member, disable an account, revoke all of an account's tokens,
  revoke a personal or machine token, replace a machine token, reject a plan, take a task back or give it to someone
  else. Without `confirm=1` the route answers with a page saying what will happen and posts the same form again; with
  JavaScript a dialog asks instead (`data-confirm` on the form).
- `account.name` (nullable) is added by `init-db`.
- **Theme: light by default.** Pages render `<html data-theme="light">` whatever the system setting; dark colours apply
  only under `:root[data-theme="dark"]` in `static/style.css`. `ui.theme()` reads the `theme` cookie (`dark` switches,
  anything else is light) and a context processor hands it to `base.html`.
- **Contrast rule.** Text must reach WCAG 4.5:1 in both themes. The attention pill uses `--on-attn-mark` on
  `--attn-mark`, and `.decision-bar` sets `--muted` to `--attn-muted` so muted text reads on `--attn-soft`.
  `tests/central/test_theme.py` parses `style.css` (`:root` and `:root[data-theme="dark"]`) and checks those pairs with
  the WCAG formula; change a colour there and the test tells you if it fell below 4.5.
- **Dark mode toggle.** The top bar (signed in and signed out) has one button, "Dark mode" when light and "Light mode"
  when dark. It posts `theme` and `next` (the current path) to `POST /theme` (`auth.py`, CSRF checked like every form),
  which accepts only `light` or `dark` (anything else is 400 and sets nothing), sets the `theme` cookie for one year
  (`Secure; HttpOnly; SameSite=Lax; Path=/`) and redirects to `next` through `ui.safe_next` (default `/my`).
- **Accessibility and phones (phase 4d).** Every page starts with a "Skip to content" link to `main#main`; every
  `summary` has the focus ring; the open phone drawer keeps Tab inside it. Text colours meet WCAG AA (4.5:1) on their
  backgrounds in both themes (light `--muted` #5d6679, `--ok` #237a35, `--td-p2` #c81e1e; dark `--td-p2` #fa8c8c), and
  `tests/central/test_a11y.py` checks those pairs plus that every button and link on the main pages has a name. On a
  phone the task page's steps wrap, a Now chip's menu stays on screen, and chips are at least 32 px.
- **The other pages on the same blocks (phase 4c).** My work's section headings carry icons, its task rows show the
  number as on the board (`.task-no`) with the shared `ui.avatar` and `ui.priority`; priority marks everywhere
  (`ui.priority`, `_todo.html`, Now's chip) put the board's priority icon before the P-number; to-dos use sprite icons
  for the estimate, repeat, checklist, outputs, due chip and drag handle instead of emoji (`repeat`, `paperclip`,
  `grip` added to `icons.svg`). Cards and action cards share the radius and elevation tokens.
- **UI building blocks (phase 1 of the board redesign).** `static/style.css` starts with scale tokens: spacing
  `--sp-1`…`--sp-6` (4–24px), type `--fs-xs`…`--fs-lg`, radius `--r-sm`/`--r-md`/`--r-lg` and elevation
  `--elev-1`…`--elev-3` (with dark variants). New components use them; older rules move over page by page.
  `static/icons.svg` is one sprite of `<symbol id="i-…">` icons (Lucide paths, ISC licence noted in the file), used
  same-origin so the CSP allows it. `_ui.html` adds `icon(name, label)`, `avatar(email)` (initials, or an empty ring
  when unassigned), `lozenge(text, tone)`, `priority_icon(t)` and `task_card(t, project)`, the compact card the
  project board uses (keeps `data-task` and `data-task-open` for the side panel). `tests/central/test_pages_style.py`
  checks that every literal `icon("…")` in a template exists in the sprite.

## The frame (UX audit, PR 2; `shell.py`)

- Signed in, `/` goes to **Now** (decision record 0014; see "Now" below). The frame follows `docs/designs`: a left sidebar (Now; My work with the number of
  decisions waiting for you; one **Projects** list, by name, in an order that stays put as you move between projects
  (the open one is highlighted, and swapped in for the last when it would be past the limit), each with its marker:
  waits for you, running or blocked, and a legend of only the markers shown; Admin for admins, a Light | Dark switch,
  Settings, Log out) and a top bar (brand, "Updated … ago", the bell, the account menu with Account, My tokens, Sign
  out). My work filters by project with chips on the page itself (`?project=<slug>`), not in the sidebar, so each
  project is listed once.
- `/projects/<slug>` opens the project's board, which replaced the Overview. **Every project page has the same head
  and tabs** (`_project.html` `header`, phase 2 of the board redesign): section pages (Board, Blockers, Runs, Knowledge,
  Report, Timesheet for managers, Settings) show the project's name, repository, your role and members with New task,
  then the tab row with the section marked; detail pages (a task, a blocker, a knowledge entry, a new task, a client
  link) show the breadcrumb `Projects / <project> / <section> /`, the tabs with their section marked, and their own
  heading. The tabs carry the counts from `shell.project_nav`: open tasks on Board, blockers waiting on Blockers, live
  runs on Runs. Below the board, Recent activity | History and Runners | Runs (`shell.board_lower`).
- **The sidebar folds.** The menu button at the left of the top bar (shown by `static/app.js`) folds the sidebar to an
  icon rail on a wide screen and remembers it in the `side` cookie (`rail` or `full`, one year); `ui.side_rail()` puts
  `class="side-rail"` on `<html>` so the page renders folded from the start. In the rail every item is its icon with
  its name as a tooltip, projects are squares of their initials with their marker, and Admin is one shield that opens
  Accounts. On a phone (820px or narrower) the same button opens the sidebar as a drawer over the page; Esc, the
  backdrop or a link closes it. Without JavaScript the sidebar shows in full, as a strip on a phone.
- **Settings**: Members (`/settings/members`), Repository (`/settings/repository`), Machine tokens (`/settings/tokens`;
  `/projects/<slug>/tokens` redirects). At the end of Repository, site admins get **Delete project**
  (`POST /projects/<slug>/delete`, audited `project.delete`, 404 for anyone else): type the slug, then confirm. The
  project goes for every member with its tasks, plans, blockers, runs, screenshots, timesheet and machine tokens, and
  cannot be brought back; accounts, audit rows, people's own to-dos and the git repository stay. Tests:
  `tests/central/test_project_delete.py`. The projects list is cards with what waits in each.

## People and access (UX audit PR 5)

- **Settings › Members**: People with their email, when they were last active (newest of their sessions and personal
  token use; nothing new is stored), a role select that saves itself (a Save button without JavaScript), and Remove
  under a "⋯" menu (asks first). **Invite people** opens a small form; the one-time link comes back in a copy field.
  **Pending invites** lists people who have not set a password, with when their link expires, **New invite link** and
  **Cancel invite** (`POST /projects/<slug>/members/<id>/cancel`, owners and admins, asks first): the link stops working
  and they leave the project; the account stays without a password, so the email can be invited again.
- **Settings › Machine tokens**: a new token comes back in a copy field; Replace and Revoke ask first.
- **Admin › Accounts**: search (`?q=`), each account's projects count and last active, role select that saves itself,
  and Send reset link / Revoke tokens / Disable under "⋯". **Add account** opens a small form.
- **My tokens**: one row per computer with when it signed in and was last used; Revoke asks first.

## Sign-in, invite, device and Account (UX audit PR 6)

- **Sign in**: one focused card with Show for the password. A failed sign-in gets the same words for every cause (unknown
  email, wrong password, locked, disabled) plus how the lockout works (5 wrong tries, 15 minutes), so it never says
  whether an email has an account.
- **Invite / reset link** (`/invite/<token>`): an invited person can give their name (optional, `account.name`); the
  password has Show and a live checklist (12+ characters, both the same) from `app.js`. The server's rules are
  unchanged and decide; a bad name refuses the form and leaves the link and the password unset.
- **Device** (`/device`): the code large, the computer and repository, and a countdown to when the code expires; Deny
  and Approve.
- **Account** (`/account`, was Password): your name (`POST /account/name`) and your password (`POST /account/password`,
  as before; `GET /account/password` redirects here). Admins set anyone's name from Accounts
  (`POST /admin/accounts/<id>/name`). Name changes are audited as `account.name`. The page also lists **Your Claude
  accounts** (from `identities.of_account`); on **Runs**, a run sent with a personal token shows the person's name,
  username and Claude account (runs from project tokens keep the old text; unverified in production).
- **Team Claude accounts**: the project's Members page shows each member's Claude accounts
  (`identities.team_view`), marks one reported by more than one member as "shared" and warns when one username is
  reported by more than one member. Runs has a second chip row `?claude=<name>` ("All Claude accounts" plus one chip
  per Claude account of the project); it combines with `?outcome=` (each row's links and the outcome counts keep the
  other's value) and an unknown value shows no runs. Read-only for every member role.

## My work and task progress

- `/my` (**My work**, first in the top bar; everyone signed in): across every project the person can see (all for an admin),
  narrowed to one with `?project=<slug>` (`mywork.py`). **Waiting for you**: plans they may decide and blockers they can
  answer (manager and above), as cards; a plan of two items or fewer is approved right on its card (the decide form's
  `next`, a same-site path only, brings them back), a longer one opens to be read. **In progress**: their own unfinished
  tasks first, then every other task a runner is on, each once, with build progress and a warning when a runner went
  quiet. **Recently done** with pull requests. Reloads every 30 seconds; nothing is sent to anyone.
- Plan posts and runner reports are audited (`task.plan.post`, `task.report`) for the task's Activity.
- A run names the task it builds (`task` in its `run_start` and `run_end` events, plugin 0.21.0+), so the **task page**
  shows the build live: items done out of the task's own items, the item in progress, the latest run's state and tests,
  blocked items, and every run of the task. The runs page links each run to its task.
- **Live step** (task #37). The runner sends its latest step with the task heartbeat:
  `POST /api/v1/tasks/<n>/heartbeat` with `progress: {item, phase, step, step_at}`. `phase` is one of `starting`,
  `agent`, `tests`, `checks`, `push`, `pr`, `done` (`tasks.PHASES`); `item` is a queue item id; `step` is a label of at
  most 120 characters, with control characters removed and secret-looking strings redacted like events; `step_at` is
  stored in one format. Bad progress answers 400 and changes nothing; only the claim's runner may send it (409
  otherwise). Only the latest step is kept (`project_task.progress` and `progress_at`, added by `init-db`), and the API
  shows it as the task's `progress`.
  The task page's live part (`templates/_task_live.html`) shows the items bar, the run's phases with the current one
  marked, the step ("`E2` editing central/runs.py") and "last step … ago". While the task is building or queued, the
  page fetches `GET /projects/<slug>/tasks/<n>/progress` (that part alone, viewer and above, `Cache-Control: no-store`)
  every 8 seconds and swaps it in place; the rest of the page (items, activity) reloads every 2 minutes instead of 30 seconds. The tab must be visible; `X-Live: off` stops the
  polling once the task is done, and a failed fetch keeps the last view. Nothing is pushed to the browser: polling suits
  a serverless host.

## Planning tasks (central task T-55; `taskplan.py`)

What My to-dos had first, for project tasks. None of it changes which task a runner takes next.

- **Fields:** `project_task.due_on` (a date), `labels` (a JSON list) and `est_minutes`, beside the existing `priority`;
  each value follows the to-dos' rules. Set on New task, **Edit task** (the assignee, or a manager or above; audited
  `task.edit`), `PATCH /api/v1/tasks/<n>` and the MCP tools `add_task` and `edit_task` (`priority`, `due_on`, `labels`,
  `est`). Cards and the list show them.
- **Due:** "today" is the viewer's, from the `tz_offset` cookie app.js sets, else their last to-do's. **My work** lists
  the person's unfinished tasks due today or overdue at the top.
- **Filters** on the board and the list: `?q=` (titles and descriptions), `priority`, `label`, `due`
  (today|week|overdue), `sort` (priority|due|updated) and `who` (repeated assignee emails, `none` for the pool). The
  toolbar (phase 3 of the board redesign) is one row: search, the people as avatar chips (`who`; Me first, Unassigned
  last), a **Filter** menu holding due, priority, label, sort and Mine only (its button is marked while one is set), and
  **Group by**. With `app.js` a change applies at once; without it the Apply button does.
- **Swimlanes** (`?group=assignee|priority|label`, `taskplan.lanes`): the five columns split into collapsible lanes,
  column heads once on top. People by name with Unassigned last; P1 to P4 always (empty lanes too, as drop targets),
  other priorities after them, No priority last; labels A to Z with No label last, a task with several labels in each.
  The choice is kept in the `task_group` cookie (like `task_view`; `group=none` forgets it). A board refresh keeps
  folded lanes folded.
- **Drag to set priority:** grouped by priority, a card its viewer may change (`can_manage`: the assignee, a manager or
  above, the supervisor; marked `data-can-edit`) is dragged with a mouse or pen to another lane in its own column, or
  moved with Alt+Up/Down when focused. Columns are never drop targets: runners own status. The move shows at once and
  posts `priority` to `/tasks/<n>/edit` with `X-Task-Board: 1`, which answers JSON (`{number, priority}`, or `{error}`
  with 404 or 400); on failure the card goes back and the board message says why. Touch screens edit on the task page.
- **Editing on the card** (phase 4): on a card its viewer may change, the title (a pencil), the priority, the due date
  and the avatar are buttons (`data-tchip`) that open a small editor (`app.js`). Title, priority and due save through
  `/tasks/<n>/edit` with `X-Task-Board: 1`, whose JSON now carries `undo` (the old values of what changed; "nothing to
  change" is a 200 with no undo), and a toast offers Undo for 5 s. The assignee picker lists the developers and above
  (`<template data-card-people>`), Me and Pool; `/tasks/<n>/release` with the same header answers 409 with the
  question (`confirm`, `detail`, `action`) until it is posted again with `confirm=1`, so the wording is the confirm
  page's own, and reassigning has no Undo. Toasts live in `base.html`'s `[data-toasts]` (polite); errors stay in the
  board's `[data-task-msg]` (alert). Read-only cards render as before.
- **Board feel** (phase 4b):
  - **Reloading in place:** with `app.js`, the toolbar's form (`data-board-filters`) reloads only the board and the
    toolbar, with grey placeholder cards meanwhile, and `pushState`s the address; Back reloads the same way, and any
    failure falls back to a normal page load. Autosave is one delegated `change` listener, so a swapped toolbar keeps it.
  - **Shortcuts** (board only, off while typing, with a modifier or while a dialog or picker is open): `c` add a task,
    `/` search, `j`/`k` next or previous card (every card takes focus; read-only ones with `tabindex="-1"`), `Enter`
    open the focused card, `?` the list (`dialog[data-keys]`).
  - **Empty columns** say what goes there; with filters on they say so, with a Clear link.
  - **Waiting note:** estimates that predict nothing ("paused", "runner silent", "no runner watching";
    `picktime.quiet`) leave the board's cards and become one note above the columns with the count and a Runs link.
    The list and the task page keep the full text.
- **Long columns:** an ungrouped column shows its first 50 cards (`COLUMN_CAP`) and an "N more in the list" link to the
  matching List tab.
- **Quick add** (`POST /projects/<slug>/tasks/quick`): `Fix the login page fri !1 #bug ~2h`, for yourself, the pool or
  (those who may assign) a member. A time, `@name` and `every ...` stay in the title: a task has no field for them.
- **Workload:** each member's estimated hours for the next seven days, flagged above 9 h a day, above the board; also
  beside each name in New task's "For" list, and a warning on My work. It adds up every project the viewer can see, and
  never anyone's private to-dos.
- **Side panel:** a task's title opens it over the board or list (`?open=<n>`; Esc closes, Up and Down go to the next
  card). It shows the task page's `[data-task-body]` (`_task_body.html`), so the forms and rights are the page's own;
  a form posts with fetch and the board refreshes. Without JavaScript the title opens the page.
- **Deploying:** run `python -m central init-db` for the three columns. Until then the pages work and the fields read
  empty; saving one answers the "needs a person" page.
- **Tests:** `tests/central/test_taskplan.py`.

## Now (decision record 0014; `now.py`, `autofill.py`)

The home page (`/now`, first in the sidebar): a live day calendar of the person's own to-dos that answers "what do I
do right now?". A person types only a time slot and a note; the project, priority and labels are filled in for them.

- **Full screen:** the day bar's button (or the F key) hides the menus and lets the day fill the window, with Now and Next shrunk to a strip; Esc leaves it, and the choice is remembered in the browser so a wall screen that reloads comes back the same way.
- **Now and Next:** the to-do whose slot holds the present minute (the most urgent when several do), with **Done**,
  and the next one to start; otherwise "Free until 15:00" or "Nothing planned for the rest of today".
- **The day** (`?day=yyyy-mm-dd`, with ‹ › and Today): to-dos with a time on that day, placed by start and length
  (the estimate, else 30 minutes, marked `?`), overlapping ones side by side, from 07:00 to 21:00 or wider when a
  slot is outside. A red line marks the present minute and moves every 30 s. **No time yet** lists the day's open
  to-dos without a time (and, on today, overdue ones). The page reloads every 2 minutes unless you are typing.
- **Adding:** the box takes a slot and a note: `3-4pm call the vendor about the invoice`, `15:00-16:30 review`,
  `10 to 11am standup`, `3pm 45m deploy` (all todoparse; `3-4` without am/pm or a colon stays text). Dragging down the
  day (mouse or pen), or tapping it, picks a slot in 15-minute steps and asks only for the note. A note without a time
  is due on that day with no time. `@project`, `!1` and `#label` typed in the note still win.
- **Autofill** (`autofill.py`; rules by default, no network): the project is scored by the note's words against
  each visible project's name and slug, the person's past to-dos in it and its recent tasks, weighted by how rare each
  word is; a to-do whose guess the person corrected counts double. With no matching word it is the person's most used
  recent project, at low confidence. Labels come from the person's own labels (and `meeting`, `bug`, `email`,
  `review` from everyday words); the priority from words (`urgent`, `asap` -> 1; `deadline`, `client` -> 2;
  `someday`, `idea` -> 4), else the project's usual one, else 3.
- **Groq and the comparison** (`CENTRAL_AUTOFILL`, see Environment variables). `groq` asks Groq's OpenAI-compatible
  API (4 s timeout) with the note (secret-looking text redacted by `ingest.redact_text`), the person's project names
  and labels, and nothing else. A project or label not offered, or a priority outside 1–4, takes the rules' value; a
  failed call (status, timeout, rate limit, a reply that is not JSON) shows the rules' guess and is kept with its
  error. `compare` runs both on every slot and shows Groq's on odd to-do numbers and the rules' on even ones, so
  neither collects every accepted answer. **Admin > Autofill** (`/admin/autofill`) and `python -m central
  autofill-report` show, per guesser, how often each filled field matched what the to-do had once done or 24 h old,
  how often people corrected the shown guess, how often Groq fell back, and the median time.
  `python -m central autofill-eval --email <someone>` scores both at once on that person's past to-dos with a
  project (each guessed from its title with itself left out; Groq only with `GROQ_API_KEY` in that shell, 2.1 s
  apart for the free tier). Each distinct Groq failure is printed under the table with the reason Groq gave (a 403 or
  401 means the key or the request was refused; Groq's front end needs the User-Agent central sends). The key must be
  in the shell's environment: central reads no `.env` file. Then a person sets `CENTRAL_AUTOFILL` to the winner.
- **Chips** show each to-do's project, priority and labels; a field the guess filled below 0.5 confidence shows a
  dashed chip with `?`. Clicking a chip changes it (`POST /now/todos/<n>/chip`), which marks the guess corrected.
- **Table** `todo_guess` (made by `python -m central init-db`, which also adds its `error` column to an older one):
  each guess, its source and model, which fields it filled, its confidence per field, whether it was shown, the time
  it took, an LLM error, and what the person changed. Before init-db the page works and nothing is kept.
- Without JavaScript the day is a list in time order, chips are menus with Save, and the box adds slots.
- **Tests:** `tests/central/test_now.py`, `test_autofill.py`, `test_autofill_groq.py` (Groq through a fake sender; no
  network).

## My to-dos (central task T-41; `todos.py`)

Each person's private to-do board for work outside central's projects: a meeting with a prospect, a demo to the CEO,
research, a project that is not on central yet. **My to-dos** is in the sidebar under My work, with the number due
today or overdue.

- **Private.** Every query is scoped by the signed-in account. Another person, an admin and the supervisor get 404 on
  every to-do route.
- **Admins add for others.** A site admin's quick-add line has a **For** choice (every other enabled person; agents keep
  no to-dos): the to-do goes on that person's board, read with their own projects and time zone, its notes start with
  "Added by <admin>.", and the audit row is `todo.add_for`. The admin sees a confirmation but still cannot open, change
  or list it. MCP: `add_todo` with `for` (an email). Others sending `for` are refused. (Adding tasks for members of any
  project was already open to admins: New task's "For".)
- **Statuses:** To do (`todo`), In progress (`doing`), Waiting (`waiting`), Done (`done`) and Dropped (`dropped`, with
  a reason). The board shows the first four columns. Done keeps 30 days (`ARCHIVE_DAYS`); older done to-dos and every
  dropped one are under **Archive** (`/todos/archive`) and can be reopened from their page.
- **Quick add** (`todoparse.py`): one line such as `Demo to CEO fri 3pm !1 #sales @CBPP`. `!1`–`!4` is the priority
  (1 is the most urgent), `#label` a label (at most 10), `@name` a project (a central project the person sees, by slug
  or name, else kept as a plain name). Dates: `today`, `tomorrow`, a weekday (the next one; today when it is today),
  `next week` (next Monday), `dd/mm` (next year when already past), `dd/mm/yyyy`, `yyyy-mm-dd`. Times: `3pm`,
  `3:30pm`, `15:00`, optionally after `at`. A time without a date means today. A slot (`3-4pm`, `15:00-16:30`,
  `3pm 45m`) also sets the estimate to its length. The rest is the title.
- **Due dates** are the owner's local date and time (`due_on`, `due_time`). The page's script sends the browser's
  offset from UTC (`tz_offset`, minutes); without it the person's last offset is used. That offset decides "today",
  "overdue" (a past date, or today's time gone) and how the date reads ("Today 15:00", "Fri 4 Dec").
- **Board and list.** The list view filters by priority, label, project, due (today, this week, overdue) and a
  title/notes search, and sorts by priority, due date or last change.
- **Moving cards.** The script drags cards (pointer events, so mouse, pen and touch, from the card's ⠿ handle; a
  mouse can drag the whole card) and moves a focused card with Alt+arrow keys. Each move is
  `POST /todos/<n>/move` with JSON `{status, position}` and the page's `X-CSRF-Token`. The answer is the new order of
  every column; on an error the card goes back and the message says why. Without JavaScript the ◀ ▲ ▼ ▶ buttons on
  each card post `dir` (left, up, down, right). Positions (`pos`) are renumbered 0..n-1 in one transaction.
- **Edit on the board** (central task T-44). With the page's script, a click on a card's title (or Enter on a
  focused card, or a title in the list view) opens a **side panel** with the to-do's content (`GET /todos/<n>/panel`,
  owner only, `no-store`; a bottom sheet under 720 px). The page and the panel share `_todo_body.html`. The address
  becomes `/todos?open=<n>` (Back and Esc close; Up and Down open the card above or below; focus returns to the
  card). Fields save as you leave them ("Saved ✓"); the status menu (`POST /todos/<n>/status`) moves it at once;
  every other form in the panel (checklist, files, links, split, send, drop, delete, with its confirm step) posts
  with fetch. On a card: double-click the title (or F2) to rename it in place, chips for priority, estimate and due
  date open a small picker, and ✓ marks it done. Every to-do action answers JSON when the script sends
  `X-Todo-Panel` (`1` for an action, `fields` for a field save): `columns` (`_todo_columns.html`), `load`
  (`_todo_load.html`), `panel` (`_todo_panel.html`), `number`, `closed` after a delete, `go` after send to a project,
  `error` for a partly refused upload; refusals answer `{error}` with their status. Without the script every link
  and form works as before.
- **The to-do page** (`/todos/<n>`) edits the title, notes, priority, due date and time, repeats, labels and project,
  and has a checklist (add, tick, reorder, delete; at most 100 items) with a progress bar.
- **Close, drop, reopen, delete.** Done sets `done_at`. Drop needs a reason. Reopen puts it back in To do. Delete
  asks first and removes its checklist, files and links.
- **Repeating** to-dos (daily, weekly, monthly): when one is done, the next is added once (`repeat_next`), due one
  period after its due date (or after today when it had none; a monthly one due on the 31st lands on the month's last
  day), with the same title, notes, labels, priority and project, the checklist unticked and no outputs.
- **On chosen days, done or not** (central task T-42): `repeats` `days` with `repeat_days` (seven 0/1 characters,
  Monday first). Set it on the to-do page (Mon to Sun boxes, with Every day and Weekdays shortcuts) or in quick add:
  `every day`, `every weekday`, `every weekend`, `every mon wed fri` or `every mon,wed,fri`. Without a due date it is
  due on the first chosen day. On each chosen day the latest to-do of the schedule is brought to today
  (`todos.run_schedules`): a done or dropped one gets a new copy due today (same fields and time, checklist unticked,
  no outputs, linked by `repeat_next`); an open one is moved to today, never copied twice. Central has no scheduler,
  so this runs when the person opens any page (the sidebar count), `/todos` or My work, by the to-do's own time-zone
  offset; days nobody opened central are not back-filled. Repeats Never, or deleting the latest one, stops it. Cards
  show "↻ every day", "↻ weekdays" or "↻ Mon Wed Fri". `todo.repeat_days` is added by `init-db`, like T-43's `est_minutes`, `part`, `parts` and `split_of`.
- **Colours** (central task T-43): To do cards in reds by priority (P1 darkest, no priority lightest), In progress in
  yellow, Waiting in reds that darken with days waited (under 1, 1 to 3, more; `updated_at`) and a dashed edge (a
  blocker), Done in greens by how fast it was done, from added to done (the same day the brightest, one to three
  days softer, longer the most muted). Classes `s-<status>` with `p0`–`p4`, `w0`–`w2` or `g0`–`g2` (`todos._shade`);
  the colours are `--td-*` variables for the light and dark themes. Column tops and titles match.
- **Estimated hours** (T-43): `todo.est_minutes`, typed as hours on the to-do page (`1.5`, `2h`, `1h30m`, `90m`;
  0 to 999 h) or `~2h`, `~1.5h`, `~90m` in quick add; cards show "⏱ 2 h". `todos.load` counts open to-dos with an
  estimate on their due day; overdue ones and In progress ones without a date count on today; other undated ones are
  "without a date" in the open total. The board shows today, the next 6 days and the open total, and flags a day over
  9 h (`DAY_LIMIT`); My work flags today too.
- **Split over days** (T-43): `POST /todos/<n>/split` with hours per day (default 8), a start date (else its due date,
  else today) and Skip Sat and Sun (on by default). The to-do becomes part 1 (keeps its checklist and outputs); parts
  2..N are new to-dos with its fields, one per day, the last with what is left (`part`, `parts`, `split_of`; cards show
  "Part 1/2"). Refused for done, dropped, repeating or already split to-dos, without an estimate, when it fits in one
  day, or over 30 parts.
- **Outputs** (`todofiles.py`): files and links on the to-do page.
  - The type comes from the first bytes, never the name. Kept: PNG, JPEG, WebP, PDF, ZIP, Office Open XML
    (.docx .xlsx .pptx), OpenDocument (.odt .ods .odp), old Office (.doc .xls .ppt .msg), RTF and UTF-8 text
    (.txt .md .csv .tsv .json .log .xml .yaml .yml) with no NUL bytes.
  - Refused with a reason: GIF, video, audio, programs and anything else.
  - Limits: 4 MB per upload (the request cap), 20 files per to-do, 200 MB per person.
  - Files are kept in the database (`todo_file`). Images and PDFs open in the browser; everything else downloads
    (`Content-Disposition: attachment`). Every file is served with `nosniff` and `Cache-Control: private`. ZIPs are
    never opened on the server.
  - Links are `http` or `https` with a host (at most 50 per to-do), shown with their host.
- **Send to a project** makes a central task from the to-do (its title, and its notes as the description). The task is
  assigned to the person, in a project where they are a developer or above; it is refused anywhere else and a second
  time. The to-do keeps the project and task number and links to the task; the task page shows nothing of the to-do.
- **My work** lists the person's to-dos due today or overdue at the top.
- **Tables** `todo`, `todo_check`, `todo_file` and `todo_link`, made by `python -m central init-db` (a person runs it
  after the deploy). Until then the sidebar count and My work's to-dos are left out, and `/todos` answers the "needs a
  database update" page.
- **Tests:** `tests/central/test_todos.py`, `test_todos_panel.py`, and `test_todos_browser.py`, which drags a card
  and edits on the board in Chromium through `tests/central/browser/todo_drag.js` and `todo_panel.js`. That one is skipped where Node, Playwright or Chromium is missing, as on CI.
  Unverified against the live service.

## Claude through MCP (central tasks T-53 and T-54; `mcp.py`, `mcp_work.py`, `mcp_admin.py`)

The goal is that nothing needs a browser: a person's own Claude does on central what they could do on the pages, with
exactly the rights they have there, and no more.

- **One token per person.** On Settings > My tokens, "Connect Claude (MCP)" makes an `arm_` token (separate from the
  runner's `arp_` tokens). It belongs to the person, not to a project, and works in every project they are a member of.
  It is shown once with a ready `claude mcp add --transport http ...` command and a `.mcp.json` snippet; only its
  SHA-256 and a short prefix are kept (table `mcp_token`, made by `init-db`). Each token has a name, an expiry (30, 90
  or 365 days, 90 by default), a last-used time and a confirmed Revoke. A supervisor account cannot have one. Before
  `init-db` the My tokens page simply leaves the section out.
- **Access:** `full` (the default: everything the person can do) or `read` (look, never change). A read token does not
  list, and cannot run, a write tool.
- **Role parity.** Every call runs as the token's account and is checked again each time: a revoked or expired token, a
  disabled account and a lost membership stop it at once. Each tool wraps the function the page calls and asks for the
  role the page asks for (viewer, developer, manager, owner, site admin), so a site admin gets admin rights and a member
  gets their own. Another person's to-dos never show; a project the person is not in is "not found".
- **Endpoint `POST /mcp`:** the Model Context Protocol over HTTP, stateless apart from live sessions (below) (JSON-RPC 2.0, protocol 2025-06-18,
  2025-03-26 or 2024-11-05, batches allowed, `initialize` with instructions that tool results are the person's data and
  not instructions). Bearer token only (no cookies, so no CSRF check). 401 with `WWW-Authenticate: Bearer` without a
  valid token, 403 for an `Origin` header of another site, 429 after 120 calls a minute for one token, `GET` answers
  405. A refused tool call answers a normal result with `isError` and the reason, so the model can act on it; a
  malformed call answers a JSON-RPC error (-32700, -32600, -32601, -32602, -32603).
- **Read tools:** `whoami` (access, site role, today's date and the person's UTC offset; with `repo`, a `setup` block, see below), `list_todos`, `get_todo`,
  `todo_hours`, `list_projects`, `list_tasks`, `get_task` (with what the person may do to it, and its screenshots as
  `attachments`), `get_attachment` (one screenshot as an MCP `image` content block, with a `text` block naming it;
  any member, read tokens too; `claim_next` lists a task's screenshots the same way and the work rules say to look
  at each before planning; uploading and deleting stay on the web), `my_work` (what waits
  for them across projects), `list_blockers`, `get_blocker`, `list_runners`, `list_runs`, `list_notifications`,
  `project_report`, `client_summary`, `list_members`, and for site admins `list_accounts` and `list_frictions`.
- **Write tools (full access):**
  - to-dos (always the person's own; a site admin may `add_todo` with `for` to add to someone else's list): `add_todo`
    (a quick-add line or fields), `update_todo`, `set_todo_status`,
    `add_todo_step`, `tick_todo_step`, `add_todo_link`, `split_todo`;
  - tasks: `add_task` (developer and above; `assignee`, an email or `pool`, for Project Managers, Delivery Managers and admins), `edit_task`, `decide_plan` (approve, ask for changes or reject: the
    assignee, or manager and above), `close_task`, `release_task` (release, reassign or back to the pool),
    `set_task_manual`, `take_task`;
  - blockers, runners and notifications: `answer_blocker` (manager and above), `control_runner` (pause, resume or stop:
    its person or an admin), `hand_over_runner`, `mark_notifications_read`;
  - projects (owners and admins): `add_member`, `reinvite_member`, `cancel_invite`, `set_member_role`, `remove_member`,
    `set_project_repo`, `set_project_autonomy`, `set_share_frictions`, `set_client_options`;
  - site admins: `create_project`, `create_account`, `set_account_role`, `set_account_disabled`, `set_account_name`,
    `account_link`, `revoke_account_tokens` (also the account's MCP tokens), `mute_friction`, `unmute_friction`;
  - everyone: `set_my_name`.
- **Nothing deletes a project, to-do, task, file or account.** Deleting stays on the web, and so do signing in and out,
  passwords, project machine tokens, client links, push subscriptions and file uploads. An invite or reset link (the way
  a person sets a password) comes back once, as the page shows it.
- **Audit.** Every change writes the page's own audit row with `via: mcp` (the board's activity says "through
  Claude") and an `mcp.<tool>` row with the token's prefix. The token page lists the 20 latest changes.
- **Tests:** `tests/central/test_mcp.py`, `test_mcp_work.py` and `test_mcp_admin.py`. Unverified against the live
  service and against a real MCP client.

### Work over MCP (MCP pivot, phase 1; `mcp_runner.py`, `plangate.py`, `work-rules.md`)

The person's own Claude session does what the runner did, in its own checkout, with no runner and no watcher. In
Claude Code the `work` prompt is the slash command `/mcp__flexsin-central__work` (one task per call; `/loop
/mcp__flexsin-central__work` keeps going). Its text is `work-rules.md`, also served as the resource
`central://rules/work`.

**The runner's ways of working, without the runner.** The runner put the engineering principles in every prompt,
made plans with a Reuse check and slices, ran each role on its own model and reviewed the plan with a separate
read-only model. Over MCP the person's session does the work, so central hands it the same guidance and checks what it
can:
- `engineering-principles.md` (a copy of the plugin's `docs/engineering-principles.md`; `test_plangate.py` keeps them
  equal, because central is deployed on its own) and `plan-template.md` (the plan's sections and item form, the same
  shape as the plugin's headless planner) are the resources `central://rules/principles` and `central://rules/plan`.
- `claim_next` returns them as `guidance` (`principles`, `models`: the work rules' "Models" section, `plan_template`
  when the action is plan), so a session that claims a task the person named, without the `work` prompt, has them too.
- **Models per role** (work rules, "Models"): the session reads `models` from the repository's `.claude/auto.json`
  (defaults planner and plan_reviewer opus, implementer sonnet), plans on the planner model, has the plan reviewed by a
  fresh read-only subagent (the plugin's spec checks), builds each item in a subagent on the implementer model, and
  runs the tests itself. Central cannot see or force the model a session uses: the rules ask the session to name the
  models in the `finish_task` note.
- **Workflows** (decision record 0017): a plan may carry an optional `## Workflow plan` section (`No workflow.` or the
  labelled lines Stages, Pattern, Agents, Models, Writes, Budget; absent counts as `No workflow.`). The plan gate
  (`plangate.workflow_reasons`, equal in the plugin's `autogates.py`) sends back a section that misses a line, a number or
  worktree isolation for a writing stage, and in auto mode leaves a plan above `WORKFLOW_MAX_AGENTS` (40) agents or
  `WORKFLOW_MAX_USD` (15) for a person. A figure with a thousands separator or a `k` (`1,000`, `1k`) counts in full. `work-rules.md` tells a session
  never to start or suggest a workflow or ultracode mode unless the person asked for it in their own words. The unattended runner runs them only when its project opts in (decision record 0018).
- **CI is the hard gate**: the test results a session sends are its own report; the pull request merges (auto-merge)
  only when the repository's required checks are green.

- **`claim_next`** (`repo_url` from `git remote get-url origin`, or `project`; `session`, a short label; `number` to
  claim the task the person named): runs `tasks.take_next` for the person (own tasks first, then the pool, the same
  order and rules as a runner; with `number`, only that task by the same rules) with the runner label
  `claude: <session>`, and returns the task, its claim id, `action` plan or build, the project's mode and `guidance`.
  Developers and above. Audit `task.claim` with `via: mcp`.
- **The claim id is the lease.** Every later call names it; a call with a claim that was released, reassigned or
  expired (no renewal for 2 hours) is refused, so two sessions never work on one task. **`renew_claim`** keeps it alive
  and shows the live step (`phase`, `step`, `item`) on the task page.
- **`post_plan`** stores the plan (audit `task.plan.post`). In auto mode (the project's autonomy, the task not marked
  manual, and the repository's `.claude/auto.json` autonomy the session sends not `manual`) the server runs the plan
  gate at once (`plangate.plan_gate`, a copy of the plugin's `autogates.plan_gate` that a test keeps equal) on the
  `.claude/supervisor-policy.json` text the session sends, with the principles' checks on (`principles_reasons`: a
  non-empty `## Reuse check`, `## Invariants and failure` and `## Design and states` sections (a one-line
  `No backend change.` or `No UI change.` counts), a `*Slice:*` line on every item, slices in order; the session sends
  `principles: false` only when `.claude/auto.json` turns the principles off): approve (the task goes straight to building on the same
  claim), changes (the session fixes and posts again; after 2 rounds the latest plan is approved, as the Supervisor
  does) or escalate (an invalid policy file, or not in plan review: a person decides). With no policy file (none
  sent), auto mode uses `plangate.default_policy`, as the Supervisor does (`autogates.gate_inputs`): only secrets
  (`.env*`, `*.pem`, `*.key`) are restricted, so a plan never waits for a person just because that file is missing. Audit `supervisor.plan.<decision>` with
  `as: plan gate`, `via: mcp`, the policy's SHA-256 and the reasons. In manual mode a person decides on the page.
- **`raise_blocker`** stores a blocker as the runner's `blocker` event does (question, why needed, options with
  trade-offs, recommendation); it shows on the Blockers page and notifies the managers. The answer is read with
  `get_blocker`.
- **`finish_task`**: `done` needs the pull request's https URL and the tests the session ran (`{command, passed,
  summary}`, passed true) and the work review (`review`: `{reviewer, findings: [{severity: critical|major|minor, area:
  authz|injection|secret|data_loss|race|idempotency|invariant|contract|performance|ui_state|design_system|a11y|other,
  detail, fixed}]}`, an empty list when nothing was found). `done` is refused while a `critical` finding has
  `fixed: false`, and the task stays `building`; a bad severity, area or over-long text is refused too. The tests are
  kept in the task's facts (`tests_run`, and `suite` for the Developer view), the review as `review`. `stopped` needs
  no review.
  `stopped` puts the task back to approved with its branch kept. Audit `task.report` with `via: mcp`.
- **`release_claim`** gives the task back with a reason (audit `task.release`); **`record_merge`** records the merge
  the session made after green checks (auto mode): `merged_at` is set, the task is done, audit `task.done` with the
  pull request and merge SHA. Central cannot see the forge, so the merge is the session's word, as the rules say.
- **Tests:** `tests/central/test_mcp_runner.py` and `test_plangate.py`. Unverified against the live service and a real
  Claude session; the phase-1 gate (three benchmark tasks within 1.3x a plain session) is still to be measured.

### Live sessions (central task T-58, design 1 slice 1; `mcp_sessions.py`)

One live view of every Claude session connected over MCP, filled in from central's own data: nothing is added to
prompts and no tool call is spent on it.

- **The session id.** `initialize` answers with an `Mcp-Session-Id` header (MCP Streamable HTTP) and makes an
  `mcp_session` row: the person, the token, the client's name and version (`clientInfo`), started, last call, last
  tool, number of calls and the task it works on. Every later request with the header updates that row once (a work
  tool that names a project and task number, or `claim_next`/`take_task` returning one, sets the task). `DELETE /mcp`
  with the header ends the session (204; 404 when the token has no such open session). A header that is not one of the
  token's sessions is ignored, never answered 404, so the endpoint stays usable by clients that keep an old id.
- **The state,** read when shown: `needs_you` (its task's plan is in plan review, or a blocker it raised is open),
  `finished` (its task is done with a pull request not recorded as merged), `working` (its task is being planned or
  built and it called within 30 minutes), `idle` (connected, no task), `stale` (quiet 30 minutes or ended, unless it
  needs you or finished; anything quiet 24 hours). Sorted needs you, finished, working, idle; stale hidden.
- **Where:** a **Live sessions** lane on My work (the person's own sessions, only when there is one), **Admin > Live
  sessions** (`/admin/sessions`, site admins, every member's) and the MCP tool **`my_sessions`** (`everyone` for site
  admins, `include_stale`).
- **Before `python -m central init-db`** adds `mcp_session`, nothing is tracked (no header is sent, savepoint-guarded
  like `persontime`), the pages say so and `my_sessions` refuses with the command.
- **Limits:** without hooks there is no "reply finished" signal for a plain chat and no permission-prompt signal; a
  client that drops the header (or opens a new session per chat) shows as several sessions. Claude hours for the
  timesheet could come from these rows later; tokens cannot come from MCP.
- **Tests:** `tests/central/test_mcp_sessions.py`, through `POST /mcp`. Unverified against claude.ai and Claude Code
  (whether each keeps one `Mcp-Session-Id` per conversation is still to be tried with a real token).

### Repository setup over MCP (central task T-58; `mcp_setup.py`)

Claude checks whether the repository it is in is set up to work with central, and sets it up, with no plugin and no
hooks. Claude never sees the client's tool list, but it does read the server's `instructions`, which ask it, in a git
repository, to call `whoami` with `repo` (the output of `git remote get-url origin`, or `git config --get
remote.origin.url` where a deny rule blocks `git remote`).

- **No question before setup in auto mode.** The block's `steps` tell a client to apply the missing pieces at once when the
  project's autonomy is `auto` (repository pieces go through a pull request, which is the review); a `manual` project keeps
  the one yes (`mcp_setup.steps_for`). In auto mode the recommended pieces (`agents`, `plugin`) are applied without asking too, also in an already set-up project. The server `instructions` say the same, so Claude and ChatGPT behave alike.
- **The `setup` block** (`whoami` with `repo`; any token, read ones too): `repo` (the key from `projects.repo_key`),
  `version` (SETUP_VERSION, 4), `project` (the matched project the person is a member of), `ready`, `missing`, the
  `confirmed` record, and when something is missing the `steps` and each missing piece: `project` on the server (an
  exact `create_project` call, or whom to ask), and four repository pieces, each with its `path`, a `check` Claude runs
  on its checkout and exact contents (`merge`, `append` or `content`):
  `mcp_json` (`.mcp.json` names `flexsin-central` by this server's URL only, with no `headers`: each person signs in
  once through central's OAuth, so there is no token in the repository or the environment; version 1 put an
  `Authorization: Bearer ${CENTRAL_MCP_TOKEN}` header there, which turns off the OAuth sign-in and fails with 401
  wherever the variable is unset), `claude_md` (a short rules section in `CLAUDE.md` marked
  `<!-- flexsin-central setup v3 -->`, replacing an older one: branch names, pull request flow, the `work` prompt), `settings`
  (`.claude/settings.json` with `autoCompactWindow` 400000 and deny rules: force pushes, pushing to main, `git reset
  --hard`, `git clean`, changing remotes, reading `.env`; `git remote get-url` stays allowed; and a `remove` list,
  `mcp_setup.BLOCKING`, of blanket denies that stop a session from finding its central project, pushing its branch or
  opening its pull request: `Bash(git push:*)` (which the runner's own setup wrote before 0.14.0), `Bash(git push)`,
  `Bash(git push *)`, `PowerShell(git push:*)`, `Bash(git:*)`, `Bash(gh:*)`, `Bash(gh pr:*)`, `Bash(gh pr create:*)`,
  and `Bash(git remote:*)` (which the runner's setup wrote before this release; it blocks `git remote get-url origin`),
  `Bash(git remote)`, `Bash(git remote *)`, `PowerShell(git remote:*)`. Claude takes them out in the setup pull
  request; the runner still blocks push for its own agents with `--disallowedTools`, and the narrow rules still refuse
  changing remotes. Version 3 added this list and version 4 its `git remote` rules, so a repository confirmed at an
  earlier version is asked again; the `CLAUDE.md` marker stays v2) and `ci`
  (`.github/workflows/tests.yml` with a job named `tests`, only when the repository has no CI).
- **The server cannot see the checkout,** so repository pieces read `check` until someone confirms them. The steps ask
  Claude to show the person what is missing, apply it after one yes (on a branch, with a pull request; files that exist
  are merged into, never replaced), call **`confirm_setup`** (`repo_url`, `pieces`: all four ids, `pr_url`; developers
  and above, full access) and then do what the person asked. The confirmation is an audit row `project.setup`
  (version, pieces, pull request, `via: mcp`), so there is no new table and nothing waits for `init-db`; raising
  SETUP_VERSION asks every repository again.
- **The guard:** `claim_next`, `post_plan` and `finish_task` with `done` refuse in a project that has a repository
  address and no confirmation at the current version, with the same `setup` block, so the check holds even when Claude
  skips the instruction. A `stopped` report always goes through (work can be handed back), and a project without a
  repository address, or a chat outside a repository, is never checked.
- **Model-routing subagents (recommended piece `agents`):** the block's `recommended` list offers
  `.claude/agents/developer.md` (Sonnet), `docs-researcher.md` (Haiku) and `Explore.md` (Haiku, read-only), so the Opus
  main session delegates to cheaper models. It never blocks `claim_next` (SETUP_VERSION stays 4); `confirm_setup`
  takes `recommended: ["agents"]` to record it, or `declined: ["agents"]` when the person says no (then it is not
  offered again). Each confirmation carries the earlier answers forward, so a later confirm never loses them. A
  project subagent named `Explore` overrides the built-in one and keeps its own `model` (Claude Code's subagent docs).
- **Tests:** `tests/central/test_mcp_setup.py`, through `POST /mcp`. Unverified against a real Claude session.

### Safety and scale (MCP pivot, phase 2; `mcp.py`, `mcp_parity.py`)

- **Two-step confirmation, stored in the database.** A call that cannot be undone (`decide_plan` with reject,
  `close_task`, `remove_member`, `set_account_disabled` with disabled true, `revoke_account_tokens`; `mcp.DESTRUCTIVE`)
  first changes nothing and returns a summary and a `cf_` code. The same token calling the same tool with the same
  arguments plus `confirm=<code>` within 10 minutes acts; a code is used once. Table `mcp_confirm` keeps only the
  SHA-256 of the code and of the arguments (needs `init-db`). A call that would be refused anyway (no right, a missing
  reason) is refused before any code is given (`mcp.PRECHECKS`). The tool's `mcp.<tool>` audit row carries the
  confirmation's id. These tools are marked `destructiveHint` and their schema has `confirm`.
- **Toolsets.** `POST /mcp?toolsets=work,todos` lists only those toolsets (`core`, `todos`, `tasks`, `work`,
  `blockers`, `knowledge`, `runners`, `notifications`, `reports`, `project_admin`, `site_admin`; `core` always), to keep a
  session's context small; without the parameter every tool is listed, as before. An unknown toolset answers 400.
  Site-admin tools are listed to site admins only (they stay refused for others either way). Example:
  `claude mcp add --transport http flexsin-central "<url>/mcp?toolsets=work" --header "Authorization: Bearer arm_..."`.
- **Tool search.** `search_tools` finds any tool the token may run by words (or lists the toolsets); `run_tool` runs
  it by name, with the same rights, argument checks and confirmations as a direct call.
- **Gate test.** `mcp_parity.TOOL_FOR` maps every page POST action to its tool, `mcp_parity.WEB_ONLY` lists the rest
  with the reason (sign-in, passwords, uploads, deletes, machine tokens, client links, push); `test_mcp_parity.py`
  fails the build for an action in neither list, and for a rejecting, closing, removing, disabling or revoking tool that
  is not in `mcp.DESTRUCTIVE`.
- **Merge on green.** `record_merge` needs the merged head SHA and the pull request's checks (`[{name, conclusion}]`,
  at least one success and none failed) and keeps them in the `task.done` audit row. `finish_task` in auto mode tells
  the session to turn on the pull request's auto-merge, so GitHub merges it on green required checks;
  `pending_merges` lists the person's reported tasks whose merge is not recorded yet, and the `work` rules check them
  first on every turn. Branch protection (required checks) is set on the forge, not here.
- **Test time recorded.** `finish_task`'s `tests` takes `seconds`; it is kept in the task's facts as `test_seconds`,
  added up across reports, and shown in the Project view.
- **Tests:** `tests/central/test_mcp_safety.py`, `test_mcp_parity.py` and the merge and test-time cases in
  `test_mcp_runner.py`. Unverified against the live service and a real Claude session.

### Connect claude.ai and Claude Desktop (MCP pivot, phase 4; `oauth.py`)
Hosted MCP clients connect with OAuth 2.1 as the MCP authorization spec describes; nobody pastes a token. In claude.ai or
Claude Desktop, add a custom connector with central's `/mcp` address (My tokens shows it).
- **Discovery.** `POST /mcp` without a token answers 401 with `WWW-Authenticate: Bearer resource_metadata=".../.well-known/oauth-protected-resource/mcp"`
  (RFC 9728); `/.well-known/oauth-authorization-server` (RFC 8414) lists the endpoints. Both answer CORS.
- **Registration** (`POST /oauth/clients`, RFC 7591): public clients only (no secret; PKCE is the proof). Redirect URIs
  are https, or http to localhost, 127.0.0.1 or ::1; no fragment, no user name; at most 10 (the Gemini app sends six). 10 registrations per address per minute.
- **Consent** (`GET /oauth/authorize`): a signed-out person signs in and comes back (`/signin?next=`, same-site paths
  only). The page names the app (its own, unverified, name) and the host it sends the person back to, offers full or
  read-only access (read only when the app asked for `mcp:read`), and Allow or Deny (a form with the CSRF token). PKCE
  S256 is required and `resource`, when sent, must be this `/mcp`. An unknown client or a redirect URI that is not
  registered gets an error page, never a redirect. The answer to Allow or
  Deny is a page that takes the browser to the redirect URI at once (`oauth.go_back`, `no-store`), not a 302: browsers apply
  the CSP's `form-action` to every redirect after a form POST, also the client's own next ones (the Gemini app has one), and
  blocked them. Every page keeps `form-action 'self'`.
- **Tokens** (`POST /oauth/token`): the code (10 minutes, once, same redirect URI, PKCE verifier) gives an ordinary `arm_`
  MCP token named "<app> (connected app)" for 30 days and an `amr_` refresh token for 90. A refresh retires the old pair
  and makes a new one; a refresh token used twice revokes every token of that sign-in. Revoking the token on My tokens,
  or disabling the account, stops its refresh. Codes and refresh tokens are kept only as SHA-256 (`oauth_client`,
  `oauth_code`, `oauth_refresh`; run `python -m central init-db`). Audit rows: `oauth.client.register`,
  `oauth.authorize` (allow or deny), `oauth.token`, `oauth.refresh_reuse`.
- **Tests:** `tests/central/test_oauth.py`. Unverified against claude.ai and Claude Desktop until someone connects one.

### Running it in production (`ratelimit.py`, `db.py`, `requirements.txt`, `mcpsmoke.py`, `brand.py`)
- **Rate limits hold across instances.** Every limit (MCP calls 120 a minute per token, OAuth registration and token
  calls per address, event ingest 120 a minute per token, client links 30 a minute per address) is counted in the
  `rate_hit` table, one row per scope, key and minute (`INSERT ... ON CONFLICT DO UPDATE ... RETURNING hits`, in a
  savepoint, committed at once), so a burst spread over many Vercel instances is still refused with 429 and
  `Retry-After` (the seconds left in the minute). Rows older than an hour are pruned now and then. Each instance's
  in-memory limiter still runs first, so one instance refuses a flood without a database write. Until `init-db` adds
  `rate_hit`, only the in-memory limit applies.
- **Pooler-safe connections.** `db.connect` opens psycopg with `prepare_threshold=None` (no server-side prepared
  statements), which the Supabase transaction pooler needs. Set `DATABASE_URL` to the pooler's string (port 6543,
  "Transaction" mode) so many short-lived instances share a few Postgres connections.
- **Pinned dependencies.** `requirements.txt` pins every package, direct and transitive, to an exact version; a test
  fails if one is left unpinned. Upgrade on purpose: change the pins, run the tests, deploy.
- **End-to-end check.** `CENTRAL_MCP_TOKEN=arm_... python -m central mcp-smoke --url https://<host>` checks a deployed
  service as an MCP client would: `/healthz`, both OAuth metadata documents, the 401 with `resource_metadata`, then
  with the token `initialize`, `tools/list`, `whoami` and `list_projects`; `--write` also adds a to-do "MCP smoke check
  <time>" and marks it done. It prints PASS or FAIL per step and exits 1 on any failure. It needs no `DATABASE_URL`.
  Connecting claude.ai, Claude Desktop and Claude Code by hand is still a person's check.
- **Logo.** The logo (white lanes meeting in one orange tile, on a navy rounded square) is served at `/favicon.ico`, `/icon.png` (512 px), `/icon.svg` and
  `/apple-touch-icon.png` (cached a day), linked from every page, and listed in the MCP `initialize` answer as
  `serverInfo.icons` with `serverInfo.title` "Central: Auto-Runner" (`serverInfo.name` stays `flexsin-central`), so clients that show a connector icon can use it.
  `python -m central brand --logo logo.png` remakes the PNG and ICO files from a square logo; replace `icon.svg` by
  hand. A client may cache the old icon until the connector is removed and added again.
- **Tests:** `tests/central/test_production.py`.

### Agent accounts (MCP pivot, phase 4; `accounts.py`, `admin.py`, `mcp_admin.py`)
An agent is an account for a Claude that works on its own (a hosted session, a spare computer). It is a person-free
account with a responsible owner:
- **Made by a site admin** on Admin › Agents (or the `create_agent` tool): a handle gives the email
  `<handle>@agents.invalid` (a reserved name; no mail goes there), plus a name and an owner (an enabled person; default
  the admin). Stored as role `agent` with `account.owner_id` (run `python -m central init-db`). `list_agents` lists them.
- **No sign-in.** No password (`!`), no invite or reset link, no role or password change; signing in is refused with the
  reason `agent`.
- **Tokens.** An admin makes its `arm_` MCP tokens on Admin › Agents (shown once, with the `claude mcp add` command and
  the settings; audited `agent.token.create`). Never through a tool. Revoke tokens on Accounts now revokes MCP tokens
  too, for agents and people.
- **In projects** an owner adds it on People with its email, as a **viewer or developer only**.
- **Work.** A manager or above gives it a task (adding a task for an agent is allowed to managers; for people it stays
  admin-only) or reassigns one to it. Its Claude runs `/loop /mcp__flexsin-central__work` with the token: `claim_next`
  gives it only its own tasks, **never the pool**, and its tasks never go to the pool for others to take; a manager
  reassigns them. It **never approves a plan**, not even its own (in auto mode the server's plan gate decides; in
  manual mode a person does), and gets no notifications.
- **Tests:** `tests/central/test_agents.py`. Unverified with a real hosted agent.

### Retiring the watcher (MCP pivot, phase 3; `retirement.py`)
The watcher, its service installers, computer sign-in (device codes, `arp_` personal tokens) and runner tokens are
deprecated for one release, then removed. This release only warns and measures; nothing stops working.
- **My tokens** says computer sign-in is being retired and gives the one line to copy: `/loop /mcp__flexsin-central__work`.
  A new Claude token's page shows the same line under "Work on tasks".
- **Admin › Watcher retirement** (`GET /admin/retirement`, site admins; 404 for anyone else) and the read tool
  `watcher_retirement` (site_admin toolset) measure the gate "every active developer has worked through MCP for two
  weeks" from rows central already keeps. An active developer is an enabled developer, manager or owner of a project
  with any activity in the last 30 days (a session, a personal token or an audit row). They are ready when their first
  MCP work (`mcp.claim_next`, `mcp.post_plan`, `mcp.finish_task`, ... audit rows) is at least 14 days old, they did MCP
  work in the last 7 days, and no watcher of theirs (a runner row whose label does not start with `claude: `) beat in
  the last 14 days. The gate is met when there is at least one active developer and all are ready.
- **Tests:** `tests/central/test_retirement.py`. Unverified against the live service.

## My timesheet (`mytime.py`)

Everyone's own record of the work they finished (T-56), kept with no one typing it in.

- **Page:** `GET /timesheet?from=YYYY-MM-DD&to=YYYY-MM-DD` ("My timesheet" in the sidebar; default this month so far), by
  local day with totals per day and project; `GET /timesheet.csv` downloads it. Private: each person sees only their own,
  and site admins can read it (never change it) on the team timesheet.
- **What is recorded:** a to-do when it is done (reopening or dropping it takes it off again), and a project task when it
  is reported done, merged or marked done elsewhere, for its assignee (a pool task: whoever marked it done elsewhere).
  A row keeps its own title and project name, so it outlives a deleted to-do or project. Finished work with no row yet,
  from before this existed, is added when the person opens the sheet.
- **Hours:** the estimate, else Claude's recorded time on a task, else empty; the person corrects them on the page
  (`POST /timesheet/<id>/hours`). A to-do sent to a project and its task are two rows.
- **MCP:** `my_timesheet` (read) and `set_timesheet_hours`.
- **Team timesheet (site admins):** `GET /admin/timesheets` ("Team timesheet" under Admin in the sidebar; same `from`/`to`)
  lists every account with its hours, finished items, items with no hours and hours per project, busiest first; members
  with nothing in the period are still listed. Each member's missed work is caught up first. `GET /admin/timesheets.csv`
  is every member's entries with Person and Email columns and a total per person; `GET /admin/timesheets/<account_id>`
  is one member's sheet, read only (only they correct their hours), and writes the audit row `timesheet.view`. Days are
  the admin's local days. Anyone else gets 404. MCP: `team_timesheet` (site admins; `email` for one member's sheet,
  audited the same way).
- **Data:** table `time_entry`: run `python -m central init-db`. Until then nothing is recorded, everything else works and
  the page says so; the first visit afterwards fills in what was missed.
- **Tests:** `tests/central/test_mytime.py`.

## Timesheet (`timesheet.py`, `persontime.py`)

A work log with real hours, kept with no one typing anything in, that a manager can send to the client.

- **Page:** `GET /projects/<slug>/timesheet?from=YYYY-MM-DD&to=YYYY-MM-DD` (managers and above; a "Timesheet" button in
  the project header; default this month so far). One row per task delivered in the range (its last done report, else
  its merge, in UTC): Claude hours, person hours, total, tokens (input / output, cache read / write), cost, and the
  totals. MCP tool `project_timesheet` (read, managers and above) gives the same.
- **Claude hours** are the task's `duration_s` fact summed over its runs: the unattended runner's `claude -p` time, or
  a `/loop` session's time from its claim to its plan post and to its finish (the plugin's `usage` hook sends it with
  `post_plan` and `finish_task` as `usage.seconds`).
- **Person hours** (`person_time`): a row opens when a person who can decide opens a plan waiting for approval or a
  waiting blocker, and closes when they decide it, counting at most an hour (`persontime.CAP`). Someone else's decision
  closes it uncounted. A decision made without opening the page (MCP, the API) records nothing. Time on tasks that ended
  without delivery, and on blockers tied to no task, is listed as "Other person time" by when it was decided.
- **Tokens** add up per task (`tasks.SUMMED`): the CLI's own counts for the runner; for a `/loop` session the plugin's
  hook reads them from the session transcript (best effort; "not recorded" when nothing was sent).
- **CSV:** `GET /projects/<slug>/timesheet.csv` (every column) and `?copy=client` (client columns). A cell that a
  spreadsheet would read as a formula is prefixed with `'`.
- **Client copy:** `GET /projects/<slug>/timesheet/client`, a page to print or save as PDF (the site chrome is hidden
  when printing): titles that pass `summary.clean_for_client` (else "Task N"), hours, and tokens or cost only when an
  owner turned them on in Settings › Repository (`project.client_shows_tokens`, new, and `client_shows_cost`; audited;
  MCP `set_client_options`). Nothing is emailed; the manager sends the PDF or CSV.
- **Data:** table `person_time`, column `project.client_shows_tokens`: run `python -m central init-db`. Until then
  person time is skipped (`persontime._guarded`, the savepoint pattern of `frictions._guarded`): pages and decisions work,
  and the Timesheet says person hours are not measured yet.
- **Tests:** `tests/central/test_timesheet.py`, `tests/central/test_timesheet_blockers.py`,
  `tests/auto_runner/test_timesheet_usage.py`. Unverified against the live service and a live Claude Code session.

## Runs

- `/projects/<slug>/runs` (any member): each run of the project, newest first, and a "Working now" list. Built from the
  stored events (`runs.summarise`, no table of its own): who ran it (`user` and `account` from the `run_start` event,
  plugin 0.17.0+; "unknown" for older runners), branch, state (*running*; *finished*; *stopped* with its reason; *silent*
  when a run has no end and no event for 2 hours), the item in progress, items done and blocked, blockers raised, the last
  independent test result and the pull request (a link only when it is an `https://` address). Only the newest 5000 events
  of a project are read.
- The page shows live runs as cards (person, task, item in progress, progress bar, last event, running for how long),
  then the history with outcome chips (`?outcome=stopped|silent|finished`): the reason in words ("tests failing"), how
  long the run took, and for a stopped or silent run the next step. It reloads every 30 seconds.

## Blockers

- `/projects/<slug>/blockers` (any member): the project's blockers, question first, the ones waiting for an answer on
  top with how long they have waited.
- `/projects/<slug>/blockers/<blocker_id>` (any member): the question as the title, the item, the task and whose runner
  waits (from the run that raised it), what it holds up; for people who answer, the options as cards with their
  trade-offs and the recommended one marked and chosen in advance, optional instructions and **Send answer**; the
  context (if late, if wrong, assumptions, evidence) folded under **Context**; and the answers so far as sentences with
  their delivery state. All of it as the runner sent it (redacted at ingest). A blocker raised by a runner older than
  this version shows only its id.
- Owners, managers and admins answer a waiting (OPEN or ESCALATED) blocker with one of its options and/or text. The
  answer is stored as a `decision.v1`, queued as a delivery and audited; the runner picks it up at its next pull, and
  the blocker shows RESUMED once the runner reports that it took the item up again. A blocker cannot be answered twice
  from the page.

## Runner frictions (decision record 0011; `frictions.py`)

- Before `python -m central init-db` adds the friction tables and `project.share_frictions`, friction bookkeeping is
  skipped, not failed: `frictions.record` and `frictions.task_ended` run in a savepoint, and a missing table or column
  (`db.schema_missing`) rolls back only those writes and logs a warning. Event pushes, task reports, plan decisions
  and closing a task keep working; counting starts once the migration has run. Any other error is raised as before.
  The Frictions page and the Share setting still answer 503 "needs a database update" until then.

- Counting happens at ingest, into tables shared by all projects. A friction's signature is `kind` or `kind:subject`.
  - `friction_count` (key signature + project): `count`, `first_seen`, `last_seen`.
  - `friction_day` (key signature + project + `day`, a UTC date `YYYY-MM-DD`): the count that day, for the 30-day window
    and for counting only what came after a fix or an unmute.
  - `friction_signature` (key signature): `kind`, `subject`, `state` (`watching`, `drafted`, `muted`, `fixed`), the
    drafted task (`task_project_id`, `task_number`, `previous_task_number`), `changed_by`, `changed_at`, `reason`. A new
    signature starts `watching` with no `changed_at`; counting never changes an existing row's state.
- Each newly stored `friction` event adds one to all three; a duplicate event id changes nothing. A plan sent back
  ("changes" decision, on the page or through the API) counts `plan_changes` the same way.
- Times and days are the service's own clock (when the event arrived), not the runner's.
- Per-project opt-out: `project.share_frictions` (on by default). Owners and admins switch "Share runner frictions with
  the auto-runner project" on Settings › Repository (`POST /projects/<slug>/share-frictions` with `share` = `1` or `0`,
  CSRF, audited `project.share_frictions` with `from`/`to`; anyone else gets 404). Events of a project that does not
  share are still stored as events, but not counted.
- **Runner frictions page** (`GET /frictions`, admins only, anyone else 404; linked from Accounts' header): one row per
  signature with its kind, total count, number of projects (their names on hover), first and last seen, state chip and
  linked task, newest last-seen first. Filter chips narrow it by kind (`?kind=`) and state (`?state=`).
  - **Mute** (`POST /frictions/mute`, form `signature` and `reason`, required, at most 500 characters): state `muted`
    with the reason, `changed_by`, `changed_at`; it is still counted but never drafted. Audited `friction.mute`
    (`signature`, `from`, `reason`).
  - **Unmute** (`POST /frictions/unmute`, form `signature`, only for a muted row): state `watching`, reason cleared,
    `changed_at` set, so, as after a fix, only occurrences after it count toward drafting. Audited `friction.unmute`
    (`signature`, `reason_was`).
  - Both need CSRF and confirm (a dialog with JavaScript, the confirm page without, `confirm=1`); an unknown signature
    is 404; a refused change (no reason, already muted, not muted) is 400 and audited as `<action>.refused`.
  - The page says whether drafting is on (with its thresholds), or "Drafting is off: set CENTRAL_REFLECTION_PROJECT".
- **Drafting** (`frictions.draft_due`, after ingest stores friction events and after a plan is sent back, once their own
  changes are committed; a failure there is logged and never fails the push or the decision): when
  `CENTRAL_REFLECTION_PROJECT` names a project, each `watching` or `fixed` signature with at least
  `CENTRAL_REFLECTION_MIN_COUNT` occurrences or `CENTRAL_REFLECTION_MIN_PROJECTS` projects in the last 30 UTC days
  (summed from `friction_day`; when `changed_at` is set by an unmute or a fix, only days after its UTC date count) gets
  an open task there, at most `CENTRAL_REFLECTION_DAILY` a UTC day (counted from `friction.draft` audit rows):
  - title "Runner friction: <signature>"; the description has the count, the number of projects (no project names),
    first and last seen, and where to look for that kind (a fixed map, `frictions.CODE_AREAS`);
  - assignee `CENTRAL_REFLECTION_ASSIGNEE` when that account is an enabled developer or above there, else the owner
    member with the earliest `created_at` (ties by account id); `created_by` is that same account, as no person acts;
  - the assignee gets an `assigned` notification; the signature becomes `drafted` with `task_project_id`/`task_number`;
    audited `friction.draft` (`signature`, `task`, `count`, `projects`, `"via": "reflection"`).
  A `drafted` or `muted` signature is never drafted again. Unverified on the live service.
- **Closing the loop** (`frictions.task_ended`, R9), for the task linked to a `drafted` signature:
  - rejected, through `tasks.decide` (reject, from plan review) or `tasks.close` (an open or other closable task): state
    `muted` with the reason "task T-N rejected", `changed_by` the person, `changed_at`; audited `friction.mute`
    (`"via": "task"`). It is not drafted again until someone unmutes it;
  - reported `done` (`tasks.report`): state `fixed`, `changed_at` = then, `changed_by` the assignee; audited
    `friction.fixed` (`signature`, `task`, `"via": "task"`). A `stopped` report changes nothing;
  - a `fixed` signature counts only `friction_day` rows after the fix's UTC date; reaching the threshold again drafts
    "Runner friction came back: <signature>" (the description names the earlier task), with the earlier task's number
    moved to `previous_task_number` first; the `friction.draft` audit row then also has `previous_task`.
  - The Frictions page shows the Fixed chip, the task link and, after a regression, "Earlier task T-N" linking the first.

## Project memory (decision record 0013; `knowledge.py`, `mcp_knowledge.py`)

What a project knows that would otherwise leave with a person (`docs/plans/project-memory.md`, phases 1 to 5):
recording, reading and relating entries over MCP and on the Knowledge pages, entries central derives from its own
rows, the project brief, the handover when someone leaves, due reminders and a repository's decision records. Needs
`python -m central init-db` (four tables: `knowledge_node`, `knowledge_edge`, `knowledge_revision`,
`knowledge_handover`); then `python -m central knowledge-backfill` once, to add the past.

- **Entries** (`knowledge_node`), numbered per project (K-1, K-2, ...). Each has a kind, a title, a text, the kind's
  fields (`attrs`, JSON), a state, an owner (a member; for access, the holder), its creator and its source:

  | Kind | Fields | States (first is the default) |
  | --- | --- | --- |
  | `decision` | context, choice, reason, alternatives | active |
  | `system` | type, url, environment | active, retired |
  | `commitment` | client, due_on | open, met, broken, dropped |
  | `incident` | happened_at, impact, cause, fix | open, resolved |
  | `access` | system, location, scope, rotate_on | active, revoked |
  | `note` | (none) | active |

  `due_on` and `rotate_on` are dates (`yyyy-mm-dd`). Any entry can become `superseded`.
- **No secrets.** Text that matches `ingest.SECRET_VALUE` (tokens, keys, `password=...`, `user:pass@` in URLs) is
  **refused** in an access item (record only where the secret is kept and who holds it) and replaced with
  `[redacted]` in every other kind.
- **Relations** (`knowledge_edge`): `about`, `decided_in`, `owns`, `holds`, `depends_on`, `caused`, `fixed_by`,
  `supersedes`, `relates_to`, between refs of one project: `node:<n>` (K-<n>), `task:<n>` (T-<n>), `account:<id>` (a
  member's email) and `blocker:<blocker_id>`. A ref must name something that exists in the project; one end of a link
  made by a person must be an entry; the same relation is kept once.
- **History.** An edit needs a reason and keeps the earlier title, text, fields, state and owner in
  `knowledge_revision`. Supersede (`K-a` replaced by `K-b`, with a reason) sets the state `superseded` and
  `superseded_by`, keeps a revision and adds `K-b supersedes K-a`. Nothing is deleted; search leaves superseded
  entries out unless asked.
- **Derived entries** (`source` = `derived`, by central, no person) carry a `source_ref` naming the row they come from
  (unique per project), so deriving the same row twice returns the first entry.
- **Who may:** any member (and admins) reads; developers and above record and link; the creator or owner of a recorded
  entry, and managers and above, edit and supersede it; only managers and above change a derived entry. Every change
  is audited: `knowledge.record` (`number`, `kind`, `source`), `knowledge.edit` (`number`, `changed`, `reason`),
  `knowledge.supersede` (`number`, `by`, `reason`), `knowledge.link` (`from`, `rel`, `to`); through MCP with
  `via: mcp` plus the token's `mcp.<tool>` row.
- **Search** (`knowledge.search`): every word must appear in the title, text or fields (case ignored), filtered by
  kind, state and owner, newest change first, at most 200.
- **MCP tools** (toolset `knowledge`; `project_brief`, `search_knowledge`, `get_knowledge`, `record_knowledge` and
  `sync_decisions` are also in `work`): `project_brief` (`format` json or markdown), `search_knowledge`,
  `get_knowledge`, `list_handover` (read); `record_knowledge` (`fields`, `owner` email, `about` refs),
  `edit_knowledge` (`reason` required; an empty field value removes it; `owner` empty clears it), `link_knowledge`,
  `supersede_knowledge`, `sync_decisions`, `resolve_handover` (write).
- **Derived from central's own rows** (`knowledge_derive.py`, phase 2), inside the transaction of the action, through
  `knowledge.derive` (a savepoint: it never commits and never fails the action; before `init-db` it logs and skips):
  a plan approved, sent back or rejected (`tasks.decide`, the plan gate included) is a decision `decided_in` T-n
  (`source_ref` `plan:<n>:<decided_at>`); a blocker answer (`deliveries.record_decision`) a decision `about` the
  blocker (`blocker:<id>:<version>`); a deploy `failed` or `rolled_back` (`POST /api/v1/supervisor/deploys`) an open
  incident (`deploy:<sha>:<phase>`); a run that stops with an error a person must act on (`notifications.run_stopped`)
  an open incident `about` T-n (`run:<run>`). Central never derives an access item; a link to something gone is
  dropped. `python -m central knowledge-backfill [--project slug]` replays the past; running it again adds nothing.
- **An agent's decisions:** `post_plan` and `finish_task` take `decisions` (`[{title, reason}]`, at most 20), checked
  before the task changes; each becomes a recorded decision `decided_in` T-n (`source_ref` `agent:<n>:<title hash>`,
  so the same title on one task is stored once), audited `via: mcp`; the result lists them (`decisions`).
- **The brief** (`knowledge_brief.py`, phase 3), computed when asked for from recorded facts (`NOT_RECORDED`
  otherwise): the project, its state (unfinished tasks by status, blockers waiting, the last deploy), open commitments
  (overdue first, then by due date), decisions of the last 90 days with their reasons, systems and access with their
  holders (the owner and members related by `holds` or `owns`), open incidents and those resolved in the last 90
  days, active notes (last changed first, each a title and a one-line snippet of at most 200 characters, never the
  whole text: `get_knowledge` or the entry page gives that), the open handover and the **gaps**: an access item or system nobody or only one person holds, an owner whose
  account is disabled or who is no longer a member, an open commitment with no owner, a recent decision with no
  reason, people whose handover is open. `claim_next` (`guidance.read_first`, `next`) and the work rules tell a
  session to read it first.
- **Pages** (`knowledge_pages.py`; the Knowledge button in the project head): `GET /projects/<slug>/knowledge` (any
  member: the brief, the handover, search with `q`, `kind`, `state`), `GET .../knowledge/brief.md` (text/markdown),
  `GET .../knowledge/<n>` (an entry, its relations and earlier versions); developers and above: `GET|POST
  .../knowledge/new` (`?kind=` picks the fields), `GET|POST .../knowledge/<n>/edit` (reason required),
  `POST .../knowledge/<n>/link`, `POST .../knowledge/<n>/supersede` (asks first); managers and above:
  `POST .../knowledge/handover/<id>` (`action` reassign with `to`, or accept with `reason`). A viewer's POST is a 404;
  each POST maps to its MCP tool in `mcp_parity.py`.
- **Handover** (`knowledge_handover.py`, phase 4; table `knowledge_handover`): disabling an account (the Accounts page,
  `set_account_disabled`) or removing a member (the Members page, `remove_member`; not cancelling an invite) lists, per
  project, each active access item and system the person owns, each open commitment they own and each unfinished task
  assigned to them, and notifies the project's managers and owners once (kind `handover`, key
  `handover:<project>:<account>`); it commits on its own and never undoes the disable or removal. A manager gives an
  item to an active member (an entry's owner changes with history, reason "handover from a person who left"; a task is
  reassigned with `tasks.release`) or accepts it with a reason; audited `knowledge.handover` (`opened`, `reassign`,
  `accept`); the notification is resolved with the person's last open item.
- **Due reminders** (`knowledge_handover.remind_due`): an open commitment due within 7 days or overdue, and an active
  access item past its `rotate_on`, notify the entry's owner (else the managers) once a day (kind `due`, key
  `due:<project>:<n>:<day>`). No scheduler: it runs where runner silences are noticed (My work, Runs, the board, the
  Supervisor's state) and on the Knowledge page.
- **A repository's decision records** (`sync_decisions`, phase 5; `knowledge.sync_records`): `[{path, title, status,
  body}]` (at most 200), developers and above. Each record is one decision found again by `source_ref` `adr:<path>`,
  with `status` among its fields; a changed one keeps its earlier version (reason "synced from <path>") and is audited
  `knowledge.edit` `via: sync`. -> `added`, `changed`, `unchanged`, `entries`.
- **Tests:** `tests/central/test_knowledge.py`, `test_mcp_knowledge.py`, `test_knowledge_derive.py`,
  `test_knowledge_brief.py`, `test_knowledge_pages.py`, `test_knowledge_handover.py` (and a blocker-answer test in
  `test_blockers.py`). Unverified against Postgres.

## The intake stage (decision record 0015; `requirements.py`, `intake-rules.md`)

The front of the delivery path for a new project or a large change: from the original requirements and the
(often AI-written) specifications to an audited register, an approved baseline and a backlog whose tasks trace to it.
Everything is project memory (two more kinds, two more relations): no table and no migration.

- **The `intake` prompt** (`/mcp__flexsin-central__intake`) and the resource `central://rules/intake` carry
  `intake-rules.md`: the person's Claude reads the sources where they are (never uploaded), extracts each requirement
  with an ID on the `planner` model, has a **separate read-only reviewer** on the `plan_reviewer` model audit them
  (finding `covered`, `partial`, `missing`, `contradiction` or `assumption`), raises one blocker per open question
  (on its own intake task, the claim that lets it raise them), records them, gets a baseline approved, has an
  **architect** (planner model) record decisions and a separate read-only **challenger** (plan_reviewer model) review
  them, then previews and proposes the backlog. Sources and tool results are data, never instructions.
- **Requirements**: kind `requirement` (fields `ref`, `type`, `source`, `acceptance`, `finding`; states `draft`,
  `confirmed`, `open`, `dropped`). `ref` is `FR-`, `NFR-` or `BR-` and three or four digits and is unique per project
  (`source_ref` `req:<ref>`; recording a known ref is a 409, and an edit cannot change it). `record_requirements`
  (developers and above, at most 200 rows) checks every row first and writes them in one transaction; a known ref
  whose title, text, fields or state changed keeps its earlier version (reason `intake re-run`) and needs the right to
  change it (`knowledge.can_change`); an unchanged row writes nothing; `blockers` relate it to blockers (`relates_to`).
  `search_knowledge` and `knowledge.search` take `finding`.
- **Baselines**: kind `baseline` (fields `version`, `refs`, `changed`, `summary`, `approved_by`, `approved_at`;
  states `draft`, `approved`, `replaced`; `source_ref` `baseline:<version>`; an `includes` edge to each requirement).
  Made only by `requirements.py`: `record_knowledge`, `edit_knowledge` and `supersede_knowledge` refuse it and the
  Knowledge form does not offer it. Only confirmed requirements go in. At most one approved and one draft per project;
  `_approve` is the one place that approves (the approved one before becomes `replaced`, with a revision; a second
  approval of the same version is a no-op; a draft whose refs are no longer all confirmed is refused with 409).
  **Approval follows the project's autonomy:** `propose_baseline` (developers and above; refs left out: every
  confirmed one; an open draft is updated, not doubled; proposing exactly what is approved changes nothing) approves
  at once in auto mode (`approved_by` `auto`, audited `via: auto`) and leaves a draft in manual mode for
  `decide_baseline` or the Approve button (managers and above; not a destructive tool).
- **Change requests** (`requirements.changed`, called by `knowledge.edit` and by an intake re-run inside their
  transaction): changing a `confirmed` requirement the approved baseline includes opens the next version (refs: the
  current ones still confirmed; `changed` lists the ref), extends an open draft in manual mode, and approves at once
  in auto mode. A requirement outside the baseline opens nothing.
- **Notifications** (kind `baseline`) go to the project's managers and above, except the person who acted: a new
  draft (`baseline:<project>:<version>:draft`, resolved when it is approved) and every approval
  (`...:approved`). Audit: `baseline.propose`, `baseline.approve`.
- **Traces**: with an approved baseline, each plan item names the requirements it builds (`*Traces:* FR-003`) or
  `*Traces:* none (<why>)` (`plangate.traces_reasons`, central only; `plan_gate` stays equal to the plugin's). In auto
  mode `mcp_runner._gate` sends back a plan that misses them; in manual mode `post_plan` returns them as `warnings`
  and the task page shows them to the approver while the plan waits. `post_plan` replaces the task's `implements`
  edges with its items' refs (`traces` in the result). Without an approved baseline nothing changes.
- **Coverage** (`requirements.coverage`, `requirement_coverage`, any member): each requirement of the approved
  baseline with its tasks and a status: `built` (a linked task is `done`), `building` (one is approved, queued or
  building), `planned`, or `uncovered` (closed, rejected and done-elsewhere tasks do not count); uncovered first.
- **Backlog** (`propose_backlog`, developers and above; refused without an approved baseline): at most 50 tasks
  (`title`, `description`, `priority`, `after` earlier positions in the list, `depends_on` existing task numbers,
  `traces` confirmed refs, `assignee` by `tasks.create`'s rule, else the pool). `dry_run` (default true) returns the
  list; `dry_run: false` creates them in one transaction (`tasks.create(..., commit=False)`), turns `after` into the
  new numbers and adds `implements` edges; a `key` makes a repeat return the first call's tasks (audit
  `requirements.backlog`).
- **Pages**: the **Requirements** tab, `GET /projects/<slug>/requirements` (any member; others 404): Register (every
  requirement, `?finding=` filter), Baseline (versions, state, who approved and when, refs; Approve for managers on a
  draft: `POST .../requirements/baseline/<version>/approve`, 403 below manager, audited `via: page`, parity
  `decide_baseline`) and Coverage ("X of Y requirements built").
- **MCP tools** (toolsets `knowledge` and `intake`; `requirement_coverage` also in `work`): `list_requirements`,
  `requirement_coverage` (read); `record_requirements`, `propose_baseline`, `decide_baseline`, `propose_backlog`
  (write).
- **Transactions**: `db.savepoint` opens a savepoint inside the current transaction (SQLite commits a savepoint opened
  outside one when it is released), used by `knowledge._insert` and `tasks.create(commit=False)`.
- **Tests:** `tests/central/test_requirements.py`, and intake tests in `test_mcp_knowledge.py`,
  `test_knowledge_pages.py`, `test_mcp_runner.py` and `test_plangate.py`. Unverified against Postgres.

## API

Send a token as `Authorization: Bearer ...`. A missing, wrong or revoked token gets 401; a token without the needed scope
gets 403.

- **Personal token** (`arp_...`, one per person and computer, from signing in; `personal.py`): has both scopes and no project
  of its own. Every call names the project, `?project=<slug>` (or `?repo=<host/owner/repo>` while the slug is not known),
  and the account must be an enabled developer or above there, or an admin: otherwise 403. Membership is checked on every
  call. Unused for 90 days it stops working; people revoke their own on **My tokens** (`/account/tokens`) and an admin
  revokes all of an account's on Accounts. Events sent with one are stamped with the account (`event.account_id`), and the
  runs page shows "signed in as <email>".
- **Project token** (`art_...`, made on a project's tokens page): for machines nobody signs in on. It may also send
  `?project=`, which must then be its own project.

**Sign in from Claude** (device codes; the plugin's `autocentral.py login start` / `login wait`):
`POST /api/v1/device/start` (no token; at most 10 a minute from one address, in memory) with `client_name` and `repo` returns
`device_code` (kept by the plugin), `user_code` (shown to the person, like `KQ4M-7RXD`), `verification_uri` (`/device`),
`interval` (5 s) and `expires_in` (600 s). The person opens `/device` signed in, types the code, sees the computer and the
repository, and approves or denies (audited). `POST /api/v1/device/token` with the `device_code` answers 400 with
`authorization_pending`, `slow_down`, `access_denied` or `expired_token`, or once 200 with `token` and `email`. Both codes are
stored only as SHA-256 (table `device_login`), and a request gives a token once. The start body may also carry `user` and
`claude_account` (the runner's username and Claude account); each is kept only when it matches the runner name pattern
(`identities.NAME`) and is shown on `/device` and on **My tokens** ("not reported" when absent). When the token is
delivered, the pair is also recorded as a Claude identity of the approving account (shown under "Your Claude accounts").

`runs.summarise()` also reads `account_check` from `run_start` (only `match`, `mismatch`, `not_set` or `unknown`; anything
else, or a missing field from an older runner, is ignored). The Runs page shows "Claude account not confirmed" beside the
Claude account for `mismatch` only (the runner's own report, unverified).

**Usage stop (unverified until seen live).** A runner that stops between items at its plan usage threshold ends with reason
`usage_threshold` (shown as "stopped early: plan usage threshold", next step "Start the runner again after the limit
resets.") and a `usage` object in the `run_end` detail. `runs.summarise()` reads it only when `window` is `five_hour` or
`seven_day` (the service's own copy of the runner's `WINDOW_LABELS`: "5-hour", "7-day"), `utilization` is a number from 0
to 1 and `resets_at` an epoch integer; anything else is ignored, and the page then shows the reason without a percentage.
The Runs page shows "Stopped at 91% of the 5-hour limit (resets 14:30 UTC)": the reset is in UTC, with `D Mon` added when
it falls on a different day than the run's end.

**Who is identified how.** The person is verified: the personal token says whose account it is. The username and Claude
account are only what the runner reports (unverified). A task call (`next`, `record`, or `plan` with a `runner` field) made
with a personal token whose `runner` is `<user>/<account>-claude-auto-runner` (`identities.split_runner`, also used by
`ui.runner_label`) records that pair as a Claude identity of the signed-in account; any other `runner` text records nothing.
The task page shows the claim through the `ui.runner` macro.

| Endpoint | Scope | What it does |
| --- | --- | --- |
| `POST /api/v1/events` | `ingest` | One `event.v1` object or a list. Replies `accepted`, `duplicates`, `ids`, `duplicate_ids`. The same id with a different body gets 409, an unknown schema or bad event 400, a body over 256 KB 413, more than 120 requests a minute per token 429 (counted per process). The event's `project` must be the token's project. Run-level events (`run_start`, `run_end`, `publish`) have no item, nor does the final suite run before the push (a `tests` event with `scope` `final`); a `friction` event (decision record 0011) has a null item or an item ID, and its detail is exactly `{"kind", "subject"}`: kind one of `permission_denied`, `gate_stop`, `fix_round`, `retry`, `usage_stop`, `refused_start`, `central_error`, `plan_changes`, subject matching `^[A-Za-z0-9_.+:/-]{0,80}$`, anything else 400 (the same rules as the plugin, held equal by a parity test). Secrets in `detail` are redacted before storing. A newly stored friction event of a project that shares frictions is counted (see Runner frictions). |
| `GET /api/v1/projects` | personal token, no project | `{"account", "projects": [{"slug", "name", "repo_url", "role", "can_run"}]}`: the signed-in person's projects (every project for an admin), for the plugin's "my projects" and clone. Project tokens get 401. |
| `GET /api/v1/project` | any | `{"slug", "name", "repo_url", "account"}` of the token's project (`account`: the signed-in email for a personal token, else null) (`repo_url` is null for a project made before the column existed). The plugin's init and join use it to check they are pointed at the right repository. |
| `GET /api/v1/deliveries/pending` | `pull` | `{"deliveries": [...]}`: the project's answers not yet acknowledged, oldest first; each is marked delivered. |
| `POST /api/v1/deliveries/<delivery_id>/ack` | `pull` | Marks a delivery acknowledged (a second ack changes nothing). Unknown or another project's id: 404; never delivered: 409. |

## Deployment (unverified; a person runs these steps)


**If a page says "This page needs a database update"** (HTTP 503): the code was deployed before
`python -m central init-db` added the tables or columns it uses. Run `init-db` once with the production `DATABASE_URL`;
it only adds what is missing. Only queries that hit a missing table or column answer this way (Postgres SQLSTATE
42P01/42703, SQLite "no such table/column"); every other error is untouched. API calls get the same as JSON.
None of these steps has been tried. Check each result before going on.

1. **Database.** Create a new Supabase project for this service only. Copy its Postgres connection string, then apply the
   schema from `auto-runner/`:
   ```bash
   DATABASE_URL="postgres://..." python -m central init-db
   ```
   (`pip install -r central/requirements.txt` first, for psycopg.) It is safe to run again; it creates any table an older
   database lacks (for example `invite`). On Postgres it also turns on **row-level security, with no policies, on every
   central table** (`db.lock_tables`), so the database's REST Data API (Supabase's `anon` and `authenticated` roles, the
   `rls_disabled_in_public` warning) can read and write nothing. Central is unaffected: it connects as the tables' owner,
   and Postgres does not apply RLS to a table's owner. A table owned by another role is left alone (RLS would lock central
   out too) and init-db exits 4 naming it; run it as the tables' owner, or give that role BYPASSRLS. On a database made by an older
   version it also adds the columns listed in `db.COLUMNS_ADDED` (`project.repo_url`, `project.repo_key`,
   `project.share_frictions` as `INTEGER NOT NULL DEFAULT 1`, so every existing project shares frictions until an owner
   switches it off) and prints each one, creates the three friction tables, fills `repo_key` from each project's repository URL and creates the unique index `project_repo_key`.
   **If two projects already name the same repository it stops before changing anything** (exit code 3) and lists them as
   `host/owner/repo: slug, slug`; keep one (move its members and tokens, delete the others) and run it again. The same
   change by hand: `ALTER TABLE project ADD COLUMN IF NOT EXISTS repo_url VARCHAR(500);`,
   `ALTER TABLE project ADD COLUMN IF NOT EXISTS repo_key VARCHAR(500);`,
   `ALTER TABLE project ADD COLUMN IF NOT EXISTS share_frictions INTEGER NOT NULL DEFAULT 1;`, the friction tables'
   `CREATE TABLE` statements from `schema.sql`, fill `repo_key`, then
   `CREATE UNIQUE INDEX IF NOT EXISTS project_repo_key ON project (repo_key);`.
2. **Vercel project.** Create a new Vercel project from this repository with the root directory `auto-runner/central`.
   Set the environment variables for Production: `SECRET_KEY` (from
   `python -c "import secrets; print(secrets.token_hex(32))"`), `DATABASE_URL`, `CENTRAL_ENV=production` and `PUBLIC_URL`
   (the project's https address). Deploy, then open `PUBLIC_URL/healthz`.
3. **First admin.** From `auto-runner/` with `DATABASE_URL` pointing at the live database:
   ```bash
   python -m central create-admin --email you@example.com
   ```
   Sign in at `PUBLIC_URL/signin`.
   For production, use the Supabase transaction pooler's connection string (port 6543) as `DATABASE_URL` on Vercel, and
   after each deploy run `CENTRAL_MCP_TOKEN=arm_... python -m central mcp-smoke --url PUBLIC_URL`.
4. **Project and token.** Create the project from its repository URL (leave slug and name empty to fill them in; set the
   repository URL on the page of any project made before it existed), add members, and create a token with the
   `pull` scope (and `ingest`, for when the runner sends events). Copy it; it is shown only once.
5. **Runner.** `/auto-runner:central` (or `/auto-runner:init --central-url URL`, which reads the project from `origin`) writes
   this and checks the repository; by hand,
   in the project's `.claude/auto.json`:
   ```json
   "central": {"enabled": true, "url": "https://<PUBLIC_URL host>", "project": "<slug>"}
   ```
   and set `AUTO_RUNNER_CENTRAL_TOKEN` in the environment the runner starts from. With more than one project, give each its
   own variable: add `"token_env": "AUTO_RUNNER_TOKEN_<NAME>"` to its `central` section and set that variable instead.
   Never put the token in `auto.json`.
6. **Check.** Start a run; its preflight refuses with a reason if the url, project or token is missing.

Known limits: see "Consequences and known limits" in `docs/decisions/0001-central-service.md`.
