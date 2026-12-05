"""Fabric playbook struggles, pinned: enum options in the operation listing, search-start
operations as read-only lookups, and a boolean isnull trigger value diagnosed as a mismatch."""
from fsr_agentic_toolkit.trigger_check import evaluate_leaf
from fsr_agentic_toolkit.verbs.lookups import is_read_only_operation
from fsr_agentic_toolkit.verbs.tools import _flatten_operation_params, _parse_options


def test_select_options_are_listed_as_a_python_list():
    raw = "['ASC', 'DESC']"
    assert _parse_options(raw) == ["ASC", "DESC"]
    assert _parse_options(["a"]) == ["a"]
    assert _parse_options("") == []


def test_flattened_select_carries_its_options_and_default():
    params = [{"name": "time-order", "type": "select", "required": "False", "value": "desc",
               "options": "['ASC', 'DESC']"}]
    out = _flatten_operation_params(params)
    assert out[0]["options"] == ["ASC", "DESC"]
    assert out[0]["default"] == "desc"


def test_search_start_is_a_read_but_a_write_named_start_is_not():
    assert is_read_only_operation("start_bulk_device_log_search_request")[0]
    assert not is_read_only_operation("start_device_isolation")[0]
    assert not is_read_only_operation("start_search_block")[0]


def test_boolean_isnull_never_matches_on_the_box():
    leaf = {"field": "sourceIp", "operator": "isnull", "value": False, "actual": "198.51.100.23"}
    row = evaluate_leaf(leaf, {"sourceIp": "198.51.100.23"})
    assert row["result"] is False
    assert "text" in row["detail"]


def test_text_isnull_still_evaluates():
    leaf = {"field": "sourceIp", "operator": "isnull", "value": "false"}
    assert evaluate_leaf(leaf, {"sourceIp": "198.51.100.23"})["result"] is True
