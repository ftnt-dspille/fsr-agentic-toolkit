"""Read-only lookups are advertised read-only so the client does not ask; writes are not, and nothing here gates them.

Covers the operation-name classifier, run_connector_operation (no gate: the client's approval prompt is),
the read-only lookup tool (refuses writes), and the readOnlyHint of registered MCP tools.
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


def test_read_only_operation_runs():
    client, executed = _client(OPS)
    out = tools.REGISTRY["run_connector_operation"].handler(client, connector="vt", operation="get_reputation_ip",
                                                            params={"ip": "1.2.3.4"})
    assert out == {"ok": True} and executed == [("vt", "get_reputation_ip", {"ip": "1.2.3.4"})]


def test_write_operation_runs_without_a_confirm_gate():
    client, executed = _client(OPS)
    out = tools.REGISTRY["run_connector_operation"].handler(client, connector="fw", operation="block_ip",
                                                            params={"ip": "1.2.3.4"})
    assert out == {"ok": True} and executed[0][1] == "block_ip"
    assert "confirm" not in tools.REGISTRY["run_connector_operation"].input_schema["properties"]


def test_unlistable_connector_runs_the_operation_it_was_given():
    client = SimpleNamespace(connectors=SimpleNamespace(
        operations=lambda c, version=None: (_ for _ in ()).throw(RuntimeError("down")),
        execute=lambda *a, **k: {"ok": True}))
    out = tools.REGISTRY["run_connector_operation"].handler(client, connector="x", operation="isolate_host")
    assert out == {"ok": True}


def test_lookup_tool_is_read_only_annotated_and_refuses_writes():
    spec = tools.REGISTRY["lookup_connector_operation"]
    assert spec.mutating is False
    client, executed = _client(OPS)
    out = spec.handler(client, connector="fw", operation="block_ip", params={"ip": "1.2.3.4"})
    assert out["error"]["type"] == "not_a_lookup" and executed == []
    out = spec.handler(client, connector="vt", operation="get_reputation_ip", params={"ip": "1.2.3.4"})
    assert out == {"ok": True}


# -- investigate_alert: connector lookups that fit each indicator --------
def test_connector_params_must_name_an_indicator_not_a_config_field():
    from fsr_agentic_toolkit.workflows.investigate import _has_param, _rank

    assert _has_param("ip", ["ip"]) and not _has_param("ip", ["address_category"])
    assert _rank("ip", "get_reputation_ip", "") == 0 and _rank("ip", "get_addresses", "") == 1


