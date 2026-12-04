"""Rate limits that hold across server instances (production blocker 1 of the MCP report).

On Vercel each request may land on a different instance, and instances restart often, so a counter in one process's
memory (`ingest.RateLimiter`) barely limits anything. `allow` counts each call in the database instead: one row per key
and minute in `rate_hit` (`INSERT ... ON CONFLICT DO UPDATE ... RETURNING`, the same on Postgres and SQLite), committed
at once so a call that later fails still counts. The window is a fixed calendar minute, so a burst across a minute's
edge can reach twice the limit; that is the price of one row per minute.

The process's own memory limiter still runs first, as a cheap filter that never touches the database. Until `python -m
central init-db` has made `rate_hit`, the memory limiter is the only one (as before). Rows older than an hour are
deleted now and then (about one call in PRUNE_ONE_IN).
"""
import datetime
import math
import secrets

from . import db as dbmod

WINDOW = datetime.timedelta(minutes=1)
KEEP = datetime.timedelta(hours=1)
PRUNE_ONE_IN = 50
MAX_KEY = 200


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def window_start(moment):
    return moment.replace(second=0, microsecond=0)


def allow(db, scope, key, limit, moment, memory=None):
    """Count one call of `key` (a token id, a client address) under `scope` (mcp, oauth-token, ...) at `moment`
    -> (allowed, seconds until the next call is allowed). Commits the count."""
    if memory is not None:
        allowed, wait = memory.allow("%s:%s" % (scope, key), moment)
        if not allowed:
            return allowed, wait
    start = window_start(moment)
    db.execute("SAVEPOINT rate_hit")
    try:
        row = db.query_one("INSERT INTO rate_hit (scope_key, window_start, hits) VALUES (?, ?, 1)"
                           " ON CONFLICT (scope_key, window_start) DO UPDATE SET hits = rate_hit.hits + 1"
                           " RETURNING hits", (("%s:%s" % (scope, key))[:MAX_KEY], _iso(start)))
        if secrets.randbelow(PRUNE_ONE_IN) == 0:
            db.execute("DELETE FROM rate_hit WHERE window_start < ?", (_iso(start - KEEP),))
    except Exception as exc:                                # noqa: BLE001 - only a missing table is forgiven
        db.execute("ROLLBACK TO SAVEPOINT rate_hit")
        db.execute("RELEASE SAVEPOINT rate_hit")
        if dbmod.schema_missing(exc):
            return True, 0                                  # before init-db: the memory limiter alone, as before
        raise
    db.execute("RELEASE SAVEPOINT rate_hit")
    db.commit()
    if row["hits"] > limit:
        wait = (start + WINDOW - moment).total_seconds()
        return False, max(1, math.ceil(wait))
    return True, 0
