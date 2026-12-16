"""Fabric playbook struggles, pinned (wave 2): run inputs reach both read paths, named connector
operations come back whole and grouped by the choice that opens each parameter, and a FortiGate
address group states its starter member."""
from fsr_agentic_toolkit.trigger_check import declared_input_names, input_env_mirror
from fsr_agentic_toolkit.verbs import tools as T
from fsr_agentic_toolkit.verbs.tools import _operation_by_choice

CREATE_ADDRESS = [
    {"name": "address_category", "type": "select", "required": True,
     "options": ["IPv4 Address", "IPv6 Address"], "value": "IPv4 Address",
     "onchange": {"IPv4 Address": [
         {"name": "name", "type": "text", "required": True},
         {"name": "type", "type": "select", "required": True, "options": ["Subnet", "FQDN"],
          "onchange": {"Subnet": [{"name": "subnet", "type": "text", "required": True},
                                  {"name": "allow-routing", "type": "select",
                                   "options": ["Enable", "Disable"]}],
                       "FQDN": [{"name": "fqdn", "type": "text", "required": True}]}}]}},
    {"name": "vdom", "type": "text"},
]


class _Op(dict):
    def model_dump(self):
        return dict(self)


class _Conn:
    def __init__(self, ops):
        self._ops = ops

    def operations(self, connector, version=None):
        return self._ops


class _Client:
    def __init__(self, ops):
        self.connectors = _Conn(ops)


def _listing(ops, **kw):
    return T._h_list_connector_operations(_Client([_Op(o) for o in ops]), connector="fortigatev2", **kw)


def test_create_address_lists_what_each_category_and_type_needs():
    grouped = _operation_by_choice(CREATE_ADDRESS)
    assert [p.split(" (")[0] for p in grouped["always"]["required"]] == ["address_category"]
    whens = {w["when"]: w for w in grouped["when"]}
    subnet = whens["address_category = IPv4 Address and type = Subnet"]
    assert subnet["required"] == ["subnet (text)"]
    assert subnet["optional"] == ["allow-routing (select: Enable|Disable)"]
    assert whens["address_category = IPv4 Address and type = FQDN"]["required"] == ["fqdn (text)"]


def test_named_operation_is_grouped_not_flattened():
    out = _listing([{"operation": "create_address", "title": "Create Address", "parameters": CREATE_ADDRESS}],
                   operation="create_address")
    op = out["operations"][0]
    assert "when" in op["parameters"] and "always" in op["parameters"]
    assert "_truncated" not in str(out)


def test_several_named_operations_are_paged_in_request_order_not_cut_off_by_the_cap():
    ops = [{"operation": f"op_{i}", "title": f"Op {i}", "parameters": CREATE_ADDRESS * 9} for i in range(6)]
    out = _listing(ops, operation=[f"op_{i}" for i in range(6)])
    shown = [o["operation"] for o in out["operations"]]
    assert shown == [f"op_{i}" for i in range(len(shown))]
    assert out["not_shown"] == [f"op_{i}" for i in range(len(shown), 6)]
    assert "call list_connector_operations" in out["hint"]
    assert "_truncated" not in str(T._cap_output(out, tool="list_connector_operations"))


def test_fortigate_address_group_states_its_starter_member():
    group = [{"operation": "create_address_group", "title": "Create Address Group",
              "parameters": [{"name": "address_group_category", "type": "select", "required": True,
                              "options": ["IPv4 Group"], "onchange": {"IPv4 Group": [
                                  {"name": "group_name", "type": "text", "required": True},
                                  {"name": "member", "type": "text", "required": True}]}}]}]
    out = _listing(group, operation="create_address_group")
    assert "starter member" in out["operations"][0]["note"]
    other = T._h_list_connector_operations(_Client([_Op(group[0])]), connector="some-other-connector",
                                           operation="create_address_group")
    assert "note" not in other["operations"][0]


def test_declared_inputs_are_mirrored_to_trigger_values():
    args = {"inputVariables": [{"name": "marker", "type": "string"}, "ip"]}
    declared = declared_input_names(args, parameters=["marker"])
    assert declared == {"marker", "ip"}
    assert input_env_mirror({"marker": "a", "other": "b", "ip": "c"}, declared) == {"marker": "a", "ip": "c"}


def test_reserved_names_never_become_trigger_values():
    assert "input" not in declared_input_names({"inputVariables": ["input", "steps", "ok"]})


def test_datetime_parameters_name_the_format_the_box_accepts():
    grouped = _operation_by_choice([{"name": "start", "type": "datetime", "required": True}])
    assert grouped["always"]["required"] == ["start (datetime: ISO 8601 with milliseconds, e.g. 2026-12-04T00:00:00.000Z)"]


def test_fortimanager_json_rpc_get_and_faz_search_start_are_reads():
    from fsr_agentic_toolkit.verbs.lookups import is_read_only_operation
    assert is_read_only_operation("json_rpc_get", annotation="json_rpc_get")[0]
    assert is_read_only_operation("start_log_search_request", annotation="start_log_search_request")[0]
    assert not is_read_only_operation("json_rpc_add")[0]
    assert not is_read_only_operation("start_device_isolation")[0]


def test_a_match_that_overflows_answers_with_names_and_says_how_to_get_the_parameters():
    ops = [{"operation": f"event_op_{i}", "title": f"Event op {i}", "description": "event " * 30,
            "parameters": CREATE_ADDRESS * 2} for i in range(12)]
    out = _listing(ops, match="event")
    assert all(set(o) <= {"operation", "title"} for o in out["operations"])
    assert len(out["operations"]) == 12 and "operation=[...]" in out["hint"]
    assert "_truncated" not in str(T._cap_output(out, tool="list_connector_operations"))


def test_the_transport_does_not_cut_a_named_operation_listing_below_the_tool_floor():
    import json

    from fsr_agentic_toolkit.verbs.mcp import _text_content
    wide = CREATE_ADDRESS + [{"name": f"extra_field_{i:02d}", "type": "text"} for i in range(160)]
    ops = [{"operation": "create_address", "title": "Create Address", "parameters": wide},
           {"operation": "create_address_group", "title": "Create Address Group",
            "parameters": [{"name": "address_group_category", "type": "select", "required": True,
                            "options": ["IPv4 Group"], "onchange": {"IPv4 Group": [
                                {"name": "group_name", "type": "text", "required": True},
                                {"name": "member", "type": "text", "required": True}]}}]}]
    out = _listing(ops, operation=["create_address", "create_address_group"])
    text = _text_content(out, tool="list_connector_operations")[0].text
    assert "truncated" not in json.loads(text)
    assert len(text) > 4000   # bigger than the generic transport cap, so the floor is what let it through
