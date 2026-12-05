"""Read-only lookups run without confirm; anything that changes something needs confirm=true.

Covers the operation-name classifier, run_connector_operation's confirm gate, the read-only
lookup tool, and the registered-MCP gate on the server's readOnlyHint.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.verbs.lookups import is_read_only_operation, mcp_tool_read_only


@pytest.mark.parametrize("name", [
    "get_reputation_ip", "search_events", "lookup_hash", "list_collectors", "query_incidents",
    "check_domain", "fetch_report", "describe_host", "get_incident_severities",
])
def test_read_verbs_are_read_only(name):
    assert is_read_only_operation(name)[0] is True


@pytest.mark.parametrize("name", [
    "block_ip", "isolate_collector", "quarantine_file", "create_ticket", "update_incident",
    "delete_rule", "get_and_block_ip", "run_script", "ip_reputation", "", None,
])
def test_writes_and_unclear_names_are_not_read_only(name):
    assert is_read_only_operation(name)[0] is False


def test_response_category_wins_over_a_read_name():
    ok, why = is_read_only_operation("get_host_state", category="Containment")
    assert ok is False and "response action" in why


def test_annotation_is_checked_too():
    assert is_read_only_operation("get_status", annotation="isolate_host")[0] is False


def test_mcp_read_only_hint_from_dict_and_model():
    assert mcp_tool_read_only({"name": "t", "annotations": {"readOnlyHint": True}}) is True
    assert mcp_tool_read_only(SimpleNamespace(annotations=SimpleNamespace(readOnlyHint=False))) is False
    assert mcp_tool_read_only(SimpleNamespace(name="t")) is None


class _Ops:
    def __init__(self, ops, executed):
        self._ops = ops
        self._executed = executed

    def operations(self, connector, version=None):
        return self._ops

    def execute(self, connector, operation, params=None, config=None):
        self._executed.append((connector, operation, params))
        return {"ok": True}


def _client(ops=None):
    executed: list = []
    listed = [SimpleNamespace(operation=o[0], annotation=None, category=o[1]) for o in (ops or [])]
    return SimpleNamespace(connectors=_Ops(listed, executed)), executed


OPS = [("get_reputation_ip", "investigation"), ("block_ip", "containment"), ("search_events", "investigation")]


def test_read_only_operation_runs_without_confirm():
    client, executed = _client(OPS)
    out = tools.REGISTRY["run_connector_operation"].handler(client, connector="vt", operation="get_reputation_ip",
                                                            params={"ip": "1.2.3.4"})
    assert out == {"ok": True} and executed == [("vt", "get_reputation_ip", {"ip": "1.2.3.4"})]


def test_write_operation_needs_confirm():
    client, executed = _client(OPS)
    out = tools.REGISTRY["run_connector_operation"].handler(client, connector="fw", operation="block_ip",
                                                            params={"ip": "1.2.3.4"})
    assert out["error"]["type"] == "confirmation_required" and executed == []


def test_write_operation_runs_with_confirm():
    client, executed = _client(OPS)
    out = tools.REGISTRY["run_connector_operation"].handler(client, connector="fw", operation="block_ip",
                                                            params={"ip": "1.2.3.4"}, confirm=True)
    assert out == {"ok": True} and executed[0][1] == "block_ip"


def test_unlistable_connector_treats_operation_by_name_and_refuses_unknown_writes():
    client = SimpleNamespace(connectors=SimpleNamespace(
        operations=lambda c, version=None: (_ for _ in ()).throw(RuntimeError("down")),
        execute=lambda *a, **k: {"ok": True}))
    out = tools.REGISTRY["run_connector_operation"].handler(client, connector="x", operation="isolate_host")
    assert out["error"]["type"] == "confirmation_required"


def test_lookup_tool_is_read_only_annotated_and_refuses_writes():
    spec = tools.REGISTRY["lookup_connector_operation"]
    assert spec.mutating is False
    client, executed = _client(OPS)
    out = spec.handler(client, connector="fw", operation="block_ip", params={"ip": "1.2.3.4"})
    assert out["error"]["type"] == "not_a_lookup" and executed == []
    out = spec.handler(client, connector="vt", operation="get_reputation_ip", params={"ip": "1.2.3.4"})
    assert out == {"ok": True}


class _MCP:
    def __init__(self, tools_):
        self._tools = tools_
        self.calls: list = []

    def list_registered_tools(self, server, token=None):
        if self._tools is None:
            raise RuntimeError("unreachable")
        return self._tools

    def call_registered_tool(self, server, tool, arguments, token=None):
        self.calls.append(tool)
        return SimpleNamespace(ok=True, status="success", result="done", error=None)


def _mcp_tool(name, ro):
    ann = None if ro is None else SimpleNamespace(readOnlyHint=ro)
    return SimpleNamespace(name=name, description="", annotations=ann)


def test_mcp_read_only_tool_runs_without_confirm():
    c = SimpleNamespace(ai=_MCP([_mcp_tool("lookup", True)]))
    out = tools.REGISTRY["call_registered_mcp_tool"].handler(c, server="s", tool="lookup")
    assert out["ok"] is True and c.ai.calls == ["lookup"]


def test_mcp_tool_without_read_only_hint_needs_confirm():
    c = SimpleNamespace(ai=_MCP([_mcp_tool("isolate", False), _mcp_tool("maybe", None)]))
    for name in ("isolate", "maybe"):
        out = tools.REGISTRY["call_registered_mcp_tool"].handler(c, server="s", tool=name)
        assert out["error"]["type"] == "confirmation_required"
    assert c.ai.calls == []


def test_unlistable_mcp_server_needs_confirm_and_runs_with_it():
    c = SimpleNamespace(ai=_MCP(None))
    assert tools.REGISTRY["call_registered_mcp_tool"].handler(c, server="s", tool="t")["error"]["type"] == \
        "confirmation_required"
    assert tools.REGISTRY["call_registered_mcp_tool"].handler(c, server="s", tool="t", confirm=True)["ok"] is True


# -- investigate_alert: which registered MCP tools fit each indicator --------
def test_investigate_alert_names_the_mcp_tools_that_fit_an_indicator():
    from fsr_agentic_toolkit.workflows.investigate import _mcp_candidates

    inventory = [
        {"server": "fortisiem", "tools": [
            {"name": "search_events", "description": "Search SIEM events for a host", "read_only": True},
            {"name": "unrelated", "description": "Something else", "read_only": True}]},
        {"server": "intel", "tools": [
            {"name": "ip_reputation", "description": "Reputation of an IP address", "read_only": None}]},
    ]
    host = _mcp_candidates("host", inventory)
    assert [c["tool"] for c in host] == ["search_events"]
    assert _mcp_candidates("ip", inventory)[0] == {"server": "intel", "tool": "ip_reputation", "read_only": None,
                                                   "params": []}
    assert _mcp_candidates("hash", inventory) == []
    # a tool that takes an indicator parameter fits even when its name says nothing about the kind
    by_param = [{"server": "s", "tools": [{"name": "fetch", "description": "x", "read_only": True,
                                           "params": ["sha256"]}]}]
    assert _mcp_candidates("hash", by_param)[0]["tool"] == "fetch"


def test_connector_params_must_name_an_indicator_not_a_config_field():
    from fsr_agentic_toolkit.workflows.investigate import _has_param, _rank

    assert _has_param("ip", ["ip"]) and not _has_param("ip", ["address_category"])
    assert _rank("ip", "get_reputation_ip", "") == 0 and _rank("ip", "get_addresses", "") == 1


def test_investigate_alert_reports_a_gap_when_no_mcp_server_is_registered(monkeypatch):
    import fsr_playbooks.mcp_server.tools_connector_discovery as disc
    import fsr_playbooks.mcp_server.tools_triage as tri

    from fsr_agentic_toolkit.workflows import investigate as inv

    monkeypatch.setattr(tri, "get_record", lambda iri: {"ok": True, "record": {"sourceIp": "1.2.3.4"}})
    monkeypatch.setattr(disc, "find_enrichment_actions", lambda target_type, probe: {"actions": []})
    out = inv.investigate_alert("/api/3/alerts/11111111-2222-3333-4444-555555555555", mcp_inventory=[])
    assert any("no registered MCP servers" in u for u in out.unknowns)
    assert any("no configured, healthy connector lookup for ip" in u for u in out.unknowns)
