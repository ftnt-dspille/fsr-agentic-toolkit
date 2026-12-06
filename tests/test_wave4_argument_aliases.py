"""Obvious argument synonyms (run -> run_pk, uuid -> ref) map to the tool's own name; anything else is untouched."""
from fsr_agentic_toolkit.verbs.tools import map_argument_aliases

RUN_PROPS = {"run_pk": {}, "wait": {}}
REC_PROPS = {"module": {}, "ref": {}}


def test_run_maps_to_run_pk():
    assert map_argument_aliases({"run": "4242"}, RUN_PROPS) == {"run_pk": "4242"}


def test_uuid_maps_to_ref():
    assert map_argument_aliases({"module": "alerts", "uuid": "x"}, REC_PROPS) == {"module": "alerts", "ref": "x"}


def test_canonical_name_already_given_is_not_overwritten():
    assert map_argument_aliases({"run": "1", "run_pk": "2"}, RUN_PROPS) == {"run": "1", "run_pk": "2"}


def test_a_tool_without_the_canonical_name_keeps_the_argument():
    assert map_argument_aliases({"uuid": "x"}, RUN_PROPS) == {"uuid": "x"}


def test_an_empty_schema_is_passed_through():
    assert map_argument_aliases({"run": "1"}, {}) == {"run": "1"}


def test_record_maps_to_ref_on_record_timeline_shape():
    assert map_argument_aliases({"module": "alerts", "record": "x"}, REC_PROPS) == {"module": "alerts", "ref": "x"}


def test_playbook_maps_to_playbook_or_id():
    props = {"playbook_or_id": {}, "run": {}}
    assert map_argument_aliases({"playbook": "Agent Lab Wave4 Gate"}, props) == {"playbook_or_id": "Agent Lab Wave4 Gate"}
