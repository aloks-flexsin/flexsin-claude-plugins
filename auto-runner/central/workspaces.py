"""Workspaces: the tenant (decision record 0016, sections 2 and 3).

- A **workspace** has members with a role (`owner`, `admin`, `member`) and holds projects (`project.workspace_id`).
  `kind` is `team` or `personal`: a personal workspace belongs to one person an admin made an account for and takes no
  one else. An account is global (its email stays unique); membership is per workspace.
- **NULL means the default workspace** (`wks_default`, slug `default`) everywhere in code, so a build deployed before
  `python -m central init-db` still behaves as before: with no workspace tables every enabled account counts as a member
  of the default workspace and no workspace is disabled. `init_db` calls `backfill` to create the default workspace,
  give it every project with a NULL `workspace_id` and give every account that belongs to no workspace a membership.
- **The access rule** (`standing`, used by the choke points in projects.py): a person who is not a platform admin
  needs an enabled membership in the project's workspace; the platform admin (site role `admin`) passes everywhere;
  a workspace `owner` or `admin` acts as Project Manager of every project of their own workspace and no other.
  A disabled workspace gives no access to anyone but the platform admin.
- **Guard** `require_admin`: for routes with a `<slug>` that name a workspace; 404 for anyone who is neither the platform
  admin nor an owner or admin of that workspace (and for an unknown slug), so a workspace does not reveal itself.
- A workspace keeps at least one owner or admin once it has one (the last cannot be removed or demoted), and removing a
  person from a workspace also removes them from that workspace's projects (`remove_member`).
"""
import functools
import re
import secrets

from . import accounts, db as dbmod, org

DEFAULT_ID = "wks_default"
DEFAULT_SLUG = "default"
DEFAULT_NAME = "Default"
KINDS = ("team", "personal")
ROLES = ("owner", "admin", "member")
ADMIN_ROLES = ("owner", "admin")
ROLE_LABELS = {"owner": "Owner", "admin": "Admin", "member": "Member"}
PLATFORM = "platform"                     # `standing` of the platform admin
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
MAX_NAME = 200
RESERVED_SLUGS = ("new", "admin", "api", "static")


class WorkspaceError(ValueError):
    """The workspace or its membership cannot be created or changed as asked."""


# ---------- reading, with the tables possibly missing ----------

_MISSING = object()


def _read(db, read):
    """`read()`, or `_MISSING` when the workspace tables or `project.workspace_id` are not there yet (code deployed
    before init-db). After one successful read the connection skips the savepoint the guard costs."""
    if getattr(db, "_workspaces_ok", False):
        try:
            return read()
        except Exception as exc:                                   # noqa: BLE001 - only a missing table is expected
            if not dbmod.schema_missing(exc):
                raise
            db._workspaces_ok = False
    out = org._guarded(db, read, _MISSING)
    if out is not _MISSING:
        db._workspaces_ok = True
    return out


def ready(db):
    """True when the workspace tables exist (init-db has run)."""
    return _read(db, lambda: db.query("SELECT w.id FROM workspace w WHERE 1 = 0")) is not _MISSING


def workspace_id_of(project):
    """The id of the workspace a project row belongs to: NULL, or a row from before the column existed, is the default."""
    return (project or {}).get("workspace_id") or DEFAULT_ID


def _virtual_default():
    return {"id": DEFAULT_ID, "slug": DEFAULT_SLUG, "name": DEFAULT_NAME, "kind": "team", "disabled": 0,
            "created_at": None, "created_by": None}


def get(db, workspace_id):
    if not workspace_id:
        return None
    row = _read(db, lambda: db.query_one("SELECT * FROM workspace WHERE id = ?", (workspace_id,)))
    if row is _MISSING:
        return _virtual_default() if workspace_id == DEFAULT_ID else None
    return row


def get_by_slug(db, slug):
    slug = (slug or "").strip().lower()
    row = _read(db, lambda: db.query_one("SELECT * FROM workspace WHERE slug = ?", (slug,)))
    if row is _MISSING:
        return _virtual_default() if slug == DEFAULT_SLUG else None
    return row


def of_project(db, project):
    """The workspace row a project belongs to (the default one for NULL)."""
    return get(db, workspace_id_of(project))


def is_disabled(db, project):
    """True when the project's workspace is disabled (data is kept; nobody but the platform admin gets in)."""
    row = of_project(db, project)
    return bool(row and row["disabled"])


def memberships(db, account_id):
    """-> {workspace id: role} for the enabled workspaces the account belongs to, or None before init-db (the caller
    then treats everyone as a member of the default workspace)."""
    rows = _read(db, lambda: db.query(
        "SELECT m.workspace_id, m.role FROM workspace_member m JOIN workspace w ON w.id = m.workspace_id"
        " WHERE m.account_id = ? AND w.disabled = 0", (account_id,)))
    if rows is _MISSING:
        return None
    return {r["workspace_id"]: r["role"] for r in rows}


def member_role(db, workspace_id, account_id):
    """The account's role in the workspace, or None when it is not a member or the workspace is disabled. Before
    init-db the default workspace has everyone as a member."""
    held = memberships(db, account_id)
    if held is None:
        return "member" if workspace_id == DEFAULT_ID else None
    return held.get(workspace_id)


def may_issue_link(db, caller, target, workspace_id):
    """May `caller` mint a set-password link for the existing account `target` while acting in `workspace_id`?
    The platform admin always may. Anyone else only for an ordinary user account that belongs to no workspace but
    this one: a pending invitee of another workspace (or any site admin, agent or supervisor) is not theirs, and a
    link would sign the caller in as that person. Before init-db there is one tenant, so the answer is yes."""
    if caller["role"] == accounts.ADMIN_ROLE:
        return True
    if target["role"] != "user":
        return False
    rows = _read(db, lambda: db.query("SELECT workspace_id FROM workspace_member WHERE account_id = ?",
                                      (target["id"],)))
    if rows is _MISSING:
        return True
    return all(r["workspace_id"] == workspace_id for r in rows)


def is_member(db, workspace_id, account_id):
    return member_role(db, workspace_id, account_id) is not None


def has_access(db, project, account):
    """May the account reach the project's workspace? The platform admin always; others when they hold an enabled
    membership in an enabled workspace. The account's own enabled flag is not looked at here (see `standing`)."""
    if project is None or account is None:
        return False
    if account["role"] == accounts.ADMIN_ROLE:
        return True
    held = memberships(db, account["id"])
    if held is None:
        return workspace_id_of(project) == DEFAULT_ID
    return workspace_id_of(project) in held


def standing(db, project, account):
    """What the account is in the project's workspace: `platform` (the platform admin), `owner`, `admin`, `member`, or
    None (no access: disabled account, not a member, or the workspace is disabled)."""
    if project is None or not accounts.is_enabled(account):
        return None
    if account["role"] == accounts.ADMIN_ROLE:
        return PLATFORM
    held = memberships(db, account["id"])
    if held is None:
        return "member" if workspace_id_of(project) == DEFAULT_ID else None
    return held.get(workspace_id_of(project))


def manages(db, workspace_id, account):
    """May the account manage the workspace (its members and projects)? The enabled platform admin, or an enabled
    owner or admin of an enabled workspace."""
    if not accounts.is_enabled(account):
        return False
    if account["role"] == accounts.ADMIN_ROLE:
        return True
    return member_role(db, workspace_id, account["id"]) in ADMIN_ROLES


def managed_ids(db, account):
    """The ids of the workspaces the account is an owner or admin of (enabled workspaces only)."""
    if not accounts.is_enabled(account):
        return set()
    held = memberships(db, account["id"]) or {}
    return {ws for ws, role in held.items() if role in ADMIN_ROLES}


def workspaces_of(db, account):
    """The workspaces the person belongs to, each with `role`: their enabled memberships, by name. Before init-db: the
    default workspace for an enabled account."""
    if not accounts.is_enabled(account):
        return []
    rows = _read(db, lambda: db.query(
        "SELECT w.*, m.role AS role FROM workspace_member m JOIN workspace w ON w.id = m.workspace_id"
        " WHERE m.account_id = ? AND w.disabled = 0 ORDER BY w.name, w.slug", (account["id"],)))
    if rows is _MISSING:
        return [dict(_virtual_default(), role="owner" if account["role"] == accounts.ADMIN_ROLE else "member")]
    return rows


def labels(db, account):
    """{workspace id: name} to show as a small label on project lists and pages, or {} when the person has only one
    workspace (then there is nothing to tell apart). The platform admin sees all of them."""
    if account is None:
        return {}
    rows = list_all(db) if account["role"] == accounts.ADMIN_ROLE else workspaces_of(db, account)
    return {r["id"]: r["name"] for r in rows} if len(rows) > 1 else {}


def list_all(db):
    """Every workspace, by name, with `members` and `projects` counts (the platform admin's list). [] before init-db."""
    rows = _read(db, lambda: db.query("SELECT * FROM workspace ORDER BY name, slug"))
    if rows is _MISSING:
        return []
    members = {r["workspace_id"]: r["n"] for r in db.query(
        "SELECT workspace_id, COUNT(*) AS n FROM workspace_member GROUP BY workspace_id")}
    counts = {}                      # a NULL workspace_id is the default workspace's (no parameter inside GROUP BY: Postgres
    for r in db.query("SELECT workspace_id, COUNT(*) AS n FROM project GROUP BY workspace_id"):   # rejects it)
        key = r["workspace_id"] or DEFAULT_ID
        counts[key] = counts.get(key, 0) + r["n"]
    return [dict(r, members=members.get(r["id"], 0), projects=counts.get(r["id"], 0)) for r in rows]


def members(db, workspace_id):
    """The workspace's members with their account fields, owners first then by email; `pending` = 1 while the account
    has no password yet (invited, link not used)."""
    rows = _read(db, lambda: db.query(
        "SELECT m.account_id, m.role, m.created_at, a.email, a.name, a.disabled, a.role AS site_role,"
        " CASE WHEN a.password_hash = '!' THEN 1 ELSE 0 END AS pending FROM workspace_member m"
        " JOIN account a ON a.id = m.account_id WHERE m.workspace_id = ?", (workspace_id,)))
    if rows is _MISSING:
        return []
    order = {r: i for i, r in enumerate(ROLES)}
    return sorted(rows, key=lambda r: (order.get(r["role"], 9), r["email"]))


def project_rows(db, workspace_id):
    """The workspace's projects, by slug."""
    return db.query("SELECT * FROM project WHERE COALESCE(workspace_id, ?) = ? ORDER BY slug",
                    (DEFAULT_ID, workspace_id))


def project_ids_of(db, workspace_id):
    return [r["id"] for r in project_rows(db, workspace_id)]


# ---------- making and changing workspaces ----------

def normalize_slug(slug):
    slug = (slug or "").strip().lower()
    if not SLUG_RE.match(slug) or slug in RESERVED_SLUGS:
        raise WorkspaceError("the slug must be 1-64 lower-case letters, digits or dashes, not starting or ending with a "
                             "dash")
    return slug


def clean_name(name):
    text = " ".join((name or "").split())
    if not text or len(text) > MAX_NAME or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise WorkspaceError("the name must be 1-%d characters" % MAX_NAME)
    return text


def _require_ready(db):
    if not ready(db):
        raise WorkspaceError("workspaces need a database update: a person runs python -m central init-db")


def ensure_default(db, at):
    """Make the default workspace if it is missing (idempotent; no commit) -> its row."""
    row = db.query_one("SELECT * FROM workspace WHERE id = ?", (DEFAULT_ID,))
    if row is None:
        if db.query_one("SELECT id FROM workspace WHERE slug = ?", (DEFAULT_SLUG,)) is not None:
            raise WorkspaceError("a workspace other than the default one has the slug default")
        db.execute("INSERT INTO workspace (id, slug, name, kind, disabled, created_at, created_by)"
                   " VALUES (?, ?, ?, 'team', 0, ?, NULL)", (DEFAULT_ID, DEFAULT_SLUG, DEFAULT_NAME, at))
        row = db.query_one("SELECT * FROM workspace WHERE id = ?", (DEFAULT_ID,))
    return row


def _insert_member(db, workspace_id, account_id, role, at):
    db.execute("INSERT INTO workspace_member (workspace_id, account_id, role, created_at) VALUES (?, ?, ?, ?)",
               (workspace_id, account_id, role, at))


def create(db, name, slug, kind, created_by, at):
    """Create a team workspace and commit -> its row. A `personal` one is made by `create_personal`, together with the
    account it belongs to."""
    _require_ready(db)
    if kind != "team":
        raise WorkspaceError("a personal workspace is made together with its account (create_personal)")
    name, slug = clean_name(name), normalize_slug(slug)
    if get_by_slug(db, slug) is not None:
        raise WorkspaceError("a workspace with that slug already exists")
    workspace_id = "wks_" + secrets.token_hex(12)
    db.execute("INSERT INTO workspace (id, slug, name, kind, disabled, created_at, created_by) VALUES (?, ?, ?, ?, 0, ?, ?)",
               (workspace_id, slug, name, kind, at, created_by))
    db.commit()
    return get(db, workspace_id)


def _free_slug(db, base):
    base = re.sub(r"[^a-z0-9]+", "-", (base or "").lower()).strip("-")[:40].strip("-") or "me"
    for candidate in ("personal-" + base, "personal-%s-%s" % (base, secrets.token_hex(3))):
        if SLUG_RE.match(candidate) and get_by_slug(db, candidate) is None:
            return candidate
    return "personal-" + secrets.token_hex(8)


def create_personal(db, account, name, created_by, at):
    """Make the personal workspace of `account` (the person is its only member, as `owner`) and commit -> its row. The
    caller made the account (an admin does; there is no self-service path)."""
    _require_ready(db)
    if account is None or accounts.is_agent(account):
        raise WorkspaceError("a personal workspace belongs to a person")
    label = " ".join((name or "").split()) or account["email"].split("@")[0]
    workspace_id = "wks_" + secrets.token_hex(12)
    slug = _free_slug(db, label)
    db.execute("INSERT INTO workspace (id, slug, name, kind, disabled, created_at, created_by) VALUES (?, ?, ?, 'personal', 0, ?, ?)",
               (workspace_id, slug, clean_name(label + " (personal)")[:MAX_NAME], at, created_by))
    _insert_member(db, workspace_id, account["id"], "owner", at)
    db.commit()
    return get(db, workspace_id)


def set_disabled(db, workspace_id, disabled):
    """Disable or enable a workspace and commit -> the row. Its data is kept; its members get 404 on its projects."""
    row = get(db, workspace_id)
    if row is None:
        raise WorkspaceError("no such workspace")
    _require_ready(db)
    db.execute("UPDATE workspace SET disabled = ? WHERE id = ?", (1 if disabled else 0, workspace_id))
    db.commit()
    return get(db, workspace_id)


def _check_role(role):
    if role not in ROLES:
        raise WorkspaceError("role must be one of %s" % ", ".join(ROLES))


def membership(db, workspace_id, account_id):
    """The raw membership row, or None (a disabled workspace's rows are still found)."""
    row = _read(db, lambda: db.query_one("SELECT * FROM workspace_member WHERE workspace_id = ? AND account_id = ?",
                                         (workspace_id, account_id)))
    return None if row is _MISSING else row


def add_member(db, workspace_id, account, role, at, commit=True):
    """Add an existing account to a workspace -> the row. A personal workspace takes no one else. Raises
    WorkspaceError when the account is already a member."""
    _require_ready(db)
    _check_role(role)
    ws = get(db, workspace_id)
    if ws is None:
        raise WorkspaceError("no such workspace")
    if ws["kind"] == "personal":
        raise WorkspaceError("a personal workspace belongs to one person and takes no other members")
    if account is None:
        raise WorkspaceError("no such account")
    if membership(db, workspace_id, account["id"]) is not None:
        raise WorkspaceError("that account is already a member")
    if workspace_id == DEFAULT_ID:
        ensure_default(db, at)
    _insert_member(db, workspace_id, account["id"], role, at)
    if commit:
        db.commit()
    return membership(db, workspace_id, account["id"])


def ensure_member(db, workspace_id, account, at, role="member"):
    """Make sure the account is in the workspace, adding it as `role` when it is not (no commit) -> True when added.
    Refuses a personal workspace that is not already the account's. Before init-db it does nothing."""
    if not ready(db):
        return False
    ws = get(db, workspace_id)
    if ws is None:
        raise WorkspaceError("no such workspace")
    if membership(db, workspace_id, account["id"]) is not None:
        return False
    add_member(db, workspace_id, account, role, at, commit=False)
    return True


# Appended to an UPDATE or DELETE on workspace_member so that, in the same statement, the row is left alone when it is
# the workspace's last owner or admin: a workspace that has managers keeps one.
_NOT_LAST_MANAGER = (" AND NOT (role IN ('owner', 'admin') AND"
                     " (SELECT COUNT(*) FROM workspace_member WHERE workspace_id = ? AND role IN ('owner', 'admin')) <= 1)")


def set_member_role(db, workspace_id, account_id, role, by=None):
    """Change a member's role and commit -> the role before. The last owner or admin cannot be demoted. Only the
    platform admin and an owner give or take away the `owner` role."""
    _check_role(role)
    row = membership(db, workspace_id, account_id)
    if row is None:
        raise WorkspaceError("not a member")
    if "owner" in (role, row["role"]) and role != row["role"] and by is not None and not _may_touch_owners(db, workspace_id, by):
        raise WorkspaceError("only an owner or the platform admin gives or takes away the owner role")
    sql, params = "UPDATE workspace_member SET role = ? WHERE workspace_id = ? AND account_id = ?", [role, workspace_id, account_id]
    if role not in ADMIN_ROLES:
        sql += _NOT_LAST_MANAGER
        params.append(workspace_id)
    if db.execute(sql, params).rowcount == 0:
        db.rollback()                                       # a refused write must not keep the write lock
        raise WorkspaceError("the last owner or admin of a workspace cannot be demoted")
    db.commit()
    return row["role"]


def _may_touch_owners(db, workspace_id, by):
    return by["role"] == accounts.ADMIN_ROLE or member_role(db, workspace_id, by["id"]) == "owner"


def remove_member(db, workspace_id, account_id, by=None):
    """Take a person out of a workspace and commit -> (the role they had, the ids of the workspace's projects they were
    removed from). Their project memberships in the workspace go too, so nobody keeps a project role without the
    workspace. The last owner or admin cannot be removed, and neither can the owner of a personal workspace."""
    row = membership(db, workspace_id, account_id)
    ws = get(db, workspace_id)
    if row is None or ws is None:
        raise WorkspaceError("not a member")
    if ws["kind"] == "personal":
        raise WorkspaceError("the owner of a personal workspace cannot be removed")
    if row["role"] == "owner" and by is not None and not _may_touch_owners(db, workspace_id, by):
        raise WorkspaceError("only an owner or the platform admin removes an owner")
    cur = db.execute("DELETE FROM workspace_member WHERE workspace_id = ? AND account_id = ?" + _NOT_LAST_MANAGER,
                     (workspace_id, account_id, workspace_id))
    if cur.rowcount == 0:
        db.rollback()
        raise WorkspaceError("the last owner or admin of a workspace cannot be removed")
    left = [r["project_id"] for r in db.query(
        "SELECT m.project_id FROM member m JOIN project p ON p.id = m.project_id WHERE m.account_id = ?"
        " AND COALESCE(p.workspace_id, ?) = ?", (account_id, DEFAULT_ID, workspace_id))]
    for project_id in left:
        db.execute("DELETE FROM member WHERE project_id = ? AND account_id = ?", (project_id, account_id))
    db.commit()
    return row["role"], left


# ---------- the creation of accounts and projects joins the right workspaces ----------

def join_default(db, account_id, site_role, at):
    """Put a new account in the default workspace (an admin as its owner, everyone else as a member). No commit; it does
    nothing before init-db and nothing for an agent (see `join_owner_workspaces`)."""
    def write():
        ensure_default(db, at)
        if db.query_one("SELECT 1 AS one FROM workspace_member WHERE workspace_id = ? AND account_id = ?",
                        (DEFAULT_ID, account_id)) is None:
            _insert_member(db, DEFAULT_ID, account_id, "owner" if site_role == accounts.ADMIN_ROLE else "member", at)
    _read(db, write)


def join_owner_workspaces(db, agent_id, owner_id, at):
    """Put a new agent account in the workspaces of its owner (not a personal one, which takes no one else), or in the
    default workspace when the owner has none of those. No commit; nothing before init-db."""
    def write():
        rows = db.query("SELECT m.workspace_id FROM workspace_member m JOIN workspace w ON w.id = m.workspace_id"
                        " WHERE m.account_id = ? AND w.kind <> 'personal' AND w.disabled = 0 ORDER BY m.workspace_id",
                        (owner_id,))
        ids = [r["workspace_id"] for r in rows] or [DEFAULT_ID]
        if DEFAULT_ID in ids:
            ensure_default(db, at)
        for workspace_id in ids:
            _insert_member(db, workspace_id, agent_id, "member", at)
    _read(db, write)


def creation_choices(db, account):
    """The workspaces `account` may create a project in -> workspace rows, by name: the platform admin any enabled one,
    an owner or admin their own, a Delivery Manager (who creates in the departments they manage) every team workspace
    they belong to. Before init-db: the default workspace."""
    if not accounts.is_enabled(account):
        return []
    rows = _read(db, lambda: db.query("SELECT * FROM workspace WHERE disabled = 0 ORDER BY name, slug"))
    if rows is _MISSING:
        return [_virtual_default()]
    if account["role"] == accounts.ADMIN_ROLE:
        return rows
    held = memberships(db, account["id"]) or {}
    manager = account["role"] == accounts.DELIVERY_MANAGER
    return [r for r in rows if held.get(r["id"]) in ADMIN_ROLES or (manager and r["id"] in held and r["kind"] != "personal")]


def default_for_creation(db, account):
    """The workspace a new project takes when the creator does not choose: the only workspace they belong to, else the
    default one."""
    held = memberships(db, account["id"]) if account else None
    return next(iter(held)) if held and len(held) == 1 else DEFAULT_ID


# ---------- init-db ----------

def backfill(db, at):
    """Bring a database up to date (idempotent; no commit; the caller is init_db, which commits): create the default
    workspace, give it every project that has none, give every person who belongs to no workspace a membership in it
    (an admin as owner, others as members), then every agent the workspaces of its owner (the default one when it has
    none that a second person may join), and last add the workspace membership a project member lacks (a project member
    who is not in the project's workspace and is not in a personal one). -> {"projects", "accounts", "agents", "repaired"}."""
    ensure_default(db, at)
    out = {}
    out["projects"] = db.execute("UPDATE project SET workspace_id = ? WHERE workspace_id IS NULL", (DEFAULT_ID,)).rowcount
    out["accounts"] = db.execute(
        "INSERT INTO workspace_member (workspace_id, account_id, role, created_at)"
        " SELECT ?, a.id, CASE WHEN a.role = 'admin' THEN 'owner' ELSE 'member' END, ? FROM account a"
        " WHERE a.role <> 'agent' AND NOT EXISTS (SELECT 1 FROM workspace_member m WHERE m.account_id = a.id)",
        (DEFAULT_ID, at)).rowcount
    agents = db.query("SELECT a.id, a.owner_id FROM account a WHERE a.role = 'agent' AND NOT EXISTS"
                      " (SELECT 1 FROM workspace_member m WHERE m.account_id = a.id) ORDER BY a.id")
    for agent in agents:
        join_owner_workspaces(db, agent["id"], agent["owner_id"], at)
    out["agents"] = len(agents)
    gaps = db.query("SELECT DISTINCT COALESCE(p.workspace_id, ?) AS ws, m.account_id FROM member m"
                    " JOIN project p ON p.id = m.project_id JOIN workspace w ON w.id = COALESCE(p.workspace_id, ?)"
                    " WHERE w.kind <> 'personal' AND NOT EXISTS (SELECT 1 FROM workspace_member k"
                    " WHERE k.workspace_id = COALESCE(p.workspace_id, ?) AND k.account_id = m.account_id)",
                    (DEFAULT_ID, DEFAULT_ID, DEFAULT_ID))
    for gap in gaps:
        _insert_member(db, gap["ws"], gap["account_id"], "member", at)
    out["repaired"] = len(gaps)
    return out


# ---------- the guard for /workspaces/<slug>/... ----------

def require_admin(view):
    """Decorate a view taking `slug` (a workspace's): 404 unless the signed-in, enabled person is the platform admin or an
    owner or admin of that workspace. Sets `g.workspace` and `g.workspace_role` (`platform`, `owner` or `admin`)."""
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        from flask import abort, g
        from .db import get_db
        db, account = get_db(), g.get("account")
        workspace = get_by_slug(db, kwargs.get("slug"))
        if workspace is None or account is None or not accounts.is_enabled(account):
            abort(404)
        if account["role"] == accounts.ADMIN_ROLE:
            role = PLATFORM
        else:
            role = member_role(db, workspace["id"], account["id"])
            if role not in ADMIN_ROLES:
                abort(404)
        g.workspace, g.workspace_role = workspace, role
        return view(*args, **kwargs)
    wrapped.__wrapped_guard__ = "workspaces.require_admin"
    return wrapped
