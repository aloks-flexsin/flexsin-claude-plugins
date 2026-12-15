"""The public website (decision record 0016, section 5): `/` shows the Cairnwright page to someone who is not signed in.

- `auth.home` (endpoint unchanged) renders `landing.html` for an anonymous visitor and redirects a signed-in person to
  Now. The page reads no database: it is plain templates, one stylesheet and one script from `static/site/`.
- `site_asset(name)` (a Jinja global) is the URL of a file in `static/site/` with `?v=<hash of its bytes>`, computed once
  per process. Every reference to that folder goes through it, so the one-year cache below can never serve a stale
  file after a deploy.
- `after_request`: a response from `/static/site/` that was asked for with a `v` gets `Cache-Control: public,
  max-age=31536000, immutable`; without `v` it stays revalidated (a short cache), so a bare link never goes stale.
- `/robots.txt`: the page is open to search engines; the sign-in, admin, API, OAuth and MCP paths are asked to be left.
- The Content-Security-Policy is the service's strict global one (script-src 'self', img-src 'self', style-src 'self');
  nothing here relaxes it.
"""
import hashlib
import os

from flask import Blueprint, Response, current_app, request

SITE_FOLDER = "site"
LONG_CACHE = "public, max-age=31536000, immutable"
SHORT_CACHE = "public, max-age=300, must-revalidate"
ROBOTS = ("User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /admin/\nDisallow: /oauth/\nDisallow: /mcp\n"
          "Disallow: /signin\n")

bp = Blueprint("site", __name__)
_versions = {}


def asset_version(name):
    """First 12 hex digits of the sha256 of `static/site/<name>`; '' when the file does not exist."""
    path = os.path.join(current_app.static_folder, SITE_FOLDER, name)
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return ""
    cached = _versions.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    with open(path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()[:12]
    _versions[path] = (stamp, digest)
    return digest


def site_asset(name):
    """The URL of `static/site/<name>` with its content hash as `?v=`."""
    from flask import url_for
    version = asset_version(name)
    args = {"v": version} if version else {}
    return url_for("static", filename="%s/%s" % (SITE_FOLDER, name), **args)


def canonical_url():
    """`PUBLIC_URL` plus '/' when the service knows its public address, else None (no canonical link is written)."""
    base = (current_app.config.get("PUBLIC_URL") or "").strip().rstrip("/")
    return base + "/" if base else None


def public_url(path):
    """An absolute address for a file of this site (Open Graph needs one), or None without PUBLIC_URL."""
    base = (current_app.config.get("PUBLIC_URL") or "").strip().rstrip("/")
    return base + path if base else None


def _cache_site_assets(response):
    if request.path.startswith("/static/%s/" % SITE_FOLDER) and response.status_code in (200, 304):
        versioned = bool(request.args.get("v"))
        response.headers["Cache-Control"] = LONG_CACHE if versioned else SHORT_CACHE      # plain assignment: Flask's own wins otherwise
    return response


@bp.get("/robots.txt")
def robots():
    return Response(ROBOTS, mimetype="text/plain")


def init_app(app):
    app.jinja_env.globals.update(site_asset=site_asset, canonical_url=canonical_url, public_url=public_url)
    app.after_request(_cache_site_assets)
    app.register_blueprint(bp)
