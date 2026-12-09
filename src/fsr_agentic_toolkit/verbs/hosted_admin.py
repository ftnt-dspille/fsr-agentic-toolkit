"""The hosted server's admin page (``/admin``): setup checks, who holds a FortiSOAR key, and which tools
each person's agent ran.

Sign-in is the same company sign-in the agents use (authorization code + PKCE against the configured
identity provider); only members of ``[admin] groups`` get in. The session is a signed, HttpOnly,
SameSite=Strict cookie that lasts 8 hours; the one write (revoking a key) also needs a per-session token.
The page shows no secrets: no key values, no arguments' values (the audit log never records them).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
import urllib.parse
import urllib.request
from typing import Any

SESSION_SECONDS = 8 * 3600
_COOKIE = "fsr_mcp_admin"
_FLOW = "fsr_mcp_admin_flow"
_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
}


class _Signer:
    def __init__(self, secret: bytes) -> None:
        self.secret = secret

    def dump(self, data: dict[str, Any]) -> str:
        body = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()
        return body + "." + hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()

    def load(self, value: str | None) -> dict[str, Any] | None:
        if not value or "." not in value:
            return None
        body, sig = value.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()):
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(body))
        except ValueError:
            return None
        return data if data.get("exp", 0) > time.time() else None


def _when(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ts)))
    except (TypeError, ValueError):
        return ""


def admin_routes(cfg: Any, *, verifier: Any, audit: Any, broker: Any, own_issuer: str) -> list[Any]:
    from starlette.responses import HTMLResponse, RedirectResponse, Response
    from starlette.routing import Route

    from .hosted import authorization_server_metadata, caller_from_token, discover, ssl_context

    secret = os.environ.get("FSR_MCP_ADMIN_SECRET", "").encode() or secrets.token_bytes(32)
    signer = _Signer(secret)
    public = urllib.parse.urlparse(cfg.resource_url)
    base = f"{public.scheme}://{public.netloc}"
    redirect_uri = f"{base}/admin/callback"
    secure = public.scheme == "https"
    ctx = ssl_context(cfg)
    meta: dict[str, Any] = {}

    async def endpoints() -> dict[str, Any]:
        if not meta:
            found = await asyncio.to_thread(discover, cfg)
            meta.update(authorization_server_metadata(cfg, found, own_issuer) if cfg.metadata_proxy else found)
        return meta

    def page(body: str, status: int = 200) -> Any:
        doc = ("<!doctype html><html><head><meta charset=utf-8><title>FortiSOAR MCP server: admin</title><style>"
               "body{font:14px system-ui,sans-serif;margin:24px;color:#222}h1{font-size:20px}h2{font-size:16px;"
               "margin-top:28px}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ddd;"
               "padding:5px 8px;text-align:left;vertical-align:top}th{background:#f4f4f4}.ok{color:#176b2c}"
               ".bad{color:#a11}.muted{color:#777}form{display:inline}button{cursor:pointer}</style></head><body>"
               + body + "</body></html>")
        return HTMLResponse(doc, status_code=status, headers=_HEADERS)

    def session(request: Any) -> dict[str, Any] | None:
        return signer.load(request.cookies.get(_COOKIE))

    async def login(request: Any) -> Any:
        m = await endpoints()
        verifier_s = secrets.token_urlsafe(48)
        state = secrets.token_urlsafe(24)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier_s.encode()).digest()).rstrip(b"=").decode()
        q = {"response_type": "code", "client_id": cfg.client_id, "redirect_uri": redirect_uri, "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", "scope": "openid profile email"}
        resp = RedirectResponse(m["authorization_endpoint"] + "?" + urllib.parse.urlencode(q), status_code=302)
        resp.set_cookie(_FLOW, signer.dump({"s": state, "v": verifier_s, "exp": time.time() + 600}),
                        httponly=True, secure=secure, samesite="lax", path="/admin")
        return resp

    async def callback(request: Any) -> Any:
        flow = signer.load(request.cookies.get(_FLOW))
        code, state = request.query_params.get("code"), request.query_params.get("state")
        if not flow or not code or not hmac.compare_digest(str(state), flow["s"]):
            return page("<h1>Sign-in failed</h1><p>The sign-in expired or did not start here. "
                        "<a href='/admin/login'>Try again</a>.</p>", 400)
        m = await endpoints()
        data = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                                       "client_id": cfg.client_id, "code_verifier": flow["v"]}).encode()

        def exchange() -> dict[str, Any]:
            req = urllib.request.Request(m["token_endpoint"], data=data,
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
                return json.loads(r.read())

        try:
            tok = await asyncio.to_thread(exchange)
            checked = await verifier.verify_token(tok["access_token"])
        except Exception as exc:  # noqa: BLE001 - shown to the person signing in
            return page(f"<h1>Sign-in failed</h1><p>{html.escape(type(exc).__name__)}</p>", 400)
        caller = caller_from_token(cfg, checked) if checked else None
        if caller is None or not set(caller.groups) & set(cfg.admin_groups):
            who = html.escape(caller.user) if caller and caller.user else "This sign-in"
            return page(f"<h1>Not an administrator</h1><p>{who} is not in an admin group for this server.</p>", 403)
        # A SameSite=Strict cookie is not sent on a redirect chain that started at the identity provider, so
        # finish on a page of our own and go on to /admin from there (a same-site navigation).
        resp = page("<meta http-equiv=refresh content='0;url=/admin'><p>Signed in. <a href='/admin'>Continue</a>.</p>")
        resp.set_cookie(_COOKIE, signer.dump({"u": caller.user, "x": secrets.token_urlsafe(16),
                                              "exp": time.time() + SESSION_SECONDS}),
                        httponly=True, secure=secure, samesite="strict", path="/admin")
        resp.delete_cookie(_FLOW, path="/admin")
        return resp

    async def logout(request: Any) -> Any:
        resp = RedirectResponse("/admin/login", status_code=302)
        resp.delete_cookie(_COOKIE, path="/admin")
        return resp

    async def checks() -> list[tuple[str, bool, str]]:
        out: list[tuple[str, bool, str]] = []
        try:
            m = await endpoints()
            out.append(("Identity provider reachable", True, m.get("issuer", "")))
        except Exception as exc:  # noqa: BLE001
            out.append(("Identity provider reachable", False, f"{type(exc).__name__}: {str(exc)[:120]}"))
        if cfg.token_check == "userinfo":
            out.append(("Tokens must be issued to this server's client", bool(cfg.client_check_url),
                        f"client {cfg.client_id}"))
        out.append(("TLS checks to the identity provider", cfg.tls_verify,
                    "on" if cfg.tls_verify else "OFF (lab only; trust the certificate instead)"))
        if broker is not None:
            svc = await asyncio.to_thread(broker.check_service)
            for k in ("read users", "read API keys"):
                out.append((f"Service login can {k}", svc[k] == "ok", svc[k]))
            out.append(("Permissions", True, f"each person's own FortiSOAR roles (matched on {cfg.broker.match_claim})"))
        else:
            out.append(("Permissions", True, f"{len(cfg.users)} stored logins"))
        out.append(("Extra limit by group", True, ", ".join(f"{g} = {p}" for g, p in cfg.groups) or "none"))
        return out

    async def index(request: Any) -> Any:
        s = session(request)
        if not s:
            return RedirectResponse("/admin/login", status_code=302)
        e = html.escape
        who = request.query_params.get("user") or None
        rows = await asyncio.to_thread(audit.tail, 300, who)
        grants = await asyncio.to_thread(broker.grants) if broker is not None else []
        parts = [(f"<h1>FortiSOAR MCP server</h1><p class=muted>{e(cfg.resource_url)} &middot; signed in as "
                  f"{e(str(s['u']))} &middot; <a href='/admin/logout'>sign out</a></p>"), "<h2>Setup checks</h2><table>"]
        for name, good, detail in await checks():
            parts.append(f"<tr><td>{e(name)}</td><td class={'ok' if good else 'bad'}>{'ok' if good else 'problem'}"
                         f"</td><td>{e(detail)}</td></tr>")
        parts.append("</table>")
        if broker is not None:
            parts.append("<h2>People with a FortiSOAR key now</h2><p class=muted>Each key carries the person's own "
                         "FortiSOAR roles and teams. FortiSOAR's audit log shows changes under the key name.</p>"
                         "<table><tr><th>Person</th><th>FortiSOAR key</th><th>Roles</th><th>Teams</th>"
                         "<th>Issued</th><th></th></tr>")
            for g in grants:
                parts.append(
                    f"<tr><td><a href='/admin?user={e(urllib.parse.quote(g['user']))}'>{e(g['user'])}</a></td>"
                    f"<td>{e(g['key_name'])}</td><td>{e(', '.join(g['roles']))}</td><td>{e(', '.join(g['teams']))}"
                    f"</td><td>{_when(g['issued'])}</td><td><form method=post action='/admin/revoke'>"
                    f"<input type=hidden name=user value='{e(g['user'])}'><input type=hidden name=x "
                    f"value='{e(s['x'])}'><button>Revoke</button></form></td></tr>")
            if not grants:
                parts.append("<tr><td colspan=6 class=muted>Nobody yet.</td></tr>")
            parts.append("</table>")
        title = f"Tool calls by {e(who)}" if who else "Recent tool calls"
        parts.append(f"<h2>{title}</h2>" + ("<p><a href='/admin'>everyone</a></p>" if who else "")
                     + "<table><tr><th>Time</th><th>Person</th><th>Tool</th><th>Outcome</th><th>Ran as</th>"
                     "<th>Argument names</th></tr>")
        for r in rows:
            bad = str(r.get("outcome", "")).startswith(("refused", "error"))
            parts.append(f"<tr><td>{_when(r.get('ts'))}</td><td>{e(str(r.get('user') or ''))}</td>"
                         f"<td>{e(str(r.get('tool') or ''))}</td><td class={'bad' if bad else 'ok'}>"
                         f"{e(str(r.get('outcome') or ''))}</td><td>{e(str(r.get('fsr_login') or ''))}</td>"
                         f"<td class=muted>{e(', '.join(r.get('args') or []))}</td></tr>")
        if not rows:
            parts.append("<tr><td colspan=6 class=muted>No calls recorded"
                         + ("" if audit.path else " (start the server with --audit-log to keep them)") + ".</td></tr>")
        parts.append("</table>")
        return page("".join(parts))

    async def revoke(request: Any) -> Any:
        s = session(request)
        form = await request.form()
        if not s or not hmac.compare_digest(str(form.get("x", "")), s["x"]):
            return Response("forbidden", status_code=403, headers=_HEADERS)
        if broker is not None and form.get("user"):
            await asyncio.to_thread(broker.revoke, str(form["user"]))
        return RedirectResponse("/admin", status_code=303)

    return [Route("/admin", index, methods=["GET"]), Route("/admin/login", login, methods=["GET"]),
            Route("/admin/callback", callback, methods=["GET"]), Route("/admin/logout", logout, methods=["GET"]),
            Route("/admin/revoke", revoke, methods=["POST"])]
