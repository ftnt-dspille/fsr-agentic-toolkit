"""Hosted mode: each person signs in with the identity provider and runs as their own FortiSOAR login.

The identity provider here is a local stand-in: an RSA key signs the tokens and the verifier is given its public
key in place of a JWKS fetch. Everything else is the real path: uvicorn, the SDK's bearer middleware, a real MCP
client over streamable HTTP.
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import urllib.error
import urllib.request

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from fsr_agentic_toolkit.verbs import hosted

ISSUER = "https://idp.example.com/realms/soc"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _Jwks:
    def get_signing_key_from_jwt(self, token):
        return type("K", (), {"key": KEY.public_key()})()


class FakeClient:
    def __init__(self, alias, calls):
        self.alias, self.calls = alias, calls

    def list_modules(self, refresh=False):
        self.calls.append(self.alias)
        return [{"type": "alerts", "label": "Alerts", "plural": "alerts"}]


class FakeRegistry:
    def __init__(self, aliases):
        self.aliases, self.calls = aliases, []

    def names(self):
        return list(self.aliases)

    def client(self, alias=None):
        if alias not in self.aliases:
            raise KeyError(alias)
        return FakeClient(alias, self.calls)


def _cfg(resource: str = "https://mcp.example.com/mcp") -> hosted.HostedConfig:
    return hosted.HostedConfig.from_dict({
        "oidc": {"issuer": ISSUER, "resource_url": resource},
        "users": {"alice": "fsr-alice", "bob": "fsr-bob", "carol": "fsr-missing"},
        "groups": {"soc-l2": "l2", "soc-l1": "l1"},
        "profiles": {"l1": {"FSR_MCP_READONLY": "1"}, "l2": {"FSR_MCP_DENY_TOOLS": "delete_*"}},
    })


def _token(user="alice", groups=("soc-l2",), aud="https://mcp.example.com/mcp", key=KEY, exp_in=300, iss=ISSUER):
    now = int(time.time())
    return jwt.encode({"iss": iss, "aud": aud, "sub": f"id-{user}", "preferred_username": user,
                       "groups": list(groups), "exp": now + exp_in, "iat": now, "azp": "copilot",
                       "scope": "openid"}, key, algorithm="RS256")


def _verifier(cfg):
    return hosted.OidcTokenVerifier(cfg, jwks_client=_Jwks())


# -- config and mapping -----------------------------------------------------------------------------------
def test_config_rejects_unknown_profile_keys_and_dangling_groups():
    with pytest.raises(ValueError, match="unknown keys"):
        hosted.HostedConfig.from_dict({"oidc": {"issuer": ISSUER, "resource_url": "https://x/mcp"},
                                       "profiles": {"l1": {"FSR_PASSWORD": "x"}}})
    with pytest.raises(ValueError, match="not defined"):
        hosted.HostedConfig.from_dict({"oidc": {"issuer": ISSUER, "resource_url": "https://x/mcp"},
                                       "groups": {"soc": "nope"}})


def test_first_listed_group_wins_and_pattern_maps_users():
    cfg = _cfg()
    assert cfg.profile_for(["soc-l1", "soc-l2"]) == "l2"
    assert cfg.profile_for(["other"]) is None
    cfg.user_alias_pattern = "fsr-{user}"
    assert cfg.alias_for("dave@example.com") == "fsr-dave"
    assert cfg.alias_for("x;rm") is None


# -- token checks -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [
    {"aud": "https://some-other-server/mcp"},
    {"iss": "https://evil.example.com"},
    {"key": OTHER_KEY},
    {"exp_in": -600},
])
def test_verifier_refuses_bad_tokens(bad):
    assert asyncio.run(_verifier(_cfg()).verify_token(_token(**bad))) is None


def test_verifier_accepts_a_good_token():
    tok = asyncio.run(_verifier(_cfg()).verify_token(_token()))
    assert tok.subject == "id-alice" and tok.client_id == "copilot"
    assert tok.resource == "https://mcp.example.com/mcp" and tok.claims["groups"] == ["soc-l2"]


# -- the call path, without HTTP --------------------------------------------------------------------------
def _access(**kw):
    return asyncio.run(_verifier(_cfg()).verify_token(_token(**kw)))


def test_each_person_runs_as_their_own_login_and_instance_is_ignored():
    reg = FakeRegistry(["fsr-alice", "fsr-bob"])
    audit = hosted.AuditLog(None)
    hosted.hosted_call(_cfg(), reg, _access(user="alice"), "list_modules", {"instance": "fsr-bob"}, audit)
    hosted.hosted_call(_cfg(), reg, _access(user="bob", groups=["soc-l1"]), "list_modules", {}, audit)
    assert reg.calls == ["fsr-alice", "fsr-bob"]


def test_profiles_narrow_the_tool_list():
    l1 = {t.name for t in hosted.hosted_list_tools(_cfg(), _access(groups=["soc-l1"]))}
    l2 = {t.name for t in hosted.hosted_list_tools(_cfg(), _access(groups=["soc-l2"]))}
    assert "list_modules" in l1 and "create_record" not in l1
    assert "create_record" in l2 and not any(n.startswith("delete_") for n in l2)
    assert not ({"run_read_command", "run_any_command"} & (l1 | l2))      # appliance tools never hosted
    assert "list_instances" not in l2


def test_unmapped_people_see_nothing_and_are_refused(capsys):
    reg = FakeRegistry(["fsr-alice"])
    stranger = _access(user="mallory")
    no_group = _access(user="alice", groups=["marketing"])
    for tok in (stranger, no_group):
        assert hosted.hosted_list_tools(_cfg(), tok) == []
        out = json.loads(hosted.hosted_call(_cfg(), reg, tok, "list_modules", {}, hosted.AuditLog(None))[0].text)
        assert out["error"]["type"] == "NotAllowed"
    assert reg.calls == []
    assert '"outcome": "refused: no mapping"' in capsys.readouterr().err


def test_a_tool_outside_the_profile_is_refused_even_if_called_directly():
    reg = FakeRegistry(["fsr-alice"])
    out = hosted.hosted_call(_cfg(), reg, _access(groups=["soc-l1"]), "create_record",
                             {"module": "alerts", "data": {}}, hosted.AuditLog(None))
    assert "not available to the l1 profile" in out[0].text and reg.calls == []


def test_a_missing_login_is_reported_not_raised(tmp_path):
    log = tmp_path / "audit.jsonl"
    out = hosted.hosted_call(_cfg(), FakeRegistry(["fsr-alice"]), _access(user="carol"), "list_modules", {},
                             hosted.AuditLog(str(log)))
    assert "could not be used" in out[0].text
    line = json.loads(log.read_text().splitlines()[0])
    assert line["user"] == "carol" and line["outcome"].startswith("refused: login")


# -- over HTTP, with a real MCP client --------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served():
    import uvicorn

    port = _free_port()
    url = f"http://127.0.0.1:{port}/mcp"
    cfg = _cfg(resource=url)
    reg = FakeRegistry(["fsr-alice", "fsr-bob"])
    app = hosted.build_hosted_app(cfg, reg, verifier=_verifier(cfg), audit=hosted.AuditLog(None))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        if time.monotonic() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.05)
    yield url, reg
    srv.should_exit = True
    t.join(timeout=10)


def test_no_token_gets_401_pointing_at_the_metadata(served):
    url, _ = served
    req = urllib.request.Request(url, data=b"{}", method="POST", headers={"content-type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=10)
    assert e.value.code == 401
    assert "/.well-known/oauth-protected-resource" in e.value.headers.get("www-authenticate", "")
    meta_url = url.replace("/mcp", "/.well-known/oauth-protected-resource/mcp")
    meta = json.loads(urllib.request.urlopen(meta_url, timeout=10).read())
    assert meta["resource"] == url and meta["authorization_servers"] == [ISSUER]


def test_two_people_on_one_server_see_their_own_tools_and_logins(served):
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    url, reg = served

    async def as_user(user, groups):
        tok = _token(user=user, groups=groups, aud=url)
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {tok}"}) as http, \
                streamable_http_client(url, http_client=http) as streams, \
                ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            await session.call_tool("list_modules", {})
            return names

    alice = asyncio.run(as_user("alice", ["soc-l2"]))
    bob = asyncio.run(as_user("bob", ["soc-l1"]))
    assert "create_record" in alice and "create_record" not in bob
    assert reg.calls == ["fsr-alice", "fsr-bob"]


def test_a_token_for_another_server_is_refused_over_http(served):
    url, _ = served
    tok = _token(aud="https://mcp.example.com/mcp")
    req = urllib.request.Request(url, data=b"{}", method="POST",
                                 headers={"content-type": "application/json", "authorization": f"Bearer {tok}"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=10)
    assert e.value.code == 401


# -- opaque tokens checked at the IdP (FortiAuthenticator style) --------------------------------------------
def _ui_cfg(**over):
    o = {"issuer": ISSUER, "resource_url": "https://mcp.example.com/mcp", "token_check": "userinfo",
         "client_id": "cid-1", "client_check_url": "https://idp/verify?client_id={client_id}",
         "userinfo_url": "https://idp/userinfo"}
    o.update(over)
    return hosted.HostedConfig.from_dict({"oidc": o, "users": {"alice": "fsr-alice"}, "groups": {"soc-l2": "l2"},
                                          "profiles": {"l2": {}}})


class _Idp:
    def __init__(self, good="tok-alice", client="cid-1"):
        self.good, self.client, self.calls = good, client, []

    def __call__(self, url, token):
        self.calls.append(url)
        if token != self.good:
            return 401, {}
        if url.startswith("https://idp/verify"):
            return (200, {"expires_in": 3600, "username": "alice"}) if f"client_id={self.client}" in url else (401, {})
        return 200, {"sub": "3", "preferred_username": "alice", "groups": ["soc-l2"]}


def test_userinfo_mode_needs_a_client_check():
    with pytest.raises(ValueError, match="client_check_url"):
        _ui_cfg(client_check_url="")


def test_userinfo_verifier_accepts_and_caches_a_token_for_this_client():
    idp = _Idp()
    v = hosted.UserinfoTokenVerifier(_ui_cfg(), fetch=idp)
    tok = asyncio.run(v.verify_token("tok-alice"))
    assert tok.claims["preferred_username"] == "alice" and tok.claims["groups"] == ["soc-l2"]
    assert tok.resource == "https://mcp.example.com/mcp"
    asyncio.run(v.verify_token("tok-alice"))
    assert len(idp.calls) == 2                      # second call served from the cache


def test_userinfo_verifier_refuses_a_token_issued_to_another_client():
    v = hosted.UserinfoTokenVerifier(_ui_cfg(), fetch=_Idp(client="someone-else"))
    assert asyncio.run(v.verify_token("tok-alice")) is None


def test_userinfo_verifier_refuses_a_bad_token():
    assert asyncio.run(hosted.UserinfoTokenVerifier(_ui_cfg(), fetch=_Idp()).verify_token("nope")) is None


def test_metadata_proxy_rebases_the_idp_endpoints():
    cfg = _ui_cfg(metadata_proxy=True, idp_public_base="https://idp.example.com:13011")
    meta = hosted.authorization_server_metadata(cfg, {
        "issuer": "https://idp.example.com/api/v1/oauth",
        "authorization_endpoint": "https://idp.example.com/api/v1/oauth/authorize/",
        "token_endpoint": "https://idp.example.com/api/v1/oauth/token/",
        "token_endpoint_auth_methods_supported": ["client_secret_post"],
    }, "https://mcp.example.com")
    assert meta["authorization_endpoint"] == "https://idp.example.com:13011/api/v1/oauth/authorize/"
    assert meta["token_endpoint"] == "https://idp.example.com:13011/api/v1/oauth/token/"
    assert meta["issuer"] == "https://mcp.example.com" and "S256" in meta["code_challenge_methods_supported"]
    assert "none" in meta["token_endpoint_auth_methods_supported"]


def test_refusals_reach_the_client_as_errors():
    from fsr_agentic_toolkit.verbs import mcp
    assert mcp.call_result(hosted._refusal("no")).is_error is True
    assert mcp.call_result(mcp._text_content({"ok": 1})).is_error is False
