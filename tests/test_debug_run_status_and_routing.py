"""debug_playbook_run: a playbook NAME resolves to its latest failed run; a finished or awaiting run is
reported as what it is; a connector failure (auth, unreachable, missing config) routes to the connector
tools, never to repair_playbook; and a connector step that 'finished' with an HTTP 401 in its output is
surfaced."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fsr_playbooks.mcp_server import _shared

from fsr_agentic_toolkit.workflows import debug as D
from fsr_agentic_toolkit.workflows.run_view import classify_error, output_status_code


class _Playbooks:
    def __init__(self, runs, executions):
        self._runs = runs  # newest first: list of dicts with pk/status
        self._exec = executions  # pk -> full run record (with steps)
        self.history_calls = []

    def execution_history(self, *, playbook=None, playbook_uuid=None, limit=20, top_level_only=False):
        self.history_calls.append(playbook)
        return list(self._runs)[:limit]

    def get_execution(self, pk, *, step_detail=False):
        return dict(self._exec[str(pk)])

    def run_failure(self, pk):
        return None


def _client(runs, executions):
    return SimpleNamespace(playbooks=_Playbooks(runs, executions), manual_input=SimpleNamespace(
        pending_for_pk=lambda pk: [], list=lambda **k: [], retrieve=lambda i: None))


def _step(name, status, connector=None, operation=None, result=None):
    s = {"name": name, "status": status, "result": result or {}}
    if connector:
        s["args"] = {"connector": connector, "operation": operation, "config": "cfg-uuid-1"}
    return s


def _use(monkeypatch, client, diag):
    monkeypatch.setattr(_shared, "_live_client", lambda: client)
    monkeypatch.setattr(D, "_diagnose", diag)


def _no_library(playbook_or_id, yaml_text=None):
    return {"ok": False, "code": "no_failed_run_provider", "message": "bare library"}


# -- 2a: a name resolves to a run ----------------------------------------------
def test_name_resolves_to_the_latest_failed_run_not_the_latest_run(monkeypatch):
    runs = [{"pk": "9", "status": "finished"}, {"pk": "8", "status": "failed"}, {"pk": "7", "status": "failed"}]
    execs = {"8": {"status": "failed", "steps": [_step("Get Alert", "failed", "alerts-conn", "get",
                                                        {"Error message": "boom"})]}}
    client = _client(runs, execs)
    seen = []

    def diag(target, yaml_text=None):
        seen.append(target)
        return {"ok": True, "pb_execution": target, "run_status": "failed", "failing_step": "Get Alert",
                "error_message": "boom", "step_diagnostics": [], "hints": []}

    _use(monkeypatch, client, diag)
    r = D.debug_run("My Playbook")
    assert seen == ["8"], "the name must be read as its latest failed run"
    assert r.data["resolved"]["chosen"] == "latest failed run"
    assert "no_failed_run_provider" not in str(r.unknowns)


def test_name_without_runs_is_blocked_with_a_plain_reason(monkeypatch):
    _use(monkeypatch, _client([], {}), _no_library)
    r = D.debug_run("Never Run")
    assert r.status == "blocked"
    assert any("has no runs" in u for u in r.unknowns)


# -- 2b: finished and awaiting runs ----------------------------------------------
def test_finished_run_is_reported_as_finished_with_its_steps(monkeypatch):
    execs = {"5": {"status": "finished", "steps": [_step("Start", "finished"), _step("End", "finished")]}}
    _use(monkeypatch, _client([{"pk": "5", "status": "finished"}], execs), lambda t, y=None: {
        "ok": True, "pb_execution": "5", "run_status": "finished", "failing_step": None,
        "error_message": None, "step_diagnostics": [], "hints": []})
    r = D.debug_run("5")
    claims = " ".join(f.claim for f in r.findings)
    assert "The run finished (2 steps); no step is marked failed" in claims
    assert "connector operation or the platform" not in " ".join(r.unknowns)
    assert [s["name"] for s in r.data["steps"]] == ["Start", "End"]


def test_awaiting_run_names_the_waiting_step_and_the_input(monkeypatch):
    execs = {"6": {"status": "awaiting input", "steps": [
        _step("Start", "finished"), _step("Approve Block", "awaiting input")]}}
    client = _client([{"pk": "6", "status": "awaiting input"}], execs)
    client.manual_input = SimpleNamespace(
        pending_for_pk=lambda pk: [SimpleNamespace(id=31, title="Approve block?", assignment_type="user",
                                                    owner_details=None, created=None, is_approval=True)],
        list=lambda **k: [], retrieve=lambda i: SimpleNamespace(workflow=6, step_id=1, response_mapping=None,
                                                               owner_details=None))
    _use(monkeypatch, client, lambda t, y=None: {
        "ok": True, "pb_execution": "6", "run_status": "awaiting input", "failing_step": None,
        "error_message": None, "step_diagnostics": [], "hints": []})
    r = D.debug_run("6")
    claim = next(f.claim for f in r.findings if "awaiting input" in f.claim)
    assert "'Approve Block'" in claim and "input id 31" in claim
    assert any(n.action.startswith("answer_input(input_id=31") for n in r.next)


# -- 2c: connector errors route to the connector tools ------------------------
@pytest.mark.parametrize("error,cls", [
    ("CS-INTEGRATION-5: failed with status code 401 Unauthorized", "auth"),
    ("Invalid API key for the service", "auth"),
    ("HTTPSConnectionPool(host='x'): Max retries exceeded: Name or service not known", "unreachable"),
    ("connection timed out after 30 seconds", "unreachable"),
    ("Connector fortinet-fortiguard-threat-intelligence does not exists", "config"),
    ("configuration is missing the required field 'url'", "config"),
])
def test_classify_error(error, cls):
    assert classify_error(error) == cls


def test_classify_error_leaves_unknown_text_unclassified():
    assert classify_error("Invalid code snippet: Uses of ['ConnectionError'] is restricted") is None


def test_auth_failure_in_a_connector_step_routes_to_healthcheck_not_repair(monkeypatch):
    execs = {"7": {"status": "failed", "steps": [
        _step("Start", "finished"),
        _step("Get Alerts", "failed", "acme-conn", "list_alerts",
              {"Error message": "CS-INTEGRATION-5: 401 Unauthorized: invalid credentials"})]}}
    _use(monkeypatch, _client([{"pk": "7", "status": "failed"}], execs), lambda t, y=None: {
        "ok": True, "pb_execution": "7", "run_status": "failed", "failing_step": "Get Alerts",
        "error_message": "401 Unauthorized: invalid credentials", "step_diagnostics": [], "hints": []})
    r = D.debug_run("7")
    assert any("connector authentication" in f.claim for f in r.findings)
    actions = [n.action for n in r.next]
    assert any(a.startswith("healthcheck_connector(connector='acme-conn', config='cfg-uuid-1')") for a in actions)
    assert any(a.startswith("setup_connector(") and "config_id=" in a for a in actions)
    assert not any(a.startswith("repair_playbook") for a in actions)


def test_missing_connector_routes_to_setup(monkeypatch):
    execs = {"8": {"status": "failed", "steps": [
        _step("Get Reports", "failed", "fg-conn", "get", {"Error message": "Connector fg-conn does not exists"})]}}
    _use(monkeypatch, _client([{"pk": "8", "status": "failed"}], execs), lambda t, y=None: {
        "ok": True, "pb_execution": "8", "run_status": "failed", "failing_step": "Get Reports",
        "error_message": "Connector fg-conn does not exists", "step_diagnostics": [], "hints": []})
    r = D.debug_run("8")
    actions = [n.action for n in r.next]
    assert any(a.startswith("setup_connector(connector='fg-conn')") for a in actions)
    assert not any(a.startswith("repair_playbook") for a in actions)


def test_a_non_connector_failure_still_goes_to_repair(monkeypatch):
    execs = {"9": {"status": "failed", "steps": [_step("Set Value", "failed", None, None,
                                                       {"Error message": "KeyError: 'x'"})]}}
    _use(monkeypatch, _client([{"pk": "9", "status": "failed"}], execs), lambda t, y=None: {
        "ok": True, "pb_execution": "9", "run_status": "failed", "failing_step": "Set Value",
        "error_message": "KeyError: 'x'", "step_diagnostics": [], "hints": []})
    r = D.debug_run("9")
    assert any(n.action.startswith("repair_playbook") for n in r.next)


# -- 2d: a connector step that 'finished' with a 401 in its output --------------
def test_a_successful_step_with_a_401_in_its_output_is_surfaced(monkeypatch):
    execs = {"10": {"status": "finished", "steps": [
        _step("Fetch Feed", "finished", "feed-conn", "pull", {"data": {"status_code": 401, "message": "denied"}}),
        _step("Create Alerts", "finished")]}}
    _use(monkeypatch, _client([{"pk": "10", "status": "finished"}], execs), lambda t, y=None: {
        "ok": True, "pb_execution": "10", "run_status": "finished", "failing_step": None,
        "error_message": None, "step_diagnostics": [], "hints": []})
    r = D.debug_run("10")
    assert any("'Fetch Feed'" in f.claim and "HTTP 401" in f.claim for f in r.findings)
    assert any(n.action.startswith("healthcheck_connector(connector='feed-conn'") for n in r.next)
    row = next(s for s in r.data["steps"] if s["name"] == "Fetch Feed")
    assert row["status_code"] == 401 and row["connector"] == "feed-conn"


def test_output_status_code_reads_text_and_nested_outputs():
    assert output_status_code({"status": "finished", "result": {"data": {"status_code": 403}}}) == 403
    assert output_status_code({"status": "finished", "result": {"Error message": "failed with status code 401"}}) == 401
    assert output_status_code({"status": "finished", "result": {"data": {"status_code": 200}}}) is None


def test_a_finished_run_ignores_the_error_text_left_in_its_result(monkeypatch):
    """The box keeps an old error message in a finished run's result: it is not this run's failure."""
    execs = {"11": {"status": "finished", "steps": [_step("Start", "finished")]}}
    _use(monkeypatch, _client([{"pk": "11", "status": "finished"}], execs), lambda t, y=None: {
        "ok": True, "pb_execution": "11", "run_status": "finished", "failing_step": None,
        "error_message": "--truncated--", "step_diagnostics": [], "hints": []})
    r = D.debug_run("11")
    # "partial": the stub client has no run_env, so the re-render reports it could not run (an unknown).
    assert r.status in ("answered", "partial")
    assert not any("--truncated--" in e.excerpt for e in r.evidence.values())


def test_get_playbook_run_puts_the_step_digest_first_and_drops_raw_steps(monkeypatch):
    from fsr_agentic_toolkit.verbs.tools import _h_get_playbook_run

    big = "x" * 5000
    execs = {"12": {"status": "failed", "name": "P", "steps": [
        _step("Fetch", "finished", "feed-conn", "pull", {"data": {"status_code": 401, "blob": big}})]}}
    client = _client([], execs)
    out = _h_get_playbook_run(client, run_pk="12")
    assert next(iter(out)) == "step_digest"
    assert out["step_digest"][0]["status_code"] == 401
    assert "steps" not in out and big not in str(out)
    assert out["name"] == "P"


def test_repair_does_not_offer_a_hand_edit_for_a_connector_failure(monkeypatch):
    from fsr_agentic_toolkit.workflows import repair

    execs = {"13": {"status": "failed", "steps": [
        _step("Get Reports", "failed", "fg-conn", "get", {"Error message": "Connector fg-conn does not exists"})]}}
    _use(monkeypatch, _client([{"pk": "13", "status": "failed"}], execs), lambda t, y=None: {
        "ok": True, "pb_execution": "13", "run_status": "failed", "failing_step": "Get Reports",
        "error_message": "Connector fg-conn does not exists", "step_diagnostics": [], "hints": []})
    debug = D.debug_run("13")
    out = repair.repair_playbook(debug.id, "collection: X\nplaybooks: []\n")
    assert out.status == "blocked"
    assert not any("hand edit" in f.claim for f in out.findings)
    assert any("connector failure" in u for u in out.unknowns)
