"""Watcher retirement readiness (MCP pivot, phase 3).

The watcher, the service installers, computer sign-in (device codes and `arp_` personal tokens) and runner tokens are
removed once every active developer has worked through MCP for two weeks. This module measures that gate from rows
central already keeps; nothing new is stored.

- An **active developer** is an enabled account that is a developer, manager or owner in at least one project and was
  active in the last 30 days (a site session, a personal token, or any audit row of theirs).
- A developer is **ready** when their first MCP work (`mcp.claim_next`, `mcp.post_plan`, `mcp.finish_task`, ... in the
  audit) is at least 14 days old, they did MCP work in the last 7 days, and no watcher of theirs (a runner row whose
  label does not start with "claude: ") beat in the last 14 days.
- The gate is met when there is at least one active developer and every one of them is ready.
"""
import datetime

from . import accounts, projects, sessions

ACTIVE_DAYS = 30
MCP_DAYS = 14
RECENT_DAYS = 7
QUIET_DAYS = 14
MCP_WORK = ("claim_next", "renew_claim", "release_claim", "post_plan", "raise_blocker", "finish_task", "pending_merges",
            "record_merge")
MCP_RUNNER_PREFIX = "claude: "          # the runner label claim_next gives an MCP session (mcp_runner.py)
LOOP_LINE = "/loop /mcp__flexsin-central__work"


def _ago(moment, days):
    return sessions.iso(moment - datetime.timedelta(days=days))


def _work_times(db):
    """-> {account_id: (first, last)} ISO times of MCP work."""
    marks = ",".join("?" for _ in MCP_WORK)
    rows = db.query("SELECT account_id, MIN(at) AS first, MAX(at) AS last FROM audit WHERE account_id IS NOT NULL"
                    " AND action IN (%s) GROUP BY account_id" % marks, tuple("mcp." + n for n in MCP_WORK))
    return {r["account_id"]: (r["first"], r["last"]) for r in rows}


def _watcher_beats(db):
    """-> {account_id: newest beat of a watcher (not an MCP session)}."""
    rows = db.query("SELECT account_id, MAX(beat_at) AS at FROM runner WHERE label NOT LIKE ? GROUP BY account_id",
                    (MCP_RUNNER_PREFIX + "%",))
    return {r["account_id"]: r["at"] for r in rows if r["at"]}


def _last_audit(db):
    rows = db.query("SELECT account_id, MAX(at) AS at FROM audit WHERE account_id IS NOT NULL GROUP BY account_id")
    return {r["account_id"]: r["at"] for r in rows}


def _developers(db):
    """-> set of account ids that are developer or above in at least one project."""
    rows = db.query("SELECT DISTINCT account_id, role FROM member")
    return {r["account_id"] for r in rows if projects.allows(r["role"], "developer")}


def readiness(db, moment):
    """-> {"ready": bool, "people": [...], "counts": {...}, "rule": {...}} for the admin page and the MCP tool."""
    seen = accounts.last_active(db)
    for account_id, at in _last_audit(db).items():
        if at and at > seen.get(account_id, ""):
            seen[account_id] = at
    work, beats, devs = _work_times(db), _watcher_beats(db), _developers(db)
    active_since, mcp_since = _ago(moment, ACTIVE_DAYS), _ago(moment, MCP_DAYS)
    recent_since, quiet_since = _ago(moment, RECENT_DAYS), _ago(moment, QUIET_DAYS)
    people = []
    for a in accounts.list_all(db):
        last = seen.get(a["id"])
        if a["id"] not in devs or not accounts.is_enabled(a) or not last or last < active_since:
            continue
        first_mcp, last_mcp = work.get(a["id"], (None, None))
        beat = beats.get(a["id"])
        missing = []
        if not first_mcp:
            missing.append("has not worked through MCP yet")
        elif first_mcp > mcp_since:
            missing.append("first MCP work is under %d days old" % MCP_DAYS)
        if first_mcp and last_mcp < recent_since:
            missing.append("no MCP work in the last %d days" % RECENT_DAYS)
        if beat and beat >= quiet_since:
            missing.append("a watcher beat in the last %d days" % QUIET_DAYS)
        people.append({"email": a["email"], "name": a["name"], "last_active": last, "first_mcp": first_mcp,
                       "last_mcp": last_mcp, "last_watcher_beat": beat, "ready": not missing, "missing": missing})
    people.sort(key=lambda p: (p["ready"], p["email"]))
    ready = sum(1 for p in people if p["ready"])
    return {"ready": bool(people) and ready == len(people), "people": people,
            "counts": {"active_developers": len(people), "ready": ready, "not_ready": len(people) - ready},
            "rule": {"active_days": ACTIVE_DAYS, "mcp_days": MCP_DAYS, "recent_days": RECENT_DAYS,
                     "quiet_days": QUIET_DAYS},
            "loop": LOOP_LINE}
