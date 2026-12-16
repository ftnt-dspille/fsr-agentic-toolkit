"""The tool surface presents WORKFLOWS first and the low-level primitives they
subsume last, each carrying a lead tag, so a model takes the recommended verb
instead of hand-rolling it. Pins the design that makes this a professional
agentic toolkit (workflow-first routing, like REA's "route the target first").
All offline."""

from __future__ import annotations

import pytest

from fsr_agentic_toolkit.spec import ToolSpec, _obj
from fsr_agentic_toolkit.verbs import tools


def _noop(client, **kwargs):
    return {}


def test_workflows_are_advertised_before_ordinary_before_advanced():
    ranks = [t.surface_rank for t in tools.enabled_tools()]
    assert ranks == sorted(ranks), "surface must be ordered workflow(0) -> ordinary(1) -> advanced(2)"
    names = [t.name for t in tools.enabled_tools()]
    # every workflow precedes every advanced primitive it subsumes
    assert names.index("provision_module") < names.index("scan_connector_code")


def test_the_workflows_lead_the_surface():
    lead = [t.name for t in tools.enabled_tools() if t.workflow]
    assert set(lead) == {
        "debug_playbook_run", "verify_write", "survey_box", "provision_module",
        "repair_playbook", "investigate_alert", "build_playbook", "build_connector",
        "run_playbook_yaml", "setup_connector", "share_to_soarshelf", "set_playbook_log_config",
    }
    # they occupy the front of the list, uninterrupted
    names = [t.name for t in tools.enabled_tools()]
    assert names[: len(lead)] == lead


def test_subsumed_primitives_are_marked_advanced():
    # create_module and publish_module_changes are now provision_module's stage_only / publish_only modes
    assert tools.REGISTRY["create_module"] is tools.REGISTRY["provision_module"]
    assert tools.REGISTRY["publish_module_changes"] is tools.REGISTRY["provision_module"]
    assert tools.REGISTRY["scan_connector_code"].advanced is True
    # create_record stays a primary tool -- records work is its own job, not subsumed
    assert tools.REGISTRY["create_record"].advanced is False


def test_advertised_description_carries_the_lead_tag():
    prov = tools.REGISTRY["provision_module"].to_dict()["description"]
    assert prov.startswith("WORKFLOW (preferred path) -- ")
    # the staged-only and publish-only modes are named in the workflow's own description
    assert "stage_only" in prov and "publish_only" in prov


def test_a_tool_cannot_be_both_workflow_and_advanced():
    with pytest.raises(ValueError):
        ToolSpec("x", "d", _obj({}), _noop, workflow=True, advanced=True)


def test_mcp_server_advertises_the_operating_guide():
    from fsr_agentic_toolkit.verbs import mcp

    assert "provision_module" in mcp.OPERATING_GUIDE
    assert "WORKFLOW" in mcp.OPERATING_GUIDE or "workflow" in mcp.OPERATING_GUIDE
    # routing guidance names survey_box as the starting read
    assert "survey_box" in mcp.OPERATING_GUIDE


def test_indicators_written_in_the_description_are_found_and_refanged():
    from fsr_agentic_toolkit.workflows.investigate import _text_indicators
    rec = {"name": "EVAL phish", "description": "<p>From it-support@micros0ft-login.example, link "
           "hxxp://micros0ft-login[.]example/reset from 203.0.113.9; hash d41d8cd98f00b204e9800998ecf8427e.</p>"}
    got = _text_indicators(rec)
    assert got["email"] == ["it-support@micros0ft-login.example"]
    assert got["url"] == ["http://micros0ft-login.example/reset"]
    assert got["ip"] == ["203.0.113.9"] and got["hash"] == ["d41d8cd98f00b204e9800998ecf8427e"]
    assert got["domain"] == ["micros0ft-login.example"]


def test_result_store_orders_writes_across_processes_and_a_clock_step_back(tmp_path, monkeypatch):
    import time as _t

    from fsr_agentic_toolkit.workflows import result as r
    a, b = r.FileResultStore(tmp_path, keep=2), r.FileResultStore(tmp_path, keep=2)  # two writers, own counters
    mk = lambda i: r.WorkflowResult.model_validate({**r.WorkflowRun("w").result().model_dump(), "id": f"id{i}"})
    a.put(mk(1))
    b.put(mk(2))
    monkeypatch.setattr(_t, "time_ns", lambda: 1)  # the wall clock stepped back far
    a.put(mk(3))
    left = sorted(p.stem for p in tmp_path.glob("*.json"))
    assert left == ["id2", "id3"], left  # the newest two survive; id3 is not taken as the oldest
