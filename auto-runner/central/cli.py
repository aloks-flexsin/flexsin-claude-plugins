"""Command line for the central service: `python -m central init-db` and `python -m central create-admin --email X`.

The password is read twice with getpass; there is deliberately no option that takes it on the command line,
where it would land in shell history and process listings.
"""
import argparse
import getpass
import os
import sys

from . import accounts, db, passwords


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m central", description="Central: Auto-Runner (the central service)")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="create an admin account (asks for the password twice)")
    admin.add_argument("--email", required=True)
    supervisor = sub.add_parser("supervisor-create", help="create a supervisor account (asks for the password twice)")
    supervisor.add_argument("email")
    sub.add_parser("init-db", help="apply schema.sql to DATABASE_URL, add columns an older database lacks and, on Postgres, turn on row-level security on every table (safe to run again)")
    logo = sub.add_parser("brand", help="make the site and connector icons from a square PNG logo (needs Pillow)")
    logo.add_argument("--logo", required=True, help="a square PNG, 512 px or larger")
    backfill = sub.add_parser("knowledge-backfill", help="turn past plan decisions, blocker answers, failed deploys and "
                              "stopped runs into project memory entries (safe to run again)")
    backfill.add_argument("--project", help="only this project's slug")
    sub.add_parser("autofill-report", help="how the Now page's guessers did: per source, how often the project, "
                   "priority and labels were right, how often people corrected them, fallbacks and speed")
    replay = sub.add_parser("autofill-eval", help="score the rules (and Groq, when GROQ_API_KEY is set here) on one "
                            "person's past to-dos that have a project")
    replay.add_argument("--email", required=True)
    replay.add_argument("--limit", type=int, default=100, help="the newest this many to-dos (default 100)")
    replay.add_argument("--pause", type=float, default=2.1, help="seconds between Groq calls (default 2.1)")
    smoke = sub.add_parser("mcp-smoke", help="check a live MCP endpoint as a client sees it (token in CENTRAL_MCP_TOKEN)")
    smoke.add_argument("--url", required=True, help="the central service's https address")
    smoke.add_argument("--write", action="store_true", help="also add a to-do and mark it done")
    return parser


def init_db(url, out=sys.stdout, err=sys.stderr):
    report = {}
    try:
        added = db.init_db(url, lock_report=report)
    except db.DuplicateRepositories as exc:
        print("stopped, nothing changed: one project per repository, but these projects share one:", file=err)
        for key, slugs in sorted(exc.args[0].items()):
            print("  %s: %s" % (key, ", ".join(slugs)), file=err)
        print("Keep one project per repository (move its members and tokens, delete the others), then run init-db again.",
              file=err)
        return 3
    except ValueError as exc:
        print(str(exc), file=err)
        return 2
    print("schema applied (%d tables)" % len(db.TABLES), file=out)
    for column in added:
        print("added column %s" % column, file=out)
    filled = getattr(db, "last_workspace_backfill", None) or {}
    if any(filled.values()):
        print("default workspace: %(projects)d projects, %(accounts)d accounts and %(agents)d agents joined it, "
              "%(repaired)d project members given their workspace membership" % filled, file=out)
    if report.get("locked"):
        print("row-level security turned on (no access through the REST Data API): %s" % ", ".join(report["locked"]),
              file=out)
    if report.get("skipped"):
        print("NOT locked, owned by another role (turning RLS on would lock central out too): %s. Run init-db as the "
              "tables' owner, or give the role BYPASSRLS." % ", ".join(report["skipped"]), file=err)
        return 4
    return 0


def create_admin(email, url, out=sys.stdout, err=sys.stderr, role="admin"):
    first = getpass.getpass("Password: ")
    if getpass.getpass("Password again: ") != first:
        print("the two passwords differ; nothing was created", file=err)
        return 1
    try:
        passwords.check_policy(first)
    except passwords.PasswordError as exc:
        print(str(exc), file=err)
        return 1
    conn = db.connect(url)
    try:
        account = accounts.create(conn, email, first, role=role)
    except accounts.AccountError as exc:
        print(str(exc), file=err)
        return 1
    finally:
        conn.close()
    print("created %s %s" % (role, account["email"]), file=out)
    return 0


def main(argv=None, environ=None, out=sys.stdout, err=sys.stderr):
    args = build_parser().parse_args(argv)
    environ = os.environ if environ is None else environ
    if args.command == "brand":                        # needs no database either: it writes static/brand/
        from . import brand
        here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "brand")
        for name in brand.make_icons(args.logo, here):
            print("wrote static/brand/%s" % name, file=out)
        print("commit them; replace static/brand/icon.svg by hand with your vector logo, or delete it", file=out)
        return 0
    if args.command == "mcp-smoke":                   # needs no database: it talks to the service over HTTPS
        from . import mcpsmoke
        return mcpsmoke.main(args.url, write=args.write, environ=environ, out=out)
    url = environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=err)
        return 2
    if args.command == "create-admin":
        return create_admin(args.email, url, out=out, err=err)
    if args.command == "supervisor-create":
        return create_admin(args.email, url, out=out, err=err, role=accounts.SUPERVISOR)
    if args.command == "init-db":
        return init_db(url, out=out, err=err)
    if args.command == "knowledge-backfill":
        return knowledge_backfill(url, args.project, out=out, err=err)
    if args.command == "autofill-report":
        return autofill_report(url, out=out)
    if args.command == "autofill-eval":
        return autofill_eval(url, args.email, args.limit, args.pause, environ, out=out, err=err)
    return 2


def autofill_report(url, out=sys.stdout):
    """The guessers side by side, from what people kept or changed (decision record 0014)."""
    import datetime
    from . import autofill
    conn = db.connect(url)
    try:
        stats = autofill.report(conn, datetime.datetime.now(datetime.timezone.utc))
    finally:
        conn.close()
    for line in autofill.report_lines(stats):
        print(line, file=out)
    return 0


def autofill_eval(url, email, limit, pause, environ, out=sys.stdout, err=sys.stderr, send=None, sleep=None):
    """Replay one person's past to-dos through the guessers. Groq runs only with GROQ_API_KEY in this environment."""
    from . import autofill, config
    settings = config.autofill({name: environ.get(name) for name in config.AUTOFILL_VARS})
    conn = db.connect(url)
    try:
        account = accounts.find_by_email(conn, email)
        if account is None:
            print("no account %s" % email, file=err)
            return 1
        stats = autofill.replay(conn, account, settings, send=send, limit=max(1, limit), pause=max(0.0, pause),
                                sleep=sleep)
    finally:
        conn.close()
    if not settings["key"]:
        print("GROQ_API_KEY is not set here: the rules only", file=out)
    for line in autofill.report_lines(stats):
        print(line, file=out)
    return 0


def knowledge_backfill(url, slug=None, out=sys.stdout, err=sys.stderr):
    """Replay the past through the project memory's derivation (decision record 0013, phase 2)."""
    import datetime
    from . import knowledge_derive, projects
    conn = db.connect(url)
    try:
        project = None
        if slug:
            project = projects.get_by_slug(conn, slug)
            if project is None:
                print("no project %s" % slug, file=err)
                return 1
        counts = knowledge_derive.backfill(conn, datetime.datetime.now(datetime.timezone.utc), project)
    finally:
        conn.close()
    print("entries added: %d plan decisions, %d blocker answers, %d failed deploys, %d stopped runs"
          % (counts["plans"], counts["blockers"], counts["deploys"], counts["runs"]), file=out)
    return 0
