"""Key broker for the hosted server: each signed-in person runs on a short-lived FortiSOAR API key with
exactly the roles and teams their own FortiSOAR user has.

FortiSOAR cannot accept the company sign-in itself, so the server holds ONE credential of its own (the
service login) and uses it to:

1. find the person's FortiSOAR user by a claim from the sign-in (email by default; exactly one match);
2. read that user's roles and teams (``$relationships=true``: a plain read returns none);
3. create, refresh or re-key that person's API key, named ``<prefix><user>`` so FortiSOAR's own audit
   log shows whose key made each change;
4. revoke it when the person is gone or inactive in FortiSOAR, or when an administrator revokes it.

Nothing per person is stored on disk: key values live in memory only. After a restart the broker finds
the person's existing key by name and regenerates it, so no orphaned key users pile up.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any


class BrokerRefusal(Exception):
    """The person cannot be given a FortiSOAR key; the message says why, for them and the audit log."""


@dataclass
class BrokerConfig:
    service: str = "env"            # "env" = FSR_* environment (Docker); otherwise an instance-registry name
    match_claim: str = "email"      # sign-in claim matched against the FortiSOAR user's email
    key_prefix: str = "mcp-"
    key_days: int = 1               # key validity; re-keyed an hour before it ends
    refresh_seconds: int = 60       # how often a person's roles are re-read from FortiSOAR

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BrokerConfig:
        bad = set(d) - {"enabled", *cls.__dataclass_fields__}
        if bad:
            raise ValueError(f"hosted config: [broker] has unknown keys {sorted(bad)}")
        c = cls(**{k: v for k, v in d.items() if k != "enabled"})
        if not 1 <= int(c.key_days) <= 30:
            raise ValueError("hosted config: [broker] key_days is 1-30")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,20}", c.key_prefix):
            raise ValueError("hosted config: [broker] key_prefix is letters, digits, . _ - (max 20)")
        return c


@dataclass
class Grant:
    user: str
    key_name: str
    person: str                     # FortiSOAR people uuid
    roles: list[str]
    teams: list[str]
    binding: str
    api_user: str
    key: str = field(repr=False)
    issued: float
    checked: float
    client: Any = field(default=None, repr=False)

    def public(self, names: dict[str, str]) -> dict[str, Any]:
        return {"user": self.user, "key_name": self.key_name, "roles": [names.get(r, r) for r in self.roles],
                "teams": [names.get(t, t) for t in self.teams], "issued": int(self.issued), "checked": int(self.checked)}


def _uid(x: Any) -> str:
    return x["uuid"] if isinstance(x, dict) else x.uuid


def _members(resp: Any) -> list[dict[str, Any]]:
    if isinstance(resp, dict):
        return list(resp.get("hydra:member") or [])
    return list(resp or [])


class KeyBroker:
    def __init__(self, cfg: BrokerConfig, service: Any, *, make_client: Any = None, clock: Any = time.time) -> None:
        self.cfg = cfg
        self.svc = service
        self._clock = clock
        self._grants: dict[str, Grant] = {}
        self._lock = threading.RLock()
        self._names: dict[str, str] = {}
        self._make_client = make_client or self._default_client

    # -- construction --------------------------------------------------------------------------------------
    @classmethod
    def from_config(cls, cfg: BrokerConfig, registry: Any = None) -> KeyBroker:
        from pyfsr import FortiSOAR

        if cfg.service == "env":
            svc = FortiSOAR.from_env()
        else:
            if registry is None:
                from pyfsr.instances import InstanceRegistry

                registry = InstanceRegistry.load()
            svc = registry.client(cfg.service)
        return cls(cfg, svc)

    def _default_client(self, key: str) -> Any:
        from pyfsr import FortiSOAR

        return FortiSOAR(base_url=self.svc.base_url, api_key=key, verify_ssl=getattr(self.svc, "verify_ssl", True))

    # -- the one public call: a FortiSOAR client for this person --------------------------------------------
    def client_for(self, user: str | None, match_value: str | None) -> tuple[Any, str]:
        if not user or not match_value:
            raise BrokerRefusal(f"the sign-in carries no {self.cfg.match_claim}, so it cannot be matched to a "
                                "FortiSOAR user")
        with self._lock:
            now = self._clock()
            g = self._grants.get(user)
            if g and now - g.checked < self.cfg.refresh_seconds and now < self._expiry(g):
                return g.client, g.key_name
            person = self._find_person(user, match_value)          # raises (and revokes) when gone
            roles, teams = sorted(person.get("roles") or []), sorted(person.get("teams") or [])
            if not roles:
                self._drop(user)
                raise BrokerRefusal(f"the FortiSOAR user for {user} has no roles")
            if g and g.person != person["uuid"]:
                self._drop(user)
                g = None
            if g is None:
                g = self._adopt_or_create(user, person["uuid"], roles, teams)
            else:
                if (roles, teams) != (g.roles, g.teams):
                    self.svc.api_keys.update(g.binding, roles=roles, teams=teams)
                    g.roles, g.teams = roles, teams
                if now >= self._expiry(g):
                    self._rekey(g)
            g.checked = now
            return g.client, g.key_name

    # -- administration --------------------------------------------------------------------------------------
    def grants(self) -> list[dict[str, Any]]:
        with self._lock:
            return [g.public(self._role_team_names()) for g in sorted(self._grants.values(), key=lambda x: x.user)]

    def revoke(self, user: str) -> bool:
        with self._lock:
            return self._drop(user)

    def check_service(self) -> dict[str, Any]:
        """Setup check: can the service login read users and API keys (what the broker needs)?"""
        out: dict[str, Any] = {"base_url": self.svc.base_url}
        for label, path in (("read users", "/api/3/people"), ("read API keys", "/api/3/api_keys")):
            try:
                self.svc.get(path, params={"$limit": 1})
                out[label] = "ok"
            except Exception as exc:  # noqa: BLE001 - reported on the setup page, not raised
                out[label] = f"failed: {type(exc).__name__}: {str(exc)[:120]}"
        return out

    # -- internals -------------------------------------------------------------------------------------------
    def key_name(self, user: str) -> str:
        return self.cfg.key_prefix + re.sub(r"[^A-Za-z0-9_.@-]", "_", user)[:80]

    def _expiry(self, g: Grant) -> float:
        return g.issued + self.cfg.key_days * 86400 - 3600

    def _find_person(self, user: str, value: str) -> dict[str, Any]:
        field_name = "email" if self.cfg.match_claim == "email" else self.cfg.match_claim
        hits = _members(self.svc.get("/api/3/people", params={field_name: value, "$limit": 3}))
        # Filters on some endpoints are ignored silently, so compare the value ourselves.
        hits = [h for h in hits if str(h.get(field_name, "")).lower() == value.lower()]
        if len(hits) != 1:
            self._drop(user)
            why = "no FortiSOAR user" if not hits else f"{len(hits)} FortiSOAR users"
            raise BrokerRefusal(f"{why} with {field_name} {value}; ask an administrator to check the FortiSOAR user")
        person = self.svc.get(f"/api/3/people/{hits[0]['uuid']}", params={"$relationships": "true"})
        if person.get("csActive") is False:
            self._drop(user)
            raise BrokerRefusal(f"the FortiSOAR user for {user} is inactive")
        return person

    def _adopt_or_create(self, user: str, person: str, roles: list[str], teams: list[str]) -> Grant:
        name = self.key_name(user)
        existing = [k for k in self.svc.api_keys.list(params={"name": name}) if (k.get("name") if isinstance(k, dict) else k.name) == name]
        now = self._clock()
        if existing:          # left from before a restart: keep the key user, give it a fresh value
            binding = _uid(existing[0])
            api_user = existing[0].get("userId") if isinstance(existing[0], dict) else existing[0].userId
            for extra in existing[1:]:
                self._delete_binding(extra)
            self.svc.api_keys.update(binding, roles=roles, teams=teams)
            fresh = self.svc.api_users.regenerate(api_user, api_key_validity=self.cfg.key_days)
            key = _key_of(fresh)
        else:
            created = self.svc.api_users.create(api_key_validity=self.cfg.key_days, warn_unbound=False)
            api_user, key = _uid(created), _key_of(created)
            binding = _uid(self.svc.api_keys.create(name=name, user_uuid=api_user, roles=roles, teams=teams))
        g = Grant(user=user, key_name=name, person=person, roles=roles, teams=teams, binding=binding,
                  api_user=api_user, key=key, issued=now, checked=now)
        g.client = self._make_client(key)
        self._grants[user] = g
        return g

    def _rekey(self, g: Grant) -> None:
        g.key = _key_of(self.svc.api_users.regenerate(g.api_user, api_key_validity=self.cfg.key_days))
        g.issued = self._clock()
        g.client = self._make_client(g.key)

    def _delete_binding(self, k: Any) -> None:
        api_user = k.get("userId") if isinstance(k, dict) else k.userId
        self.svc.api_keys.delete(_uid(k))
        if api_user:
            self.svc.api_users.revoke(api_user)

    def _drop(self, user: str) -> bool:
        g = self._grants.pop(user, None)
        if g is None:
            return False
        self.svc.api_keys.delete(g.binding)
        self.svc.api_users.revoke(g.api_user)
        return True

    def _role_team_names(self) -> dict[str, str]:
        want = {i for g in self._grants.values() for i in (*g.roles, *g.teams)} - set(self._names)
        for iri in want:
            try:
                self._names[iri] = self.svc.get(iri).get("name") or iri
            except Exception:  # noqa: BLE001 - a name is cosmetic
                self._names[iri] = iri
        return self._names


def _key_of(api_user: Any) -> str:
    ak = api_user.get("api_key") if isinstance(api_user, dict) else getattr(api_user, "api_key", None)
    key = ak.get("key") if isinstance(ak, dict) else getattr(ak, "key", None)
    if not key:
        raise BrokerRefusal("FortiSOAR did not return the new key's value")
    return key
