"""Connector reads: a read that names a write-looking noun (quarantine_hosts) or starts a log search task runs
as a read; a real write is advertised as one. A required input left out is named before the box is called."""
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools as T
from fsr_agentic_toolkit.verbs.lookups import is_read_only_operation, unconditional_required


@pytest.mark.parametrize("name", ["get_quarantine_hosts", "start_and_fetch_bulk_device_logs",
                                  "start_log_search_request", "get_blocked_ip", "get_block_list"])
def test_reads_run_without_confirm(name):
    assert is_read_only_operation(name)[0] is True


@pytest.mark.parametrize("name,annotation", [
    ("block_ip", None),
    ("get_block_ip", None),
    ("start_and_run_scan", None),
    ("get_quarantine_hosts", "quarantine the host"),      # the annotation says to act, so it stays a write
    ("start_and_fetch_bulk_device_logs", "block the sender"),
    ("quarantine_host", None),
])
def test_writes_stay_gated(name, annotation):
    assert is_read_only_operation(name, annotation=annotation)[0] is False


def test_a_conditional_input_is_not_a_required_one():
    op = {"operation": "list_incidents", "parameters": [
        {"name": "adom_name", "required": True},
        {"name": "field", "required": True, "when": "sort-by = true"},
        {"name": "limit", "required": False}]}
    assert unconditional_required(op) == ["adom_name"]


class _Connectors:
    def __init__(self, ops):
        self.ops, self.executed = ops, []

    def operations(self, connector):
        return self.ops

    def execute(self, connector, operation, params=None, config=None):
        self.executed.append((operation, params))
        return {"status": "Success", "data": {"ok": True}}


OPS = [
    {"operation": "get_blocked_ip", "parameters": [{"name": "ip", "required": True, "type": "text"}]},
    {"operation": "get_quarantine_hosts", "parameters": []},
]


def test_a_missing_required_input_is_named_and_the_box_is_not_called():
    conn = _Connectors(OPS)
    out = T.dispatch(SimpleNamespace(connectors=conn), "run_connector_operation",
                     {"connector": "fortigate-firewall", "operation": "get_blocked_ip"})
    assert "needs ['ip'] in params" in out["error"]["message"]
    assert conn.executed == []


def test_the_required_input_given_runs_the_read():
    conn = _Connectors(OPS)
    out = T.dispatch(SimpleNamespace(connectors=conn), "run_connector_operation",
                     {"connector": "fortigate-firewall", "operation": "get_blocked_ip", "params": {"ip": "192.0.2.1"}})
    assert "error" not in out and conn.executed == [("get_blocked_ip", {"ip": "192.0.2.1"})]


def test_a_read_that_names_quarantine_runs_without_confirm():
    conn = _Connectors(OPS)
    out = T.dispatch(SimpleNamespace(connectors=conn), "run_connector_operation",
                     {"connector": "fortigate-firewall", "operation": "get_quarantine_hosts"})
    assert "error" not in out and conn.executed == [("get_quarantine_hosts", {})]


def test_a_lookup_with_a_missing_required_input_is_refused_before_the_box():
    conn = _Connectors(OPS)
    out = T.dispatch(SimpleNamespace(connectors=conn), "lookup_connector_operation",
                     {"connector": "fortigate-firewall", "operation": "get_blocked_ip"})
    assert "needs ['ip'] in params" in out["error"]["message"]
    assert conn.executed == []


def test_read_names_seen_on_a_box_classify_as_reads_and_writes_stay_writes():
    from fsr_agentic_toolkit.verbs.lookups import is_read_only_operation as ro
    for name in ("ioc_search", "threat_intel_search", "get_verdict_set", "predict", "domain_lookup"):
        assert ro(name)[0], name
    for name in ("train", "set_verdict", "add_to_set", "block_ip_search", "delete_search", "run_search",
                 "update_ioc_lookup", "submit_sample"):
        assert not ro(name)[0], name
