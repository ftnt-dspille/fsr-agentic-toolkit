"""Tool output carries what an agent decides with, not boilerplate repeated on every row."""

from __future__ import annotations

import json

from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.verbs.mcp import _text_content


class _Client:
    def describe_module(self, m):
        return {"module": m, "fields": [
            {"name": "ip", "title": "IP", "type": "string", "form_type": "text", "required": False,
             "picklist_name": None, "picklist_values": []},
            {"name": "name", "title": "Alert name", "type": "string", "form_type": "text", "required": True},
            {"name": "seen", "title": "Seen", "type": "integer", "form_type": "datetime", "required": False},
            {"name": "sev", "title": "Severity", "type": "picklists", "form_type": "picklist",
             "picklist_name": "Severity", "picklist_values": ["Low", "High"], "required": False}]}


def test_describe_module_rows_drop_what_every_row_repeats():
    rows = {f["name"]: f for f in tools._h_describe_module(_Client(), module="alerts")["fields"]}
    assert rows["ip"] == {"name": "ip", "type": "string"}
    assert rows["name"] == {"name": "name", "title": "Alert name", "type": "string", "required": True}
    assert rows["seen"] == {"name": "seen", "type": "integer", "form_type": "datetime"}
    assert rows["sev"] == {"name": "sev", "title": "Severity", "picklist_name": "Severity", "picklist_values": ["Low", "High"]}


def test_wire_json_is_compact_and_the_transport_uses_it():
    assert tools.wire_dumps({"a": [1, 2], "b": "x"}) == '{"a":[1,2],"b":"x"}'
    assert _text_content({"a": [1]})[0].text == '{"a":[1]}'


def test_summary_rows_clip_long_text_and_say_how_much():
    clipped = tools._clip_long_text({"members": [{"name": "n", "description": "x" * 500}]})
    text = clipped["members"][0]["description"]
    assert text.startswith("x" * 200) and text.endswith("... (+300 chars)")
    assert clipped["members"][0]["name"] == "n"
    json.dumps(clipped)


def test_a_run_read_leaves_out_the_playbooks_route_graph():
    class _Playbooks:
        def get_execution(self, pk, step_detail=True):
            return {"pk": pk, "name": "P", "status": "finished", "steps": [],
                    "metadata": {"id": 1, "metadata": {"routes": [{"name": f"r{i}"} for i in range(40)]}}}

    class _C:
        playbooks = _Playbooks()

    out = tools._run_detail(_C(), "7")
    assert "metadata" not in out
    assert out["route_graph"].startswith("40 routes left out") and "get_playbook_yaml" in out["route_graph"]


def test_a_long_playbook_yaml_comes_in_parts_that_join_back_exactly():
    text = "".join(f"- type: no_op\n  name: step {i}\n  note: '{'x' * 60}'\n" for i in range(120))
    head = {"ok": True, "collection": "C", "playbook": "P", "is_active": True}
    parts = tools._split_text_to_fit(text, head, 4000, reserve=500)
    assert len(parts) > 1 and "".join(parts) == text
    for i, chunk in enumerate(parts, 1):
        body = {**head, "part": i, "parts": len(parts), "yaml_text": chunk, "note": "n" * 400}
        assert len(tools.wire_dumps(body)) <= 4000
    assert tools._split_text_to_fit("short\n", head, 4000, reserve=500) == ["short\n"]
    assert tools._split_text_to_fit(text, head, 0, reserve=500) == [text]


class _YamlClient:
    class _Coll:
        uuid = "c1"
        name = "EVAL"

    class workflow_collections:
        @staticmethod
        def list(name=None):
            return [_YamlClient._Coll()]

        @staticmethod
        def export_to_yaml(_uuid):
            return "collection: EVAL\nplaybooks:\n- name: EVAL - one\n  is_active: true\n  steps: []\n"

    @staticmethod
    def get(*_a, **_k):
        return {"hydra:member": []}


def test_get_playbook_yaml_never_answers_with_another_playbooks_yaml():
    miss = tools._h_get_playbook_yaml(_YamlClient(), playbook="One", collection="EVAL")
    assert miss["ok"] is False and miss["playbooks_in_collection"] == ["EVAL - one"]
    hit = tools._h_get_playbook_yaml(_YamlClient(), playbook="EVAL - one", collection="EVAL")
    assert hit["ok"] is True and hit["is_active"] is True and "part" not in hit


def test_list_playbook_runs_is_a_status_list_by_default():
    class _PB:
        @staticmethod
        def execution_history(**_k):
            return [{"pk": "1", "name": "P", "status": "finished", "steps": [{"x": "y" * 5000}], "env": {"a": "b" * 5000}}]

    class _C:
        playbooks = _PB()

    out = tools._h_list_playbook_runs(_C())
    assert out["runs"] == [{"pk": "1", "name": "P", "status": "finished"}]
    assert "steps" in tools._h_list_playbook_runs(_C(), compact=False)["runs"][0]


def test_debug_data_states_each_fact_once():
    from fsr_agentic_toolkit.workflow_tools import _lean_debug_data

    err = "CS-WF-8: division by zero"
    data = {
        "pb_execution": "7", "playbook": None, "run_status": "failed",
        "steps": [{"name": "Calc", "status": "failed", "error": err, "output": f"{{'Error message': '{err}'}}"},
                  {"name": "Start", "status": "finished",
                   "output": "{'debug': True, 'task_id': 'abc', 'force_debug': True}"}],
        "resolved": {"playbook": "P", "chosen": "latest failed run", "run_status": "failed"},
        "definition_vs_run": {
            "verdict": "failed", "summary": "P: run 7 failed", "playbook": {"name": "P", "uuid": "u"},
            "definition_steps": [{"name": "Calc", "step_type": "SetVariable", "status": "failed"}],
            "executed_not_defined": [], "not_reached": ["End"],
            "run": {"pk": "7", "name": "P", "status": "failed", "uuid": None},
            "failing_step": "Calc", "error_message": err},
        "schedule": {"fired": False, "problems": []},
    }
    out = _lean_debug_data(data)
    assert out["steps"] == [{"name": "Calc", "status": "failed", "error": err, "step_type": "SetVariable"},
                            {"name": "Start", "status": "finished"}]
    assert out["resolved"] == "latest failed run" and out["playbook"] == "P" and out["playbook_uuid"] == "u"
    assert out["definition_vs_run"] == {"not_reached": ["End"], "failing_step": "Calc"}
    assert out["schedule"] == {"fired": False, "problems": []}  # other checks keep their keys


def test_ai_config_never_shows_an_api_key():
    from fsr_agentic_toolkit.output_scrub import scrub

    class _Ai:
        def features_enabled(self):
            return True

        def list_llm_configs(self):
            return [{"name": "Claude", "modelname": "m", "provider": "anthropic", "isdefault": True, "active": True,
                     "apikey": "sk-ant-api03-" + "x" * 40, "baseurl": None, "uuid": "u", "config": {}}]

        def list_mcp_servers(self):
            return [{"name": "FortiSIEM", "id": "i"}]

    class _C:
        ai = _Ai()

    out = tools._h_list_ai_config(_C())
    assert "sk-" not in str(out) and out["llm_configs"][0]["api_key_set"] is True
    assert out["llm_configs"][0] == {"name": "Claude", "model": "m", "provider": "anthropic", "default": True,
                                     "active": True, "uuid": "u", "api_key_set": True}
    assert scrub({"x": "apikey='sk-ant-api03-" + "y" * 40 + "' name='n'"})["x"] == "apikey='[redacted]' name='n'"


def test_lean_trims_drop_only_what_is_said_twice():
    from fsr_agentic_toolkit import lean_output as L

    rows = L.picklists({"name": "Sev", "values": [{"@id": "/api/3/picklists/u", "uuid": "u", "itemValue": "Low",
                                                   "listName": "/x", "orderIndex": 1, "color": "#fff", "icon": None,
                                                   "@type": "Picklist", "id": 4, "importedBy": []}]})
    assert rows["values"] == [{"itemValue": "Low", "@id": "/api/3/picklists/u"}]

    rec = {"@id": "/api/3/alerts/u", "name": "n", "severity": "Low", "written": {"name": "n", "severity": "Low", "x": 1}}
    assert L.write(rec)["written"] == {"x": 1}
    assert "written" not in L.write({"name": "n", "written": {"name": "n"}})

    op = L.connector_operation({"operation": None, "status": "Success", "message": "", "agent": "a", "agent_id": "a",
                                "via_playbook": "p", "playbook_removed": True, "note": "ran on a through p"})
    assert op == {"status": "Success", "agent": "a", "via_playbook": "p", "playbook_removed": True}

    pub = L.publish({"ok": True, "published": True, "collection": "C", "playbooks": ["P"],
                     "on_box": [{"name": "P", "uuid": "u1", "is_active": True}], "restored": [],
                     "result": {"collection": "C", "collection_uuid": "cu", "backup": None, "new": [], "unchanged": ["P"],
                                "updated": ["u1"], "dry_run": False, "pruned": []}})
    assert "playbooks" not in pub and "restored" not in pub
    assert pub["result"] == {"collection_uuid": "cu", "unchanged": ["P"]}

    hc = L.healthcheck({"status": "Available", "_status": True, "request_id": None, "reachable": None,
                        "read_check": {"performed": False, "reachable": None}})
    assert hc == {"status": "Available", "reachable": None, "read_check": {"performed": False}}


def test_survey_box_default_keeps_data_and_problems_not_restatements(monkeypatch):
    from fsr_agentic_toolkit import workflow_tools as W
    from fsr_agentic_toolkit.workflows.result import WorkflowRun

    run = WorkflowRun("survey_box")
    e = run.evidence("schema", "alerts", "126 fields")
    p = run.evidence("permission", "/api/3/alerts", "HTTP 403")
    run.finding("alerts has 126 fields; relevant to the goal: name", [e], "high")
    run.finding("the caller can read incidents", [e], "high")
    run.finding("the caller cannot read alerts: unpublished (publish the module)", [p], "high")
    run.data["modules"] = {"alerts": {"field_count": 126}}
    monkeypatch.setattr(W, "_orient", lambda **_k: run.result())
    monkeypatch.setattr(W, "_bind", lambda _c: None)

    out = W._orient_tool(None, goal="g", modules=["alerts"])
    assert [f["claim"] for f in out["findings"]] == ["the caller cannot read alerts: unpublished (publish the module)"]
    assert out["evidence"] == {p: "permission /api/3/alerts"} and out["data"]["modules"]["alerts"]["field_count"] == 126
    assert len(W._orient_tool(None, goal="g", modules=["alerts"], detail=True)["findings"]) == 3


def test_every_workflow_tier_two_tool_is_advertised_as_a_write():
    from fsr_agentic_toolkit.verbs.tools import REGISTRY
    from fsr_agentic_toolkit.workflow_tools import WORKFLOW_TIERS

    for name, tier in WORKFLOW_TIERS.items():
        if tier >= 2 and name in REGISTRY:
            assert REGISTRY[name].mutating, f"{name} is tier {tier} but advertised as a read"


def test_investigate_alert_text_indicators_skip_attack_names_and_are_said_once():
    from fsr_agentic_toolkit.workflows.investigate import _text_indicators

    got = _text_indicators({"description": "Signature MS.RDP.Brute.Force hit; C2 at evil.example.com and 203.0.113.9"})
    assert got["domain"] == ["evil.example.com"] and got["ip"] == ["203.0.113.9"]


def test_steps_are_listed_in_the_order_they_ran():
    from types import SimpleNamespace as N

    from fsr_agentic_toolkit.workflows.run import _ran_order

    steps = [N(name="B", start_time="2026-01-01T00:00:02"), N(name="Never", start_time=None),
             N(name="A", start_time="2026-01-01T00:00:01"), N(name="NoAttr")]
    assert [s.name for s in sorted(steps, key=_ran_order)] == ["A", "B", "Never", "NoAttr"]


def test_list_connectors_configs_include_remote_node_configurations():
    from types import SimpleNamespace as N

    hub = {"config_id": "h1", "name": "Hub cfg", "default": False, "config": {"server_url": "https://x"}}
    node = {"config_id": "a1", "name": "Node cfg", "default": True, "config": {"server_url": "https://y"}}
    client = N(
        connectors=N(
            configurations_by_location=lambda c: [N(config_id="h1", agent=""), N(config_id="a1", agent="abc")],
            list_configurations=lambda **kw: [hub, node],
        ),
        agents=N(list=lambda: [N(agentId="abc", name="tour-agent")]),
    )
    rows = tools._config_rows(client, "x")
    assert [(r["name"], r["where"]) for r in rows] == [("Hub cfg", "hub"), ("Node cfg", "remote node tour-agent")]
    assert [r["name"] for r in tools._config_rows(client, "x", include_agents=False)] == ["Hub cfg"]
