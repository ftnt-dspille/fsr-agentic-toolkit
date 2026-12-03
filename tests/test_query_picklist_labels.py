from fsr_agentic_toolkit.verbs.tools import _friendly_picklist_filters


class C:
    def describe_module(self, module):
        return {"fields": [{"name": "status", "type": "picklists"}, {"name": "name", "type": "string"}]}


def test_label_values_on_a_picklist_go_to_item_value():
    out = _friendly_picklist_filters(C(), "alerts", [
        {"field": "status", "operator": "in", "value": ["Open", "Closed"]},
        {"field": "name", "operator": "eq", "value": "x"},
        {"field": "status", "operator": "eq", "value": "/api/3/picklists/abc"},
        {"logic": "OR", "filters": [{"field": "status", "operator": "eq", "value": "Open"}]},
    ])
    assert out[0]["field"] == "status.itemValue"
    assert out[1]["field"] == "name"
    assert out[2]["field"] == "status"
    assert out[3]["filters"][0]["field"] == "status.itemValue"


def test_no_run_timeout_is_not_called_an_unanswering_appliance():
    from fsr_agentic_toolkit.verbs.tools import _agent_error
    err = _agent_error(TimeoutError("playbook 'X' has no runs newer than 'T' within 5s"), tool="wait_for_playbook_run")["error"]
    assert "No run of this playbook started" in err["next_action"]
