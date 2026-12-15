"""SQLite accepts SQL that Postgres rejects, so tests on SQLite alone let it through to production (the workspace counts
broke `whoami` for site admins: a placeholder inside GROUP BY). Guard the known traps statically, and check the counts."""
import glob
import os
import re

from central import db as dbmod, projects, workspaces

CENTRAL = os.path.join(os.path.dirname(__file__), '..', '..', 'auto-runner', 'central')


def test_no_sql_has_a_placeholder_after_group_by():
    """Postgres sends each `?` as its own parameter, so `SELECT COALESCE(x, ?) ... GROUP BY COALESCE(x, ?)` is two
    different expressions and fails. Group by the column and map NULL in Python."""
    found = []
    for path in glob.glob(os.path.join(CENTRAL, '*.py')):
        for number, line in enumerate(open(path, encoding='utf-8'), 1):
            if re.search(r'GROUP BY[^"\']*\?', line):
                found.append('%s:%d' % (os.path.basename(path), number))
    assert not found, 'a ? placeholder after GROUP BY (breaks on Postgres): ' + ', '.join(found)


def test_workspace_counts_put_a_null_workspace_id_in_the_default_workspace(app, db_url):
    conn = dbmod.connect(db_url)
    projects.create(conn, 'alpha', 'Alpha', '2026-11-02T09:00:00Z', 'https://github.com/example/alpha.git')
    projects.create(conn, 'beta', 'Beta', '2026-11-02T09:00:00Z', 'https://github.com/example/beta.git')
    conn.execute('UPDATE project SET workspace_id = NULL')                 # rows from before the column existed
    conn.commit()
    row = [w for w in workspaces.list_all(conn) if w['id'] == workspaces.DEFAULT_ID][0]
    assert row['projects'] == 2
