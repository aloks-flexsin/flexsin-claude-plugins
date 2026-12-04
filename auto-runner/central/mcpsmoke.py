"""A smoke check of the live MCP endpoint, the way a real client sees it (production blocker 4 of the MCP report).

`python -m central mcp-smoke --url https://<central>` with the token in `CENTRAL_MCP_TOKEN` (never on the command line).
Read-only unless `--write`. It checks, in order:

1. `GET /healthz` answers 200.
2. The OAuth discovery documents (RFC 8414 and RFC 9728) answer with the endpoints a hosted client needs.
3. `POST /mcp` without a token answers 401 with `WWW-Authenticate` naming the resource metadata.
4. With the token: `initialize` agrees a protocol version, `tools/list` lists tools, `whoami` and `list_projects` work.
5. With `--write`: `add_todo` makes a to-do titled "MCP smoke check <time>" and `set_todo_status` marks it done, so a
   write and its audit row are proven too.

Each step prints PASS or FAIL with a short reason; the exit code is 0 only when all pass. Run it after every deploy
(the Supervisor's smoke check can call it) and once from each client (claude.ai, Claude Desktop, Claude Code) when
proving OAuth by hand: connecting the hosted clients needs a person and a browser, which no script can do.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

TIMEOUT = 20
TOKEN_ENV = "CENTRAL_MCP_TOKEN"


def http(method, url, body=None, headers=None):
    """-> (status, headers dict with lower-case names, text). The real transport; tests pass their own."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=dict(headers or {}))
    if data is not None:
        request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json, text/event-stream")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:      # noqa: S310 - an https URL a person gives
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read().decode("utf-8", "replace")


class Smoke:
    def __init__(self, url, token, transport=http):
        self.url, self.token, self.transport = url.rstrip("/"), token, transport
        self.results, self._id = [], 0

    def step(self, name, ok, detail=""):
        self.results.append((name, bool(ok), detail))
        return ok

    def rpc(self, method, params=None):
        self._id += 1
        status, _, text = self.transport("POST", self.url + "/mcp",
                                         {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}},
                                         {"Authorization": "Bearer " + self.token})
        try:
            return status, json.loads(text)
        except ValueError:
            return status, {"error": {"message": text[:200]}}

    def call(self, name, arguments=None):
        status, out = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        result = out.get("result") or {}
        if status != 200 or "error" in out or result.get("isError"):
            reason = (out.get("error") or {}).get("message") or _text(result) or "HTTP %d" % status
            return None, reason
        text = _text(result)
        try:
            return json.loads(text), ""
        except ValueError:
            return text, ""

    def run(self, write=False):
        status, _, _ = self.transport("GET", self.url + "/healthz")
        self.step("healthz", status == 200, "HTTP %d" % status)
        status, _, text = self.transport("GET", self.url + "/.well-known/oauth-authorization-server")
        meta = _json(text)
        self.step("oauth metadata", status == 200 and meta.get("token_endpoint") and meta.get("authorization_endpoint"),
                  "HTTP %d" % status)
        status, _, text = self.transport("GET", self.url + "/.well-known/oauth-protected-resource/mcp")
        self.step("resource metadata", status == 200 and _json(text).get("authorization_servers"), "HTTP %d" % status)
        status, headers, _ = self.transport("POST", self.url + "/mcp", {"jsonrpc": "2.0", "id": 0, "method": "ping"})
        challenge = headers.get("www-authenticate", "")
        self.step("401 without a token", status == 401 and "resource_metadata" in challenge,
                  "HTTP %d, WWW-Authenticate %r" % (status, challenge[:80]))
        if not self.token:
            return self.step("token", False, "set %s to run the signed-in steps" % TOKEN_ENV)
        status, out = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "central-mcp-smoke", "version": "1"}})
        version = (out.get("result") or {}).get("protocolVersion")
        if not self.step("initialize", status == 200 and version, "HTTP %d, protocol %s" % (status, version)):
            return False
        status, out = self.rpc("tools/list")
        tools = [t.get("name") for t in (out.get("result") or {}).get("tools", [])]
        self.step("tools/list", status == 200 and "whoami" in tools, "%d tools" % len(tools))
        who, reason = self.call("whoami")
        self.step("whoami", isinstance(who, dict) and who.get("email"),
                  reason or "as %s, %s access" % (who.get("email"), who.get("access")))
        listed, reason = self.call("list_projects")
        self.step("list_projects", listed is not None, reason or "%d projects" % len((listed or {}).get("projects", [])))
        if write:
            made, reason = self.call("add_todo", {"title": "MCP smoke check %s" % time.strftime("%Y-%m-%d %H:%M")})
            number = (made or {}).get("number") if isinstance(made, dict) else None
            if self.step("add_todo", number, reason or "to-do %s" % number):
                done, reason = self.call("set_todo_status", {"number": number, "status": "done"})
                self.step("set_todo_status", done is not None, reason or "to-do %s done" % number)
        return all(ok for _, ok, _ in self.results)


def _text(result):
    return "".join(c.get("text", "") for c in (result or {}).get("content", []) if c.get("type") == "text")


def _json(text):
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def main(url, write=False, environ=None, out=sys.stdout, transport=http):
    environ = os.environ if environ is None else environ
    smoke = Smoke(url, environ.get(TOKEN_ENV, ""), transport)
    passed = smoke.run(write=write)
    for name, ok, detail in smoke.results:
        print("%s  %s%s" % ("PASS" if ok else "FAIL", name, (": " + detail) if detail else ""), file=out)
    print("all passed" if passed else "FAILED", file=out)
    return 0 if passed else 1
