"""The picklists and describe_module reads return the box's current values, not a copy from an earlier call.

pyfsr caches picklist values in-process for the client's lifetime. The MCP server keeps one client alive, so a
value deleted in the UI still read as present and a new one stayed missing until restart. The handlers drop those
caches once they are older than the read TTL (FSR_MCP_READ_TTL); with TTL 0 every read is fresh. A toolkit write
that changes picklists or modules expires them at once.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools as T
from fsr_agentic_toolkit.verbs.tools import dispatch


@pytest.fixture(autouse=True)
def _fresh_ttl_state(monkeypatch):
    monkeypatch.setattr(T, "_cleared_at", {})
    monkeypatch.setenv("FSR_MCP_READ_TTL", "0")


class _CachingPicklists:
    """Answers from a snapshot until clear_cache(), as pyfsr's PicklistsAPI does."""

    def __init__(self, server: dict[str, list[str]]):
        self._server = server
        self._cache: dict[str, list[str]] | None = None
        self.clears = 0

    def clear_cache(self) -> None:
        self._cache = None
        self.clears += 1

    def list(self):
        return sorted(self._server)

    def values(self, name):
        if self._cache is None:
            self._cache = {k: list(v) for k, v in self._server.items()}
        return [{"itemValue": v} for v in self._cache.get(name, [])]

    def resolve(self, value, *, picklist=None, module=None, field=None):
        return f"/api/3/picklists/{value}"


class _Modules:
    def __init__(self):
        self.calls: list[dict] = []
        self.clears = 0

    def clear_cache(self):
        self.clears += 1

    def describe(self, module, *, refresh=False, with_values=False):
        self.calls.append({"module": module, "refresh": refresh, "with_values": with_values})
        return {"module": module, "fields": []}


def _client(server):
    pl = _CachingPicklists(server)
    mods = _Modules()
    return SimpleNamespace(picklists=pl, modules=mods), pl, mods


def _values(client, name="Triage"):
    out = dispatch(client, "picklists", {"name": name})
    return sorted(v["itemValue"] for v in out["values"])


def test_a_replaced_value_is_seen_on_the_next_read():
    server = {"Triage": ["Triaged", "Open"]}
    client, _pl, _ = _client(server)
    assert _values(client) == ["Open", "Triaged"]
    # The value is replaced in the UI (another client); this client read before the edit.
    server["Triage"] = ["Open", "Triage Complete"]
    assert _values(client) == ["Open", "Triage Complete"]


def test_the_list_of_picklist_names_is_fresh_too():
    server = {"Triage": ["Open"]}
    client, pl, _ = _client(server)
    dispatch(client, "picklists", {})
    server["Severity"] = ["High"]
    out = dispatch(client, "picklists", {})
    assert "Severity" in out["picklists"]
    assert pl.clears >= 2


def test_resolve_drops_the_cache_before_it_answers():
    client, pl, _ = _client({"Triage": ["Open"]})
    dispatch(client, "picklists", {"name": "Triage", "value": "Open"})
    assert pl.clears >= 1


def test_describe_module_refetches_its_field_and_picklist_values():
    client, pl, mods = _client({"Triage": ["Open"]})
    dispatch(client, "describe_module", {"module": "alerts"})
    # the caches were just cleared, so pyfsr's describe reads the box without a forced refresh
    assert mods.calls == [{"module": "alerts", "refresh": False, "with_values": True}]
    assert mods.clears >= 1 and pl.clears >= 1


def test_within_the_ttl_reads_answer_from_the_cache(monkeypatch):
    monkeypatch.setenv("FSR_MCP_READ_TTL", "600")
    server = {"Triage": ["Open"]}
    client, pl, _ = _client(server)
    assert _values(client) == ["Open"]
    server["Triage"] = ["Open", "Closed"]  # changed outside the toolkit
    assert _values(client) == ["Open"]  # still the cached copy
    assert pl.clears == 1


def test_connector_execution_clears_whatever_the_age(monkeypatch):
    monkeypatch.setenv("FSR_MCP_READ_TTL", "600")
    client, pl, _ = _client({"Triage": ["Open"]})
    T._drop_live_read_caches(client)
    T._drop_live_read_caches(client, force=True)
    assert pl.clears == 2


def test_a_toolkit_write_expires_the_cache(monkeypatch):
    monkeypatch.setenv("FSR_MCP_READ_TTL", "600")
    server = {"Triage": ["Open"]}
    client, _pl, _ = _client(server)
    assert _values(client) == ["Open"]
    server["Triage"] = ["Open", "Closed"]
    T._expire_read_caches(client)  # what dispatch does after a picklist, module or connector write
    assert _values(client) == ["Closed", "Open"]


def test_module_cache_is_kept_until_the_box_publishes(monkeypatch):
    monkeypatch.setenv("FSR_MCP_READ_TTL", "600")
    monkeypatch.setattr(T, "_publish_seen", {})
    monkeypatch.setattr(T, "_PUBLISH_CHECK_SECONDS", 0.0)
    client, _pl, mods = _client({"Triage": ["Open"]})
    published = {"t": 100}
    client.modules_admin = SimpleNamespace(_last_publish_time=lambda: published["t"])
    T._drop_live_read_caches(client)  # first read: everything cleared
    T._drop_live_read_caches(client)
    assert mods.clears == 1  # no publish since: the module schemas are kept
    published["t"] = 200
    T._drop_live_read_caches(client)
    assert mods.clears == 2  # the box published: module schemas re-read


def test_module_cache_prefers_the_public_publish_read(monkeypatch):
    """Same invalidation driven through the public pyfsr name (last_publish_time);
    the private fallback keeps older pyfsr installs working."""
    monkeypatch.setenv("FSR_MCP_READ_TTL", "600")
    monkeypatch.setattr(T, "_publish_seen", {})
    monkeypatch.setattr(T, "_PUBLISH_CHECK_SECONDS", 0.0)
    client, _pl, mods = _client({"Triage": ["Open"]})
    published = {"t": 100}
    client.modules_admin = SimpleNamespace(last_publish_time=lambda: published["t"])
    T._drop_live_read_caches(client)  # first read: everything cleared
    T._drop_live_read_caches(client)
    assert mods.clears == 1  # no publish since: the module schemas are kept
    published["t"] = 200
    T._drop_live_read_caches(client)
    assert mods.clears == 2  # the public name drives the invalidation


def test_a_failed_connector_call_forgets_its_health(monkeypatch):
    monkeypatch.setattr(T, "_health", {})
    calls = []

    def healthcheck(name, config=None):
        calls.append(name)
        return {"status": "Available"}

    def execute(*a, **k):
        raise RuntimeError("connection refused")

    client = SimpleNamespace(base_url="https://box", connectors=SimpleNamespace(healthcheck=healthcheck, execute=execute))
    T.cached_healthcheck(client, "vt")
    T.cached_healthcheck(client, "vt")
    assert calls == ["vt"]  # second answer from the cache
    with pytest.raises(RuntimeError):
        T._execute_connector(client, "vt", "lookup_ip")
    T.cached_healthcheck(client, "vt")
    assert calls == ["vt", "vt"]  # checked live again after the failure


def test_module_and_field_return_that_fields_picklist_values():
    client, _pl, mods = _client({"Severity": ["High", "Low"]})
    mods.describe = lambda module, **k: {"fields": [{"name": "severity", "title": "Severity", "picklist_name": "Severity"}]}
    out = dispatch(client, "picklists", {"module": "alerts", "field": "severity"})
    assert sorted(v["itemValue"] for v in out["values"]) == ["High", "Low"]
