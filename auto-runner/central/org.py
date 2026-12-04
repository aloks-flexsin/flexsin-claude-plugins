"""The organisation: departments, designations and Delivery Managers. Only site admins see roles.

- **Roles stay internal.** Site roles (admin, delivery_manager, user, supervisor, agent) and project roles (owner,
  manager, developer, viewer) decide what a person may do. Only admins see them, plus the people who manage a
  project's members (its Project Managers and Delivery Managers), who must pick a role when they add someone. Everyone
  else sees each person's **designation** (Intern, SDE, ...), a name from a list admins keep.
- **Project Manager** is the project role stored as `owner` (`projects.ROLE_LABELS`): everything inside the project,
  members included.
- **Departments** group projects (`project.department_id`; a project in no department is seen by admins and its members
  only). A **Delivery Manager** (site role `delivery_manager`) manages one or more departments (`department_manager`):
  they see every project of those departments, act in them as their Project Manager, create projects in them and add
  their members. They never see another department's projects (404, as for any outsider).
- **Admins** create departments and designations, make Delivery Managers (the site role on Admin > Accounts, then the
  departments here), give people their designation and move projects between departments.

Tables `department`, `designation`, `department_manager`; columns `project.department_id`, `account.designation_id`
(`python -m central init-db`). Until init-db has run, reads give empty results, so pages keep working.
"""
import secrets

from . import accounts, db as dbmod

MAX_NAME = 80


class OrgError(ValueError):
    """The department or designation cannot be created or changed as asked."""


def _name(value, what):
    name = " ".join((value or "").split())
    if not name or len(name) > MAX_NAME:
        raise OrgError("the %s name must be 1-%d characters" % (what, MAX_NAME))
    return name


def _guarded(db, read, empty):
    """`read()`, or `empty` when the tables are not there yet (deployed before init-db)."""
    db.execute("SAVEPOINT org_read")
    try:
        out = read()
    except Exception as exc:                                 # noqa: BLE001 - only a missing table or column is expected
        db.execute("ROLLBACK TO SAVEPOINT org_read")
        db.execute("RELEASE SAVEPOINT org_read")
        if dbmod.schema_missing(exc):
            return empty
        raise
    db.execute("RELEASE SAVEPOINT org_read")
    return out


# ---------- departments ----------

def departments(db):
    """-> every department, by name, with `managers`: the Delivery Managers' emails and names."""
    def read():
        rows = [dict(r, managers=[]) for r in db.query("SELECT * FROM department ORDER BY name")]
        by_id = {r["id"]: r for r in rows}
        for m in db.query("SELECT dm.department_id, a.id AS account_id, a.email, a.name FROM department_manager dm"
                          " JOIN account a ON a.id = dm.account_id ORDER BY a.email"):
            if m["department_id"] in by_id:
                by_id[m["department_id"]]["managers"].append(dict(m))
        return rows
    return _guarded(db, read, [])


def department(db, department_id):
    if not department_id:
        return None
    return _guarded(db, lambda: db.query_one("SELECT * FROM department WHERE id = ?", (department_id,)), None)


def _unique(db, table, name, keep_id=None):
    row = db.query_one("SELECT id FROM %s WHERE LOWER(name) = ?" % table, (name.lower(),))
    if row is not None and row["id"] != keep_id:
        raise OrgError("there is already a %s called %s" % (table, name))


def save_department(db, name, now, department_id=None):
    """Create a department, or rename the one with `department_id`; commit -> its row."""
    name = _name(name, "department")
    _unique(db, "department", name, department_id)
    if department_id:
        if department(db, department_id) is None:
            raise OrgError("no such department")
        db.execute("UPDATE department SET name = ? WHERE id = ?", (name, department_id))
    else:
        department_id = secrets.token_hex(16)
        db.execute("INSERT INTO department (id, name, created_at) VALUES (?, ?, ?)", (department_id, name, now))
    db.commit()
    return department(db, department_id)


def managed_departments(db, account):
    """-> the ids of the departments an enabled Delivery Manager manages (an empty set for anyone else)."""
    if not accounts.is_enabled(account) or account["role"] != accounts.DELIVERY_MANAGER:
        return set()
    return _guarded(db, lambda: {r["department_id"] for r in db.query(
        "SELECT department_id FROM department_manager WHERE account_id = ?", (account["id"],))}, set())


def set_managers(db, department_id, account_ids, now):
    """Make exactly `account_ids` (Delivery Manager accounts) the department's managers; commit -> (added, removed)."""
    if department(db, department_id) is None:
        raise OrgError("no such department")
    wanted = set(account_ids)
    for account_id in wanted:
        a = accounts.get(db, account_id)
        if a is None or a["role"] != accounts.DELIVERY_MANAGER:
            raise OrgError("only Delivery Manager accounts manage a department (give the role on Admin > Accounts)")
    current = {r["account_id"] for r in db.query("SELECT account_id FROM department_manager WHERE department_id = ?",
                                                 (department_id,))}
    for account_id in wanted - current:
        db.execute("INSERT INTO department_manager (department_id, account_id, created_at) VALUES (?, ?, ?)",
                   (department_id, account_id, now))
    for account_id in current - wanted:
        db.execute("DELETE FROM department_manager WHERE department_id = ? AND account_id = ?", (department_id, account_id))
    db.commit()
    return sorted(wanted - current), sorted(current - wanted)


def set_project_department(db, project_id, department_id):
    """Move a project into a department (None: into none); commit -> the previous department id."""
    if department_id and department(db, department_id) is None:
        raise OrgError("no such department")
    before = db.query_one("SELECT department_id FROM project WHERE id = ?", (project_id,))
    db.execute("UPDATE project SET department_id = ? WHERE id = ?", (department_id or None, project_id))
    db.commit()
    return before["department_id"] if before else None


def in_managed_department(db, project, account):
    """True when `project` belongs to a department the account manages as Delivery Manager."""
    dept = project.get("department_id") if project else None
    return bool(dept) and dept in managed_departments(db, account)


# ---------- designations ----------

def designations(db):
    return _guarded(db, lambda: db.query("SELECT * FROM designation ORDER BY name"), [])


def designation(db, designation_id):
    if not designation_id:
        return None
    return _guarded(db, lambda: db.query_one("SELECT * FROM designation WHERE id = ?", (designation_id,)), None)


def save_designation(db, name, now, designation_id=None):
    """Create a designation, or rename the one with `designation_id`; commit -> its row."""
    name = _name(name, "designation")
    _unique(db, "designation", name, designation_id)
    if designation_id:
        if designation(db, designation_id) is None:
            raise OrgError("no such designation")
        db.execute("UPDATE designation SET name = ? WHERE id = ?", (name, designation_id))
    else:
        designation_id = secrets.token_hex(16)
        db.execute("INSERT INTO designation (id, name, created_at) VALUES (?, ?, ?)", (designation_id, name, now))
    db.commit()
    return designation(db, designation_id)


def set_designation(db, account_id, designation_id):
    """Give a person a designation (None: none); commit -> the previous designation's name or None."""
    if designation_id and designation(db, designation_id) is None:
        raise OrgError("no such designation")
    before = names_by_account(db).get(account_id)
    db.execute("UPDATE account SET designation_id = ? WHERE id = ?", (designation_id or None, account_id))
    db.commit()
    return before


def names_by_account(db):
    """-> {account id: designation name} for everyone who has one."""
    return _guarded(db, lambda: {r["id"]: r["name"] for r in db.query(
        "SELECT a.id, d.name FROM account a JOIN designation d ON d.id = a.designation_id")}, {})


def designation_of(db, account_id):
    """-> the person's designation name, or None."""
    row = _guarded(db, lambda: db.query_one("SELECT d.name FROM account a JOIN designation d ON d.id = a.designation_id"
                                            " WHERE a.id = ?", (account_id,)), None)
    return row["name"] if row else None


def designation_by_name(db, name):
    if not (name or "").strip():
        return None
    return _guarded(db, lambda: db.query_one("SELECT * FROM designation WHERE LOWER(name) = ?",
                                             (" ".join(name.split()).lower(),)), None)


def department_by_name(db, name):
    if not (name or "").strip():
        return None
    return _guarded(db, lambda: db.query_one("SELECT * FROM department WHERE LOWER(name) = ?",
                                             (" ".join(name.split()).lower(),)), None)


# ---------- who sees roles ----------

def sees_roles(account):
    """Site roles are shown to site admins only."""
    return bool(account) and account["role"] == accounts.ADMIN_ROLE
