"""Projects, their members and the access model.

- A project has a slug (lower-case letters, digits and dashes) and a name. Admins create projects, and Delivery
  Managers in their own departments (org.py).
- Members hold one role: owner > manager > developer > viewer. A role includes everything the roles below it may do.
  The owner role is shown as "Project Manager" (`ROLE_LABELS`).
- Admins see and manage every project as if they were its owner, without being a member. A Delivery Manager does the
  same for the projects of the departments they manage, in the workspaces they belong to.
- **Workspaces** (decision record 0016, workspaces.py): every project belongs to one workspace (NULL: the default one),
  and nobody but the platform admin reaches a project without an enabled membership in its workspace. A workspace owner
  or admin is the Project Manager of every project of their own workspace. `visible_to`, `effective_role` and
  `member_role` enforce it, so the pages, the API, the machine tokens and MCP inherit it.
- Anyone else who is not a member with at least the needed role gets 404, never 403, so a project's existence is
  not revealed to people outside it.
- Owners and admins manage members. The last owner of a project cannot be removed or demoted.
- A project names its git repository (`repo_url`), so a runner can check it is pointed at the right checkout. Only
  `https://host/owner/repo`, `ssh://[user@]host[:port]/owner/repo` and `user@host:owner/repo` forms are taken, never
  with a password or token in them: the service never holds git credentials. The path may have more than two parts
  and percent-encoded bytes, as Azure DevOps uses (`ssh://git@vs-ssh.visualstudio.com/v3/Org/My%20Project/repo`).
  Owners and admins change it.
"""
import re
import secrets
from urllib.parse import unquote, urlsplit

from . import accounts, org, workspaces

MEMBER_ROLES = ("viewer", "developer", "manager", "owner")
RANK = {role: rank for rank, role in enumerate(MEMBER_ROLES)}
ADMIN = "admin"
ROLE_LABELS = {"viewer": "Viewer", "developer": "Developer", "manager": "Manager", "owner": "Project Manager"}
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
MAX_NAME = 200
MAX_REPO_URL = 500
_SEGMENT = r"(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2})+"     # a path part; %XX is a percent-encoded byte (Azure DevOps
                                                       # project names with spaces: POC-Microsoft%20Team-Internal)
_REPO_PATH_RE = re.compile(r"^%s(?:/%s)+/?$" % (_SEGMENT, _SEGMENT))
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
_USER_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SCP_RE = re.compile(r"^(?P<user>[A-Za-z0-9._-]+)@(?P<host>[^:/@]+):(?P<path>[^/].*)$")


class ProjectError(ValueError):
    """The project or membership cannot be created or changed as asked."""


def normalize_slug(slug):
    slug = (slug or "").strip().lower()
    if not SLUG_RE.match(slug):
        raise ProjectError("the slug must be 1-64 lower-case letters, digits or dashes, not starting or ending with a dash")
    return slug


REPO_URL_HELP = ("the repository URL must be https://host/owner/repo, ssh://host/owner/repo or git@host:owner/repo,"
                 " with no password or token in it")


def _safe_parts(path):
    """No part is `..` or `.`, and no percent-encoded byte decodes to a slash, a backslash or a control character."""
    for part in path.strip("/").split("/"):
        plain = unquote(part)
        if plain in ("..", ".") or any(c in "/\\" or ord(c) < 32 for c in plain):
            return False
    return True


def _repo_parts_ok(host, path):
    return bool(host and _HOST_RE.match(host) and _REPO_PATH_RE.match(path) and _safe_parts(path))


def normalize_repo_url(url):
    """The trimmed repository URL, or ProjectError. Credentials (`user:pass@`, any user in an https URL), queries,
    fragments, other schemes and local paths are refused."""
    url = (url or "").strip()
    if not url or len(url) > MAX_REPO_URL or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ProjectError(REPO_URL_HELP)
    scp = _SCP_RE.match(url)
    if scp and "://" not in url:
        if not _repo_parts_ok(scp.group("host"), scp.group("path")):
            raise ProjectError(REPO_URL_HELP)
        return url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ProjectError(REPO_URL_HELP) from None
    if parts.scheme not in ("https", "ssh") or "?" in url or "#" in url:
        raise ProjectError(REPO_URL_HELP)
    if parts.password is not None or (parts.scheme == "https" and "@" in parts.netloc):
        raise ProjectError(REPO_URL_HELP)
    if parts.username is not None and not _USER_RE.match(parts.username):
        raise ProjectError(REPO_URL_HELP)
    if port == 0 or not parts.path.startswith("/") or not _repo_parts_ok(parts.hostname, parts.path[1:]):
        raise ProjectError(REPO_URL_HELP)
    return url


_KEY_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
_KEY_PATH_RE = re.compile(r"^%s(?:/%s)+$" % (_SEGMENT, _SEGMENT))


def repo_key(url):
    """`https://host/o/r(.git)`, `ssh://[user@]host[:port]/o/r` and `user@host:o/r` -> 'host/o/r' (lower case, no user,
    port or .git), so one repository compares equal in every form; None for anything else. The plugin's
    autocentral.repo_key does the same (a test keeps them equal)."""
    url = (url or "").strip()
    if not url or any(c.isspace() for c in url):
        return None
    m = _SCP_RE.match(url)
    if m and "://" not in url:
        host, path = m.group("host"), m.group("path")
    else:
        try:
            parts = urlsplit(url)
            parts.port
        except ValueError:
            return None
        if parts.scheme not in ("https", "http", "ssh", "git") or parts.query or parts.fragment:
            return None
        host, path = parts.hostname, parts.path
    path = (path or "").strip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    if not host or not _KEY_HOST_RE.match(host) or not _KEY_PATH_RE.match(path) or not _safe_parts(path):
        return None
    return "%s/%s" % (host.lower(), path.lower())


def slug_from_repo(url):
    """The slug a repository gets: its name, lower case, other characters as '-' -> e.g. 'case-study-va'.
    The plugin's autocentral.slug_from_repo does the same (a test keeps them equal). None when there is no key."""
    key = repo_key(url)
    if key is None:
        return None
    return _slugify(key.rsplit("/", 1)[1]) or None


def _slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:64].strip("-")


def get_by_repo_key(db, key):
    return db.query_one("SELECT * FROM project WHERE repo_key = ?", (key,)) if key else None


def _free_slug(db, url):
    """The repository's name as a slug, or '<owner>-<repo>' when that is taken; ProjectError when both are."""
    key = repo_key(url)
    parts = key.split("/")
    for candidate in (_slugify(parts[-1]), _slugify("-".join(parts[-2:]))):
        if candidate and SLUG_RE.match(candidate) and get_by_slug(db, candidate) is None:
            return candidate
    raise ProjectError("no free slug for this repository: enter one")


def _refuse_taken_repo(db, key, project_id=None, by=None):
    """One project per repository, across workspaces. With `by` (the caller) the other project's slug is named only
    when the caller can see that project: a project of another workspace must not be revealed (record 0016)."""
    other = get_by_repo_key(db, key)
    if other is not None and other["id"] != project_id:
        if by is not None and other["id"] not in {p["id"] for p in visible_to(db, by)}:
            raise ProjectError("this repository already belongs to another project: one project per repository")
        raise ProjectError('this repository already belongs to project "%s": one project per repository' % other["slug"])


def create(db, slug, name, now, repo_url, department_id=None, workspace_id=None, by=None):
    """Create and commit a project; return its row. One project per repository: a repository that another project
    already has (in any URL form) is refused. An empty slug is filled in from the repository (slug_from_repo, or
    '<owner>-<repo>' when taken) and an empty name with the repository's name. `workspace_id` None is the default
    workspace; a workspace that does not exist or is disabled is refused (before init-db only the default one is)."""
    repo_url = normalize_repo_url(repo_url)
    key = repo_key(repo_url)
    if key is None:
        raise ProjectError(REPO_URL_HELP)
    _refuse_taken_repo(db, key, by=by)
    slug = normalize_slug(slug) if (slug or "").strip() else _free_slug(db, repo_url)
    name = (name or "").strip() or key.rsplit("/", 1)[1]
    if len(name) > MAX_NAME:
        raise ProjectError("the name must be 1-%d characters" % MAX_NAME)
    if get_by_slug(db, slug) is not None:
        raise ProjectError("a project with that slug already exists")
    project_id = secrets.token_hex(16)
    workspace = workspaces.get(db, workspace_id or workspaces.DEFAULT_ID)
    if workspace is None or workspace["disabled"]:
        raise ProjectError("choose an existing, enabled workspace")
    db.execute("INSERT INTO project (id, slug, name, repo_url, repo_key, created_at) VALUES (?, ?, ?, ?, ?, ?)",
               (project_id, slug, name, repo_url, key, now))
    if workspaces.ready(db):                          # before init-db there is no column: the project is the default's
        db.execute("UPDATE project SET workspace_id = ? WHERE id = ?", (workspace["id"], project_id))
    if department_id:
        db.execute("UPDATE project SET department_id = ? WHERE id = ?", (department_id, project_id))
    db.commit()
    return get_by_slug(db, slug)


def can_create(db, account, department_id, workspace_id=None):
    """May the account create a project in `department_id` (None: in no department) in workspace `workspace_id` (None:
    the default one)? Admins anywhere; a Delivery Manager only in a department they manage, in a workspace they belong
    to; an owner or admin of a workspace only in their own workspace and in no department (departments are the
    platform's, so they are not offered to a workspace's own admins)."""
    if not accounts.is_enabled(account):
        return False
    workspace_id = workspace_id or workspaces.DEFAULT_ID
    if workspace_id not in {w["id"] for w in workspaces.creation_choices(db, account)}:
        return False
    if account["role"] == ADMIN:
        return True
    if department_id:
        return department_id in org.managed_departments(db, account)
    return workspace_id in workspaces.managed_ids(db, account)


def creates_projects(db, account):
    """Does the account see the "New project" form at all?"""
    return accounts.is_enabled(account) and (account["role"] == ADMIN or bool(org.managed_departments(db, account))
                                             or bool(workspaces.managed_ids(db, account)))


def set_repo_url(db, project_id, repo_url, by=None):
    """Change a project's repository URL and commit; return the previous value (None when it was not set)."""
    repo_url = normalize_repo_url(repo_url)
    key = repo_key(repo_url)
    if key is None:
        raise ProjectError(REPO_URL_HELP)
    before = db.query_one("SELECT repo_url FROM project WHERE id = ?", (project_id,))
    if before is None:
        raise ProjectError("no such project")
    _refuse_taken_repo(db, key, project_id, by=by)
    db.execute("UPDATE project SET repo_url = ?, repo_key = ? WHERE id = ?", (repo_url, key, project_id))
    db.commit()
    return before["repo_url"]


AUTONOMY = ("auto", "manual")


def autonomy(project):
    """A project's autonomy: "auto" (the default; the supervisor decides plans and merges) or "manual" (a person
    decides, as before decision record 0012). A database that has not run init-db yet has no column: "auto"."""
    value = (project or {}).get("autonomy")
    return value if value in AUTONOMY else "auto"


def set_autonomy(db, project_id, value):
    """Switch a project to "auto" or "manual"; -> the value before. The caller audits and commits."""
    if value not in AUTONOMY:
        raise ProjectError('autonomy is "auto" or "manual"')
    before = autonomy(db.query_one("SELECT * FROM project WHERE id = ?", (project_id,)))
    db.execute("UPDATE project SET autonomy = ? WHERE id = ?", (value, project_id))
    return before


def get_by_slug(db, slug):
    return db.query_one("SELECT * FROM project WHERE slug = ?", ((slug or "").lower(),))


def delete(db, project_id):
    """Delete a project for good, with everything in it: the schema's ON DELETE CASCADE removes its members, tokens,
    tasks, plans, blockers, runners, events and files. Accounts stay; audit rows stay without their project; people's
    own to-dos stay, no longer tied to a task of it; a friction whose drafted task goes is watched again. Return True
    when a project was deleted. The caller commits."""
    db.execute("UPDATE todo SET task_number = NULL WHERE project_id = ?", (project_id,))
    db.execute("UPDATE friction_signature SET state = 'watching', task_number = NULL"
               " WHERE task_project_id = ? AND state = 'drafted'", (project_id,))
    return db.execute("DELETE FROM project WHERE id = ?", (project_id,)).rowcount > 0


def visible_to(db, account):
    """The projects an account may see: all for an enabled admin, else the ones it is a member of, plus for a Delivery
    Manager every project of the departments they manage, plus every project of a workspace they own or administer; all
    of them only in workspaces the account is an enabled member of (workspaces.py)."""
    if not accounts.is_enabled(account):
        return []
    if account["role"] == ADMIN:
        return db.query("SELECT * FROM project ORDER BY slug")
    held = workspaces.memberships(db, account["id"])          # None before init-db: no workspace to check
    rows = db.query("SELECT p.*, m.role AS member_role FROM project p JOIN member m ON m.project_id = p.id"
                    " WHERE m.account_id = ? ORDER BY p.slug", (account["id"],))
    extra = []
    managed = org.managed_departments(db, account)
    if managed:
        marks = ", ".join("?" for _ in managed)
        extra += db.query("SELECT * FROM project WHERE department_id IN (%s) ORDER BY slug" % marks, tuple(sorted(managed)))
    if held is not None:
        rows = [r for r in rows if workspaces.workspace_id_of(r) in held]
        extra = [r for r in extra if workspaces.workspace_id_of(r) in held]
        owned = sorted(ws for ws, role in held.items() if role in workspaces.ADMIN_ROLES)
        if owned:
            marks = ", ".join("?" for _ in owned)
            extra += db.query("SELECT * FROM project WHERE COALESCE(workspace_id, ?) IN (%s) ORDER BY slug" % marks,
                              (workspaces.DEFAULT_ID,) + tuple(owned))
    if extra:
        seen = {r["id"] for r in rows}
        for r in extra:
            if r["id"] not in seen:
                seen.add(r["id"])
                rows.append(r)
        rows.sort(key=lambda r: r["slug"])
    return rows


def _member_row_role(db, project_id, account_id):
    """The role stored in the `member` table, whatever the workspace says (for the membership changes themselves)."""
    row = db.query_one("SELECT role FROM member WHERE project_id = ? AND account_id = ?", (project_id, account_id))
    return row["role"] if row else None


def member_role(db, project_id, account_id):
    """The account's role as a member of the project, or None: not a member, or not allowed into the project's
    workspace (it is disabled, or the account is in none of it) unless the account is the platform admin."""
    role = _member_row_role(db, project_id, account_id)
    if role is None:
        return None
    project = db.query_one("SELECT * FROM project WHERE id = ?", (project_id,))
    if not workspaces.has_access(db, project, accounts.get(db, account_id)):
        return None
    return role


def effective_role(db, project, account):
    """'admin' for an enabled admin; 'owner' (Project Manager) for an owner or admin of the project's workspace and for a
    Delivery Manager of the project's department who belongs to that workspace; the member role for a member of the
    project who belongs to its workspace; else None."""
    if project is None or not accounts.is_enabled(account):
        return None
    if account["role"] == ADMIN:
        return ADMIN
    standing = workspaces.standing(db, project, account)
    if standing is None:
        return None
    if standing in workspaces.ADMIN_ROLES or org.in_managed_department(db, project, account):
        return "owner"
    return _member_row_role(db, project["id"], account["id"])


def allows(role, min_role):
    """True when `role` (a member role, 'admin' or None) is at least `min_role`."""
    if min_role not in RANK:
        raise ValueError("unknown project role: %r" % (min_role,))
    if role == ADMIN:
        return True
    return role in RANK and RANK[role] >= RANK[min_role]


def members(db, project_id):
    """Members with `pending` = 1 while the account has no password yet (invited, link not used)."""
    return db.query("SELECT m.account_id, m.role, m.created_at, a.email, a.disabled,"
                    " CASE WHEN a.password_hash = '!' THEN 1 ELSE 0 END AS pending FROM member m"
                    " JOIN account a ON a.id = m.account_id WHERE m.project_id = ? ORDER BY a.email", (project_id,))


def _check_role(role):
    if role not in RANK:
        raise ProjectError("role must be one of %s" % ", ".join(MEMBER_ROLES))


AGENT_ROLES = ("viewer", "developer")    # an agent account works on tasks; it never approves, merges or manages


def _check_agent(account, role):
    if accounts.is_agent(account) and role not in AGENT_ROLES:
        raise ProjectError("an agent can be a viewer or a developer, not a %s" % role)


def check_open_to_members(db, project_id, email=None):
    """Raise ProjectError when the project's workspace takes no one else (a personal workspace), before an account is made
    for the email. A person who is already in the workspace passes."""
    project = db.query_one("SELECT * FROM project WHERE id = ?", (project_id,))
    workspace = workspaces.of_project(db, project)
    if workspace is None or workspace["kind"] != "personal":
        return
    who = accounts.find_by_email(db, email) if email else None
    if who is None or workspaces.membership(db, workspace["id"], who["id"]) is None:
        raise ProjectError("this project is in a personal workspace, which belongs to one person and takes no other members")


def add_member(db, project_id, email, role, now, by=None):
    """Add an existing account by email and commit; return the account row (with `workspace_added`: True when the
    account was not in the project's workspace and now is, as a member). A personal workspace takes no one else, and an
    agent or the supervisor account joins a workspace only through the platform admin (`by`; None: not checked)."""
    _check_role(role)
    account = accounts.find_by_email(db, email)
    if account is None:
        raise ProjectError("no account with that email")
    _check_agent(account, role)
    if _member_row_role(db, project_id, account["id"]) is not None:
        raise ProjectError("that account is already a member")
    project = db.query_one("SELECT * FROM project WHERE id = ?", (project_id,))
    check_open_to_members(db, project_id, email)
    if (by is not None and by["role"] != ADMIN and account["role"] in (accounts.AGENT, accounts.SUPERVISOR)
            and workspaces.ready(db) and not workspaces.has_access(db, project, account)):
        raise ProjectError("only the platform admin adds an agent or the supervisor account to a workspace")
    try:
        joined = workspaces.ensure_member(db, workspaces.workspace_id_of(project), account, now)
    except workspaces.WorkspaceError as exc:
        db.rollback()
        raise ProjectError(str(exc)) from None
    db.execute("INSERT INTO member (project_id, account_id, role, created_at) VALUES (?, ?, ?, ?)",
               (project_id, account["id"], role, now))
    db.commit()
    return dict(account, workspace_added=joined)


# Appended to an UPDATE/DELETE's WHERE so that, in the same statement, the row is left alone when it is the
# project's only owner: a project without an owner has nobody but admins to manage it.
_NOT_LAST_OWNER = (" AND NOT (role = 'owner' AND"
                   " (SELECT COUNT(*) FROM member WHERE project_id = ? AND role = 'owner') <= 1)")


def _require_member(db, project_id, account_id):
    role = _member_row_role(db, project_id, account_id)
    if role is None:
        raise ProjectError("not a member")
    return role


def set_member_role(db, project_id, account_id, role):
    """Change a member's role and commit; return the previous role."""
    _check_role(role)
    before = _require_member(db, project_id, account_id)
    _check_agent(accounts.get(db, account_id), role)
    sql = "UPDATE member SET role = ? WHERE project_id = ? AND account_id = ?"
    params = [role, project_id, account_id]
    if role != "owner":
        sql += _NOT_LAST_OWNER
        params.append(project_id)
    if db.execute(sql, params).rowcount == 0:
        raise ProjectError("the last owner cannot be demoted")
    db.commit()
    return before


def remove_member(db, project_id, account_id):
    """Remove a member and commit; return the role it had."""
    before = _require_member(db, project_id, account_id)
    cur = db.execute("DELETE FROM member WHERE project_id = ? AND account_id = ?" + _NOT_LAST_OWNER,
                     (project_id, account_id, project_id))
    if cur.rowcount == 0:
        raise ProjectError("the last owner cannot be removed")
    db.commit()
    return before
