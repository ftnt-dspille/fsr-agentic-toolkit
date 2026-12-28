"""Recorded samples and render_jinja: Jinja is tried on real data before it is published.

A connector with no output schema (an HTTP body, a SIEM event list) compiles clean for any path and renders empty
at run time. A read-only call made through the toolkit is recorded; the validator then names a path the operation
does not return, and render_jinja renders on the box's engine against the sample. Nothing here may write: only a
read-only operation is recorded, and render_jinja never calls a connector.
"""
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit import samples
from fsr_agentic_toolkit.verbs import tools

RELEASE = {
    "operation": None,
    "status": "Success",
    "message": "",
    "data": {
        "status_code": 200,
        "body": {
            "tag_name": "v2.34.2",
            "assets": [{"name": "a.whl", "browser_download_url": "https://x/a.whl"}],
        },
    },
}


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("FSR_SAMPLES_DIR", str(tmp_path))
    from fsr_playbooks.mcp_server import tools_verify as tv

    monkeypatch.setattr(tv, "_GROUNDED_STORE", None)
    monkeypatch.setattr(samples, "_loaded", False)


def test_a_successful_result_is_recorded_and_read_back():
    assert samples.record("generic-http", "http_get", RELEASE, {"rest_api": "/x"})
    row = samples.get("generic-http", "http_get")
    assert row["result"]["data"]["body"]["tag_name"] == "v2.34.2"
    assert samples.listing()[0]["sample"] == "generic-http:http_get"


@pytest.mark.parametrize(
    "result",
    [
        {"error": {"message": "boom"}},
        {"status": "Failed", "data": {"x": 1}},
        {"status": "Success", "data": None},
        {"status": "Success", "data": {}},
        "not a dict",
    ],
)
def test_an_error_or_empty_result_is_not_recorded(result):
    assert not samples.record("c", "get_x", result)
    assert samples.get("c", "get_x") is None


def test_long_lists_are_trimmed_but_keep_their_shape():
    big = {"status": "Success", "data": {"rows": [{"id": i, "name": "n" * 5000} for i in range(500)]}}
    samples.record("c", "list_rows", big)
    rows = samples.get("c", "list_rows")["result"]["data"]["rows"]
    assert len(rows) == samples.KEEP_ITEMS and len(rows[0]["name"]) < 2100


def test_the_validator_names_a_typo_once_a_sample_exists():
    """virustotal is in the packaged catalog. Before a sample the path passes; after, the typo is a required fix."""
    from fsr_playbooks.mcp_server import tools_verify as tv

    yaml = """collection: T
description: t
visible: true
playbooks:
  - name: P
    description: p
    is_active: true
    steps:
      - name: Start
        type: start
        next: Look Up
      - name: Look Up
        type: connector
        connector: virustotal
        operation: get_output_schema_ip
        config: ''
        params: {}
        next: Use
      - name: Use
        type: set_variable
        vars:
          v: "{{ vars.steps.Look_Up.data.body.tagname }}"
        next: Done
      - name: Done
        type: end
"""
    before = tv.verify_playbook(yaml)
    assert not any("tagname" in str(f) for f in before.get("required_fixes") or [])
    samples.record("virustotal", "get_output_schema_ip", RELEASE)
    after = tv.verify_playbook(yaml)
    fixes = " ".join(str(f.get("message", f)) for f in after.get("required_fixes") or [])
    assert "tagname" in fixes and "tag_name" in fixes


def test_recorded_shapes_survive_a_new_process(monkeypatch):
    from fsr_playbooks.mcp_server import tools_verify as tv

    samples.record("virustotal", "get_output_schema_ip", RELEASE)
    monkeypatch.setattr(tv, "_GROUNDED_STORE", None)  # a fresh process: nothing in memory
    monkeypatch.setattr(samples, "_loaded", False)
    samples.load_into_verify()
    assert tv._grounded_store().shape_for("virustotal", "get_output_schema_ip") is not None


# --- render_jinja -----------------------------------------------------------------------------------------


class _Playbooks:
    def __init__(self, out):
        self.out, self.seen = out, []

    def render_jinja(self, template, ctx):
        self.seen.append((template, ctx))
        return self.out


class _Client:
    def __init__(self, out="v2.34.2"):
        self.playbooks = _Playbooks(out)
        self.connectors = SimpleNamespace(execute=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call a connector")))


def test_render_uses_a_recorded_sample_and_never_calls_a_connector():
    samples.record("generic-http", "http_get", RELEASE)
    c = _Client()
    out = tools._h_render_jinja(
        c,
        template="{{ vars.steps.Get_Release.data.body.tag_name }}",
        steps={"Get Release": {"sample": "generic-http:http_get"}},
    )
    assert out["rendered"] == "v2.34.2" and not out["empty"] and "missing" not in out
    ctx = c.playbooks.seen[0][1]
    assert ctx["vars"]["steps"]["Get_Release"]["data"]["body"]["tag_name"] == "v2.34.2"


def test_render_names_the_path_that_is_not_in_the_data():
    c = _Client(out='{\n  "result": ""\n}')
    out = tools._h_render_jinja(
        c,
        template="{{ vars.steps.Get_Release.data.body.tagname }}",
        steps={"Get Release": RELEASE["data"]},
    )
    assert out["empty"] and out["rendered"] == ""
    m = out["missing"][0]
    assert "tagname" in m["problem"] and "tag_name" in m["available"]


def test_render_catches_a_list_index_past_the_data_and_a_wrong_step():
    c = _Client(out="")
    out = tools._h_render_jinja(
        c,
        template="{{ vars.steps.Get_Release.data.body.assets[3].name }}{{ vars.steps.Nope.data.x }}",
        steps={"Get Release": RELEASE["data"]},
    )
    problems = " ".join(m["problem"] for m in out["missing"])
    assert "[3]" in problems and "Nope" in problems


def test_render_without_a_sample_says_to_run_the_read_first():
    out = tools._h_render_jinja(_Client(), template="{{ x }}", steps={"S": {"sample": "nope:get_x"}})
    assert out["error"]["type"] == "no_sample"


def test_a_write_operation_is_not_recorded_by_the_tool(monkeypatch):
    """The recording hook is read-only only: a create/update result is never kept as a sample."""
    tools._keep_sample("servicenow", "create_incident", {"annotation": None}, {}, RELEASE)
    assert samples.get("servicenow", "create_incident") is None
    tools._keep_sample("generic-http", "http_get", {"annotation": None}, {}, RELEASE)
    assert samples.get("generic-http", "http_get") is not None
    tools._keep_sample("generic-http", "http_post", {"annotation": None}, {}, RELEASE)
    assert samples.get("generic-http", "http_post") is None


def test_list_connectors_shows_config_names_and_never_secrets():
    cfg = SimpleNamespace(model_dump=lambda: {
        "name": "mock-snow", "default": True, "config_id": "c1",
        "config": {"server_url": "https://snow.example.com", "username": "u", "password": "hunter2", "verify_ssl": False},
    })
    conn = SimpleNamespace(model_dump=lambda: {"name": "servicenow", "version": "3.7.0", "config_count": 1})
    client = SimpleNamespace(connectors=SimpleNamespace(
        list_configured=lambda refresh=True: [conn], list_configurations=lambda **kw: [cfg],
        configurations_by_location=lambda c: [SimpleNamespace(config_id="c1", agent="")]))
    out = tools._h_list_connectors(client, match="servicenow", configs=True)
    row = out["configurations"]["servicenow"][0]
    assert row["name"] == "mock-snow" and row["default"] is True and row["where"] == "hub"
    assert row["settings"]["server_url"] == "https://snow.example.com"
    assert "password" in row["other_fields"] and "hunter2" not in str(out)
