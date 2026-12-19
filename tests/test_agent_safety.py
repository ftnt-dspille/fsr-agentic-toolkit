"""Safety gate + new agent tools: readonly/allow/deny policy, destructive hints,
error enrichment, and the whoami/create_user/list_connector_operations/
install_connector handlers. All offline (fake client, env monkeypatching)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pyfsr.exceptions import (
    ConfigurationExistsError,
    ConfigValidationError,
    ConnectorConfigNotFoundError,
    FortiSOARException,
)
from pyfsr.schema import OwnershipNotSupported

from fsr_agentic_toolkit.verbs import tools

# --------------------------------------------------------------------------- fakes


class _FakeUsers:
    def whoami(self):
        return {"loginid": "analyst", "email": "analyst@example.com"}

    def identify(self):
        from pyfsr.models import CallerIdentity  # what pyfsr's identify() returns

        return CallerIdentity(**self.whoami(), auth_mode="jwt")

    def get_or_create(self, loginid, password, firstname, lastname, email, roles, **kwargs):
        self.created = {"loginid": loginid, "password": password, "email": email, "roles": roles, "kwargs": kwargs}
        return ({"email": email, "loginid": loginid}, True)


class _FakeSystem:
    def version(self):
        return {"version": "8.0.0"}


class _Op:
    def __init__(self, name):
        self._d = {
            "operation": name,
            "title": name.replace("_", " ").title(),
            "description": f"does {name}",
            "parameters": [{"name": "ip", "title": "IP", "type": "text", "required": True}],
        }

    def model_dump(self):
        return self._d


class _FakeConnectors:
    def __init__(self):
        self.installed = []
        self.box = []  # what the box lists afterwards: SimpleNamespace(name, version)

    def clear_cache(self):
        pass

    def list_configured(self, refresh=False):
        return list(self.box)

    def operations(self, connector, *, version=None):
        self.ops_asked = (connector, version)
        return [_Op("get_reputation_ip"), _Op("submit_url")]

    def install(self, name, *, version=None, wait=True, timeout=300.0):
        self.installed.append(("hub", name, version))
        self.box.append(SimpleNamespace(name=name, version=version or "2.0.0"))
        return {"name": name, "status": "finished"}

    def install_from_dir(self, source_dir, *, replace=True, wait=False, timeout=300.0, on_existing_version="bump_patch", **route):
        self.route = route
        self.installed.append(("dir", source_dir, replace))
        self.box.append(SimpleNamespace(name="custom-conn", version="1.0.0"))
        return {"name": "custom-conn", "version": "1.0.0"}

    def install_from_file(self, path, *, replace=False, wait=True, timeout=300.0, on_existing_version="bump_patch"):
        self.installed.append(("file", path, replace))
        self.box.append(SimpleNamespace(name="custom-conn", version="1.0.0"))
        return {"name": "custom-conn", "version": "1.0.0", "status": "finished"}

    def healthcheck(self, name, config=None):
        return {"status": "Available", "connector": name}

    def republish(self, name):
        self.republished = getattr(self, "republished", []) + [name]
        return {"republished": name}


class _FakeClient:
    base_url = "https://fortisoar.example.com"

    def __init__(self):
        self.users = _FakeUsers()
        self.system = _FakeSystem()
        self.connectors = _FakeConnectors()
        # Content Hub: an install by name alone takes the hub's version
        self.content_hub = SimpleNamespace(search_available_connectors=lambda q, limit=30: [
            {"name": "virustotal", "version": "2.0.0"}])

    def version(self):  # API-key-safe probe (/cyops_version.json, /api/3/appliances)
        return {"version": "8.0.0"}


@pytest.fixture
def client():
    return _FakeClient()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("FSR_MCP_READONLY", "FSR_MCP_ALLOW_TOOLS", "FSR_MCP_DENY_TOOLS"):
        monkeypatch.delenv(var, raising=False)


# --------------------------------------------------------------------------- classification


def test_destructive_tools_are_exactly_the_documented_set():
    destructive = {t.name for t in tools.list_tools() if t.destructive}
    assert destructive == {
        # deletes state
        "delete_record",
        "delete_module",
        "delete_dashboard", "delete_playbook_collection",
        "delete_schedule",
        # cancels a run parked on a person and deletes the input it holds
        "terminate_playbook_run",
        # arbitrary commands over SSH: they can restart, rewrite or upgrade the box
        "run_csadm_command",
        "run_any_command",
    }


def test_destructive_when_marks_only_the_risky_calls():
    # Creates, grants, publishes and resumes are mutating only; a tool is destructive-hinted on the calls
    # whose arguments say it overwrites, deletes or commits everything staged. Hint only: nothing is refused.
    per_call = {t.name: t.destructive_when for t in tools.list_tools() if t.destructive_when}
    assert set(per_call) == {"install_connector", "deploy_widget", "provision_module", "setup_connector", "create_dashboard"}
    assert per_call["create_dashboard"]({"name": "d", "replace": True}) and not per_call["create_dashboard"]({"name": "d"})
    assert per_call["install_connector"]({"replace": True}) and per_call["install_connector"]({"on_existing_version": "allow"})
    assert not per_call["install_connector"]({"name": "virustotal"})
    assert per_call["deploy_widget"]({"path": "x", "bump": "none"}) and not per_call["deploy_widget"]({"path": "x"})
    assert per_call["provision_module"]({"publish_only": True}) and not per_call["provision_module"]({"module": "m"})
    assert per_call["setup_connector"]({"connector": "c", "delete": True}) and not per_call["setup_connector"]({"connector": "c"})


def test_every_destructive_tool_is_mutating():
    for t in tools.list_tools():
        if t.destructive:
            assert t.mutating, f"{t.name} is destructive but not mutating"


def test_write_shaped_names_are_flagged_mutating():
    # Relationship assertion, not a parallel list: any tool whose NAME says it
    # writes must carry mutating=True, so a new write tool can't ship unflagged.
    write_prefixes = (
        "create_",
        "update_",
        "delete_",
        "upsert_",
        "install_",
        "publish",
        "set_default",
        "schedule_playbook",
        "trigger_",
        "run_connector",
    )
    for t in tools.list_tools():
        if t.name.startswith(write_prefixes):
            assert t.mutating, f"{t.name} looks like a write tool but mutating=False"


def test_readonly_tools_are_not_flagged():
    for name in ("list_modules", "get_record", "search_records", "whoami", "list_connector_operations"):
        assert not tools.get_tool(name).mutating


# --------------------------------------------------------------------------- policy filtering


def test_readonly_hides_mutating_tools(monkeypatch):
    monkeypatch.setenv("FSR_MCP_READONLY", "1")
    names = {t["name"] for t in tools.tool_schemas()}
    assert "get_record" in names and "whoami" in names
    for t in tools.list_tools():
        if t.mutating:
            assert t.name not in names


def test_readonly_refuses_dispatch(monkeypatch, client):
    monkeypatch.setenv("FSR_MCP_READONLY", "true")
    out = tools.dispatch(client, "create_record", {"module": "alerts", "data": {}})
    assert out["error"]["type"] == "ToolDisabled"
    assert "read-only" in out["error"]["message"]


def test_allow_globs_narrow_the_surface(monkeypatch, client):
    monkeypatch.setenv("FSR_MCP_ALLOW_TOOLS", "list_*,get_record,whoami")
    names = {t["name"] for t in tools.tool_schemas()}
    # an allow on a former name surfaces its merged tool too (list_picklists -> picklists)
    former_list = {n for n in names if any(a.startswith("list_") for a in tools.REGISTRY[n].aliases)}
    assert names and all(n.startswith("list_") or n in {"get_record", "whoami"} or n in former_list for n in names)
    out = tools.dispatch(client, "create_record", {"module": "alerts", "data": {}})
    assert out["error"]["type"] == "ToolDisabled"


def test_deny_globs_hide_tools(monkeypatch, client):
    monkeypatch.setenv("FSR_MCP_DENY_TOOLS", "schedule_*,delete_*")
    names = {t["name"] for t in tools.tool_schemas()}
    assert not any(n.startswith(("schedule_", "delete_")) for n in names)
    out = tools.dispatch(client, "delete_record", {"module": "alerts", "ref": "u1", "confirm": True})
    assert out["error"]["type"] == "ToolDisabled"


def test_policy_filters_anthropic_and_openai_exports(monkeypatch):
    monkeypatch.setenv("FSR_MCP_READONLY", "yes")
    assert all(not tools.get_tool(t["name"]).mutating for t in tools.to_anthropic_tools())
    assert all(not tools.get_tool(t["function"]["name"]).mutating for t in tools.to_openai_tools())


# --------------------------------------------------------------------------- no confirm gate


def test_destructive_tool_runs_without_any_confirm_argument(client):
    class _Recs:
        def delete(self, ref, hard=False):
            self.deleted = (ref, hard)

    recs = _Recs()
    client.records = lambda module: recs
    out = tools.dispatch(client, "delete_record", {"module": "alerts", "ref": "u1"})
    assert out == {"deleted": "u1", "module": "alerts", "hard": False}
    assert recs.deleted == ("u1", False)


@pytest.mark.parametrize("value", [True, False, "yes"])
def test_a_stale_confirm_argument_is_dropped_silently(client, value):
    # Older clients and skills still send confirm: it must neither error nor reach the handler.
    class _Recs:
        def delete(self, ref, hard=False):
            self.deleted = (ref, hard)

    recs = _Recs()
    client.records = lambda module: recs
    out = tools.dispatch(client, "delete_record", {"module": "alerts", "ref": "u1", "confirm": value})
    assert out == {"deleted": "u1", "module": "alerts", "hard": False}
    assert recs.deleted == ("u1", False)


def test_no_tool_schema_or_handler_takes_confirm():
    import inspect
    for t in tools.list_tools():
        assert "confirm" not in t.rendered_schema()["properties"], t.name
        assert "confirm" not in inspect.signature(t.handler).parameters, t.name


def test_rendered_schema_does_not_mutate_the_spec():
    spec = tools.get_tool("delete_record")
    spec.rendered_schema()
    assert "offset" not in spec.input_schema["properties"]


# --------------------------------------------------------------------------- error enrichment


class _FakeRequest:
    method = "POST"
    url = "https://fortisoar.example.com/api/3/alerts?x=1"


class _FakeResponse:
    status_code = 400
    request = _FakeRequest()
    url = "https://fortisoar.example.com/api/3/alerts?x=1"
    text = '{"hydra:description": "Invalid severity IRI"}'


def test_agent_error_carries_method_url_and_body(client):
    def boom(module):
        raise FortiSOARException("Bad Request", response=_FakeResponse())

    client.records = boom
    out = tools.dispatch(client, "create_record", {"module": "alerts", "data": {}})
    err = out["error"]
    assert err["status_code"] == 400
    assert err["method"] == "POST"
    assert err["url"] == "/api/3/alerts?x=1"
    assert "Invalid severity IRI" in err["body"]


def test_agent_error_body_is_truncated(client):
    class _BigResponse(_FakeResponse):
        text = "x" * 5000

    def boom(module):
        raise FortiSOARException("Bad Request", response=_BigResponse())

    client.records = boom
    out = tools.dispatch(client, "create_record", {"module": "alerts", "data": {}})
    assert len(out["error"]["body"]) <= 620


def test_agent_error_surfaces_structured_connector_config_fields():
    exc = ConnectorConfigNotFoundError("imap", "prod-1", ["default", "prod"])
    err = tools._agent_error(exc, tool="setup_connector")["error"]
    assert err["connector"] == "imap"
    assert err["config_name"] == "prod-1"
    assert err["available"] == ["default", "prod"]
    assert "available names" in err["next_action"]


def test_agent_error_surfaces_the_existing_configuration_hint():
    exc = ConfigurationExistsError("imap", "prod")
    err = tools._agent_error(exc, tool="setup_connector")["error"]
    assert err["config_name"] == "prod"
    assert "upsert_configuration" in err["next_action"]


def test_agent_error_carries_config_validation_problems():
    exc = ConfigValidationError("bad config", errors=[{"field": "host", "message": "required"}])
    err = tools._agent_error(exc, tool="setup_connector")["error"]
    assert err["problems"] == [{"field": "host", "message": "required"}]
    assert "do not resend unchanged" in err["next_action"]


def test_agent_error_tells_the_agent_to_drop_owners():
    err = tools._agent_error(OwnershipNotSupported("owners dropped"), tool="create_record")["error"]
    assert "not team-ownable" in err["next_action"]


# --------------------------------------------------------------------------- new tools


def test_whoami_returns_user_base_url_and_version(client):
    out = tools.dispatch(client, "whoami", {})
    assert out["user"]["loginid"] == "analyst"
    assert out["auth_mode"] == "jwt"
    assert out["base_url"] == "https://fortisoar.example.com"
    assert out["version"] == {"version": "8.0.0"}


def test_whoami_version_failure_is_soft(client):
    def _boom():
        raise RuntimeError("no version endpoint answered")

    client.version = _boom
    out = tools.dispatch(client, "whoami", {})
    assert out["user"]["loginid"] == "analyst"
    assert "version_error" in out


def test_create_user_is_get_or_create(client):
    out = tools.dispatch(
        client,
        "create_user",
        {
            "loginid": "analyst1",
            "password": "pw",
            "firstname": "Ana",
            "lastname": "Lyst",
            "email": "ana@example.com",
            "roles": ["Security Analyst"],
            "options": {"access_type": "concurrent"},
            "confirm": True,
        },
    )
    assert out["created"] is True
    assert out["user"]["email"] == "ana@example.com"
    assert client.users.created["kwargs"] == {"access_type": "concurrent"}


def test_list_connector_operations_slims_live_ops(client):
    out = tools.dispatch(client, "list_connector_operations", {"connector": "virustotal"})
    assert out["count"] == 2
    op = out["operations"][0]
    assert op["operation"] == "get_reputation_ip"
    assert op["parameters"] == [{"name": "ip", "title": "IP", "type": "text", "required": True}]
    assert client.connectors.ops_asked == ("virustotal", None)


def test_install_connector_from_hub_with_healthcheck(client):
    out = tools.dispatch(client, "install_connector", {"name": "virustotal", "confirm": True})
    assert client.connectors.installed == [("hub", "virustotal", "2.0.0")]
    assert out["healthcheck"]["status"] == "Available"
    assert out["installed_version"] == "2.0.0"  # read back from the box, not the request


def test_install_connector_from_file(client):
    out = tools.dispatch(
        client, "install_connector", {"path": "/tmp/custom-conn.tgz", "replace": True, "confirm": True}
    )
    assert client.connectors.installed == [("file", "/tmp/custom-conn.tgz", True)]
    assert out["install"]["name"] == "custom-conn"
    assert out["installed_version"] == "1.0.0"
    # a local bundle changed files under a same-named module: the workers are recycled
    assert client.connectors.republished == ["custom-conn"]
    assert out["republish"] == {"republished": "custom-conn"}


def test_install_connector_from_hub_does_not_republish(client):
    tools.dispatch(client, "install_connector", {"name": "virustotal", "confirm": True})
    assert not getattr(client.connectors, "republished", [])


def test_republish_connector_is_a_write_that_recycles_the_workers(client):
    assert tools.REGISTRY["republish_connector"].mutating
    out = tools.dispatch(client, "republish_connector", {"connector": "virustotal"})
    assert client.connectors.republished == ["virustotal"] and out == {"republished": "virustotal"}


def test_install_connector_requires_name_or_path(client):
    out = tools.dispatch(client, "install_connector", {"confirm": True})
    assert out["error"]["type"] == "ValueError"


def test_replacing_an_installed_connector_is_destructive_but_runs(client):
    spec = tools.REGISTRY["install_connector"]
    assert spec.destructive_when({"path": "/tmp/custom-conn.tgz", "replace": True})
    assert spec.destructive_when({"path": "/tmp/custom-conn.tgz", "on_existing_version": "allow"})
    assert not spec.destructive_when({"name": "virustotal"})
    out = tools.dispatch(client, "install_connector", {"path": "/tmp/custom-conn.tgz", "replace": True})
    assert "error" not in out
    assert client.connectors.installed == [("file", "/tmp/custom-conn.tgz", True)]


_LAB_YAML = """
collection: Agent Lab Pack
visible: true
playbooks:
  - name: Agent Lab Hello
    steps:
      - name: Start
        type: start
        next: Set Var
      - name: Set Var
        type: set_variable
        next: Done
        vars:
          greeting: "hello from the agent lab"
      - name: Done
        type: end
"""


def _has_playbooks_extra() -> bool:
    try:
        import fsr_playbooks  # noqa: F401
    except ImportError:
        return False
    return True


@pytest.mark.skipif(not _has_playbooks_extra(), reason="fsr_playbooks (pyfsr[playbooks]) not installed")
def test_compile_playbook_yaml_offline(client):
    out = tools.dispatch(client, "compile_playbook_yaml", {"yaml_text": _LAB_YAML})
    assert out["ok"] is True
    assert out["playbooks"] == ["Agent Lab Hello"]
    assert out["collection"] == "Agent Lab Pack"


@pytest.mark.skipif(not _has_playbooks_extra(), reason="fsr_playbooks (pyfsr[playbooks]) not installed")
def test_publish_playbook_compiles_then_deploys_a_collection(client):
    # deploy(), not a bare workflow upsert: upserted workflows alone run but
    # appear in no visible collection (live-verified on 8.0.0).
    class _WC:
        def deploy(self, data, *, overwrite_changed=False):
            self.envelope = data
            self.overwrite_changed = overwrite_changed
            return {"collection": "Agent Lab Pack", "created": 1, "updated": 0}

    client.workflow_collections = _WC()
    out = tools.dispatch(client, "publish_playbook", {"yaml_text": _LAB_YAML})
    assert out["ok"] and out["published"]
    assert out["collection"] == "Agent Lab Pack"
    env = client.workflow_collections.envelope
    rows = env["data"][0]["workflows"]
    assert rows and "uuid" in rows[0] and len(rows[0]["steps"]) == 3
    assert client.workflow_collections.overwrite_changed is False


@pytest.mark.skipif(not _has_playbooks_extra(), reason="fsr_playbooks (pyfsr[playbooks]) not installed")
def test_publish_playbook_blocks_on_compile_errors(client):
    called = {}

    class _PB:
        def upsert_playbooks(self, rows):
            called["rows"] = rows

    client.playbooks = _PB()
    bad_yaml = "collection: X\nplaybooks:\n  - name: Y\n    steps: []\n"
    out = tools.dispatch(client, "publish_playbook", {"yaml_text": bad_yaml})
    assert out["ok"] is False and out["published"] is False
    assert out["errors"]
    assert "rows" not in called


def test_compile_playbook_yaml_without_extra_gives_install_hint(client, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_fsr_playbooks(name, *args, **kwargs):
        if name.startswith("fsr_playbooks"):
            raise ImportError("No module named 'fsr_playbooks'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_fsr_playbooks)
    out = tools.dispatch(client, "compile_playbook_yaml", {"yaml_text": "name: x"})
    assert "pyfsr[playbooks]" in out["error"]["message"]


def test_create_user_generates_password_when_omitted(client):
    out = tools.dispatch(
        client,
        "create_user",
        {"loginid": "a2", "firstname": "A", "lastname": "B", "email": "a2@example.com",
         "roles": ["Security Analyst"], "confirm": True},
    )
    pw = out["generated_password"]
    assert pw == client.users.created["password"]
    assert len(pw) >= 16
    assert any(c.isupper() for c in pw) and any(c.islower() for c in pw)
    assert any(c.isdigit() for c in pw) and any(not c.isalnum() for c in pw)
    assert out["sensitive"] == ["generated_password"]
    assert "password" not in tools.REGISTRY["create_user"].input_schema["required"]


def test_create_user_given_password_is_not_echoed(client):
    out = tools.dispatch(
        client,
        "create_user",
        {"loginid": "a3", "password": "Given-Pw-123!", "firstname": "A", "lastname": "B",
         "email": "a3@example.com", "roles": ["Security Analyst"], "confirm": True},
    )
    assert "generated_password" not in out
    assert "Given-Pw-123!" not in str(out)


def test_api_only_no_appliance_shell_tools():
    """The toolkit reaches FortiSOAR through its API only; shell tools are a human CLI."""
    import inspect

    names = {t.name for t in tools.list_tools()}
    assert not {n for n in names if n.startswith("appliance_")}
    assert "pyfsr.cli.appliance" not in inspect.getsource(tools)


def test_a_wrong_argument_name_lists_the_accepted_ones():
    out = tools.dispatch(object(), "get_record", {"module": "alerts", "record_key": "x"})
    err = out["error"]
    assert err["type"] == "UnknownArgument" and "ref" in err["accepted"] and "'ref'" in err["message"]


def test_install_connector_from_folder_packs_it(client, tmp_path):
    (tmp_path / "info.json").write_text("{}")
    out = tools.dispatch(client, "install_connector", {"path": str(tmp_path), "confirm": True})
    assert client.connectors.installed == [("dir", str(tmp_path), False)]
    assert out["install"]["name"] == "custom-conn"
    assert out["installed_version"] == "1.0.0"
    assert client.connectors.republished == ["custom-conn"]


def test_install_connector_refuses_a_folder_without_info_json(client, tmp_path):
    out = tools.dispatch(client, "install_connector", {"path": str(tmp_path), "confirm": True})
    assert "not a connector folder" in str(out)
    assert client.connectors.installed == []


def test_no_advertised_text_asks_for_a_confirm_argument():
    # Regression guard: the approval gate is the MCP client's, so no tool description, argument description or
    # server instruction may tell the model to pass confirm / confirm_install.
    import re

    from fsr_agentic_toolkit.verbs.mcp import OPERATING_GUIDE

    pattern = re.compile(r"confirm(_install)?\s*[:=]\s*true|needs? confirm|confirm_install", re.IGNORECASE)

    def texts(schema):
        for prop in (schema.get("properties") or {}).values():
            yield prop.get("description", "")

    for t in tools.list_tools():
        assert not pattern.search(t.advertised_description), t.name
        for text in texts(t.rendered_schema()):
            assert not pattern.search(text), t.name
    assert not pattern.search(OPERATING_GUIDE)


def test_install_connector_with_an_agent_passes_it_and_the_server_side_hosts(client, tmp_path, monkeypatch):
    (tmp_path / "info.json").write_text("{}")
    monkeypatch.setattr(tools, "_agent_hosts", lambda: {"edge-1": "HOST"})
    tools.dispatch(client, "install_connector", {"path": str(tmp_path), "agent": "edge-1", "confirm": True})
    assert client.connectors.route == {"agent": "edge-1", "agent_host": {"edge-1": "HOST"}}


def test_install_connector_without_an_agent_is_tenant_only(client, tmp_path, monkeypatch):
    (tmp_path / "info.json").write_text("{}")
    monkeypatch.setattr(tools, "_agent_hosts", lambda: {})
    tools.dispatch(client, "install_connector", {"path": str(tmp_path), "confirm": True})
    assert client.connectors.route == {}


def test_install_connector_agent_needs_a_path(client):
    out = tools.dispatch(client, "install_connector", {"name": "virustotal", "agent": "edge-1", "confirm": True})
    assert "tenant only" in str(out) and client.connectors.installed == []
