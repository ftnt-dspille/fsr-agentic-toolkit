"""run_playbook is by name: a name in two collections must say which, and inputs are checked before the run starts."""
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import diagnosis_tools as d

DECLARED = {
    "sys_id": {"name": "sys_id", "defaultValue": "does-not-exist", "required": False},
    "ticket": {"name": "ticket", "required": True},
}


def test_an_undeclared_input_stops_with_the_declared_names_and_a_near_match():
    with pytest.raises(ValueError) as e:
        d._check_inputs("PB", DECLARED, {"sysid": "x", "ticket": "1"})
    assert "sys_id" in str(e.value) and "did you mean 'sys_id'" in str(e.value)


def test_a_missing_required_input_stops_before_the_run():
    with pytest.raises(ValueError, match=r"needs input\(s\) \['ticket'\]"):
        d._check_inputs("PB", DECLARED, {})


def test_a_plain_default_is_filled_in_and_a_jinja_default_is_not():
    declared = {"a": {"defaultValue": "x"}, "b": {"defaultValue": "{{ vars.input.records[0].name }}"}}
    assert d._check_inputs("PB", declared, {}) == {"a": "x"}


def test_inputs_for_a_playbook_that_declares_none_are_refused():
    with pytest.raises(ValueError, match="declares no inputs"):
        d._check_inputs("PB", {}, {"x": 1})


def test_declared_inputs_read_the_trigger_rows_and_bare_parameters():
    out = d._declared_inputs({"inputVariables": [{"name": "a"}, "b"]}, ["c"])
    assert set(out) == {"a", "b", "c"}


def _client(rows):
    pb = SimpleNamespace(
        find=lambda name=None, limit=20: rows,
        resolve=lambda name, collection=None: next((r for r in rows if r["collection"]["name"] == collection), None),
        get_definition=lambda ref, relationships=True: {"uuid": ref, "name": "PB"},
    )
    return SimpleNamespace(playbooks=pb)


ROWS = [{"uuid": "u1", "name": "PB", "collection": {"name": "A"}}, {"uuid": "u2", "name": "PB", "collection": {"name": "B"}}]


def test_a_name_in_two_collections_names_them():
    with pytest.raises(ValueError, match=r"collections: A, B.*collection="):
        d._resolve_playbook(_client(ROWS), "PB", None)


def test_the_collection_picks_one():
    assert d._resolve_playbook(_client(ROWS), "PB", "B")["uuid"] == "u2"


def test_an_unknown_collection_is_an_error_not_the_first_match():
    with pytest.raises(ValueError, match="no playbook named 'PB' in collection 'Z'"):
        d._resolve_playbook(_client(ROWS), "PB", "Z")


def test_one_match_is_used_without_a_collection():
    assert d._resolve_playbook(_client(ROWS[:1]), "PB", None)["uuid"] == "u1"
