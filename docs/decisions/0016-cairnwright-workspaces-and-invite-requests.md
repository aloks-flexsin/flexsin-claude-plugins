# 0016: Cairnwright, workspaces, personal accounts and invite requests

Status: **accepted** (2026-12-15, decided by Claude on the person's brief, see "Assumed"). Amends 0001 (the "no self
sign-up" rule gains a request step; it does not gain a sign-up) and 0008 (who may create an account). Builds on 0007
(one project per repository) and 0012 (autonomy by default).

## Context

The product is called three things today: the plugin "auto-runner", the service "central" and the owner "Flexsin".
None of them is distinctive, and the service has no public face: `/` sends an anonymous visitor to the sign-in page.
Three things were asked for together:

1. a distinctive name, with a marketing website built on three.js;
2. a way for anyone to ask an admin for an invite;
3. multi-tenancy, and individual (personal) accounts added by an admin.

Today every account, project, department and token lives in one global space. Isolation between projects is by
`project_id` membership; an `admin` sees everything. There is no tenant.

## Decisions

### 1. The name is **Cairnwright**
A cairn is a stack of stones that marks a trail; each tested commit is a stone, and the project memory and handover are
how the next person finds the way. A wright is a maker. Candidates were checked against npm, PyPI, GitHub repository
names and the web (December 2026): no exact match for `cairnwright`; `loomwright` was dropped as too close to Loom,
`ostinato` (a network-testing product) and `orrery` (taken on npm and PyPI) as colliding.

**Only the display name changes.** These stay, because installed plugins, permission lists and client configs depend on
them: the plugin id `auto-runner` and the `/auto-runner:*` commands; the `AUTO_RUNNER_*` and `CENTRAL_*` variables; the
Python package `central` and the `bin/auto*.py` modules; the MCP server key and `serverInfo.name` `flexsin-central`
(tool names are `mcp__flexsin-central__*`); the `central://` resource scheme; the CLAUDE.md block marker
`<!-- flexsin-central setup v2 -->`; the cookies; the commit trailer `Auto-Runner-Done`; the marketplace slug and the
deploy host `auto-runner-central.vercel.app`. Past decision records are history and are not edited.
"Flexsin" stays as the company and plugin author.

*Needs a person:* a trademark and domain search for "Cairnwright" (this session cannot reach registries of marks or
domains), and the decision to move the deploy host and the MCP server key later (a breaking change for every client).

### 2. Tenancy: the **workspace**
The word "organisation" already means departments, designations and Delivery Managers (`org.py`), so the tenant is a
**workspace**.

- Tables `workspace` (id, slug UNIQUE, name, `kind` = `team` or `personal`, `disabled`, created_at, created_by) and
  `workspace_member` (workspace_id, account_id, `role` = `owner` | `admin` | `member`, PRIMARY KEY on both ids). Both
  are in `schema.sql` and `db.TABLES`.
- `project.workspace_id`, a nullable column added through `COLUMNS_ADDED`. **NULL means the default workspace**
  (`wks_default`, slug `default`) everywhere in code, so a build deployed before `python -m central init-db` still
  behaves as today. `init_db` creates the default workspace, gives every existing project to it and every existing
  account a membership (account role `admin` becomes workspace `owner`, others `member`), like `fill_repo_keys`.
  Additive only; nothing is dropped, rewritten or renamed.
- **One email, many workspaces.** An account is global (email stays UNIQUE); membership is per workspace.
- `email`, `project.slug` and `project.repo_key` **stay globally unique.** Per-workspace uniqueness would need SQLite
  table rebuilds and would make "which project is this git remote?" ambiguous for the plugin. Trade-off accepted:
  two workspaces cannot host the same repository or the same slug.
- **Roles.** `account.role = 'admin'` stays the **platform admin** and sees every workspace. A workspace `owner` or
  `admin` is a membership role with its own guard (`workspaces.require_admin`); `admin._require_admin` is not reused.
  A workspace admin manages only that workspace's members and projects.
- **Access rule.** A person may see or act on a project only if they hold the project role today **and** are an
  enabled member of the project's workspace (the platform admin and an enabled workspace owner/admin act as today
  within their scope). Anything else is 404, never 403. The rule lives in the choke points `projects.visible_to`,
  `projects.effective_role` and `projects.member_role`; the global lookups `get_by_slug` and `get_by_repo_key` keep
  returning the row and the role check refuses it, so tokens (`art_`, `arp_`, `arm_`), the API, MCP and the pages all
  inherit it. Adding a project member who is not in the project's workspace adds them as a `member` of it (the inviter
  must be allowed to), except in a personal workspace, which takes no one else.
- **Disabled workspace**: every member loses access to its projects (404) until it is enabled again; data is kept.
- A new project belongs to the creator's chosen workspace (default: their only workspace, else the default one).
- **Out of scope, on purpose:** departments and designations stay platform-wide; runner frictions stay cross-project
  (0011); the `audit` table gets no tenant column (its rows keep their project and account); `oauth_client` stays
  global. Per-workspace Postgres row-level security is not added (the existing RLS has no policies and only blocks
  Supabase's REST API); isolation is enforced in the application and proven by tests.

### 3. Personal accounts
An account the **platform admin** creates for one individual, with an automatic single-member workspace of kind
`personal` (that person is its `owner`). It reuses `invites.create_account` and `invites.issue` (the link is shown
once, never stored or audited), so no shared password exists. A personal workspace takes no other members and cannot be
converted; the person can still be added to team workspaces by their admins, which makes them a member there. There is
no self-service path to a personal account.

### 4. Invite requests
- A public page `/request-invite` (never named sign-up or register: `test_no_self_signup_route`) takes a name, an email,
  an optional company and note, and a hidden honeypot. It creates a row in `invite_request`
  (`pending` | `approved` | `declined`); **it never creates an account.**
- **The visitor always sees the same thank-you**, whether or not the email already has an account or a pending
  request, so the form cannot be used to find out who has an account. Pending requests are unique per normalised email;
  a repeat updates nothing and says the same thing.
- **Flood guard:** a per-address rate limit (`ratelimit.allow`; behind Vercel the address may be the proxy's, so this
  is not trusted alone), the honeypot, field length caps and a **cap on pending rows** (200; past it the page still
  gives the same answer and stores nothing). IP addresses are not stored.
- **Admins** (platform admins) see the count on the admin menu and a list at `/admin/invite-requests`. They **approve**
  (as a member of a chosen workspace, or as a personal account) or **decline**, with an optional note, audited
  (`invite_request.create|approve|decline`). Approving a new email calls `create_account` and `issue`; the link is shown
  once to the admin to pass on (decision 0008: the service sends no email). Approving an email that already has an
  account only marks the request approved and adds the membership; **it never issues a reset link.**
- MCP: `list_invite_requests` and `decide_invite_request` (site admin only); the public submit is web-only in
  `mcp_parity`.
- *Needs a person:* sending the link by email needs a mail provider and its secret (reserved to a person by 0008 and
  0012).

### 5. The website
`/` shows the **marketing page to an anonymous visitor** and redirects a signed-in person to `/now` (endpoint
`auth.home` unchanged). It is its own full-bleed template with its own stylesheet and one vendored script under
`static/site/`, because the page security policy (`script-src 'self'`, `img-src 'self'`) is unchanged and stays strict.
- three.js is vendored at an exact version (0.170.0, MIT) and bundled with esbuild into one same-origin file
  (no CDN, no import map, no `data:` or `blob:` textures, no WebAssembly). The scene is procedural.
- The scene shows what the product does, not decoration: queue items fall into isolated worktree chambers, are tested
  (rough stone becomes polished), and stack into a cairn; one stone stops glowing amber (a blocker) until a person
  answers. Scrolling moves the camera along that path.
- It works without WebGL or JavaScript (the content is plain HTML and a drawn fallback), honours
  `prefers-reduced-motion` (one still frame, no loop), pauses when the tab is hidden and caps the pixel ratio on phones.
- No invented customers, logos, quotes or figures.
- `vercel.json` is not touched (restricted path).

## Consequences
- Existing installations keep working untouched; the default workspace holds everything until a platform admin creates
  more. Nothing runs until a person runs `python -m central init-db` on production; before that, new pages show the
  usual "update needed" answer and the access rules treat every project as being in the default workspace.
- Every `role == 'admin'` check and cross-project aggregation (`retirement`, `frictions.overview`, `accounts.list_all`,
  the admin pages, `mcp_admin`) was reviewed for leaks across workspaces; the ones that stay platform-wide are
  platform-admin-only by design.
- Public traffic now reaches the service: the request form is the new abuse surface, guarded as above.
- Rebranding the `flexsin-central` server key, the setup-block marker and the deploy host is a separate, breaking change.

## Assumed (the brief left these open)
- The product as a whole is Cairnwright; Flexsin remains the company.
- "Personal account" means an individual with a private single-member workspace, created by an admin.
- Only platform admins decide invite requests (workspace admins do not, yet).
