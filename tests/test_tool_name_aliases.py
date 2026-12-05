"""Renamed tools keep their former names as hidden dispatch aliases, so saved
MCP calls, scripts and skills that use the old name keep working. The alias
resolves to the same spec but is never advertised (only the current name shows
in the catalog). All offline."""
from __future__ import annotations

from fsr_agentic_toolkit.verbs import tools

# former name -> current name
RENAMES = {
    "orient": "survey_box",
    "debug_run": "debug_playbook_run",
    "verify_effect": "verify_write",
    "publish": "provision_module",
    "execution_context": "get_execution_context",
    "record_lifecycle": "record_timeline",
    "map_use_case": "plan_use_case",
    "audit_activities": "record_timeline",
    "default_connector_config": "setup_connector",
    "schedule_audit": "debug_playbook_run",
    "diagnose_run": "debug_playbook_run",
    # consolidated into a merged tool (see test_consolidated_tools.py for the argument mapping)
    "diagnose_playbook_run": "debug_playbook_run",
    "diagnose_trigger": "debug_playbook_run",
    "diagnose_schedule": "debug_playbook_run",
    "last_playbook_run": "list_playbook_runs",
    "wait_for_playbook_run": "get_playbook_run",
    "query_records": "find_records",
    "count_records": "find_records",
    "count_by": "find_records",
    "find_duplicates": "find_records",
    "get_or_create_record": "upsert_record",
    "list_picklists": "picklists",
    "get_picklist_values": "picklists",
    "resolve_picklist": "picklists",
    "create_connector_configuration": "setup_connector",
    "update_connector_configuration": "setup_connector",
    "upsert_connector_configuration": "setup_connector",
    "validate_connector_config": "setup_connector",
    "get_default_connector_config": "setup_connector",
    "set_default_connector_config": "setup_connector",
    "create_module": "provision_module",
    "get_record_history": "record_timeline",
    "list_record_activity": "record_timeline",
    "list_comments": "record_timeline",
}


def test_each_old_name_resolves_to_the_renamed_spec():
    for old, new in RENAMES.items():
        assert new in tools.REGISTRY, f"current name {new} missing"
        assert old in tools.REGISTRY, f"alias {old} dropped"
        assert tools.REGISTRY[old] is tools.REGISTRY[new], f"{old} must alias {new}"
        assert tools.REGISTRY[new].name == new


def test_aliases_are_never_advertised():
    advertised = {t.name for t in tools.enabled_tools()}
    for old, new in RENAMES.items():
        assert old not in advertised, f"former name {old} leaked into the catalog"
        assert new in advertised, f"current name {new} not advertised"


def test_an_alias_dispatches_like_the_current_name():
    # Routing by an alias reaches the handler, not the UnknownTool path. Use a
    # client-free tool (plan_use_case ignores the client, reads a local store) and
    # omit its required arg: the handler raises a plain arg error, proving the
    # alias resolved -- and no appliance or network is touched.
    out = tools.dispatch(None, "map_use_case", {})
    assert isinstance(out, dict) and "error" in out
    assert out["error"].get("type") != "UnknownTool"


def test_deny_on_a_former_name_still_blocks_the_renamed_tool(monkeypatch):
    # No fail-open: a deny set with the OLD name keeps holding after the rename.
    monkeypatch.setenv("FSR_MCP_DENY_TOOLS", "publish")
    names = {t["name"] for t in tools.tool_schemas()}
    assert "publish_module_changes" not in names
    # and both the new name and the alias are refused at dispatch
    for n in ("publish_module_changes", "publish"):
        out = tools.dispatch(None, n, {"confirm": True})
        assert out["error"]["type"] == "ToolDisabled", n


def test_allow_on_a_former_name_surfaces_the_renamed_tool(monkeypatch):
    monkeypatch.setenv("FSR_MCP_ALLOW_TOOLS", "survey_box,orient")
    names = {t["name"] for t in tools.tool_schemas()}
    assert names == {"survey_box"}  # the alias in the pattern still selects it
