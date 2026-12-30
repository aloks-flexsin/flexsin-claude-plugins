"""OAuth 2.1 for hosted MCP connectors (MCP pivot, phase 4: Reach).

claude.ai, Claude Desktop and other MCP clients connect to `/mcp` without anyone pasting a token. They follow the MCP
authorization spec:

1. `POST /mcp` without a token answers 401 with `WWW-Authenticate: Bearer resource_metadata="..."`, pointing at
   `/.well-known/oauth-protected-resource/mcp` (RFC 9728), which names this service as the authorization server.
2. `/.well-known/oauth-authorization-server` (RFC 8414) lists the endpoints below.
3. `POST /oauth/clients` (RFC 7591): a client registers itself. Public clients only (no secret), so PKCE is the only
   proof; redirect URIs must be https, or http to this computer (localhost, 127.0.0.1, [::1]). Limited per address.
4. `GET /oauth/authorize`: the person signs in (and comes back here), sees which app asks and where it sends them back,
   chooses full or read-only access and allows or denies (`POST`, with the page's CSRF token). PKCE S256 is required.
   A bad client or redirect URI gets an error page, never a redirect.
5. `POST /oauth/token`: the code (10 minutes, once, the same redirect URI and the PKCE verifier) becomes an `arm_` MCP
   token for ACCESS_DAYS and a refresh token for REFRESH_DAYS. A refresh gives a new pair and retires the old one; a
   refresh token used twice revokes every token of its sign-in (it was copied). A refresh stops working when the person
   revokes its MCP token on My tokens or the account is disabled.

The MCP token is an ordinary one: it is listed on My tokens with the app's name, has the person's rights in each
project, and is revoked there. Codes and refresh tokens are kept only as SHA-256. Every step writes an audit row.
"""
import base64
import datetime
import hashlib
import json
import re
import secrets
import urllib.parse

from flask import (Blueprint, abort, current_app, g, jsonify, make_response, redirect, render_template, request,
                   url_for)

from . import accounts, audit, auth, ingest, mcp, ratelimit, sessions
from .db import get_db

bp = Blueprint("oauth", __name__)

CODE_MINUTES = 10
ACCESS_DAYS = 30                       # one of mcp.EXPIRY_DAYS
REFRESH_DAYS = 90
SCOPES = {"mcp:full": "full", "mcp:read": "read"}
MAX_REDIRECTS = 10                     # the Gemini app registers six at once
MAX_URI = 500
REGISTER_LIMIT = 10                    # registrations per address per minute
TOKEN_LIMIT = 60                       # token calls per address per minute
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")


class OAuthError(Exception):
    def __init__(self, error, description, status=400):
        super().__init__(description)
        self.error, self.description, self.status = error, description, status


def _hash(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _iso(moment):
    return sessions.iso(moment)


def base_url():
    base = (current_app.config.get("PUBLIC_URL") or "").strip().rstrip("/")
    return base or request.url_root.rstrip("/")


def resource_url():
    return mcp.endpoint_url()


def resource_metadata_url():
    return base_url() + "/.well-known/oauth-protected-resource/mcp"


def _limiter(name, limit):
    key = "oauth_limiter_" + name
    return current_app.extensions.setdefault(key, ingest.RateLimiter(limit, datetime.timedelta(minutes=1)))


def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, MCP-Protocol-Version"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def _json(payload, status=200):
    response = jsonify(payload)
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    return _cors(response)


def _error(exc):
    return _json({"error": exc.error, "error_description": exc.description}, exc.status)


def _printable(text, limit):
    return "".join(ch for ch in str(text or "") if ch.isprintable()).strip()[:limit]


# ---------- clients ----------

def check_redirect_uri(uri):
    """-> the URI when it is https, or http to this computer, with no fragment or user name; else raise OAuthError."""
    if not isinstance(uri, str) or not uri or len(uri) > MAX_URI:
        raise OAuthError("invalid_redirect_uri", "a redirect URI is missing or too long")
    try:
        parts = urllib.parse.urlsplit(uri)
        host = parts.hostname
    except ValueError:
        raise OAuthError("invalid_redirect_uri", "a redirect URI is not a valid address")
    if parts.fragment or "@" in parts.netloc or not host:
        raise OAuthError("invalid_redirect_uri", "a redirect URI may not have a fragment or a user name")
    if parts.scheme == "https" or (parts.scheme == "http" and host in LOCAL_HOSTS):
        return uri
    raise OAuthError("invalid_redirect_uri", "redirect URIs must be https, or http to localhost")


def register(db, data, moment):
    """Register a public client -> its registration response (RFC 7591)."""
    if not isinstance(data, dict):
        raise OAuthError("invalid_client_metadata", "send the client metadata as a JSON object")
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECTS:
        raise OAuthError("invalid_redirect_uri", "give 1 to %d redirect_uris" % MAX_REDIRECTS)
    uris = [check_redirect_uri(u) for u in uris]
    method = data.get("token_endpoint_auth_method", "none")
    if method != "none":
        raise OAuthError("invalid_client_metadata", "only public clients (token_endpoint_auth_method none) are accepted")
    grants = data.get("grant_types", ["authorization_code", "refresh_token"])
    if not isinstance(grants, list) or not set(grants) <= {"authorization_code", "refresh_token"}:
        raise OAuthError("invalid_client_metadata", "grant_types may be authorization_code and refresh_token")
    if data.get("response_types", ["code"]) != ["code"]:
        raise OAuthError("invalid_client_metadata", "response_types must be [\"code\"]")
    name = _printable(data.get("client_name"), 100) or "An MCP app"
    client_id = "mcc_" + secrets.token_urlsafe(18)
    at = _iso(moment)
    db.execute("INSERT INTO oauth_client (id, name, redirect_uris, created_at) VALUES (?, ?, ?, ?)",
               (client_id, name, json.dumps(uris), at))
    audit.record(db, "oauth.client.register", at, detail={"client_id": client_id, "name": name, "redirect_uris": uris})
    db.commit()
    return {"client_id": client_id, "client_name": name, "redirect_uris": uris, "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "client_id_issued_at": int(moment.timestamp())}


def get_client(db, client_id):
    if not client_id or not isinstance(client_id, str) or len(client_id) > 64:
        return None
    row = db.query_one("SELECT * FROM oauth_client WHERE id = ?", (client_id,))
    return dict(row, redirect_uris=json.loads(row["redirect_uris"])) if row else None


# ---------- authorization ----------

def _same_resource(given):
    if not given:
        return True
    a, b = urllib.parse.urlsplit(given), urllib.parse.urlsplit(resource_url())
    # Host and path only: behind a proxy this service may see http while the client says https.
    return (a.netloc.lower(), a.path.rstrip("/")) == (b.netloc.lower(), b.path.rstrip("/"))


def read_request(db, args):
    """Check an authorization request -> (client, request dict). Raises OAuthError with `redirect` False when the
    client or redirect URI is wrong (show an error page), True when the client should hear about it."""
    client = get_client(db, args.get("client_id"))
    if client is None:
        err = OAuthError("invalid_client", "this app is not registered here; remove the connector and add it again")
        err.redirect = False
        raise err
    uri = args.get("redirect_uri") or (client["redirect_uris"][0] if len(client["redirect_uris"]) == 1 else "")
    if uri not in client["redirect_uris"]:
        err = OAuthError("invalid_request", "the redirect address does not match the app's registration")
        err.redirect = False
        raise err
    req = {"client_id": client["id"], "redirect_uri": uri, "state": args.get("state") or "",
           "code_challenge": args.get("code_challenge") or "", "scope": args.get("scope") or "",
           "resource": args.get("resource") or ""}
    problems = []
    if args.get("response_type") != "code":
        problems.append(("unsupported_response_type", "response_type must be code"))
    elif args.get("code_challenge_method") != "S256" or not CHALLENGE.match(req["code_challenge"]):
        problems.append(("invalid_request", "PKCE with code_challenge_method S256 is required"))
    elif not _same_resource(req["resource"]):
        problems.append(("invalid_target", "the resource is not this service's MCP endpoint"))
    else:
        asked = set(req["scope"].split()) if req["scope"] else {"mcp:full"}
        unknown = asked - set(SCOPES)
        if unknown:
            problems.append(("invalid_scope", "unknown scope: %s" % " ".join(sorted(unknown))))
        req["max_access"] = "full" if "mcp:full" in asked else "read"
    if problems:
        err = OAuthError(*problems[0])
        err.redirect, err.req = True, req
        raise err
    return client, req


def redirect_with(uri, **params):
    params = {k: v for k, v in params.items() if v}
    sep = "&" if urllib.parse.urlsplit(uri).query else "?"
    return redirect(uri + sep + urllib.parse.urlencode(params), code=302)


def issue_code(db, client, req, account, access, moment):
    raw = secrets.token_urlsafe(32)
    at = _iso(moment)
    db.execute("INSERT INTO oauth_code (id, code_hash, client_id, account_id, redirect_uri, code_challenge, access,"
               " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (secrets.token_hex(16), _hash(raw), client["id"], account["id"], req["redirect_uri"],
                req["code_challenge"], access, at, _iso(moment + datetime.timedelta(minutes=CODE_MINUTES))))
    audit.record(db, "oauth.authorize", at, account_id=account["id"],
                 detail={"client_id": client["id"], "client": client["name"], "access": access, "decision": "allow"})
    db.commit()
    return raw


# ---------- tokens ----------

def _pkce_ok(verifier, challenge):
    if not isinstance(verifier, str) or not VERIFIER.match(verifier):
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(digest, challenge)


def _account(db, account_id):
    account = accounts.get(db, account_id)
    if not accounts.is_enabled(account):
        raise OAuthError("invalid_grant", "the account is disabled")
    return account


def _pair(db, client, account, access, moment, family=None):
    """Make an MCP token and a refresh token -> the token response."""
    try:
        raw, row = mcp.create_token(db, account, "%s (connected app)" % client["name"][:80], access, ACCESS_DAYS, moment)
    except mcp.McpError as exc:
        raise OAuthError("access_denied", str(exc))
    refresh = "amr_" + secrets.token_urlsafe(32)
    db.execute("INSERT INTO oauth_refresh (id, family, token_hash, client_id, account_id, mcp_token_id, access,"
               " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (secrets.token_hex(16), family or secrets.token_hex(16), _hash(refresh), client["id"], account["id"],
                row["id"], access, _iso(moment), _iso(moment + datetime.timedelta(days=REFRESH_DAYS))))
    db.commit()
    return {"access_token": raw, "token_type": "Bearer", "expires_in": ACCESS_DAYS * 86400, "refresh_token": refresh,
            "scope": "mcp:" + access}


def exchange_code(db, form, moment):
    client = get_client(db, form.get("client_id"))
    if client is None:
        raise OAuthError("invalid_client", "unknown client", 401)
    code = form.get("code") or ""
    row = db.query_one("SELECT * FROM oauth_code WHERE code_hash = ?", (_hash(code),)) if code else None
    if (row is None or row["client_id"] != client["id"] or row["used_at"]
            or sessions.parse_iso(row["expires_at"]) <= moment):
        raise OAuthError("invalid_grant", "the code is unknown, expired or already used")
    db.execute("UPDATE oauth_code SET used_at = ? WHERE id = ?", (_iso(moment), row["id"]))
    db.commit()                                         # used even when a check below fails: a code works once
    if form.get("redirect_uri") and form.get("redirect_uri") != row["redirect_uri"]:
        raise OAuthError("invalid_grant", "redirect_uri does not match the authorization request")
    if not _pkce_ok(form.get("code_verifier"), row["code_challenge"]):
        raise OAuthError("invalid_grant", "the PKCE code_verifier does not match")
    account = _account(db, row["account_id"])
    out = _pair(db, client, account, row["access"], moment)
    audit.record(db, "oauth.token", _iso(moment), account_id=account["id"],
                 detail={"client_id": client["id"], "grant": "authorization_code", "access": row["access"]})
    db.commit()
    return out


def _revoke_family(db, family, moment):
    at = _iso(moment)
    for r in db.query("SELECT mcp_token_id FROM oauth_refresh WHERE family = ?", (family,)):
        db.execute("UPDATE mcp_token SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (at, r["mcp_token_id"]))
    db.execute("UPDATE oauth_refresh SET used_at = COALESCE(used_at, ?) WHERE family = ?", (at, family))


def refresh(db, form, moment):
    client = get_client(db, form.get("client_id"))
    if client is None:
        raise OAuthError("invalid_client", "unknown client", 401)
    raw = form.get("refresh_token") or ""
    row = db.query_one("SELECT * FROM oauth_refresh WHERE token_hash = ?", (_hash(raw),)) if raw else None
    if row is None or row["client_id"] != client["id"]:
        raise OAuthError("invalid_grant", "unknown refresh token")
    if row["used_at"]:                                  # used twice: someone copied it; end the whole sign-in
        _revoke_family(db, row["family"], moment)
        audit.record(db, "oauth.refresh_reuse", _iso(moment), account_id=row["account_id"],
                     detail={"client_id": client["id"]})
        db.commit()
        raise OAuthError("invalid_grant", "this refresh token was already used; connect again")
    token = db.query_one("SELECT * FROM mcp_token WHERE id = ?", (row["mcp_token_id"],))
    if sessions.parse_iso(row["expires_at"]) <= moment or token is None or token["revoked_at"]:
        raise OAuthError("invalid_grant", "the sign-in expired or was revoked; connect again")
    account = _account(db, row["account_id"])
    access = row["access"]
    scope = form.get("scope")
    if scope:
        if scope not in SCOPES or (SCOPES[scope] == "full" and access == "read"):
            raise OAuthError("invalid_scope", "a refresh cannot widen the access")
        access = SCOPES[scope]
    at = _iso(moment)
    db.execute("UPDATE oauth_refresh SET used_at = ? WHERE id = ?", (at, row["id"]))
    db.execute("UPDATE mcp_token SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (at, row["mcp_token_id"]))
    out = _pair(db, client, account, access, moment, family=row["family"])
    audit.record(db, "oauth.token", at, account_id=account["id"],
                 detail={"client_id": client["id"], "grant": "refresh_token", "access": access})
    db.commit()
    return out


# ---------- routes ----------

def _metadata_server():
    base = base_url()
    return {"issuer": base, "authorization_endpoint": base + "/oauth/authorize", "token_endpoint": base + "/oauth/token",
            "registration_endpoint": base + "/oauth/clients", "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": sorted(SCOPES)}


def _metadata_resource():
    return {"resource": resource_url(), "authorization_servers": [base_url()], "bearer_methods_supported": ["header"],
            "scopes_supported": sorted(SCOPES), "resource_name": "Cairnwright"}


@bp.route("/.well-known/oauth-authorization-server", methods=["GET", "OPTIONS"])
@bp.route("/.well-known/oauth-authorization-server/mcp", methods=["GET", "OPTIONS"])
def server_metadata():
    return _json(_metadata_server())


@bp.route("/.well-known/oauth-protected-resource", methods=["GET", "OPTIONS"])
@bp.route("/.well-known/oauth-protected-resource/mcp", methods=["GET", "OPTIONS"])
def resource_metadata():
    return _json(_metadata_resource())


@bp.route("/oauth/clients", methods=["POST", "OPTIONS"])
def register_post():
    if request.method == "OPTIONS":
        return _json({})
    moment = auth.now()
    allowed, wait = ratelimit.allow(get_db(), "oauth-register", request.remote_addr or "?", REGISTER_LIMIT, moment,
                                    _limiter("register", REGISTER_LIMIT))
    if not allowed:
        response = _json({"error": "slow_down", "error_description": "too many registrations; wait a minute"}, 429)
        response.headers["Retry-After"] = str(wait)
        return response
    try:
        return _json(register(get_db(), request.get_json(silent=True), moment), 201)
    except OAuthError as exc:
        return _error(exc)


@bp.route("/oauth/token", methods=["POST", "OPTIONS"])
def token_post():
    if request.method == "OPTIONS":
        return _json({})
    moment = auth.now()
    allowed, wait = ratelimit.allow(get_db(), "oauth-token", request.remote_addr or "?", TOKEN_LIMIT, moment,
                                    _limiter("token", TOKEN_LIMIT))
    if not allowed:
        response = _json({"error": "slow_down", "error_description": "too many requests; wait a minute"}, 429)
        response.headers["Retry-After"] = str(wait)
        return response
    form = request.form.to_dict()
    if request.authorization and request.authorization.username and not form.get("client_id"):
        form["client_id"] = request.authorization.username
    try:
        grant = form.get("grant_type")
        if grant == "authorization_code":
            return _json(exchange_code(get_db(), form, moment))
        if grant == "refresh_token":
            return _json(refresh(get_db(), form, moment))
        raise OAuthError("unsupported_grant_type", "grant_type is authorization_code or refresh_token")
    except OAuthError as exc:
        return _error(exc)


_ORIGIN_SAFE = re.compile(r"^[A-Za-z0-9.\-:\[\]]+$")


def consent_csp(redirect_uri):
    """The site's CSP with the client's callback origin added to `form-action`. Browsers apply `form-action` to the
    redirect that follows a form POST too, so with `'self'` alone the Allow (and Deny) answer's 302 to the client's
    callback (for example https://claude.ai/api/mcp/auth_callback) is blocked and the button seems to do nothing."""
    from . import CSP
    parts = urllib.parse.urlsplit(redirect_uri)
    if parts.scheme not in ("https", "http") or not _ORIGIN_SAFE.match(parts.netloc or ""):
        return CSP
    return CSP.replace("form-action 'self'", "form-action 'self' %s://%s" % (parts.scheme, parts.netloc))


def _page_error(exc):
    return render_template("oauth_error.html", message=exc.description), 400


@bp.get("/oauth/authorize")
def authorize():
    db = get_db()
    try:
        client, req = read_request(db, request.args)
    except OAuthError as exc:
        if not getattr(exc, "redirect", False):
            return _page_error(exc)
        return redirect_with(exc.req["redirect_uri"], error=exc.error, error_description=exc.description,
                             state=exc.req["state"])
    if g.get("account") is None:
        return redirect(url_for("auth.signin", next=request.full_path))
    response = make_response(render_template(
        "oauth_consent.html", client=client, req=req, back_to=urllib.parse.urlsplit(req["redirect_uri"]).netloc,
        access_words=mcp.ACCESS_WORDS, days=ACCESS_DAYS, refresh_days=REFRESH_DAYS))
    response.headers["Content-Security-Policy"] = consent_csp(req["redirect_uri"])
    return response


@bp.post("/oauth/authorize")
def authorize_post():
    if g.get("account") is None:
        abort(401)
    db, moment = get_db(), auth.now()
    try:
        client, req = read_request(db, request.form)
    except OAuthError as exc:
        return _page_error(exc)
    if request.form.get("decision") != "allow":
        audit.record(db, "oauth.authorize", _iso(moment), account_id=g.account["id"],
                     detail={"client_id": client["id"], "client": client["name"], "decision": "deny"})
        db.commit()
        return redirect_with(req["redirect_uri"], error="access_denied", error_description="the person said no",
                             state=req["state"])
    access = request.form.get("access")
    if access not in mcp.ACCESS or (req["max_access"] == "read" and access == "full"):
        access = "read"
    if g.account["role"] == accounts.SUPERVISOR:
        return _page_error(OAuthError("access_denied", "a supervisor account cannot connect an MCP app"))
    code = issue_code(db, client, req, g.account, access, moment)
    return redirect_with(req["redirect_uri"], code=code, state=req["state"])


def challenge_header():
    """The WWW-Authenticate value for a 401 from /mcp: where to find how to sign in."""
    return 'Bearer realm="central", resource_metadata="%s"' % resource_metadata_url()
