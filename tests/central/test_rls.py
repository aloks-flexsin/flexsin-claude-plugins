"""Central's tables are locked against the database's REST Data API (Supabase's `rls_disabled_in_public` warning):
init-db turns on row-level security, with no policies, on every table on Postgres. Postgres is faked here (tests never
reach a live database); SQLite has no RLS."""
import io
import re

from central import cli, db

with open(db.SCHEMA_PATH, encoding="utf-8") as _f:
    SCHEMA_TABLES = set(re.findall(r"^CREATE TABLE IF NOT EXISTS (\w+)", _f.read(), re.M))


class FakePostgres:
    kind = "postgres"

    def __init__(self, tables, me="postgres", bypass=False):
        self.tables = tables            # name -> {"rls": bool, "owner": str}
        self.me, self.bypass, self.sql = me, bypass, []

    def query_one(self, sql, params=()):
        assert "pg_roles" in sql
        return {"name": self.me, "bypass": self.bypass}

    def query(self, sql, params=()):
        assert "relrowsecurity" in sql
        return [dict(name=n, **t) for n, t in self.tables.items()]

    def execute(self, sql, params=()):
        self.sql.append(sql)
        m = re.match(r'ALTER TABLE "(\w+)" ENABLE ROW LEVEL SECURITY$', sql)
        assert m, sql
        self.tables[m.group(1)]["rls"] = True


def test_every_table_in_the_schema_is_one_lock_tables_covers():
    assert SCHEMA_TABLES == set(db.TABLES)


def test_every_unlocked_central_table_is_locked_once():
    fake = FakePostgres({t: {"rls": t == "account", "owner": "postgres"} for t in db.TABLES} |
                        {"not_central": {"rls": False, "owner": "postgres"}})
    locked, skipped = db.lock_tables(fake)
    assert set(locked) == set(db.TABLES) - {"account"} and skipped == []
    assert all(fake.tables[t]["rls"] for t in db.TABLES) and fake.tables["not_central"]["rls"] is False
    assert db.lock_tables(fake) == ([], [])                     # idempotent: nothing left to do


def test_a_table_owned_by_another_role_is_not_locked_unless_central_bypasses_rls():
    tables = {"account": {"rls": False, "owner": "someone_else"}, "session": {"rls": False, "owner": "postgres"}}
    fake = FakePostgres({k: dict(v) for k, v in tables.items()})
    assert db.lock_tables(fake) == (["session"], ["account"])
    fake = FakePostgres({k: dict(v) for k, v in tables.items()}, bypass=True)
    assert db.lock_tables(fake) == (["account", "session"], [])


def test_sqlite_has_nothing_to_lock(db_url):
    conn = db.connect(db_url)
    try:
        assert db.lock_tables(conn) == ([], [])
    finally:
        conn.close()
    report = {}
    db.init_db(db_url, lock_report=report)
    assert report == {"locked": [], "skipped": []}


def test_init_db_says_what_it_locked_and_fails_on_what_it_could_not(monkeypatch):
    def fake_init(url, lock_report=None):
        lock_report.update(locked=["account", "session"], skipped=[])
        return []
    monkeypatch.setattr(db, "init_db", fake_init)
    out, err = io.StringIO(), io.StringIO()
    assert cli.init_db("postgres://x", out=out, err=err) == 0
    assert "row-level security turned on" in out.getvalue() and "account, session" in out.getvalue()

    def fake_skip(url, lock_report=None):
        lock_report.update(locked=[], skipped=["account"])
        return []
    monkeypatch.setattr(db, "init_db", fake_skip)
    out, err = io.StringIO(), io.StringIO()
    assert cli.init_db("postgres://x", out=out, err=err) == 4
    assert "NOT locked" in err.getvalue() and "account" in err.getvalue()
