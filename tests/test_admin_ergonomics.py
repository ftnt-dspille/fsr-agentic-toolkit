"""Admin and access ergonomics: the confirm plan, check_only without confirm,
the 403 mapping, create_user teams, hard delete, the picklist refusal, and the
CLI's tool-error shape and full output. All offline (fake clients)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pyfsr.exceptions import FortiSOARException

from fsr_agentic_toolkit import cli
from fsr_agentic_toolkit.verbs import admin_tools, tools
from fsr_agentic_toolkit.workflow_tools import WORKFLOW_SPECS
from fsr_agentic_toolkit.workflows import provision


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("FSR_MCP_READONLY", "FSR_MCP_ALLOW_TOOLS", "FSR_MCP_DENY_TOOLS", "FSR_MCP_OUTPUT_CAP"):
        monkeypatch.delenv(var, raising=False)


class _Users:
    def __init__(self):
        self.created = None
        self.deleted = None

    def get_or_create(self, loginid, password, firstname, lastname, email, roles, **kwargs):
        self.created = {"roles": roles, "kwargs": kwargs}
        return ({"email": email, "loginid": loginid}, True)

    def delete(self, user, *, hard=True):
        self.deleted = (user, hard)


class _Client:
    base_url = "https://fortisoar.example.com"

    def __init__(self):
        self.users = _Users()


# --------------------------------------------------------------------------- confirm plan


def test_confirmation_required_carries_the_plan():
    out = tools.dispatch(_Client(), "delete_record", {"module": "alerts", "ref": "abc-1", "hard": True})
    err = out["error"]
    assert err["type"] == "confirmation_required"
    assert err["plan"]["target"] == {"module": "alerts", "ref": "abc-1"}
    assert err["plan"]["arguments"]["hard"] is True
    assert "hard purge" in err["plan"]["summary"]
    assert "alerts" in err["message"] and "abc-1" in err["message"]


def test_create_user_is_a_plain_write_not_a_destructive_one():
    spec = tools.REGISTRY["create_user"]
    assert spec.mutating and not spec.destructive and spec.high_impact_when is None
    assert tools._policy_refusal(spec, {"loginid": "example.user", "roles": ["Read-Only User"],
                                        "teams": ["SOC Team"]}) is None


def test_provision_creates_need_no_confirm_but_publish_only_does():
    spec = tools.REGISTRY["provision_module"]
    assert spec.read_only_when == "check_only"
    assert tools._policy_refusal(spec, {"module": "heists", "check_only": True}) is None
    assert tools._policy_refusal(spec, {"module": "heists"}) is None
    refused = tools._policy_refusal(spec, {"publish_only": True})
    assert refused["error"]["type"] == "confirmation_required"


def test_provision_timeout_is_a_schema_argument_with_a_long_floor():
    spec = tools.REGISTRY["provision_module"]
    assert "timeout" in spec.input_schema["properties"]
    assert tools._tool_deadline({}, "provision_module") >= 600


# --------------------------------------------------------------------------- 403 mapping


def test_action_for_maps_method_and_path():
    assert admin_tools.action_for("PUT", "/api/3/alerts/abc") == ("alerts", "update")
    assert admin_tools.action_for("POST", "/api/3/alerts") == ("alerts", "create")
    assert admin_tools.action_for("DELETE", "/api/3/alerts/abc?$hardDelete=true") == ("alerts", "delete")
    assert admin_tools.action_for("POST", "/api/query/alerts") == ("alerts", "read")
    assert admin_tools.action_for("GET", "/api/integration/configuration/x/") == (None, None)


def test_403_on_update_names_module_action_and_roles(monkeypatch):
    monkeypatch.setattr(admin_tools, "caller_roles", lambda client: ["Read-Only User"])
    err = {"status_code": 403, "method": "PUT", "url": "/api/3/alerts/abc",
           "message": "Access Denied\n\nIf this is a newly created module, it may have no role permissions yet"}
    out = admin_tools.permission_error(object(), dict(err))
    assert out["message"].startswith("alerts: update denied for this user (roles: Read-Only User)")
    assert "newly created" not in out["message"]
    assert out["module"] == "alerts" and out["action"] == "update"


def test_403_team_guard_message_is_left_alone(monkeypatch):
    monkeypatch.setattr(admin_tools, "caller_roles", lambda client: ["X"])
    err = {"status_code": 403, "method": "POST", "url": "/api/3/alerts",
           "message": "A user must be on at least one team in order to create records"}
    out = admin_tools.permission_error(object(), dict(err))
    assert out["message"] == err["message"]


def test_dispatch_maps_a_module_403(monkeypatch):
    monkeypatch.setattr(admin_tools, "caller_roles", lambda client: None)

    class _Records:
        def update(self, ref, data, **kw):
            raise FortiSOARException("Access Denied", SimpleNamespace(
                status_code=403, text="Access Denied", request=SimpleNamespace(method="PUT"),
                url="https://fortisoar.example.com/api/3/alerts/abc"))

    class _C(_Client):
        def records(self, module):
            return _Records()

    monkeypatch.setattr(tools, "_prepare_write", lambda *a, **k: (a[2], []))
    out = tools.dispatch(_C(), "update_record", {"module": "alerts", "ref": "abc", "data": {"name": "x"}})
    assert out["error"]["status_code"] == 403
    assert "alerts: update denied for this user (roles: unknown" in out["error"]["message"]


# --------------------------------------------------------------------------- admin tools


def test_create_user_passes_teams_through():
    c = _Client()
    tools.dispatch(c, "create_user", {
        "loginid": "example.user", "firstname": "P", "lastname": "F", "email": "p@example.com",
        "roles": ["Read-Only User"], "teams": ["SOC Team"], "confirm": True})
    assert c.users.created["kwargs"] == {"teams": ["SOC Team"]}


def test_setup_connector_delete_is_confirm_gated():
    spec = tools.REGISTRY["setup_connector"]
    assert spec.confirm_when == "delete"
    assert tools._policy_refusal(spec, {"connector": "whois-rdap", "config_name": "x"}) is None
    refused = tools._policy_refusal(spec, {"connector": "whois-rdap", "config_name": "x", "delete": True})
    assert refused["error"]["type"] == "confirmation_required"
    assert refused["error"]["plan"]["target"]["config_name"] == "x"
    assert tools._policy_refusal(spec, {"connector": "whois-rdap", "delete": True, "confirm": True}) is None


def test_setup_connector_delete_removes_the_named_configuration(monkeypatch):
    from fsr_agentic_toolkit.workflows import connector_setup as cs

    calls = {}

    class _Conn:
        def resolve_config(self, connector, name):
            calls["resolve"] = (connector, name)
            return "cfg-1"

        def delete_configuration(self, cid):
            calls["deleted"] = cid

    client = SimpleNamespace(connectors=_Conn())
    monkeypatch.setattr(cs._shared, "_live_client", lambda: client)
    res = cs.setup_connector("whois-rdap", config_name="example cfg", delete=True)
    assert calls == {"resolve": ("whois-rdap", "example cfg"), "deleted": "cfg-1"}
    assert res.status == "answered"


def test_provision_creates_the_picklists_it_is_given(monkeypatch):
    created = []

    class _PL:
        def get_picklist(self, name):
            return None

        def get_or_create_picklist(self, name, options=None):
            created.append((name, options))
            return object(), True

    admin = _Admin()
    client = SimpleNamespace(modules_admin=admin, roles=None, picklists=_PL())
    monkeypatch.setattr(provision._shared, "_live_client", lambda: client)
    res = provision.provision_module("example_box", check_only=True,
                                     fields=[{"name": "level", "type": "picklist", "picklist": "Example Level"}],
                                     picklists={"Example Level": ["Low", "High"]})
    assert created == []  # check_only writes nothing
    assert res.status != "blocked"
    res = provision.provision_module("example_box",
                                     fields=[{"name": "level", "type": "picklist", "picklist": "Example Level"}],
                                     picklists={"Example Level": ["Low", "High"]})
    assert created == [("Example Level", ["Low", "High"])]


def test_delete_record_hard_is_passed_to_the_records_api():
    seen = {}

    class _Records:
        def delete(self, ref, *, hard=False):
            seen["hard"] = hard

    class _C(_Client):
        def records(self, module):
            return _Records()

    out = tools.dispatch(_C(), "delete_record", {"module": "workflow_collections", "ref": "u", "hard": True,
                                                 "confirm": True})
    assert seen["hard"] is True and out["hard"] is True


# --------------------------------------------------------------------------- provision picklists


class _Picklists:
    def __init__(self, known):
        self.known = set(known)

    def get_picklist(self, name):
        return object() if name in self.known else None


class _Admin:
    def __init__(self):
        self.created = []

    def fields_from_specs(self, module, specs):
        return list(specs)

    def pending_changes(self):
        return []

    def publish(self, **kw):
        return None

    def is_published(self, module):
        return False

    def get_staging(self, module):
        return None

    def create_module(self, *a, **k):
        self.created.append(a)


def test_provision_refuses_a_missing_picklist_before_writing(monkeypatch):
    admin = _Admin()
    client = SimpleNamespace(modules_admin=admin, roles=None, picklists=_Picklists({"Severity"}))
    monkeypatch.setattr(provision._shared, "_live_client", lambda: client)
    res = provision.provision_module("example_box", fields=[
        {"name": "severity", "type": "picklist", "picklist": "Sevrity"}])
    assert res.status == "blocked"
    assert admin.created == []
    assert "Sevrity" in json.dumps(res.to_tool())
    assert "picklists=" in json.dumps(res.to_tool())


def test_already_granted_role_is_not_granted_again():
    class _Roles:
        def __init__(self):
            self.granted = []

        def module_permissions(self, role):
            return [{"canRead": True, "canCreate": True, "canUpdate": True, "canDelete": True,
                     "module": {"type": "example_box"}}]

        def grant_module_permissions(self, role, **kw):
            self.granted.append(role)

    roles = _Roles()
    assert provision._already_granted(roles, "Full App Permissions", "example_box") is True
    assert provision._already_granted(roles, "Full App Permissions", "other") is False


def test_provision_spec_lists_timeout_and_read_only_when():
    spec = next(s for s in WORKFLOW_SPECS if s.name == "provision_module")
    assert spec.read_only_when == "check_only"
    assert "timeout" in spec.input_schema["properties"]


# --------------------------------------------------------------------------- CLI


def test_cli_setup_failure_is_the_tool_error_shape(monkeypatch, capsys):
    monkeypatch.delenv("FSR_BASE_URL", raising=False)
    monkeypatch.setenv("PYFSR_INSTANCES", "/nonexistent/instances.toml")
    rc = cli.main(["call", "whoami", "{}", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "error" in out and out["error"]["tool"] == "whoami"


def test_cli_call_json_is_not_capped(monkeypatch, capsys):
    big = {"rows": ["x" * 200 for _ in range(60)]}
    fake = tools.ToolSpec("probe_big_output", "d", {"type": "object", "properties": {}},
                          lambda client: big)
    monkeypatch.setitem(tools.REGISTRY, "probe_big_output", fake)
    monkeypatch.setattr(tools, "_cap_output", lambda result, **kw: {"truncated": True})
    assert tools.dispatch(_Client(), "probe_big_output", {}) == {"truncated": True}
    assert tools.dispatch(_Client(), "probe_big_output", {}, full=True) == big


def test_cli_surface_lists_search_records_arguments(capsys):
    cli.main(["tools"])
    text = capsys.readouterr().out
    line = next(ln for ln in text.splitlines() if ln.startswith("search_records"))
    assert "args:" in text[text.index(line):text.index(line) + 300] or "module" in text


# --------------------------------------------------------------------------- verify_write picklist rename


def test_verify_reports_a_renamed_picklist_item_by_id(monkeypatch):
    from fsr_agentic_toolkit.workflows import verify as V

    item = {"@id": "/api/3/picklists/9f1c", "itemValue": "Investigating (renamed)"}
    monkeypatch.setattr(V, "_read_record", lambda module, uuid: ({"status": item}, ""))
    res = V.verify_effect(module="alerts", uuid="a1",
                          fields={"status": {"@id": "/api/3/picklists/9f1c", "itemValue": "Investigating"}})
    text = json.dumps(res.to_tool())
    assert "value renamed: 'Investigating' -> 'Investigating (renamed)'" in text
    assert res.status == "answered"


def test_verify_label_mismatch_points_at_the_item_id(monkeypatch):
    from fsr_agentic_toolkit.workflows import verify as V

    item = {"@id": "/api/3/picklists/9f1c", "itemValue": "Investigating (renamed)"}
    monkeypatch.setattr(V, "_read_record", lambda module, uuid: ({"status": item}, ""))
    res = V.verify_effect(module="alerts", uuid="a1", fields={"status": "Investigating"})
    text = json.dumps(res.to_tool())
    assert "did not take effect" in text and "/api/3/picklists/9f1c" in text


# --------------------------------------------------------------------------- setup_connector onchange


def test_onchange_sub_fields_are_in_the_schema_and_required_only_when_revealed():
    from fsr_agentic_toolkit.workflows.connector_setup import _flatten_schema

    rows = [{"name": "auth_method", "type": "select", "required": True,
             "onchange": {"Username/Password": [{"name": "username", "type": "text", "required": True},
                                                 {"name": "password", "type": "password", "required": True}],
                          "API Key": [{"name": "api_key", "type": "password", "required": True}]}},
            {"name": "address", "type": "text", "required": True}]
    schema = _flatten_schema(rows)
    assert {"auth_method", "address", "username", "password", "api_key"} <= set(schema)
    assert schema["username"]["revealed_by"] == {"auth_method": "Username/Password"}
    assert "revealed_by" not in schema["auth_method"]
