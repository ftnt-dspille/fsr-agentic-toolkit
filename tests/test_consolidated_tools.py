"""The consolidated tool surface: the default-visible count, the hidden optional groups, and the
former names. Every former name still resolves to its merged tool, and its arguments and result
map onto that tool. Offline: the connector flows run against a fake connector API."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from pyfsr.models._integration import ConfigSchemaField

from fsr_agentic_toolkit.spec import legacy_data
from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.workflows import MemoryResultStore, set_result_store
from fsr_agentic_toolkit.workflows import connector_setup as CS

OPTIONAL_ENV = ("FSR_MCP_TOOL_GROUPS", "FSR_MCP_ALLOW_TOOLS", "FSR_MCP_DENY_TOOLS", "FSR_MCP_READONLY")
DEFAULT_VISIBLE = 86  # 89 registered tools, less the 3 appliance tools hidden by default


@pytest.fixture(autouse=True)
def _clean_policy(monkeypatch):
    for var in OPTIONAL_ENV:
        monkeypatch.delenv(var, raising=False)
    set_result_store(MemoryResultStore())


# -- the surface -------------------------------------------------------------
def test_default_surface_lists_dashboards_and_widgets_and_hides_appliance():
    visible = tools.enabled_tools({})
    assert len(visible) == DEFAULT_VISIBLE
    assert len(tools.list_tools()) == 89
    assert all(t.group is None for t in visible)
    names = {t.name for t in visible}
    assert {"find_widgets", "create_dashboard", "place_widget", "widget_config_fields"} <= names
    assert {"run_read_command", "run_csadm_command", "run_any_command"}.isdisjoint(names)
    assert {"debug_playbook_run", "find_records", "picklists", "record_timeline"} <= names


def test_the_appliance_group_switch_adds_the_appliance_tools():
    names = {t.name for t in tools.enabled_tools({"FSR_MCP_TOOL_GROUPS": "appliance"})}
    assert len(names) == DEFAULT_VISIBLE + 3
    assert "run_read_command" in names


def test_all_switches_every_group_on():
    assert len(tools.enabled_tools({"FSR_MCP_TOOL_GROUPS": "all"})) == 89


def test_an_allow_on_a_hidden_tool_surfaces_it_alone():
    names = {t.name for t in tools.enabled_tools({"FSR_MCP_ALLOW_TOOLS": "run_read_command"})}
    assert names == {"run_read_command"}


def test_a_hidden_tool_called_by_name_is_refused_with_the_switch():
    out = tools.dispatch(None, "run_read_command", {})
    assert out["error"]["type"] == "ToolDisabled"
    assert "FSR_MCP_TOOL_GROUPS=appliance" in out["error"]["message"]


def test_the_merged_tools_replace_the_retired_names_in_the_catalog():
    names = {t.name for t in tools.enabled_tools({})}
    retired = {"query_records", "count_records", "count_by", "find_duplicates", "get_or_create_record",
               "list_picklists", "get_picklist_values", "resolve_picklist", "create_module",
               "publish_module_changes", "create_connector_configuration", "diagnose_trigger",
               "diagnose_schedule", "diagnose_playbook_run", "last_playbook_run", "wait_for_playbook_run",
               "get_record_history", "list_record_activity", "list_comments", "default_connector_config"}
    assert retired.isdisjoint(names)


# -- former names: argument mapping -------------------------------------------
MAPPINGS = [
    # (former name, its arguments, merged tool, the merged tool's arguments)
    ("query_records", {"module": "alerts", "filters": [{"field": "severity", "operator": "eq", "value": "High"}],
                       "logic": "AND", "limit": 5}, "find_records",
     {"module": "alerts", "filters": [{"field": "severity", "operator": "eq", "value": "High"}],
      "logic": "AND", "limit": 5}),
    ("count_records", {"module": "alerts", "where": "status=Open"}, "find_records",
     {"module": "alerts", "where": "status=Open", "count_only": True}),
    ("count_by", {"module": "alerts", "field": "severity", "top": 3}, "find_records",
     {"module": "alerts", "group_by": "severity", "top": 3}),
    ("find_duplicates", {"module": "alerts", "key": "name"}, "find_records",
     {"module": "alerts", "group_by": "name", "duplicates_only": True, "limit": 50}),
    ("get_or_create_record", {"module": "crew", "data": {"alias": "a"}, "key": "alias"}, "upsert_record",
     {"module": "crew", "data": {"alias": "a"}, "key": "alias", "on_conflict": "keep"}),
    ("list_picklists", {}, "picklists", {}),
    ("get_picklist_values", {"name": "Severity"}, "picklists", {"name": "Severity"}),
    ("resolve_picklist", {"value": "High", "picklist": "Severity"}, "picklists",
     {"value": "High", "name": "Severity"}),
    ("create_module", {"module": "crew", "grant_to": ["Full App Permissions"]}, "provision_module",
     {"module": "crew", "grant_to": ["Full App Permissions"], "stage_only": True}),
    ("publish_module_changes", {"timeout": 30, "precheck": False}, "provision_module",
     {"timeout": 30, "precheck": False, "publish_only": True}),
    ("publish", {"timeout": 30}, "provision_module", {"timeout": 30, "publish_only": True}),
    ("last_playbook_run", {"playbook": "Block IP"}, "list_playbook_runs", {"playbook": "Block IP", "limit": 1}),
    ("wait_for_playbook_run", {"playbook": "Block IP", "timeout": 5}, "get_playbook_run",
     {"playbook": "Block IP", "timeout": 5, "wait": True}),
    ("diagnose_playbook_run", {"playbook_uuid": "5f0e", "run": "1042"}, "debug_playbook_run",
     {"playbook_or_id": "5f0e", "run": "1042"}),
    ("diagnose_run", {"playbook": "Block IP"}, "debug_playbook_run", {"playbook_or_id": "Block IP"}),
    ("diagnose_trigger", {"playbook": "Block IP", "record": "9d0f", "module": "alerts"}, "debug_playbook_run",
     {"playbook_or_id": "Block IP", "record": "9d0f", "module": "alerts"}),
    ("diagnose_schedule", {"name": "nightly", "run_limit": 3, "wait_for_fire": True}, "debug_playbook_run",
     {"schedule": "nightly", "run_limit": 3, "wait_for_fire": True}),
    ("schedule_audit", {"name": "nightly"}, "debug_playbook_run", {"schedule": "nightly"}),
    ("get_record_history", {"entity_uuid": "u1", "entity_type": "alerts", "include_executions": False},
     "record_timeline", {"ref": "u1", "module": "alerts", "include_executions": False, "source": "history"}),
    ("record_lifecycle", {"entity_uuid": "u1"}, "record_timeline", {"ref": "u1", "source": "history"}),
    ("list_record_activity", {"entity_uuid": "u1", "operation": "Update", "limit": 9}, "record_timeline",
     {"ref": "u1", "operation": "Update", "limit": 9, "source": "activity"}),
    ("audit_activities", {"entity_uuid": "u1"}, "record_timeline", {"ref": "u1", "source": "activity"}),
    ("list_comments", {"module": "alerts", "ref": "u1", "limit": 5}, "record_timeline",
     {"module": "alerts", "ref": "u1", "limit": 5, "source": "comments"}),
    ("create_connector_configuration",
     {"connector": "vt", "config": {"server": "x"}, "name": "Lab", "default": True}, "setup_connector",
     {"connector": "vt", "fields": {"server": "x"}, "config_name": "Lab", "make_default": True,
      "exist_ok": False}),
    ("upsert_connector_configuration", {"connector": "vt", "config": {"server": "x"}, "name": "Lab"},
     "setup_connector", {"connector": "vt", "fields": {"server": "x"}, "config_name": "Lab", "exist_ok": True}),
    ("update_connector_configuration",
     {"connector": "vt", "config_id": "c1", "config": {"server": "x"}, "name": "Lab"}, "setup_connector",
     {"connector": "vt", "config_id": "c1", "fields": {"server": "x"}, "config_name": "Lab"}),
    ("validate_connector_config", {"connector": "vt", "config": {"server": "x"}}, "setup_connector",
     {"connector": "vt", "fields": {"server": "x"}, "check_only": True}),
    ("get_default_connector_config", {"connector": "vt"}, "setup_connector", {"connector": "vt", "get_default": True}),
    ("default_connector_config", {"connector": "vt"}, "setup_connector", {"connector": "vt", "get_default": True}),
    ("set_default_connector_config", {"connector": "vt", "config_id": "c1"}, "setup_connector",
     {"connector": "vt", "config_id": "c1", "default_only": True}),
    ("set_default_connector_config", {"connector": "vt", "name": "Lab"}, "setup_connector",
     {"connector": "vt", "config_name": "Lab", "default_only": True}),
]


@pytest.mark.parametrize("former, args, merged, expected", MAPPINGS, ids=[m[0] for m in MAPPINGS])
def test_a_former_name_maps_its_arguments_onto_the_merged_tool(former, args, merged, expected):
    spec = tools.REGISTRY[former]
    assert spec.name == merged
    mapper = spec.legacy_args.get(former)
    mapped = mapper(dict(args)) if mapper else dict(args)
    assert mapped == expected


def test_every_former_name_resolves_to_a_merged_tool():
    for former, _args, merged, _expected in MAPPINGS:
        assert tools.REGISTRY[former] is tools.REGISTRY[merged], former
        assert former not in {t.name for t in tools.list_tools()}, former


def test_a_former_name_keeps_its_former_result_shape():
    assert legacy_data("schedule")({"data": {"schedule": {"problems": []}}}) == {"problems": []}
    assert legacy_data("trigger")({"error": {"message": "boom"}}) == {"error": {"message": "boom"}}
    assert legacy_data("trigger")({"data": {}}) == {"data": {}}


def test_last_playbook_run_answers_the_newest_run_or_none():
    spec = tools.REGISTRY["last_playbook_run"]
    reshape = spec.legacy_results["last_playbook_run"]
    assert reshape({"runs": [{"pk": "7", "status": "failed"}], "count": 1}) == {"pk": "7", "status": "failed"}
    assert reshape({"runs": [], "count": 0}) == {"run": None}


# -- the safety gate for the merged modes ---------------------------------------
def test_publish_only_is_destructive_hinted_on_that_call_only():
    spec = tools.get_tool("provision_module")
    assert spec.destructive_when({"publish_only": True}) is True
    assert spec.destructive_when({"stage_only": True}) is False
    assert tools.get_tool("provision_module").destructive is False


def test_a_read_only_box_refuses_the_staged_create_too(monkeypatch):
    monkeypatch.setenv("FSR_MCP_READONLY", "1")
    out = tools.dispatch(None, "create_module", {"module": "crew"})
    assert out["error"]["type"] == "ToolDisabled"


# -- connector configuration through setup_connector ---------------------------
SCHEMA = [
    ConfigSchemaField(name="server", type="text", title="Server URL", required=True, value=None),
    ConfigSchemaField(name="api_key", type="password", title="API Key", required=False, value=None),
]


class FakeConnectors:
    def __init__(self, existing=()):
        self.existing = list(existing)
        self.saved, self.updated, self.defaults = [], [], []

    def list_configured(self, refresh=False, name=None):
        return [SimpleNamespace(name="vt")] if name in (None, "vt") else []

    def config_schema(self, connector, version=None):
        return SCHEMA

    def configurations(self, connector):
        return [SimpleNamespace(name=n, config_id=f"id-{n}", default=False) for n in self.existing]

    def upsert_configuration(self, connector, config, *, name, version=None, default=False, agent=None,
                             validate=True, autofill=True):
        self.saved.append((config, name, default))

    def update_configuration(self, connector, config_id, config, *, name, default=False, agent=None,
                             validate=True, autofill=True, version=None):
        self.updated.append((config_id, config, name))

    def healthcheck(self, connector, config=None):
        return SimpleNamespace(status="Available", message="ok")

    def default_config(self, connector, version=None):
        return {"server": "", "verify_ssl": True}

    def set_default_configuration(self, connector, config_id=None, name=None):
        self.defaults.append((config_id, name))
        return {"config_id": config_id, "default": True}


@pytest.fixture
def connectors(monkeypatch):
    fake = FakeConnectors()
    client = SimpleNamespace(connectors=fake)
    monkeypatch.setattr(CS._shared, "_live_client", lambda: client)
    return fake, client


def test_the_upsert_alias_saves_the_config_through_setup(connectors):
    fake, client = connectors
    out = tools.dispatch(client, "upsert_connector_configuration",
                         {"connector": "vt", "config": {"server": "www.virustotal.com"}, "name": "Lab"})
    assert out["status"] == "answered"
    assert fake.saved == [({"server": "www.virustotal.com"}, "Lab", True)]


def test_the_create_alias_refuses_an_existing_name(connectors):
    fake, client = connectors
    fake.existing = ["Lab"]
    out = tools.dispatch(client, "create_connector_configuration",
                         {"connector": "vt", "config": {"server": "www.virustotal.com"}, "name": "Lab"})
    assert out["status"] == "blocked" and not fake.saved


def test_the_update_alias_writes_by_config_id(connectors):
    fake, client = connectors
    fake.existing = ["Lab"]
    out = tools.dispatch(client, "update_connector_configuration",
                         {"connector": "vt", "config_id": "id-Lab", "config": {"server": "www.virustotal.com"},
                          "name": "Lab"})
    assert out["status"] == "answered"
    assert fake.updated == [("id-Lab", {"server": "www.virustotal.com"}, "Lab")] and not fake.saved


def test_the_validate_alias_checks_without_writing(connectors):
    fake, client = connectors
    out = tools.dispatch(client, "validate_connector_config",
                         {"connector": "vt", "config": {"server": "www.virustotal.com"}})
    assert out["status"] == "answered" and not fake.saved and not fake.updated


def test_the_default_config_alias_returns_the_template(connectors):
    _fake, client = connectors
    out = tools.dispatch(client, "default_connector_config", {"connector": "vt"})
    assert out == {"server": "", "verify_ssl": True}


def test_the_set_default_alias_promotes_without_rewriting(connectors):
    fake, client = connectors
    tools.dispatch(client, "set_default_connector_config", {"connector": "vt", "config_id": "id-Lab"})
    assert fake.defaults == [("id-Lab", None)] and not fake.saved and not fake.updated


def test_a_literal_secret_in_a_former_config_save_is_refused_without_echo(connectors):
    fake, client = connectors
    secret = "literal-VALUE-41"
    out = tools.dispatch(client, "upsert_connector_configuration",
                         {"connector": "vt", "config": {"server": "www.virustotal.com", "api_key": secret},
                          "name": "Lab"})
    assert out["status"] == "blocked" and not fake.saved
    assert secret not in str(out)


def test_list_playbook_runs_by_collection_alone_is_scoped_or_refused():
    from types import SimpleNamespace
    runs = {"u1": [{"name": "A", "created": "2026-01-02"}], "u2": [{"name": "B", "created": "2026-01-03"}],
            None: [{"name": "other", "created": "2026-01-04"}]}
    pb = SimpleNamespace(
        list=lambda collection=None, limit=200: [{"uuid": "u1"}, {"uuid": "u2"}] if collection == "c1" else [],
        execution_history=lambda playbook=None, playbook_uuid=None, limit=20: runs[playbook_uuid])
    c = SimpleNamespace(playbooks=pb, workflow_collections=SimpleNamespace(list=lambda name=None: [{"name": "EVAL x", "uuid": "c1"}]))
    out = tools.dispatch(c, "list_playbook_runs", {"collection": "EVAL x"})
    assert [r["name"] for r in out["runs"]] == ["B", "A"]
    bad = tools.dispatch(c, "list_playbook_runs", {"collection": "nope"})
    assert "no playbook collection named 'nope'" in bad["error"]["message"]


def test_install_connector_by_name_alone_takes_the_hub_version():
    from types import SimpleNamespace
    seen = {}
    hub = SimpleNamespace(search_available_connectors=lambda q, limit=30: [
        {"name": "zendesk-legacy", "version": "1.0.0"}, {"name": "zendesk", "version": "2.0.0"}])
    conns = SimpleNamespace(install=lambda n, version=None, wait=True, timeout=300: seen.update(n=n, v=version) or {"ok": 1},
                            list=lambda **k: [])
    c = SimpleNamespace(content_hub=hub, connectors=conns)
    tools.dispatch(c, "install_connector", {"name": "zendesk"})
    assert seen == {"n": "zendesk", "v": "2.0.0"}
    out = tools.dispatch(c, "install_connector", {"name": "nope"})
    assert "no connector named 'nope'" in out["error"]["message"]


def test_a_wide_record_is_cut_by_whole_fields_and_names_what_it_left_out():
    from fsr_agentic_toolkit.verbs.tools import _cap_output
    rec = {"name": "x", "empty": None, "blank": "", **{f"f{i}": "v" * 300 for i in range(20)}}
    out = _cap_output(rec, tool="get_record", cap=4000)
    note = out["_truncated"]
    assert out["name"] == "x" and "empty" not in out and note["empty_fields_hidden"] == 2
    assert note["omitted_fields"] and all(k not in out for k in note["omitted_fields"])
    assert "fields=" in note["hint"]


def test_offset_past_a_tools_own_limit_still_pages(monkeypatch):
    from fsr_agentic_toolkit.verbs import tools as t
    seen = {}

    def handler(client, *, limit=5):
        seen["limit"] = limit
        return {"items": list(range(limit)), "count": limit}
    spec = t.ToolSpec("probe_list", "x", t._obj({"limit": {"type": "integer"}}), handler)
    monkeypatch.setitem(t.REGISTRY, "probe_list", spec)
    out = t.dispatch(object(), "probe_list", {"limit": 3, "offset": 4})
    assert seen["limit"] == 7 and out["items"] == [4, 5, 6]
