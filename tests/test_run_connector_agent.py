"""run_connector_operation / lookup_connector_operation on an agent-bound configuration.

pyfsr's execute() runs an agent-bound configuration through a temporary playbook and reports where it ran.
These tests fake that client result: the tool must pass agent= through, keep the hub call unchanged, and say
on the result which agent ran it and that the temporary playbook was removed.
"""

from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools

OPS = [("get_blocked_ip", "investigation"), ("block_ip_new", "containment")]


class _Connectors:
    def __init__(self, result=None, raise_on_agent=False):
        self.calls = []
        self._result = result
        self._raise_on_agent = raise_on_agent

    def operations(self, connector, version=None):
        return [SimpleNamespace(operation=o, annotation=None, category=c) for o, c in OPS]

    def execute(self, connector, operation, params=None, config=None, agent=None):
        self.calls.append(
            {"connector": connector, "operation": operation, "params": params, "config": config, "agent": agent}
        )
        return self._result if self._result is not None else {"status": "Success", "data": {"hub": True}}


class _LegacyConnectors(_Connectors):
    """A client whose execute() predates the agent= keyword."""

    def execute(self, connector, operation, params=None, config=None):
        self.calls.append({"connector": connector, "operation": operation, "params": params, "config": config})
        return {"status": "Success", "data": {"hub": True}}


def _agent_result(removed=True):
    return {
        "status": "Success",
        "message": "",
        "operation": None,
        "data": {"result": [{"name": "banned", "results": []}]},
        "agent": "svc01-dm-edge",
        "agent_id": "52cef3816be95649d046c351269a599c",
        "via_playbook": "pyfsr-agent-exec-8e28048d9278",
        "run_pk": "1898885",
        "playbook_removed": removed,
    }


def _client(connectors):
    return SimpleNamespace(connectors=connectors, picklists=None, modules=None)


def test_run_passes_agent_through_and_reports_where_it_ran():
    conn = _Connectors(_agent_result())
    out = tools.REGISTRY["run_connector_operation"].handler(
        _client(conn),
        connector="fortigate-firewall",
        operation="get_blocked_ip",
        params={"vdom": "", "method": "Quarantine Based"},
        config="FGT_DunderMifflin",
        agent="svc01-dm-edge",
    )
    assert conn.calls[0]["agent"] == "svc01-dm-edge"
    assert conn.calls[0]["config"] == "FGT_DunderMifflin"
    assert out["data"] == {"result": [{"name": "banned", "results": []}]}
    assert out["agent"] == "svc01-dm-edge"
    assert out["via_playbook"] == "pyfsr-agent-exec-8e28048d9278"
    assert out["playbook_removed"] is True
    assert "svc01-dm-edge" in out["note"]
    assert "pyfsr-agent-exec-8e28048d9278" in out["note"]
    assert "removed" in out["note"]


def test_run_warns_when_the_temporary_playbook_could_not_be_confirmed_removed():
    conn = _Connectors(_agent_result(removed=False))
    out = tools.REGISTRY["run_connector_operation"].handler(
        _client(conn), connector="fortigate-firewall", operation="get_blocked_ip", agent="svc01-dm-edge"
    )
    assert "WARNING" in out["note"]
    assert "pyfsr-agent-exec-8e28048d9278" in out["note"]


def test_agent_bound_config_without_agent_arg_still_runs_through_the_playbook_path():
    # config alone is enough: pyfsr detects the agent-bound configuration; the tool passes config through
    conn = _Connectors(_agent_result())
    out = tools.REGISTRY["run_connector_operation"].handler(
        _client(conn), connector="fortigate-firewall", operation="get_blocked_ip", config="FGT_DunderMifflin"
    )
    assert conn.calls[0]["agent"] is None
    assert out["via_playbook"] == "pyfsr-agent-exec-8e28048d9278"


def test_hub_run_keeps_the_direct_result_and_adds_no_note():
    conn = _Connectors()
    out = tools.REGISTRY["run_connector_operation"].handler(
        _client(conn), connector="virustotal", operation="get_blocked_ip", params={"ip": "8.8.8.8"}
    )
    assert conn.calls[0]["agent"] is None
    assert out == {"status": "Success", "data": {"hub": True}}


def test_legacy_execute_without_agent_keyword_still_works_on_the_hub():
    conn = _LegacyConnectors()
    out = tools.REGISTRY["run_connector_operation"].handler(
        _client(conn), connector="virustotal", operation="get_blocked_ip", params={"ip": "8.8.8.8"}
    )
    assert out == {"status": "Success", "data": {"hub": True}}


def test_legacy_execute_with_agent_would_fail_loudly_not_silently():
    conn = _LegacyConnectors()
    with pytest.raises(TypeError):
        tools.REGISTRY["run_connector_operation"].handler(
            _client(conn), connector="virustotal", operation="get_blocked_ip", agent="svc01-dm-edge"
        )


def test_lookup_passes_agent_through_for_a_read_only_operation():
    conn = _Connectors(_agent_result())
    out = tools.REGISTRY["lookup_connector_operation"].handler(
        _client(conn),
        connector="fortigate-firewall",
        operation="get_blocked_ip",
        config="FGT_DunderMifflin",
        agent="svc01-dm-edge",
    )
    assert conn.calls[0]["agent"] == "svc01-dm-edge"
    assert out["agent"] == "svc01-dm-edge"
    assert "note" in out


def test_lookup_still_refuses_a_write_on_an_agent():
    conn = _Connectors(_agent_result())
    out = tools.REGISTRY["lookup_connector_operation"].handler(
        _client(conn), connector="fortigate-firewall", operation="block_ip_new", agent="svc01-dm-edge"
    )
    assert out["error"]["type"] == "not_a_lookup"
    assert conn.calls == []


def test_tool_schemas_advertise_agent_and_say_so_in_the_description():
    for name in ("run_connector_operation", "lookup_connector_operation"):
        spec = tools.REGISTRY[name]
        assert "agent" in spec.input_schema["properties"], name
        assert spec.input_schema["properties"]["agent"]["type"] == "string"
        assert "temporary playbook" in spec.description, name
        assert "fire-and-forget" not in spec.description, name
