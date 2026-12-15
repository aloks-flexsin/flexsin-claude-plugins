"""Account store: create, look up, disable, change role and password. Emails are unique regardless of case
(stored lower-cased).

There is no self sign-up: accounts come from `python -m central create-admin` or an admin (see admin.py).
"""
import datetime
import re
import secrets

from . import passwords

ROLES = ("admin", "delivery_manager", "user", "supervisor")
INVITE_ROLES = ("admin", "delivery_manager", "user")   # what an invite or the add-account form may give; a supervisor
                                                       # is made by the CLI only
ADMIN_ROLE = "admin"
DELIVERY_MANAGER = "delivery_manager"   # manages the projects of their departments (org.py)
SUPERVISOR = "supervisor"
AGENT = "agent"                       # an agent account (MCP pivot, phase 4): no sign-in, works through its MCP token
ROLE_LABELS = {"admin": "Admin", "delivery_manager": "Delivery Manager", "user": "Member", "supervisor": "Supervisor",
               "agent": "Agent"}
AGENT_DOMAIN = "agents.invalid"       # agent emails are `<handle>@agents.invalid` (a reserved name: no mail goes there)
AGENT_HANDLE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
NO_PASSWORD = "!"                     # never verifies (the same marker as invites.NO_PASSWORD)
MAX_EMAIL = 320


class AccountError(ValueError):
    """The account cannot be created or changed as asked."""


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_email(email):
    """Trim and lower-case; raise AccountError for something that is not an email address."""
    email = (email or "").strip().lower()
    local, at, domain = email.partition("@")
    if (not at or not local or "@" in domain or "." not in domain.strip(".") or domain.startswith(".")
            or domain.endswith(".") or len(email) > MAX_EMAIL or any(ch.isspace() for ch in email)):
        raise AccountError("not a valid email address")
    return email


def find_by_email(db, email):
    try:
        email = normalize_email(email)
    except AccountError:
        return None
    return db.query_one("SELECT * FROM account WHERE email = ?", (email,))


def get(db, account_id):
    return db.query_one("SELECT * FROM account WHERE id = ?", (account_id,))


def create(db, email, password, role="user", now=None, join_default=True):
    """Create and commit an account; return its row. The password is checked against the policy and hashed. The account
    joins the default workspace (an admin as its owner) unless `join_default` is False (workspaces.py)."""
    if role not in ROLES:
        raise AccountError("role must be one of %s" % ", ".join(ROLES))
    email = normalize_email(email)
    password_hash = passwords.hash_password(password)
    if find_by_email(db, email) is not None:
        raise AccountError("an account with that email already exists")
    account_id = secrets.token_hex(16)
    at = now or now_iso()
    db.execute("INSERT INTO account (id, email, password_hash, role, disabled, created_at) VALUES (?, ?, ?, ?, ?, ?)",
               (account_id, email, password_hash, role, 0, at))
    if join_default:
        from . import workspaces                       # it imports this module
        workspaces.join_default(db, account_id, role, at)
    db.commit()
    return get(db, account_id)


MAX_NAME = 100


def clean_name(name):
    """A person's display name: trimmed, inner spaces collapsed, None when empty. AccountError when too long or when it
    holds control characters."""
    text = " ".join((name or "").split()) if isinstance(name, str) else ""
    if len(text) > MAX_NAME:
        raise AccountError("the name is longer than %d characters" % MAX_NAME)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise AccountError("the name holds characters that cannot be shown")
    return text or None


def set_name(db, account_id, name):
    """Set (or clear, with an empty name) the account's display name and commit -> the cleaned name."""
    value = clean_name(name)
    db.execute("UPDATE account SET name = ? WHERE id = ?", (value, account_id))
    db.commit()
    return value


def list_all(db):
    return db.query("SELECT * FROM account ORDER BY email")


def last_active(db):
    """-> {account_id: newest ISO time the account used the site (a session) or a personal token}. Nothing is stored for
    it: an account whose sessions ended and whose tokens were never used has no entry."""
    seen = {}
    for sql in ("SELECT account_id, MAX(last_seen_at) AS at FROM session GROUP BY account_id",
                "SELECT account_id, MAX(last_used_at) AS at FROM personal_token WHERE last_used_at IS NOT NULL"
                " GROUP BY account_id"):
        for r in db.query(sql):
            if r["at"] and r["at"] > seen.get(r["account_id"], ""):
                seen[r["account_id"]] = r["at"]
    return seen


def project_counts(db):
    """-> {account_id: number of projects it is a member of}."""
    return {r["account_id"]: r["n"] for r in db.query("SELECT account_id, COUNT(*) AS n FROM member GROUP BY account_id")}


# Appended to an UPDATE's WHERE so that, in the same statement, the row is left alone when it is the only
# enabled admin. Disabling or demoting it would leave nobody able to administer the service.
_NOT_LAST_ADMIN = (" AND NOT (role = 'admin' AND disabled = 0 AND"
                   " (SELECT COUNT(*) FROM account WHERE role = 'admin' AND disabled = 0) <= 1)")


def _require(db, account_id):
    account = get(db, account_id)
    if account is None:
        raise AccountError("no such account")
    return account


def set_disabled(db, account_id, disabled):
    """Disable or enable and commit; disabling ends every session of the account. The last enabled admin
    cannot be disabled."""
    _require(db, account_id)
    if disabled:
        cur = db.execute("UPDATE account SET disabled = 1 WHERE id = ?" + _NOT_LAST_ADMIN, (account_id,))
        if cur.rowcount == 0:
            raise AccountError("the last enabled admin cannot be disabled")
        db.execute("DELETE FROM session WHERE account_id = ?", (account_id,))
    else:
        db.execute("UPDATE account SET disabled = 0 WHERE id = ?", (account_id,))
    db.commit()
    return get(db, account_id)


def is_agent(account):
    return bool(account) and account["role"] == AGENT


def create_agent(db, handle, name, owner, now=None):
    """Create and commit an agent account -> its row. `owner` is the enabled person (not an agent or supervisor) who
    answers for it. An agent has no password and never signs in; it works only through MCP tokens an admin makes."""
    handle = (handle or "").strip().lower()
    if not AGENT_HANDLE.match(handle):
        raise AccountError("the handle is 1 to 32 lower-case letters, digits and dashes, for example builder-1")
    if owner is None or not is_enabled(owner) or owner["role"] in (AGENT, SUPERVISOR):
        raise AccountError("the owner must be an enabled person's account")
    name = clean_name(name) or handle
    email = "%s@%s" % (handle, AGENT_DOMAIN)
    if find_by_email(db, email) is not None:
        raise AccountError("an agent with that handle already exists")
    account_id = secrets.token_hex(16)
    at = now or now_iso()
    db.execute("INSERT INTO account (id, email, password_hash, role, disabled, created_at, name, owner_id)"
               " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
               (account_id, email, NO_PASSWORD, AGENT, 0, at, name, owner["id"]))
    from . import workspaces                           # it imports this module
    workspaces.join_owner_workspaces(db, account_id, owner["id"], at)     # its owner's workspaces, else the default one
    db.commit()
    return get(db, account_id)


def agents(db):
    """-> every agent account with its owner's email (`owner_email`), by handle."""
    return db.query("SELECT a.*, o.email AS owner_email FROM account a LEFT JOIN account o ON o.id = a.owner_id"
                    " WHERE a.role = ? ORDER BY a.email", (AGENT,))


def set_role(db, account_id, role):
    """Change the role and commit. The last enabled admin cannot be demoted."""
    if role not in ROLES:
        raise AccountError("role must be one of %s" % ", ".join(ROLES))
    current = _require(db, account_id)
    if current["role"] == AGENT:
        raise AccountError("an agent account keeps its role; disable it and make a person's account instead")
    if SUPERVISOR in (role, current["role"]) and role != current["role"]:
        raise AccountError("the supervisor role cannot be given or taken away here; use the command line")
    sql = "UPDATE account SET role = ? WHERE id = ?"
    if role != "admin":
        sql += _NOT_LAST_ADMIN
    cur = db.execute(sql, (role, account_id))
    if cur.rowcount == 0:
        raise AccountError("the last enabled admin cannot be demoted")
    db.commit()
    return get(db, account_id)


def set_password(db, account_id, password):
    """Check the policy, store the new hash, clear any lockout and end every session of the account; commit."""
    if is_agent(_require(db, account_id)):
        raise AccountError("an agent account has no password")
    password_hash = passwords.hash_password(password)
    db.execute("UPDATE account SET password_hash = ?, failed_count = 0, locked_until = NULL WHERE id = ?",
               (password_hash, account_id))
    db.execute("DELETE FROM session WHERE account_id = ?", (account_id,))
    db.commit()
    return get(db, account_id)


def is_enabled(account):
    return bool(account) and not account["disabled"]
