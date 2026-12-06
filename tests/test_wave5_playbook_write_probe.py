"""provision_module proves a playbook can write: a one-step probe playbook creates a record (ok), is refused
with a 403 (refused, with the exact grant as the fix), or cannot finish (unknown). A playbook write refused
with a 403 is also named, with its fix, by debug_playbook_run."""
from types import SimpleNamespace

import yaml

from fsr_agentic_toolkit.workflows import access as A
from fsr_agentic_toolkit.workflows import debug as D
from fsr_agentic_toolkit.workflows import provision as P
from fsr_agentic_toolkit.workflows.result import WorkflowRun

UUID = "8d48c941-53ec-4501-bdaf-09bc67840956"
MODULE = "agent_lab_wave5_probe_mod"


def _run_result(status, steps):
    return SimpleNamespace(to_tool=lambda: {"data": {"run": {"status": status, "steps": steps}}})


def _steps(write_status, result="", error=None):
    write = {"name": "Write probe", "status": write_status, "result": result}
    if error:
        write["error"] = error
    return [{"name": "Start", "status": "finished"}, write]


def _probe(monkeypatch, result, *, ready_timeout=0.0):
    deleted = []
    results = list(result) if isinstance(result, list) else None
    monkeypatch.setattr("fsr_agentic_toolkit.workflows.run.run_playbook_yaml",
                        lambda *a, **k: results.pop(0) if results else result)
    monkeypatch.setattr(P, "PLAYBOOK_READY_TIMEOUT", ready_timeout)
    monkeypatch.setattr(P, "PLAYBOOK_READY_POLL", 0.0)
    monkeypatch.setattr(P, "live_request", lambda method, client, url, **k: deleted.append((method, url)))
    client = SimpleNamespace(base_url="https://box")
    run = WorkflowRun("provision_module")
    return P._probe_playbook_write(run, MODULE, {"title": "provision-probe"}, client), run, deleted


def test_probe_yaml_is_a_start_then_one_create_record_in_the_module():
    doc = yaml.safe_load(P._probe_yaml(MODULE, {"title": "provision-probe"}))
    steps = doc["playbooks"][0]["steps"]
    assert [s["type"] for s in steps] == ["start", "create_record"]
    assert steps[1]["module"] == MODULE and steps[1]["fields"] == {"title": "provision-probe"}


def test_a_probe_that_writes_passes_and_removes_its_record(monkeypatch):
    res = _run_result("finished", _steps("finished", result=f"{{'@id': '/api/3/{MODULE}/{UUID}'}}"))
    (access, _), run, deleted = _probe(monkeypatch, res)
    assert access == "ok"
    assert deleted == [("delete", f"https://box/api/3/{MODULE}/{UUID}")]
    assert any("a playbook can write" in f["claim"] for f in run.result("answered").to_tool()["findings"])


def test_a_probe_refused_with_403_names_the_grant_as_the_fix(monkeypatch):
    err = f"Access Denied. URL: https://localhost/api/3/{MODULE}/{UUID} failed with status code 403"
    res = _run_result("failed", _steps("failed", error=err))
    (access, _), run, _ = _probe(monkeypatch, res)
    assert access == "refused"
    out = run.result("partial").to_tool()
    claims = " ".join(f["claim"] for f in out["findings"])
    assert "cannot write" in claims and "Playbook Administrator" in claims
    assert any("Playbook Administrator" in n["action"] for n in out["next"])


def test_a_probe_that_cannot_finish_is_unknown_not_refused(monkeypatch):
    res = _run_result("blocked", [])
    (access, _), run, _ = _probe(monkeypatch, res)
    assert access == "unknown"
    assert run.result("partial").to_tool()["unknowns"]


def test_denied_module_reads_the_module_from_a_403_only():
    err = f"Access Denied. URL: https://localhost/api/3/{MODULE}/{UUID} Call failed with status code 403"
    assert A.denied_module(err) == MODULE
    assert A.denied_module(f"https://localhost/api/3/{MODULE}/{UUID} returned 200") is None
    assert A.denied_module("boom") is None


def test_debug_names_the_grant_when_a_playbook_write_is_refused(monkeypatch):
    err = f"Access Denied. URL: https://localhost/api/3/{MODULE}/{UUID} failed with status code 403"
    raw = {"ok": True, "pb_execution": "8", "run_status": "failed", "failing_step": "Set Owner",
           "error_message": err, "step_diagnostics": [], "hints": [],
           "steps": [{"name": "Set Owner", "status": "failed", "result": {"error": err}}]}
    client = SimpleNamespace(playbooks=SimpleNamespace(
        execution_history=lambda **k: [{"pk": "8", "status": "failed"}],
        get_execution=lambda pk, **k: {"status": "failed", "steps": raw["steps"]}),
        manual_input=SimpleNamespace(pending_for_pk=lambda pk: [], list=lambda **k: [], retrieve=lambda i: None))
    from fsr_playbooks.mcp_server import _shared
    monkeypatch.setattr(_shared, "_live_client", lambda: client)
    monkeypatch.setattr(D, "_diagnose", lambda target, yaml_text=None: raw)
    r = D.debug_run("Agent Lab Wave5 Ticket Owner")
    findings = " ".join(f["claim"] for f in r.to_tool()["findings"])
    assert "refused (403)" in findings and f"'{MODULE}'" in findings
    assert any("Playbook Administrator" in n["action"] for n in r.to_tool()["next"])


def test_a_403_right_after_publish_is_waited_out_when_the_engine_catches_up(monkeypatch):
    err = f"Access Denied. URL: https://localhost/api/3/{MODULE}/{UUID} failed with status code 403"
    refused = _run_result("failed", _steps("failed", error=err))
    wrote = _run_result("finished", _steps("finished", result=f"{{'@id': '/api/3/{MODULE}/{UUID}'}}"))
    (access, _), run, _ = _probe(monkeypatch, [refused, refused, wrote], ready_timeout=60.0)
    assert access == "ok"
    out = run.result("answered").to_tool()
    assert any("playbook engine caught up" in f["claim"] for f in out["findings"])
    assert not any("cannot write" in f["claim"] for f in out["findings"])
