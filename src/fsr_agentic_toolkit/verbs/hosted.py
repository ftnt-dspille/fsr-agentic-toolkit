"""Hosted mode: one MCP server for many people, each signed in with the company identity provider.

    fsr-agentic-toolkit mcp --http --hosted-config hosted.toml [--host 0.0.0.0] [--certfile ... --keyfile ...]

How a person connects: they add the server URL to their agent (Copilot, Claude Code, Codex, ...). The
server answers the first call with 401 and a pointer to its OAuth protected-resource metadata
(RFC 9728); the agent reads the identity provider from it, opens the person's browser once to sign
in (OAuth 2.1 + PKCE), and sends the access token on every call. The server never sees a password.

What the server does with the token:

1. Checks it (signature against the issuer's JWKS, issuer, audience = this server, expiry).
2. Maps the person to THEIR OWN FortiSOAR credential: a pyfsr instance alias per user, so every call
   runs with that person's FortiSOAR roles and FortiSOAR's audit log names them. FortiSOAR has no
   OAuth, so the token itself never goes to FortiSOAR (no token passthrough).
3. Maps the person's identity-provider groups to a tool profile (read-only, deny lists, ...), which
   narrows what their agent even sees. A person with no mapping sees no tools and every call is refused.

The appliance (SSH) tools are never offered in hosted mode.

Config (TOML)::

    [oidc]
    issuer = "https://idp.example.com/realms/soc"        # discovery: <issuer>/.well-known/openid-configuration
    resource_url = "https://mcp.example.com/mcp"          # this server's public URL; tokens must name it
    audience = ["https://mcp.example.com/mcp"]           # accepted aud values (default: resource_url)
    user_claim = "preferred_username"                    # which claim names the person (sub, email, upn ...)
    groups_claim = "groups"
    required_scopes = []                                 # scopes every token must carry
    ca_file = ""                                         # CA bundle for a lab IdP with a private CA

    [users]                                              # person -> pyfsr instance alias with their FortiSOAR login
    "jdoe" = "fsr-jdoe"
    # user_alias_pattern = "fsr-{user}"                  # or one rule for everyone (in [oidc])

    [groups]                                             # IdP group -> profile; the first listed match wins
    "soc-l2" = "l2"
    "soc-l1" = "l1"

    [profiles.l1]                                        # the same switches as the stdio server's env policy
    FSR_MCP_READONLY = "1"
    [profiles.l2]
    FSR_MCP_DENY_TOOLS = "delete_*,provision_module"
"""
from __future__ import annotations

import json
import re
import ssl
import sys
import time
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

NEVER_HOSTED_GROUPS = frozenset({"appliance"})
POLICY_KEYS = ("FSR_MCP_READONLY", "FSR_MCP_ALLOW_TOOLS", "FSR_MCP_DENY_TOOLS", "FSR_MCP_TOOL_GROUPS")
_ALIAS_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass
class HostedConfig:
    issuer: str
    resource_url: str
    audience: list[str]
    user_claim: str = "preferred_username"
    groups_claim: str = "groups"
    required_scopes: list[str] = field(default_factory=list)
    ca_file: str = ""
    users: dict[str, str] = field(default_factory=dict)
    user_alias_pattern: str = ""
    groups: list[tuple[str, str]] = field(default_factory=list)
    profiles: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> HostedConfig:
        data = tomllib.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HostedConfig:
        o = data.get("oidc") or {}
        for k in ("issuer", "resource_url"):
            if not o.get(k):
                raise ValueError(f"hosted config: [oidc] {k} is required")
        aud = o.get("audience") or [o["resource_url"]]
        profiles = {}
        for name, p in (data.get("profiles") or {}).items():
            bad = set(p) - set(POLICY_KEYS)
            if bad:
                raise ValueError(f"hosted config: profile {name!r} has unknown keys {sorted(bad)}; use {', '.join(POLICY_KEYS)}")
            profiles[name] = {k: str(v) for k, v in p.items()}
        groups = list((data.get("groups") or {}).items())
        for g, prof in groups:
            if prof not in profiles:
                raise ValueError(f"hosted config: group {g!r} names profile {prof!r}, which is not defined")
        return cls(
            issuer=o["issuer"].rstrip("/"), resource_url=o["resource_url"], audience=[aud] if isinstance(aud, str) else list(aud),
            user_claim=o.get("user_claim", "preferred_username"), groups_claim=o.get("groups_claim", "groups"),
            required_scopes=list(o.get("required_scopes") or []), ca_file=o.get("ca_file", ""),
            users=dict(data.get("users") or {}), user_alias_pattern=o.get("user_alias_pattern", ""),
            groups=groups, profiles=profiles,
        )

    # -- who is this person on FortiSOAR, and what may their agent see ------------------------------------
    def alias_for(self, user: str | None) -> str | None:
        if not user:
            return None
        if user in self.users:
            return self.users[user]
        if self.user_alias_pattern:
            alias = self.user_alias_pattern.format(user=user.split("@")[0])
            return alias if _ALIAS_RE.match(alias) else None
        return None

    def profile_for(self, groups: list[str]) -> str | None:
        have = set(groups)
        for g, prof in self.groups:
            if g in have:
                return prof
        return None


@dataclass
class Caller:
    user: str | None
    groups: list[str]
    alias: str | None
    profile: str | None
    policy: dict[str, str]

    @property
    def mapped(self) -> bool:
        return bool(self.alias and self.profile is not None)


def caller_from_token(cfg: HostedConfig, token: Any) -> Caller:
    claims = (getattr(token, "claims", None) or {}) if token is not None else {}
    user = claims.get(cfg.user_claim) or (getattr(token, "subject", None) if cfg.user_claim == "sub" else None)
    raw = claims.get(cfg.groups_claim) or []
    groups = [raw] if isinstance(raw, str) else [str(g) for g in raw]
    profile = cfg.profile_for(groups)
    return Caller(user=user, groups=groups, alias=cfg.alias_for(user), profile=profile,
                  policy=dict(cfg.profiles.get(profile or "", {})))


def tool_allowed_for(spec: Any, caller: Caller) -> bool:
    """Both the server's own env policy and the caller's profile must allow the tool."""
    from .tools import tool_enabled

    if spec.group in NEVER_HOSTED_GROUPS:
        return False
    return tool_enabled(spec) and tool_enabled(spec, caller.policy)


# -- token checking ----------------------------------------------------------------------------------------
class OidcTokenVerifier:
    """Checks a JWT access token from the configured issuer (mcp ``TokenVerifier`` protocol)."""

    def __init__(self, cfg: HostedConfig, *, jwks_client: Any = None, leeway: int = 30) -> None:
        self.cfg = cfg
        self.leeway = leeway
        self._jwks = jwks_client
        self._ctx = ssl.create_default_context(cafile=cfg.ca_file) if cfg.ca_file else None

    def _discover(self) -> dict[str, Any]:
        url = f"{self.cfg.issuer}/.well-known/openid-configuration"
        with urllib.request.urlopen(url, timeout=15, context=self._ctx) as r:
            meta = json.loads(r.read())
        if meta.get("issuer", "").rstrip("/") != self.cfg.issuer:
            raise ValueError(f"discovery at {url} names issuer {meta.get('issuer')!r}, not {self.cfg.issuer!r}")
        return meta

    def jwks(self) -> Any:
        if self._jwks is None:
            import jwt

            self._jwks = jwt.PyJWKClient(self._discover()["jwks_uri"], cache_keys=True, ssl_context=self._ctx)
        return self._jwks

    def check(self, token: str) -> dict[str, Any]:
        """The token's claims, or raise. Synchronous (PyJWKClient fetches keys with urllib)."""
        import jwt

        key = self.jwks().get_signing_key_from_jwt(token).key
        return jwt.decode(
            token, key, algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"],
            audience=self.cfg.audience, issuer=self.cfg.issuer, leeway=self.leeway,
            options={"require": ["exp", "iss", "aud"]},
        )

    async def verify_token(self, token: str) -> Any:
        import asyncio

        from mcp.server.auth.provider import AccessToken

        try:
            claims = await asyncio.to_thread(self.check, token)
        except Exception as exc:  # noqa: BLE001 - any failure is an invalid token (401), logged without the token
            print(f"hosted: token refused: {type(exc).__name__}: {exc}", file=sys.stderr)
            return None
        aud = claims.get("aud")
        auds = [aud] if isinstance(aud, str) else list(aud or [])
        resource = self.cfg.resource_url if self.cfg.resource_url in auds else (auds[0] if auds else None)
        scope = claims.get("scope") or claims.get("scp") or ""
        scopes = scope.split() if isinstance(scope, str) else list(scope)
        return AccessToken(token=token, client_id=str(claims.get("azp") or claims.get("client_id") or ""),
                           scopes=scopes, expires_at=int(claims["exp"]), resource=resource,
                           subject=claims.get("sub"), claims=claims)


# -- the call path ------------------------------------------------------------------------------------------
class AuditLog:
    """One JSON line per call: who, which tool, which FortiSOAR login, the outcome. Never arguments' values."""

    def __init__(self, path: str | None) -> None:
        self.path = Path(path).expanduser() if path else None

    def write(self, caller: Caller, tool: str, outcome: str, arg_names: list[str]) -> None:
        line = json.dumps({"ts": int(time.time()), "user": caller.user, "fsr_login": caller.alias,
                           "profile": caller.profile, "tool": tool, "args": sorted(arg_names), "outcome": outcome})
        if self.path is None:
            print(f"hosted-audit {line}", file=sys.stderr)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def _refusal(message: str) -> list[Any]:
    from .mcp import _text_content

    return _text_content({"error": {"type": "NotAllowed", "message": message}})


def hosted_list_tools(cfg: HostedConfig, token: Any) -> list[Any]:
    from .mcp import _mcp_tools
    from .tools import _TOOLS

    caller = caller_from_token(cfg, token)
    if not caller.mapped:
        return []
    allowed = {t.name for t in _TOOLS if tool_allowed_for(t, caller)}
    return [t for t in _mcp_tools(None) if t.name in allowed]


def hosted_call(cfg: HostedConfig, registry: Any, token: Any, name: str, arguments: dict[str, Any] | None,
                audit: AuditLog) -> list[Any]:
    from .mcp import _call
    from .tools import _TOOLS

    args = dict(arguments or {})
    args.pop("instance", None)          # the box is the caller's own login, never the agent's choice
    caller = caller_from_token(cfg, token)
    if not caller.mapped:
        audit.write(caller, name, "refused: no mapping", list(args))
        who = caller.user or "this sign-in"
        return _refusal(f"{who} has no FortiSOAR access on this server: ask an administrator to map the user "
                        "to a FortiSOAR login and their group to a profile.")
    spec = next((t for t in _TOOLS if name in (t.name, *t.aliases)), None)
    if spec is None or not tool_allowed_for(spec, caller):
        audit.write(caller, name, "refused: profile", list(args))
        return _refusal(f"{name} is not available to the {caller.profile} profile.")
    try:
        client = registry.client(caller.alias)
    except Exception as exc:  # noqa: BLE001 - a missing/broken login is the caller's problem to report, not a crash
        audit.write(caller, name, f"refused: login {type(exc).__name__}", list(args))
        return _refusal(f"the FortiSOAR login for {caller.user} could not be used ({type(exc).__name__}); "
                        "ask an administrator to check it.")
    out = _call(client, name, args)
    audit.write(caller, name, "error" if '"error"' in (out[0].text[:200] if out else "") else "ok", list(args))
    return out


def build_hosted_server(cfg: HostedConfig, registry: Any, audit: AuditLog) -> Any:
    import asyncio

    from mcp import types
    from mcp.server.auth.middleware.auth_context import get_access_token
    from mcp.server.lowlevel import Server

    from .mcp import _CALL_LOCK, OPERATING_GUIDE, SERVER_NAME

    async def on_list_tools(ctx: Any, params: Any) -> Any:
        return types.ListToolsResult(tools=hosted_list_tools(cfg, get_access_token()))

    def _serialized(token: Any, name: str, arguments: Any) -> list[Any]:
        with _CALL_LOCK:
            return hosted_call(cfg, registry, token, name, arguments, audit)

    async def on_call_tool(ctx: Any, params: Any) -> Any:
        token = get_access_token()      # read on the request's own context, before the worker thread
        content = await asyncio.to_thread(_serialized, token, params.name, params.arguments)
        return types.CallToolResult(content=content)

    guide = OPERATING_GUIDE + ("\nThis server is shared: every call runs as the signed-in person, with their own "
                               "FortiSOAR rights. A refusal names what is missing; do not retry it another way.\n")
    return Server(SERVER_NAME, instructions=guide, on_list_tools=on_list_tools, on_call_tool=on_call_tool)


def build_hosted_app(cfg: HostedConfig, registry: Any, *, verifier: Any = None, audit: AuditLog | None = None,
                     allowed_hosts: list[str] | None = None) -> Any:
    """Starlette app: RFC 9728 metadata + ``/mcp`` behind OAuth bearer checks."""
    import contextlib
    from urllib.parse import urlparse

    from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
    from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
    from mcp.server.auth.routes import build_resource_metadata_url, create_protected_resource_routes
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from mcp.server.transport_security import TransportSecuritySettings
    from pydantic import AnyHttpUrl
    from starlette.applications import Starlette
    from starlette.middleware import Middleware
    from starlette.middleware.authentication import AuthenticationMiddleware
    from starlette.routing import Route

    verifier = verifier or OidcTokenVerifier(cfg)
    audit = audit or AuditLog(None)
    resource = AnyHttpUrl(cfg.resource_url)
    public = urlparse(cfg.resource_url)
    hosts = allowed_hosts or [public.netloc, f"{public.hostname}:*"]
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                         allowed_origins=[f"{public.scheme}://{h}" for h in hosts])
    manager = StreamableHTTPSessionManager(app=build_hosted_server(cfg, registry, audit), security_settings=security)

    class Handle:
        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            await manager.handle_request(scope, receive, send)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Any):  # type: ignore[no-untyped-def]
        async with manager.run():
            yield

    guarded = RequireAuthMiddleware(Handle(), cfg.required_scopes, build_resource_metadata_url(resource))
    routes = [
        *create_protected_resource_routes(resource, [AnyHttpUrl(cfg.issuer)],
                                          scopes_supported=cfg.required_scopes or None,
                                          resource_name="FortiSOAR (fsr-agentic-toolkit)"),
        Route(public.path or "/mcp", endpoint=guarded, methods=["GET", "POST", "DELETE"]),
    ]
    return Starlette(routes=routes, lifespan=lifespan, middleware=[
        Middleware(AuthenticationMiddleware, backend=BearerAuthBackend(verifier, resource_server_url=resource)),
        Middleware(AuthContextMiddleware),
    ])


def serve_hosted(config_path: str, host: str, port: int, *, certfile: str | None = None, keyfile: str | None = None,
                 audit_log: str | None = None) -> None:
    import uvicorn
    from pyfsr.instances import InstanceRegistry

    cfg = HostedConfig.load(config_path)
    if not cfg.resource_url.startswith("https://") and not certfile:
        print("hosted: resource_url is not https; agents send tokens only to an https server outside localhost",
              file=sys.stderr)
    registry = InstanceRegistry.load()
    missing = sorted({a for a in cfg.users.values() if a not in (registry.names() or [])})
    if missing:
        print(f"hosted: users map to logins that are not in the instance registry: {', '.join(missing)}", file=sys.stderr)
    print(f"fsr-agentic-toolkit hosted MCP: {cfg.resource_url} (sign-in: {cfg.issuer}; {len(cfg.users)} mapped users, "
          f"profiles: {', '.join(cfg.profiles) or 'none'})", file=sys.stderr)
    uvicorn.run(build_hosted_app(cfg, registry, audit=AuditLog(audit_log)), host=host, port=port,
                ssl_certfile=certfile, ssl_keyfile=keyfile, log_level="warning")
