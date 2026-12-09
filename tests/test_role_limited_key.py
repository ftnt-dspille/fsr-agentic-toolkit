"""A role-limited API key: refusals are MCP errors, default writes do not need picklist metadata, whoami is honest.

The box refuses a role-limited key's reads of the module metadata and the picklist catalog, and a refused
write comes back as data. These tests pin the three fixes: a refusal sets ``isError``; a write with the default
``resolve_picklists=true`` is sent as given when the catalog is unreadable; ``whoami`` reports the key's effective
module access and says plainly that the key cannot read its role names.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from pyfsr.exceptions import FortiSOARException
from pyfsr.exceptions import PermissionError as FortiSOARPermissionError
from pyfsr.models import CallerIdentity

from fsr_agentic_toolkit.verbs import admin_tools, mcp, tools


def _refusal(method="PUT", url="https://fortisoar.example.com/api/3/alerts/abc"):
    return FortiSOARException("Access Denied.", SimpleNamespace(
        status_code=403, text="Access Denied.", request=SimpleNamespace(method=method), url=url))


class _Denied:
    """A client whose every record write is refused with the box's 403."""

    base_url = "https://fortisoar.example.com"

    def records(self, module):
        raise _refusal()


class _Unreadable:
    """Stands in for a role-limited key: the schema and the picklist catalog are refused."""

    def get(self, module):
        raise FortiSOARPermissionError("Access Denied.")

    def list(self):
        raise FortiSOARPermissionError("Access Denied.")


class _RoleKey:
    """A pyfsr-like client for a role-limited key that can update alerts but read no metadata."""

    base_url = "https://fortisoar.example.com"

    def __init__(self, *, readable=False):
        self.schema = _Unreadable() if not readable else SimpleNamespace(get=lambda module: object())
        self.picklists = _Unreadable() if not readable else SimpleNamespace(list=list)
        self.calls = []

    def records(self, module):
        client = self

        class _Records:
            def update(self, ref, data, **kw):
                client.calls.append({"ref": ref, "data": dict(data), **kw})
                return {"@id": f"/api/3/alerts/{ref}", "uuid": ref, **data}

            def create(self, data, **kw):
                client.calls.append({"data": dict(data), **kw})
                return {"@id": "/api/3/alerts/new", "uuid": "new", **data}

            def verify_write(self, ref, data, rec):
                return {"verified": True}

        return _Records()


# -- 1. a refusal is an MCP error ------------------------------------------------------------

def test_success_result_is_not_an_mcp_error():
    content = mcp._text_content({"uuid": "abc"})
    assert content.is_error is False
    assert mcp.call_result(content).is_error is False


def test_error_envelope_is_an_mcp_error():
    content = mcp._text_content({"error": {"type": "PermissionError", "message": "alerts: update denied"}})
    assert content.is_error is True
    assert mcp.call_result(content).is_error is True


def test_a_refused_write_reaches_the_client_as_an_error_with_module_and_tool(monkeypatch):
    monkeypatch.setattr(admin_tools, "caller_roles", lambda client: None)
    monkeypatch.setattr(tools, "_prepare_write", lambda client, module, data, **k: (data, []))
    content = mcp._route_call(mcp._SingleClientRegistry(_Denied()), "update_record",
                              {"module": "alerts", "ref": "abc", "data": {"description": "x"}})
    result = mcp.call_result(content)
    assert result.is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"]["tool"] == "update_record"
    assert payload["error"]["module"] == "alerts"
    assert payload["error"]["message"].startswith("alerts: update denied")


def test_unknown_tool_is_an_mcp_error():
    content = mcp._call(_RoleKey(), "no_such_tool", {})
    assert mcp.call_result(content).is_error is True


def test_unknown_instance_is_an_mcp_error():
    class _Reg:
        def client(self, alias=None):
            raise ValueError("no instance named " + str(alias))

        def names(self):
            return ["a"]

        def describe(self):
            return []

    assert mcp.call_result(mcp._route_call(_Reg(), "list_modules", {"instance": "zzz"})).is_error is True


# -- 2. default update/create work for a key that cannot read picklist metadata -------------

def test_default_update_succeeds_when_picklist_metadata_is_unreadable():
    client = _RoleKey(readable=False)
    out = tools.dispatch(client, "update_record", {
        "module": "alerts", "ref": "abc",
        "data": {"description": "triaged", "severity": "/api/3/picklists/40187287-89fc-4e9c-b717-e9443d57eedb"},
    })
    assert "error" not in out, out
    assert client.calls[0]["resolve_picklists"] is False
    assert client.calls[0]["data"]["severity"].startswith("/api/3/picklists/")
    assert "picklists" in out and "IRI" in out["picklists"]


def test_default_create_succeeds_when_picklist_metadata_is_unreadable():
    client = _RoleKey(readable=False)
    out = tools.dispatch(client, "create_record", {"module": "alerts", "data": {"name": "n"}})
    assert "error" not in out, out
    assert client.calls[0]["resolve_picklists"] is False


def test_readable_metadata_keeps_default_picklist_resolution():
    client = _RoleKey(readable=True)
    out = tools.dispatch(client, "update_record", {"module": "alerts", "ref": "abc", "data": {"name": "n"}})
    assert "error" not in out, out
    assert client.calls[0]["resolve_picklists"] is True
    assert "picklists" not in out


def test_explicit_resolve_picklists_false_is_left_alone():
    client = _RoleKey(readable=True)
    tools.dispatch(client, "update_record", {"module": "alerts", "ref": "abc", "data": {"name": "n"},
                                             "resolve_picklists": False})
    assert client.calls[0]["resolve_picklists"] is False


# -- 3. whoami reports what an API key can see of its own access ---------------------------

class _ApiKeyWhoami:
    base_url = "https://fortisoar.example.com"

    def __init__(self):
        from pyfsr.api.users import UsersAPI

        class _Users(UsersAPI):
            def __init__(inner, client):
                inner.client = client

            def identify(inner):
                return CallerIdentity(auth_mode="api_key", principal_type="ApiKey", name="mcp-test-l2-key",
                                      person_uuid="k-1", user_id="d-1")

            def whoami(inner):
                raise AssertionError("an API key must not call whoami")

        self.users = _Users(self)
        self.paths = []

    def get(self, path, **kw):
        self.paths.append(path)
        assert not path.startswith("/api/3/people"), "an API key has no People record to read"
        return {"@type": "ApiKey", "name": "mcp-test-l2-key", "uuid": "k-1",
                "@permissions": {"alerts": {"read": True, "update": True, "create": False, "delete": False}}}

    def version(self):
        return "8.0.1-6095"


def test_whoami_for_an_api_key_reports_effective_access_and_says_roles_are_unreadable():
    client = _ApiKeyWhoami()
    out = tools.dispatch(client, "whoami", {})
    assert "error" not in out, out
    assert out["auth_mode"] == "api_key"
    assert out["roles"] is None
    assert "cannot read its own role names" in out["roles_note"]
    assert out["module_access"]["alerts"]["update"] is True


def test_caller_roles_is_none_for_an_api_key_without_calling_people():
    assert admin_tools.caller_roles(_ApiKeyWhoami()) is None
