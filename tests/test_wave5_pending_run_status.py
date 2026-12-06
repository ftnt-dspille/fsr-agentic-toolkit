"""list_pending_inputs on a run with nothing to answer (finished, terminated, unknown): an empty list and the
run's status, never the raw 400 the box returns for a run pk its ``workflow`` filter does not list."""
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import diagnosis_tools as D


class _Resp:
    def __init__(self, code, text):
        self.status_code = code
        self.text = text


class _Http(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.response = _Resp(code, text)


BAD_CHOICE = _Http(400, '{"workflow":["Select a valid choice. That choice is not one of the available choices."]}')


def _client(execution=None, execution_exc=None):
    def get_execution(pk, **kw):
        if execution_exc is not None:
            raise execution_exc
        return execution

    return SimpleNamespace(playbooks=SimpleNamespace(get_execution=get_execution))


def test_a_finished_run_with_nothing_waiting_is_an_empty_list_with_its_status(monkeypatch):
    monkeypatch.setattr(D, "pending_inputs", lambda client, **kw: [])
    out = D._h_list_pending_inputs(_client({"status": "finished"}), run="25559")
    assert out["inputs"] == [] and out["count"] == 0
    assert out["run"] == "25559" and out["run_status"] == "finished"
    assert "no manual input is waiting" in out["note"]


def test_a_terminated_run_whose_filter_answers_400_is_an_empty_list_not_an_error(monkeypatch):
    def refused(client, **kw):
        raise BAD_CHOICE

    monkeypatch.setattr(D, "pending_inputs", refused)
    out = D._h_list_pending_inputs(_client({"status": "terminated"}), run="25560")
    assert out["inputs"] == [] and out["count"] == 0
    assert out["run_status"] == "terminated"
    assert "terminated" in out["note"]


def test_a_pk_the_box_does_not_know_says_not_found(monkeypatch):
    def refused(client, **kw):
        raise BAD_CHOICE

    monkeypatch.setattr(D, "pending_inputs", refused)
    out = D._h_list_pending_inputs(_client(execution_exc=_Http(404, "no run")), run="999999999")
    assert out["inputs"] == [] and out["run_status"] == "not found" and out["run"] == "999999999"
    assert "not readable on this box" in out["note"]


def test_other_errors_on_a_run_still_raise(monkeypatch):
    def broken(client, **kw):
        raise _Http(500, "server error")

    monkeypatch.setattr(D, "pending_inputs", broken)
    with pytest.raises(_Http):
        D._h_list_pending_inputs(_client({"status": "finished"}), run="25559")


def test_a_run_with_a_waiting_input_returns_the_rows_and_its_status(monkeypatch):
    row = {"input_id": 31, "run": "25561", "title": "Approve?"}
    monkeypatch.setattr(D, "pending_inputs", lambda client, **kw: [row])
    out = D._h_list_pending_inputs(_client({"status": "awaiting input"}), run="25561")
    assert out["inputs"] == [row] and out["count"] == 1 and out["run_status"] == "awaiting input"
    assert "note" not in out


def test_a_task_id_resolves_to_its_top_level_run_pk_before_the_lookup(monkeypatch):
    task = "a16b4e0f-cb6a-4b1f-9ccb-fe132884391f"
    seen = []
    monkeypatch.setattr(D, "pending_inputs", lambda client, run_pk=None, **kw: seen.append(run_pk) or [])
    client = _client({"status": "finished"})
    client.playbooks.log_list = lambda task_id=None, limit=None: {"hydra:member": [
        {"@id": "/wf/api/workflows/25559/", "parent_wf": "/wf/api/workflows/25500/"},
        {"@id": "/wf/api/workflows/25500/"}]}
    out = D._h_list_pending_inputs(client, run=task)
    assert seen == ["25500"], "the top-level run (no parent_wf) is the one that is asked"
    assert out["run"] == "25500" and out["task_id"] == task and out["run_status"] == "finished"


def test_a_task_id_the_log_cannot_resolve_is_not_found(monkeypatch):
    monkeypatch.setattr(D, "pending_inputs", lambda client, **kw: [])
    client = _client({"status": "finished"})
    client.playbooks.log_list = lambda task_id=None, limit=None: {"hydra:member": []}
    out = D._h_list_pending_inputs(client, run="a16b4e0f-cb6a-4b1f-9ccb-fe132884391f")
    assert out["run_status"] == "not found" and out["inputs"] == []


def test_a_task_id_is_resolved_from_the_run_summary_rows_the_log_returns(monkeypatch):
    seen = []
    monkeypatch.setattr(D, "pending_inputs", lambda client, run_pk=None, **kw: seen.append(run_pk) or [])
    client = _client({"status": "terminated"})
    rows = SimpleNamespace(members=[SimpleNamespace(pk="25559", parent_wf="/wf/api/workflows/25500/"),
                                    SimpleNamespace(pk="25500", parent_wf=None)])
    client.playbooks.log_list = lambda task_id=None, limit=None: rows
    out = D._h_list_pending_inputs(client, run="a16b4e0f-cb6a-4b1f-9ccb-fe132884391f")
    assert seen == ["25500"] and out["run_status"] == "terminated"
