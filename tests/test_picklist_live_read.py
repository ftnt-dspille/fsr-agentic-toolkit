"""The picklists and describe_module reads return the box's current values, not a copy from an earlier call.

pyfsr caches picklist values in-process for the client's lifetime. The MCP server keeps one client alive, so a
value deleted in the UI still read as present and a new one stayed missing until restart. The handlers drop those
caches before reading.
"""
from __future__ import annotations

from types import SimpleNamespace

from fsr_agentic_toolkit.verbs.tools import dispatch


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
    assert mods.calls == [{"module": "alerts", "refresh": True, "with_values": True}]
    assert mods.clears >= 1 and pl.clears >= 1
