"""healthcheck_connector follows the configuration check with ONE read-only operation.

The configuration check alone only proves the configuration exists, so a configuration whose server does not
resolve still read "Available". The probe runs a read-only operation that needs no inputs and reports what it
returned; a failed read makes the verdict "unreachable" and keeps the config check's answer as config_status.
"""
from __future__ import annotations

from types import SimpleNamespace

from fsr_agentic_toolkit.verbs.tools import dispatch


class _Connectors:
    def __init__(self, ops, *, health="Available", read_result=None, read_error=None):
        self._ops = ops
        self._health = health
        self._read_result = read_result
        self._read_error = read_error
        self.executed: list[tuple[str, str]] = []

    def configurations(self, connector):
        return [SimpleNamespace(name="Default", config_id="uuid-default", default=True)]

    def healthcheck(self, connector, *, config=None, **kw):
        return {"status": self._health, "message": "ok", "config_id": config}

    def operations(self, connector):
        return list(self._ops)

    def execute(self, connector, operation, *, params=None, config=None, **kw):
        self.executed.append((operation, config))
        if self._read_error is not None:
            raise self._read_error
        return self._read_result


def _ok(data=None):
    return SimpleNamespace(ok=True, status="Success", message="", data=data)


def _failed(message):
    return SimpleNamespace(ok=False, status="failed", message=message, data=None)


GET_JOKE = {"operation": "get_joke", "annotation": "get_joke", "category": None, "parameters": []}
BLOCK = {"operation": "block_ip", "annotation": "block_ip", "category": None,
         "parameters": [{"name": "ip", "required": True}]}
SEARCH_NEEDS_INPUT = {"operation": "search_events", "annotation": None, "category": None,
                      "parameters": [{"name": "query", "required": True}]}


def _run(conn):
    return dispatch(SimpleNamespace(connectors=conn), "healthcheck_connector",
                    {"connector": "agentlab-dadjoke"})


def test_a_working_read_keeps_available_and_says_it_was_reachable():
    conn = _Connectors([GET_JOKE], read_result=_ok({"joke": "x"}))
    out = _run(conn)
    assert out["status"] == "Available"
    assert out["reachable"] is True
    assert out["read_check"] == {"performed": True, "operation": "get_joke", "reachable": True,
                                 "status": "Success"}
    assert conn.executed == [("get_joke", None)]


def test_an_unresolvable_server_is_unreachable_not_available():
    conn = _Connectors([GET_JOKE], read_error=RuntimeError("Failed to resolve dad-joke.example.invalid"))
    out = _run(conn)
    assert out["status"] == "unreachable"
    assert out["config_status"] == "Available"
    assert out["reachable"] is False
    assert "dad-joke.example.invalid" in out["message"]
    assert out["read_check"]["performed"] is True and out["read_check"]["reachable"] is False


def test_a_read_that_reports_failure_is_unreachable_too():
    conn = _Connectors([GET_JOKE], read_result=_failed("connection refused"))
    out = _run(conn)
    assert out["status"] == "unreachable"
    assert "connection refused" in out["message"]


def test_no_read_only_operation_says_only_the_configuration_was_checked():
    conn = _Connectors([BLOCK])
    out = _run(conn)
    assert out["status"] == "Available"
    assert out["read_check"]["performed"] is False
    assert "only the configuration was checked" in out["read_check"]["reason"]
    assert out["reachable"] is None
    assert conn.executed == [], "a write operation must never be run as a health probe"


def test_read_only_operations_that_need_inputs_are_not_guessed_at():
    conn = _Connectors([SEARCH_NEEDS_INPUT])
    out = _run(conn)
    assert out["read_check"]["performed"] is False
    assert "need inputs" in out["read_check"]["reason"]
    assert conn.executed == []


def test_a_read_only_operation_without_required_inputs_is_preferred_to_one_with_them():
    conn = _Connectors([SEARCH_NEEDS_INPUT, GET_JOKE], read_result=_ok({}))
    _run(conn)
    assert conn.executed == [("get_joke", None)]


def test_a_configuration_that_is_not_green_is_not_probed():
    conn = _Connectors([GET_JOKE], health="no-config", read_result=_ok({}))
    out = _run(conn)
    assert out["status"] == "no-config"
    assert out["read_check"]["performed"] is False
    assert conn.executed == []


def test_a_named_configuration_is_the_one_probed():
    conn = _Connectors([GET_JOKE], read_result=_ok({}))
    out = dispatch(SimpleNamespace(connectors=conn), "healthcheck_connector",
                   {"connector": "agentlab-dadjoke", "config": "Default"})
    assert out["checked_config"] == "Default"
    assert conn.executed == [("get_joke", "uuid-default")]


def test_a_connector_that_answers_the_probe_input_as_missing_is_reachable():
    """fortinet-fortiguard-ioc: the schema marks `indicator` optional, the connector answers the bare call with
    "IOC/ID Value not Provided". The server replied, so the configuration is green and the verdict is not unreachable."""
    op = {"operation": "get_selected_ioc_fields", "title": "Get Selected IOC Fields", "category": "investigation",
          "parameters": [{"name": "indicator", "type": "text", "required": False}]}
    conn = _Connectors([op], read_result=_failed("IOC/ID Value not Provided"))
    out = _run(conn)
    assert out["status"] == "Available" and out["reachable"] is True
    assert out["read_check"]["performed"] is True and out["read_check"]["reachable"] is None
    assert "refused for a missing or invalid input" in out["read_check"]["note"]


def test_a_refused_login_is_still_a_failed_read():
    op = {"operation": "get_selected_ioc_fields", "title": "Get Selected IOC Fields", "category": "investigation",
          "parameters": []}
    conn = _Connectors([op], read_result=_failed("401 Unauthorized: invalid API key"))
    out = _run(conn)
    assert out["status"] == "read_check_failed" and out["reachable"] is False
