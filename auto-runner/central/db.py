"""Thin DB-API layer: sqlite3 for `sqlite:` URLs, psycopg (imported only when needed) for `postgres:` URLs.

SQL is written with `?` placeholders; for Postgres they become `%s`.
"""
import os
import re
import sqlite3

SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")

TABLES = (
    "account", "session", "project", "member", "token", "event", "task",
    "plan", "blocker", "decision", "delivery", "issue", "audit", "invite", "device_login", "personal_token",
    "project_task", "claude_identity", "runner", "notification", "push_subscription",
    "task_attachment", "friction_count", "friction_day", "friction_signature", "task_share", "todo", "todo_check",
    "todo_file", "todo_link", "todo_guess", "mcp_token", "mcp_confirm", "mcp_session", "oauth_client", "oauth_code",
    "oauth_refresh",
    "person_time", "department", "designation", "department_manager", "rate_hit", "time_entry",
    "knowledge_node", "knowledge_edge", "knowledge_revision", "knowledge_handover",
    "workspace", "workspace_member", "invite_request",
)

# Columns added to a table after it first shipped: (table, column, type). init_db adds each one that is missing
# (nullable, or NOT NULL with a DEFAULT, so existing rows stay valid). Keep schema.sql's CREATE TABLE in step.
COLUMNS_ADDED = (
    ("project", "repo_url", "VARCHAR(500)"),
    ("project", "repo_key", "VARCHAR(500)"),
    ("event", "account_id", "VARCHAR(64)"),
    ("account", "name", "VARCHAR(100)"),
    ("account", "owner_id", "VARCHAR(64)"),
    ("device_login", "runner_user", "VARCHAR(64)"),
    ("device_login", "claude_account", "VARCHAR(64)"),
    ("personal_token", "runner_user", "VARCHAR(64)"),
    ("personal_token", "claude_account", "VARCHAR(64)"),
    ("project_task", "merged_at", "VARCHAR(32)"),
    ("project_task", "priority", "INTEGER"),
    ("project_task", "depends_on", "TEXT"),
    ("project_task", "rank", "INTEGER"),
    ("project", "share_frictions", "INTEGER NOT NULL DEFAULT 1"),
    ("project", "autonomy", "VARCHAR(8) NOT NULL DEFAULT 'auto'"),
    ("project_task", "manual", "INTEGER NOT NULL DEFAULT 0"),
    ("runner", "control_source", "VARCHAR(16)"),
    ("project_task", "follow_up_of", "INTEGER"),
    ("project_task", "duplicate_of", "INTEGER"),
    ("project_task", "progress", "TEXT"),
    ("project_task", "progress_at", "VARCHAR(32)"),
    ("runner", "usage", "TEXT"),
    ("runner", "usage_at", "VARCHAR(32)"),
    ("runner", "limited_until", "INTEGER"),
    ("runner", "stop_at_percent", "INTEGER"),
    ("project_task", "facts", "TEXT"),
    ("project", "client_shows_cost", "INTEGER NOT NULL DEFAULT 0"),
    ("project", "client_links", "INTEGER NOT NULL DEFAULT 0"),
    ("project", "client_shows_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ("todo", "repeat_days", "VARCHAR(7)"),
    ("todo", "est_minutes", "INTEGER"),
    ("todo", "part", "INTEGER"),
    ("todo", "parts", "INTEGER"),
    ("todo", "split_of", "INTEGER"),
    ("project", "department_id", "VARCHAR(64)"),
    ("account", "designation_id", "VARCHAR(64)"),
    ("project_task", "due_on", "VARCHAR(10)"),
    ("project_task", "labels", "TEXT"),
    ("project_task", "est_minutes", "INTEGER"),
    ("todo_guess", "error", "VARCHAR(200)"),
    ("project", "workspace_id", "VARCHAR(64)"),
)
REPO_KEY_INDEX = "CREATE UNIQUE INDEX IF NOT EXISTS project_repo_key ON project (repo_key)"
last_workspace_backfill = {}                         # what the latest init_db gave the default workspace (the CLI prints it)
INVITE_REQUEST_INDEXES = (                           # not unique: one pending row per email is kept by code (not portable)
    "CREATE INDEX IF NOT EXISTS invite_request_email ON invite_request (email, status)",
    "CREATE INDEX IF NOT EXISTS invite_request_status ON invite_request (status, created_at)",
)
WORKSPACE_MEMBER_INDEX = "CREATE INDEX IF NOT EXISTS workspace_member_account ON workspace_member (account_id)"


class DuplicateRepositories(RuntimeError):
    """Two or more projects name the same repository: a person decides which one stays (init_db changes nothing then)."""


def parse_url(url):
    """Return ('sqlite', path) or ('postgres', url). Raise ValueError for anything else."""
    if not url:
        raise ValueError("DATABASE_URL is not set")
    if url.startswith("sqlite:"):
        rest = url[len("sqlite:"):]
        if rest.startswith("///"):
            rest = rest[3:]
        elif rest.startswith("//"):
            rest = rest[2:]
        if not rest:
            raise ValueError("sqlite URL has no path: %r" % url)
        return "sqlite", rest
    if url.startswith(("postgres://", "postgresql://")):
        return "postgres", url
    raise ValueError("unsupported DATABASE_URL scheme (use sqlite: or postgres:)")


def convert_placeholders(sql):
    """`?` → `%s` outside quoted literals, and `%` → `%%` so psycopg reads it literally."""
    out = []
    quote = None
    for ch in sql:
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "?":
            out.append("%s")
            continue
        out.append("%%" if ch == "%" else ch)
    return "".join(out)


def split_script(script):
    """Split an SQL script into statements, dropping `--` comments and blank statements."""
    lines = []
    for line in script.splitlines():
        cut = line.find("--")
        lines.append(line if cut < 0 else line[:cut])
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


class Database:
    """One connection. Rows come back as dicts."""

    def __init__(self, conn, kind):
        self.conn = conn
        self.kind = kind

    def _sql(self, sql):
        return convert_placeholders(sql) if self.kind == "postgres" else sql

    def execute(self, sql, params=()):
        cur = self.conn.cursor()
        cur.execute(self._sql(sql), tuple(params))
        return cur

    def query(self, sql, params=()):
        return [dict(row) for row in self.execute(sql, params).fetchall()]

    def query_one(self, sql, params=()):
        row = self.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def columns(self, table):
        """The column names of `table` (lower case), read from an empty result so it works on SQLite and Postgres."""
        cur = self.execute("SELECT * FROM %s WHERE 1 = 0" % table)
        return {col[0].lower() for col in cur.description}

    def executescript(self, script):
        for statement in split_script(script):
            self.execute(statement)

    def savepoint(self, name):
        """Open savepoint `name` inside the current transaction. SQLite opens no transaction for a SAVEPOINT by itself
        and then commits on its RELEASE, so a transaction is begun first: releasing the savepoint keeps the work for
        the caller's commit or rollback."""
        if self.kind == "sqlite" and not self.conn.in_transaction:
            self.conn.execute("BEGIN")
        self.execute("SAVEPOINT %s" % name)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


MISSING_SQLSTATES = ("42P01", "42703")       # Postgres: undefined table, undefined column


def schema_missing(exc):
    """True when `exc` says a table or column the code uses is not in the database, which means the code was deployed
    before `python -m central init-db` brought the database up to date."""
    if getattr(exc, "sqlstate", None) in MISSING_SQLSTATES:
        return True
    if isinstance(exc, sqlite3.OperationalError):
        text = str(exc).lower()
        return text.startswith(("no such table", "no such column")) or "has no column named" in text
    return False


def connect(url):
    kind, target = parse_url(url)
    if kind == "sqlite":
        conn = sqlite3.connect(target)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return Database(conn, kind)
    import psycopg  # only needed for Postgres deployments
    from psycopg.rows import dict_row
    # prepare_threshold=None: no server-side prepared statements, which Supabase's transaction pooler (port 6543)
    # cannot keep between transactions; with the pooler each request borrows a connection instead of opening one.
    return Database(psycopg.connect(target, row_factory=dict_row, prepare_threshold=None), kind)


def add_missing_columns(db):
    """ALTER TABLE ... ADD COLUMN for each COLUMNS_ADDED entry the database lacks; return what was added."""
    added = []
    for table, column, kind in COLUMNS_ADDED:
        if column not in db.columns(table):
            db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, kind))
            added.append("%s.%s" % (table, column))
    return added


IDENTITY_DDL = """CREATE TABLE %s (
    id VARCHAR(64) PRIMARY KEY,
    account_id VARCHAR(64) NOT NULL REFERENCES account (id) ON DELETE CASCADE,
    username VARCHAR(64) NOT NULL,
    claude_account VARCHAR(64) NOT NULL,
    surface VARCHAR(32) NOT NULL,
    first_seen VARCHAR(32) NOT NULL,
    last_seen VARCHAR(32) NOT NULL,
    UNIQUE (account_id, username, claude_account, surface)
)"""


def add_identity_surface(db):
    """Rebuild a `claude_identity` table made before it had `surface` (its unique key changes, so ALTER cannot do it):
    create the new table under a temporary name, copy every row with surface `auto-runner`, drop the old table and rename
    the new one. Return True when it rebuilt, False when the table already has `surface`. The caller commits."""
    if "surface" in db.columns("claude_identity"):
        return False
    if db.kind == "sqlite" and not db.conn.in_transaction:
        db.execute("BEGIN")                          # sqlite3 does not open a transaction for DDL by itself
    db.execute("DROP TABLE IF EXISTS claude_identity_new")
    db.execute(IDENTITY_DDL % "claude_identity_new")
    db.execute("INSERT INTO claude_identity_new (id, account_id, username, claude_account, surface, first_seen, last_seen)"
               " SELECT id, account_id, username, claude_account, 'auto-runner', first_seen, last_seen"
               " FROM claude_identity")
    db.execute("DROP TABLE claude_identity")
    db.execute("ALTER TABLE claude_identity_new RENAME TO claude_identity")
    return True


def task_assignee_optional(db):
    """Let `project_task.assignee_id` be NULL (a task in the project's pool) in a database made when it was NOT NULL.
    Postgres: ALTER COLUMN ... DROP NOT NULL. SQLite cannot drop a constraint, so the table is rebuilt from its own
    CREATE statement with the NOT NULL removed and every row copied. Return True when it changed something. The caller
    commits."""
    if db.kind == "postgres":
        row = db.query_one("SELECT is_nullable FROM information_schema.columns WHERE table_name = 'project_task'"
                           " AND column_name = 'assignee_id'")
        if row is None or row["is_nullable"] == "YES":
            return False
        db.execute("ALTER TABLE project_task ALTER COLUMN assignee_id DROP NOT NULL")
        return True
    info = {r["name"]: r for r in db.query("PRAGMA table_info(project_task)")}
    if "assignee_id" not in info or not info["assignee_id"]["notnull"]:
        return False
    create = db.query_one("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'project_task'")["sql"]
    rebuilt = re.sub(r"(assignee_id\s+VARCHAR\(64\))\s+NOT\s+NULL", r"\1", create, count=1, flags=re.I)
    rebuilt = re.sub(r"^\s*CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?\"?project_task\"?", "CREATE TABLE project_task_new",
                     rebuilt, count=1, flags=re.I)
    if rebuilt == create or "project_task_new" not in rebuilt:
        raise RuntimeError("could not rebuild project_task to make assignee_id optional")
    columns = ", ".join(info)
    if not db.conn.in_transaction:
        db.execute("BEGIN")                          # sqlite3 does not open a transaction for DDL by itself
    db.execute("DROP TABLE IF EXISTS project_task_new")
    db.execute(rebuilt)
    db.execute("INSERT INTO project_task_new (%s) SELECT %s FROM project_task" % (columns, columns))
    db.execute("DROP TABLE project_task")
    db.execute("ALTER TABLE project_task_new RENAME TO project_task")
    return True


def _repo_keys(db):
    """-> [(project id, slug, stored repo_key or None, key computed from repo_url or None)]."""
    from . import projects as _projects                          # the one place that turns a URL into a key
    cols = db.columns("project")
    extra = [c for c in ("repo_url", "repo_key") if c in cols]
    rows = db.query("SELECT %s FROM project" % ", ".join(["id", "slug"] + extra))
    return [(r["id"], r["slug"], r["repo_key"] if "repo_key" in cols else None,
             _projects.repo_key(r["repo_url"]) if "repo_url" in cols else None) for r in rows]


def duplicate_repositories(db):
    """-> {repo_key: [slugs]} for repositories that more than one project names (empty when there are none)."""
    owners = {}
    for _, slug, stored, computed in _repo_keys(db):
        if stored or computed:
            owners.setdefault(stored or computed, []).append(slug)
    return {k: sorted(v) for k, v in owners.items() if len(v) > 1}


def fill_repo_keys(db):
    """Set `project.repo_key` from `repo_url` where it is missing."""
    for project_id, _, stored, computed in _repo_keys(db):
        if computed and not stored:
            db.execute("UPDATE project SET repo_key = ? WHERE id = ?", (computed, project_id))


def init_db(url, lock_report=None):
    """Apply schema.sql (idempotent: every table is CREATE TABLE IF NOT EXISTS), add each COLUMNS_ADDED column an older
    database lacks, fill `project.repo_key` and make it unique (one project per repository), and bring the workspaces up
    to date (`workspaces.backfill`: the default workspace, every project and every account in it; its counts are left in
    `last_workspace_backfill`). Return the columns added ("table.column"). On Postgres, turn on row-level
    security on every table (`lock_tables`; a dict given as `lock_report` gets its `locked` and `skipped` lists). Raise
    DuplicateRepositories, before adding any column, key or index, when two projects name the same repository."""
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        script = f.read()
    db = connect(url)
    try:
        db.executescript(script)                    # only creates what is missing; existing rows are untouched
        add_identity_surface(db)                     # not in COLUMNS_ADDED: the unique key changes too
        duplicates = duplicate_repositories(db)      # checked before any column, key or index is added
        if duplicates:
            raise DuplicateRepositories(duplicates)
        added = add_missing_columns(db)
        task_assignee_optional(db)                   # not a column add: a NOT NULL is dropped (the task pool)
        fill_repo_keys(db)
        db.execute(REPO_KEY_INDEX)
        db.execute(WORKSPACE_MEMBER_INDEX)           # a person's workspaces are read on every request
        for statement in INVITE_REQUEST_INDEXES:     # the pending count and the email lookup of the invite requests
            db.execute(statement)
        from . import accounts, workspaces
        backfilled = workspaces.backfill(db, accounts.now_iso())   # the default workspace, its projects and members
        locked, skipped = lock_tables(db)            # Postgres: no access through the REST Data API
        if lock_report is not None:
            lock_report.update(locked=locked, skipped=skipped)
        last_workspace_backfill.clear()
        last_workspace_backfill.update(backfilled)
        db.commit()
    finally:
        db.close()
    return added


def lock_tables(db):
    """Postgres only: turn on row-level security, with no policies, on every central table that lacks it, so the
    database's REST Data API (Supabase's `anon` and `authenticated` roles) can read and write nothing. Central itself
    is unaffected: it connects as the tables' owner, and Postgres does not apply RLS to a table's owner (no FORCE).
    A table owned by another role is skipped unless the connecting role has BYPASSRLS, because RLS would then lock
    central out too. -> (locked, skipped): table names. Idempotent; the caller commits. SQLite has no RLS: ([], [])."""
    if db.kind != "postgres":
        return [], []
    me = db.query_one("SELECT current_user AS name, rolbypassrls AS bypass FROM pg_roles WHERE rolname = current_user")
    rows = db.query("SELECT c.relname AS name, c.relrowsecurity AS rls, pg_get_userbyid(c.relowner) AS owner"
                    " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = current_schema() AND c.relkind = 'r'")
    found = {r["name"]: r for r in rows}
    locked, skipped = [], []
    for table in TABLES:
        r = found.get(table)
        if r is None or r["rls"]:
            continue
        if r["owner"] != me["name"] and not me["bypass"]:
            skipped.append(table)
            continue
        db.execute('ALTER TABLE "%s" ENABLE ROW LEVEL SECURITY' % table)
        locked.append(table)
    return locked, skipped


def get_db():
    """The request's connection, opened on first use and closed at teardown."""
    from flask import current_app, g
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE_URL"])
    return g.db


def close_db(_exc=None):
    from flask import g
    db = g.pop("db", None)
    if db is not None:
        db.close()
