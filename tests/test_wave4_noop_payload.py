"""A cyops_utilities no_op step that carries a message does nothing; the compile gate says so."""
from fsr_agentic_toolkit.verbs.tools import _noop_payload_warnings

YAML = """collection: c
playbooks:
  - name: pb
    steps:
      - name: Start
        type: start
        next: Comment Failure
      - name: Comment Failure
        type: connector
        connector: cyops_utilities
        operation: no_op
        message:
          content: "pull failed"
          record: "{{ vars.steps.Find_Triage_Alert[0]['@id'] }}"
        next: Done
      - name: Plain End
        type: connector
        connector: cyops_utilities
        operation: no_op
        next: Done
      - name: Done
        type: end
"""


def test_a_no_op_with_a_message_is_flagged_by_name():
    out = _noop_payload_warnings(YAML)
    assert len(out) == 1
    assert out[0]["severity"] == "warning" and out[0]["code"] == "NOOP_CARRIES_PARAMS"
    assert "'Comment Failure'" in out[0]["message"] and "message" in out[0]["message"]
    assert "post_comment" in out[0]["message"]


def test_a_bare_no_op_is_not_flagged():
    assert all("'Plain End'" not in w["message"] for w in _noop_payload_warnings(YAML))


def test_unparseable_yaml_yields_no_warning():
    assert _noop_payload_warnings("playbooks: [") == []


def test_other_connector_steps_with_params_are_not_flagged():
    yaml_text = """playbooks:
  - name: pb
    steps:
      - name: Pull
        type: connector
        connector: fortinet-fortianalyzer
        operation: get_alerts
        params: {adom_name: root}
"""
    assert _noop_payload_warnings(yaml_text) == []
