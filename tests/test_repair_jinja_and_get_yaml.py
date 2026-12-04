"""repair_playbook closes an unfinished Jinja expression, hands every other finding back as a hand edit,
and get_playbook_yaml returns one published playbook as editable YAML."""
from __future__ import annotations

from types import SimpleNamespace

import yaml

from fsr_agentic_toolkit.verbs import tools as T
from fsr_agentic_toolkit.workflows import debug, repair

_YAML = """\
collection: Agent Lab
playbooks:
- name: Heartbeat
  steps:
  - {name: Start, type: start, next: Count}
  - name: Count
    type: find_record
    module: alerts
    filters:
    - {field: name, operator: like, value: "{{ 'Agent Lab%'"}
"""


def _diag(err):
    def fake(playbook_or_id, yaml_text=None):
        return {"ok": True, "pb_execution": "21426", "run_status": "failed", "failing_step": "Count",
                "error_message": err, "step_diagnostics": [], "hints": []}
    return fake


def test_an_unclosed_expression_is_closed_and_validates(monkeypatch):
    err = "CS-WF-6: Invalid Jinja syntax: '{{ \"Agent Lab%\"' gives the error 'unexpected end of template, expected end of print statement.'."
    y = _YAML.replace("\"{{ 'Agent Lab%'\"", "'{{ \"Agent Lab%\"'")
    monkeypatch.setattr(debug, "_diagnose", _diag(err))
    res = debug.debug_run("21426")
    fixed = repair.repair_playbook(res.id, y)
    assert '{{ "Agent Lab%" }}' in fixed.data["yaml"], fixed.findings
    assert any("Closed the unfinished Jinja" in f.claim for f in fixed.findings)


def test_a_finding_without_a_fix_comes_back_as_a_hand_edit(monkeypatch):
    monkeypatch.setattr(debug, "_diagnose", _diag("CS-WF-9: something the repair cannot fix"))
    res = debug.debug_run("21426")
    out = repair.repair_playbook(res.id, _YAML)
    assert out.status == "partial"
    assert any("hand edit" in f.claim for f in out.findings)
    assert all("verify_playbook" not in n.action and "update_playbook" not in n.action for n in out.next)
    assert any("publish_playbook" in n.action for n in out.next)


def test_get_playbook_yaml_keeps_only_the_named_playbook():
    exported = yaml.safe_dump({"collection": "Agent Lab", "playbooks": [
        {"name": "Heartbeat", "uuid": "u1", "is_active": False, "steps": []},
        {"name": "Other", "uuid": "u2", "steps": []}]})
    client = SimpleNamespace(
        get=lambda path, params=None: {"hydra:member": [
            {"name": "Heartbeat", "collection": "/api/3/workflow_collections/c1"}]},
        workflow_collections=SimpleNamespace(export_to_yaml=lambda uuid: exported if uuid == "c1" else ""),
    )
    out = T._h_get_playbook_yaml(client, playbook="Heartbeat")
    doc = yaml.safe_load(out["yaml_text"])
    assert [p["name"] for p in doc["playbooks"]] == ["Heartbeat"]
    assert out["is_active"] is False and out["ok"] is True


def test_get_playbook_yaml_says_when_the_name_is_unknown():
    client = SimpleNamespace(get=lambda path, params=None: {"hydra:member": []})
    out = T._h_get_playbook_yaml(client, playbook="Nope")
    assert out["ok"] is False and "Nope" in out["error"]
