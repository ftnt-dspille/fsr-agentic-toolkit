"""Key broker and admin page for the hosted server, against an in-memory FortiSOAR stand-in."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from starlette.testclient import TestClient

from fsr_agentic_toolkit.verbs import hosted, hosted_admin
from fsr_agentic_toolkit.verbs.hosted_broker import BrokerConfig, BrokerRefusal, KeyBroker

ROLE_RO, ROLE_AN, TEAM = "/api/3/roles/ro", "/api/3/roles/analyst", "/api/3/teams/soc"


class FakeSoar:
    """People, API-key users and key bindings, enough for the broker's calls."""

    def __init__(self) -> None:
        self.base_url = "https://fortisoar.example.com"
        self.verify_ssl = True
        self.people = {
            "p-alice": {"uuid": "p-alice", "email": "alice@example.com", "roles": [ROLE_AN], "teams": [TEAM]},
            "p-bob": {"uuid": "p-bob", "email": "bob@example.com", "roles": [ROLE_RO], "teams": [TEAM]},
        }
        self.bindings: dict[str, dict] = {}
        self.key_users: dict[str, dict] = {}
        self.n = 0
        self.api_keys = self._Keys(self)
        self.api_users = self._Users(self)

    def get(self, path, params=None):
        params = params or {}
        if path == "/api/3/people":
            want = params.get("email")
            hits = [{k: v for k, v in p.items() if k not in ("roles", "teams")}   # a plain read has no roles
                    for p in self.people.values() if want is None or p["email"] == want]
            return {"hydra:member": hits}
        if path.startswith("/api/3/people/"):
            p = dict(self.people[path.rsplit("/", 1)[1]])
            if params.get("$relationships") != "true":
                p.pop("roles"), p.pop("teams")
            return p
        if path == "/api/3/api_keys":
            return {"hydra:member": list(self.bindings.values())}
        return {"name": path.rsplit("/", 1)[1]}

    def _id(self, kind):
        self.n += 1
        return f"{kind}-{self.n}"

    class _Users:
        def __init__(self, s):
            self.s = s

        def create(self, *, api_key_validity, warn_unbound=True):
            uid = self.s._id("ku")
            self.s.key_users[uid] = {"key": f"key-{uid}-1", "revoked": False}
            return {"uuid": uid, "api_key": {"key": self.s.key_users[uid]["key"]}}

        def regenerate(self, uid, *, api_key_validity=365):
            ku = self.s.key_users[uid]
            ku["key"] = ku["key"][:-1] + str(int(ku["key"][-1]) + 1)
            return {"uuid": uid, "api_key": {"key": ku["key"]}}

        def revoke(self, uid):
            self.s.key_users[uid]["revoked"] = True

    class _Keys:
        def __init__(self, s):
            self.s = s

        def list(self, params=None):
            rows = list(self.s.bindings.values())
            if params and "name" in params:
                rows = [r for r in rows if r.get("name") == params["name"]]
            return rows

        def create(self, *, name, user_uuid, roles, teams):
            bid = self.s._id("b")
            self.s.bindings[bid] = {"uuid": bid, "name": name, "userId": user_uuid, "roles": roles, "teams": teams}
            return self.s.bindings[bid]

        def update(self, bid, **f):
            self.s.bindings[bid].update(f)

        def delete(self, bid):
            del self.s.bindings[bid]


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def _broker(soar=None, clock=None, **cfg):
    soar = soar or FakeSoar()
    made: list[str] = []
    b = KeyBroker(BrokerConfig(**cfg), soar, make_client=lambda key: made.append(key) or f"client:{key}",
                  clock=clock or Clock())
    return b, soar, made


def test_each_person_gets_a_key_with_their_own_roles_named_after_them():
    b, soar, _ = _broker()
    _, a = b.client_for("alice", "alice@example.com")
    _, bo = b.client_for("bob", "bob@example.com")
    by_name = {k["name"]: k for k in soar.bindings.values()}
    assert (a, bo) == ("mcp-alice", "mcp-bob")
    assert by_name["mcp-alice"]["roles"] == [ROLE_AN] and by_name["mcp-bob"]["roles"] == [ROLE_RO]


def test_a_key_is_reused_then_follows_role_changes():
    clock = Clock()
    b, soar, made = _broker(clock=clock)
    b.client_for("bob", "bob@example.com")
    b.client_for("bob", "bob@example.com")
    assert len(soar.bindings) == 1 and len(made) == 1
    soar.people["p-bob"]["roles"] = [ROLE_AN]
    clock.t += 61
    b.client_for("bob", "bob@example.com")
    assert next(iter(soar.bindings.values()))["roles"] == [ROLE_AN] and len(made) == 1


def test_a_key_is_regenerated_before_it_expires():
    clock = Clock()
    b, soar, made = _broker(clock=clock, key_days=1)
    b.client_for("bob", "bob@example.com")
    clock.t += 86400 - 3500
    b.client_for("bob", "bob@example.com")
    assert len(made) == 2 and made[0] != made[1] and len(soar.bindings) == 1


def test_after_a_restart_the_existing_key_is_adopted_not_duplicated():
    soar = FakeSoar()
    _broker(soar)[0].client_for("bob", "bob@example.com")
    b2, _, made = _broker(soar)
    b2.client_for("bob", "bob@example.com")
    assert len(soar.bindings) == 1 and len(soar.key_users) == 1 and made == ["key-ku-1-2"]


@pytest.mark.parametrize("change", ["gone", "inactive", "no_roles"])
def test_a_person_who_loses_their_fortisoar_user_loses_the_key(change):
    clock = Clock()
    b, soar, _ = _broker(clock=clock)
    b.client_for("bob", "bob@example.com")
    if change == "gone":
        del soar.people["p-bob"]
    elif change == "inactive":
        soar.people["p-bob"]["csActive"] = False
    else:
        soar.people["p-bob"]["roles"] = []
    clock.t += 61
    with pytest.raises(BrokerRefusal):
        b.client_for("bob", "bob@example.com")
    assert soar.bindings == {} and all(k["revoked"] for k in soar.key_users.values())


def test_no_match_or_no_claim_is_refused_without_creating_anything():
    b, soar, _ = _broker()
    for user, value in (("mallory", "mallory@example.com"), ("bob", None)):
        with pytest.raises(BrokerRefusal):
            b.client_for(user, value)
    assert soar.bindings == {} and soar.key_users == {}


def test_a_filter_the_endpoint_ignores_does_not_match_the_wrong_person():
    soar = FakeSoar()
    real_get = soar.get
    soar.get = lambda path, params=None: (real_get(path, {}) if path == "/api/3/people" else real_get(path, params))
    b, _, _ = _broker(soar)
    _, name = b.client_for("bob", "bob@example.com")
    assert next(iter(soar.bindings.values()))["roles"] == [ROLE_RO] and name == "mcp-bob"


def test_revoke_removes_the_key():
    b, soar, _ = _broker()
    b.client_for("bob", "bob@example.com")
    assert b.revoke("bob") and soar.bindings == {} and not b.revoke("bob")


# -- wiring into hosted mode -------------------------------------------------------------------------------
ISSUER = "https://idp.example.com"


def _cfg(**extra):
    data = {"oidc": {"issuer": ISSUER, "resource_url": "https://mcp.example.com/mcp"}, "broker": {}}
    data.update(extra)
    return hosted.HostedConfig.from_dict(data)


class Tok:
    def __init__(self, user, email, groups=()):
        self.claims = {"preferred_username": user, "email": email, "groups": list(groups)}


def test_config_needs_a_broker_or_stored_logins():
    with pytest.raises(ValueError):
        hosted.HostedConfig.from_dict({"oidc": {"issuer": ISSUER, "resource_url": "https://x/mcp"}})
    with pytest.raises(ValueError):
        _cfg(broker={"key_days": 90})
    assert _cfg().broker.match_claim == "email"


def test_broker_mode_runs_each_call_on_the_persons_key_and_audits_the_key_name(tmp_path, monkeypatch):
    from fsr_agentic_toolkit.verbs import mcp as mcp_mod

    seen = []
    monkeypatch.setattr(mcp_mod, "_call", lambda client, name, args: seen.append(client) or
                        [type("T", (), {"text": "{}"})()])
    b, _, _ = _broker()
    audit = hosted.AuditLog(str(tmp_path / "a.jsonl"))
    hosted.hosted_call(_cfg(), None, Tok("bob", "bob@example.com"), "list_modules", {"instance": "x"}, audit, b)
    out = hosted.hosted_call(_cfg(), None, Tok("eve", "eve@example.com"), "list_modules", {}, audit, b)
    rows = audit.tail()
    assert seen == ["client:key-ku-1-1"] and "no FortiSOAR user" in out[0].text
    assert rows[1]["fsr_login"] == "mcp-bob" and rows[0]["outcome"] == "refused: no FortiSOAR user"
    assert audit.tail(user="bob")[0]["tool"] == "list_modules"


def test_without_groups_no_profile_is_needed_and_with_groups_one_must_match():
    b, _, _ = _broker()
    assert hosted.hosted_list_tools(_cfg(), Tok("bob", "bob@example.com"), b)
    assert hosted.hosted_list_tools(_cfg(), Tok("eve", "eve@example.com"), b) == []
    limited = _cfg(groups={"soc_l1": "l1"}, profiles={"l1": {"FSR_MCP_READONLY": "1"}})
    assert hosted.hosted_list_tools(limited, Tok("bob", "bob@example.com", ["other"]), b) == []
    tools = {t.name for t in hosted.hosted_list_tools(limited, Tok("bob", "bob@example.com", ["soc_l1"]), b)}
    assert "find_records" in tools and "create_record" not in tools


# -- admin page --------------------------------------------------------------------------------------------
class AdminVerifier:
    async def verify_token(self, token):
        user, _, groups = token.partition(":")
        return Tok(user, f"{user}@example.com", groups.split(",") if groups else [])


@pytest.fixture
def admin(monkeypatch, tmp_path):
    monkeypatch.setattr(hosted, "discover", lambda cfg: {"issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/auth",
                                                         "token_endpoint": f"{ISSUER}/token"})
    codes = {}

    class Resp:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None, context=None):
        form = dict(p.split("=", 1) for p in req.data.decode().split("&"))
        return Resp(json.dumps({"access_token": codes[form["code"]]}).encode())

    monkeypatch.setattr(hosted_admin.urllib.request, "urlopen", urlopen)
    cfg = _cfg(admin={"groups": ["mcp_admins"]})
    cfg.client_id = "fsr_mcp"
    b, soar, _ = _broker()
    audit = hosted.AuditLog(str(tmp_path / "a.jsonl"))
    app = hosted.build_hosted_app(cfg, None, verifier=AdminVerifier(), audit=audit, broker=b)
    return TestClient(app, base_url="https://mcp.example.com"), codes, b, soar, audit


def _sign_in(client, codes, token):
    r = client.get("/admin/login", follow_redirects=False)
    state = r.headers["location"].split("state=")[1].split("&")[0]
    assert "code_challenge_method=S256" in r.headers["location"]
    codes["c1"] = token
    return client.get(f"/admin/callback?code=c1&state={state}", follow_redirects=False)


def test_admin_page_needs_a_sign_in_from_an_admin_group(admin):
    client, codes, *_ = admin
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"
    assert _sign_in(client, codes, "bob:soc_l1").status_code == 403
    assert client.get("/admin", follow_redirects=False).status_code == 302


def test_a_forged_or_replayed_callback_is_refused(admin):
    client, codes, *_ = admin
    codes["c1"] = "root:mcp_admins"
    assert client.get("/admin/callback?code=c1&state=guess", follow_redirects=False).status_code == 400


def test_admin_sees_checks_keys_and_calls_and_revokes_with_the_session_token(admin):
    client, codes, b, soar, audit = admin
    b.client_for("bob", "bob@example.com")
    audit.write(hosted.Caller("bob", [], None, None, {}), "find_records", "ok", ["module"], "mcp-bob")
    done = _sign_in(client, codes, "root:mcp_admins")
    assert done.status_code == 200 and "url=/admin" in done.text
    page = client.get("/admin")
    assert page.status_code == 200 and "default-src 'none'" in page.headers["content-security-policy"]
    assert "mcp-bob" in page.text and "find_records" in page.text and "Service login can read users" in page.text
    assert client.post("/admin/revoke", data={"user": "bob", "x": "wrong"}).status_code == 403
    x = page.text.split("name=x value='")[1].split("'")[0]
    assert client.post("/admin/revoke", data={"user": "bob", "x": x}, follow_redirects=False).status_code == 303
    assert soar.bindings == {}


def test_signer_refuses_tampered_and_expired_values():
    s = hosted_admin._Signer(b"k")
    good = s.dump({"u": "a", "exp": time.time() + 10})
    assert s.load(good)["u"] == "a"
    assert s.load(good[:-1] + ("0" if good[-1] != "0" else "1")) is None
    assert s.load(s.dump({"u": "a", "exp": time.time() - 1})) is None
    assert asyncio.run(AdminVerifier().verify_token("x:y")).claims["groups"] == ["y"]
