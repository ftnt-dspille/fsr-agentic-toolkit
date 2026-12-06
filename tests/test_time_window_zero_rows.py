"""A green connector step that returned 0 rows from a time-window parameter is a named suspect."""
import pytest

from fsr_agentic_toolkit.workflows.time_window import zero_row_time_window_steps

YAML = """playbooks:
  - name: Sweep
    steps:
      - name: Pull
        type: connector
        connector: fortinet-fortianalyzer
        operation: get_logs
        params:
          start_time: "{{ arrow.utcnow().shift(hours=-1).format('YYYY-MM-DDTHH:mm:ss') }}"
          device: fw1
      - name: Other
        type: connector
        connector: x
        operation: y
        params:
          device: "{{ vars.device }}"
"""


def _steps(result, status="finished"):
    return [{"name": "Pull", "status": status, "result": result}, {"name": "Other", "status": "finished",
                                                                    "result": '{"data": []}'}]


@pytest.mark.parametrize("result", ['{"data": []}', "[]", {"records": []}, None])
def test_zero_rows_from_window_param_is_flagged(result):
    out = zero_row_time_window_steps(YAML, _steps(result))
    assert len(out) == 1
    assert "'Pull'" in out[0] and "start_time" in out[0]
    assert "int_timestamp" in out[0]


def test_populated_result_is_not_flagged():
    assert zero_row_time_window_steps(YAML, _steps('{"data": [{"id": 1}]}')) == []


def test_zero_rows_without_a_time_param_is_not_flagged():
    # "Other" returns zero rows but its only param is not a time window.
    assert all("'Other'" not in s for s in zero_row_time_window_steps(YAML, _steps('{"data": [{"id": 1}]}')))


def test_unfinished_step_is_not_flagged():
    assert zero_row_time_window_steps(YAML, _steps('{"data": []}', status="failed")) == []


def test_unparseable_yaml_yields_nothing():
    assert zero_row_time_window_steps("playbooks: [", _steps('{"data": []}')) == []


@pytest.mark.parametrize("result", [
    '{"data": {"id": 1, "result": {"data": []}, "jsonrpc": "2.0"}, "status": "Success"}',
    {"data": {"result": {"data": []}}},
    {"data": {"result": {"data": None}}},
])
def test_zero_rows_inside_a_jsonrpc_envelope_is_flagged(result):
    # FortiAnalyzer's JSON-RPC envelope: the rows sit at data.result.data, not at the top level.
    out = zero_row_time_window_steps(YAML, _steps(result))
    assert len(out) == 1 and "'Pull'" in out[0]


def test_populated_envelope_is_not_flagged():
    result = '{"data": {"id": 1, "result": {"data": [{"incid": 7}]}, "jsonrpc": "2.0"}}'
    assert zero_row_time_window_steps(YAML, _steps(result)) == []


def test_a_result_with_no_row_list_is_not_called_zero_rows():
    # A single record (no list anywhere) is not an empty window: it is not flagged.
    assert zero_row_time_window_steps(YAML, _steps('{"data": {"id": 7, "name": "x"}}')) == []
