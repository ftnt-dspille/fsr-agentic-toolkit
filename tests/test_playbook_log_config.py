"""Playbook step logs: a failed run with no step error names the box's log level, and set_playbook_log_config
keeps step errors (failed_workflow), only the settings named, read back.

The box stores a step's error text only at DEBUG; with debug, failed_workflow and allow_pb_to_override all off a
failed run has no error. The check runs only for that case, and the three causes are told apart."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fsr_playbooks.mcp_server import _shared

from fsr_agentic_toolkit.workflow_tools import _set_log_config_tool
from fsr_agentic_toolkit.workflows import debug as D
from fsr_agentic_toolkit.workflows import log_config as L
from fsr_agentic_toolkit.workflows.result import WorkflowRun


def _cfg(debug=False, failed=False, allow=False):
    return SimpleNamespace(debug=debug, failed_workflow=failed, allow_pb_to_override=allow)


class _Settings:
    """A box's workflow_log_config: get and the typed setter, with the same keyword names as pyfsr."""

    def __init__(self, debug=False, failed=False, allow=False):
        self.state = {"debug": debug, "failed_workflow": failed, "allow_pb_to_override": allow}
        self.writes = []

    def get_playbook_log_config(self):
        return _cfg(
            debug=self.state["debug"], failed=self.state["failed_workflow"], allow=self.state["allow_pb_to_override"]
        )

    def set_playbook_log_config(self, *, debug=None, failed_runs=None, allow_playbook_override=None):
        named = {"debug": debug, "failed_workflow": failed_runs, "allow_pb_to_override": allow_playbook_override}
        changed = {k: v for k, v in named.items() if v is not None}
        self.writes.append(changed)
        self.state.update(changed)
        return self.get_playbook_log_config()


class _Playbooks:
    def __init__(self, runs):
        self._runs = runs  # pk -> full run record

    def get_execution(self, pk, *, step_detail=False):
        return dict(self._runs[str(pk)])

    def get_definition(self, name, *, relationships=True):
        return {"name": name}


def _client(settings, runs=None):
    return SimpleNamespace(system_settings=settings, playbooks=_Playbooks(runs or {}))


def _failed_step(name="Tag Alert", result=None):
    return {"name": name, "status": "failed", "result": result or {}}


# -- the three causes -----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "cfg, playbook_debug, code",
    [
        (_cfg(), None, "failed_run_logs_info"),  # failed-run DEBUG off
        (_cfg(), True, "playbook_debug_ignored"),  # debug: true in the playbook, override off
        (_cfg(failed=True), None, "logs_on_still_empty"),  # failed-run DEBUG on, still nothing
        (_cfg(debug=True), None, "logs_on_still_empty"),  # DEBUG for everything
        (_cfg(allow=True), True, "failed_run_logs_info"),  # override on but the playbook has no debug flag
    ],
)
def test_classify_tells_the_causes_apart(cfg, playbook_debug, code):
    got, claim = L.classify(cfg, playbook_debug)
    assert got == code
    assert "workflow_log_config" in claim or "playbook sets debug" in claim


def test_classify_names_the_ignored_playbook_debug_flag():
    _, claim = L.classify(_cfg(), True)
    assert "allow_pb_to_override is off" in claim and "INFO" in claim


def test_classify_does_not_blame_settings_when_they_are_on():
    code, claim = L.classify(_cfg(failed=True), None)
    assert code == "logs_on_still_empty" and "settings do not explain it" in claim


def test_no_step_text_detection():
    assert L.run_has_no_step_text([_failed_step()])
    assert not L.run_has_no_step_text([_failed_step(result={"Error message": "No filter named 'lenght'"})])
    assert L.run_has_no_step_text([{"name": "ok", "status": "finished", "result": {"a": 1}}, _failed_step()])
    assert not L.run_has_no_step_text([{"name": "s", "status": "failed", "result": {"output": "x"}}])


# -- debug_playbook_run ---------------------------------------------------------------------------------------
def _debug_env(monkeypatch, settings, steps, *, run_error=None):
    run_record = {"pk": "8", "status": "failed", "steps": steps}
    client = _client(settings, {"8": run_record})
    monkeypatch.setattr(_shared, "_live_client", lambda: client)
    monkeypatch.setattr(
        D,
        "_diagnose",
        lambda p, y: {
            "ok": True,
            "pb_execution": "8",
            "playbook_name": "Tag Agent Lab Alerts",
            "run_status": "failed",
            "failing_step": "Tag Alert",
            "error_message": run_error,
            "step_diagnostics": [],
            "hints": [],
        },
    )
    return client


def test_debug_run_names_the_log_setting_for_a_failed_run_with_no_step_text(monkeypatch):
    settings = _Settings()
    _debug_env(monkeypatch, settings, [_failed_step()])
    r = D.debug_run("8")
    claims = [f.claim for f in r.findings]
    assert any("step logs are empty because the box logs playbooks at INFO" in c for c in claims)
    assert any("workflow_log_config debug=false failed_workflow=false allow_pb_to_override=false" in c for c in claims)
    assert not any("platform" in u for u in r.unknowns)  # the settings are the cause; no platform guess
    assert any(n.action == L.FIX_CALL and n.tier == 2 for n in r.next)


def test_debug_run_reports_the_playbook_debug_flag_is_ignored(monkeypatch):
    settings = _Settings()
    _debug_env(monkeypatch, settings, [_failed_step()])
    monkeypatch.setattr(L, "playbook_debug", lambda client, playbook, yaml_text=None: True)
    r = D.debug_run("8")
    assert any("allow_pb_to_override is off" in f.claim for f in r.findings)
    assert any(n.action == L.OVERRIDE_CALL for n in r.next)


def test_debug_run_with_step_text_never_reads_the_settings(monkeypatch):
    settings = _Settings()
    _debug_env(monkeypatch, settings, [_failed_step(result={"Error message": "No filter named 'lenght'"})])
    monkeypatch.setattr(settings, "get_playbook_log_config", lambda: (_ for _ in ()).throw(AssertionError("read")))
    r = D.debug_run("8")
    assert any("failed at step 'Tag Alert'" in f.claim for f in r.findings)
    assert not any(n.action == L.FIX_CALL for n in r.next)


def test_debug_run_with_a_run_error_is_not_read_as_hidden_logs(monkeypatch):
    settings = _Settings()
    _debug_env(monkeypatch, settings, [_failed_step()], run_error="404 Not Found")
    r = D.debug_run("8")
    assert not any("workflow_log_config" in f.claim for f in r.findings)


def test_unreadable_settings_are_reported_as_unknown(monkeypatch):
    class Broken(_Settings):
        def get_playbook_log_config(self):
            raise RuntimeError("403 Forbidden")

    _debug_env(monkeypatch, Broken(), [_failed_step()])
    r = D.debug_run("8")
    assert any("could not be read" in u and "403" in u for u in r.unknowns)


# -- get_playbook_run and the wait tools (one shared run read) ----------------------------------------------
def test_run_read_reports_log_config_for_a_failed_run_with_no_step_text():
    from fsr_agentic_toolkit.verbs.tools import _run_detail

    settings = _Settings(failed=False)
    client = _client(settings, {"8": {"pk": "8", "status": "failed", "steps": [_failed_step()]}})
    out = _run_detail(client, "8")
    assert out["log_config"]["code"] == "failed_run_logs_info"
    assert out["log_config"]["fix"] == L.FIX_CALL
    assert out["log_config"]["settings"]["failed_workflow"] is False


def test_run_read_without_failure_has_no_log_config():
    from fsr_agentic_toolkit.verbs.tools import _run_detail

    client = _client(
        _Settings(),
        {"8": {"pk": "8", "status": "finished", "steps": [{"name": "ok", "status": "finished", "result": {"a": 1}}]}},
    )
    assert "log_config" not in _run_detail(client, "8")


# -- survey_box: one read, shown in the box summary --------------------------------------------------------
def test_survey_box_shows_the_log_level_and_offers_the_fix():
    from fsr_agentic_toolkit.workflows.orient import _box_context

    client = SimpleNamespace(system_settings=_Settings(), version=lambda: "8.0.1")
    client.ai = SimpleNamespace(features_enabled=lambda: False, list_mcp_servers=list)
    run = WorkflowRun("survey_box")
    _box_context(client, run)
    assert run.data["box"]["playbook_logs"].startswith("debug=false, failed_workflow=false")
    assert any(n.action == L.FIX_CALL for n in run._next)


# -- set_playbook_log_config --------------------------------------------------------------------------------
def test_set_defaults_to_failed_runs_only_and_reads_back(monkeypatch):
    settings = _Settings(debug=False, failed=False, allow=False)
    client = _client(settings)
    monkeypatch.setattr(_shared, "_live_client", lambda: client)
    out = _set_log_config_tool(client)
    assert settings.writes == [{"failed_workflow": True}]  # nothing else touched
    assert settings.state == {"debug": False, "failed_workflow": True, "allow_pb_to_override": False}
    assert out["status"] == "answered" and out["data"]["after"]["failed_workflow"] is True
    assert out["data"]["before"]["failed_workflow"] is False


def test_set_never_turns_on_global_debug_unless_named(monkeypatch):
    settings = _Settings()
    monkeypatch.setattr(_shared, "_live_client", lambda: _client(settings))
    _set_log_config_tool(_client(settings), allow_playbook_override=True)
    assert settings.writes == [{"allow_pb_to_override": True}]
    assert settings.state["debug"] is False


def test_set_debug_only_when_named(monkeypatch):
    settings = _Settings()
    monkeypatch.setattr(_shared, "_live_client", lambda: _client(settings))
    _set_log_config_tool(_client(settings), debug=True)
    assert settings.state["debug"] is True and settings.writes == [{"debug": True}]


def test_set_reports_partial_when_the_value_does_not_stick(monkeypatch):
    class Stubborn(_Settings):
        def set_playbook_log_config(self, **kw):
            return self.get_playbook_log_config()  # accepts the write, keeps the old value

    settings = Stubborn()
    client = _client(settings)
    monkeypatch.setattr(_shared, "_live_client", lambda: client)
    out = _set_log_config_tool(client)
    assert out["status"] == "partial"
    assert any("did not stick" in u for u in out["unknowns"])


def test_set_is_a_tier_two_write():
    from fsr_agentic_toolkit.workflow_tools import WORKFLOW_TIERS

    assert WORKFLOW_TIERS["set_playbook_log_config"] == 2
