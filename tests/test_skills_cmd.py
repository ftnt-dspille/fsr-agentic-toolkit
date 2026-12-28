"""The packaged agent skills install where coding agents read them."""
from __future__ import annotations

import pytest

from fsr_agentic_toolkit import skills_cmd as S

EXPECTED = {"investigation", "box-onboarding", "connector-building", "connector-secrets",
            "debug-and-repair", "module-building", "playbook-authoring", "prove-the-work", "use-case-building",
            "widget-building", "dashboard-building"}


def test_every_skill_ships_with_a_description():
    found = S.bundled()
    assert set(found) == EXPECTED
    for name, src in found.items():
        assert S._description(src / "SKILL.md"), name


def test_every_skill_header_is_strict_yaml():
    """An unquoted ': ' in a description is invalid YAML: a strict agent drops the header, and with it the skill."""
    import yaml

    for name, src in S.bundled().items():
        text = (src / "SKILL.md").read_text()
        assert text.startswith("---\n"), name
        head = yaml.safe_load(text.split("\n---", 1)[0][4:])
        assert head["name"] == name
        assert 0 < len(head["description"]) <= 1024, name
        assert S._description(src / "SKILL.md") == " ".join(head["description"].split()), name


def test_skills_name_only_tools_the_toolkit_has():
    import re

    from fsr_agentic_toolkit.verbs.tools import REGISTRY

    # Python names the connector skill shows in code, not tool calls.
    code_names = {"execute", "check_health", "deploy_connector", "quote", "print",
                      # CSS functions the widget design skill writes in its style examples
                      "rgba", "rgb", "hsl", "hsla", "color-mix", "var", "calc",
                      # JS calls the AngularJS widget skill shows in code
                      "define"}
    for name, src in S.bundled().items():
        text = (src / "SKILL.md").read_text()
        for call in re.findall(r"`([a-z_]+)\(", text):
            assert call in REGISTRY or call in code_names, f"{name} names {call}(), which is not a toolkit tool"


def test_install_copies_and_keeps_local_edits(tmp_path):
    assert all(line.startswith("installed") for line in S.install(tmp_path))
    assert all(line.startswith("unchanged") for line in S.install(tmp_path))
    edited = tmp_path / "prove-the-work" / "SKILL.md"
    edited.write_text("team notes")
    lines = S.install(tmp_path)
    assert any(line.startswith("kept       prove-the-work") for line in lines)
    assert edited.read_text() == "team notes"
    S.install(tmp_path, force=True)
    assert edited.read_text() != "team notes"


def test_a_changed_reference_file_is_not_reported_as_unchanged(tmp_path):
    S.install(tmp_path)
    ref = tmp_path / "widget-building" / "references" / "footguns.md"
    ref.write_text("old")
    assert any(line.startswith("kept       widget-building") for line in S.install(tmp_path))
    S.install(tmp_path, force=True)
    assert ref.read_text() != "old"


def test_fortiagent_names_a_retired_skill_it_still_has(tmp_path, monkeypatch):
    rt = tmp_path / "runtime.json"
    rt.write_text('{"host": "127.0.0.1", "port": 1, "token": "t"}')
    monkeypatch.setattr(S, "_fortiagent_runtime", lambda: rt)
    monkeypatch.setattr(S, "_engine", lambda _rt, method, path, body=None: (
        {"skills": [{"id": "widget-design", "tags": []}]} if method == "GET" else {"proposalId": "p"}))
    assert any(line.startswith("retired    widget-design") for line in S.install_fortiagent())


def test_a_retired_skill_is_named_and_only_force_removes_it(tmp_path):
    old = tmp_path / "widget-design"
    old.mkdir()
    (old / "SKILL.md").write_text("mine")
    assert any(line.startswith("retired    widget-design") for line in S.install(tmp_path))
    assert old.exists()
    S.install(tmp_path, force=True)
    assert not old.exists()


def test_agents_md_block_is_added_once_and_refreshed(tmp_path):
    md = tmp_path / "AGENTS.md"
    md.write_text("# My project\n\nKeep this.\n")
    S.write_agents_md(md, tmp_path / "skills")
    S.write_agents_md(md, tmp_path / "skills")
    text = md.read_text()
    assert text.count(S._BEGIN) == 1 and "Keep this." in text
    assert "playbook-authoring" in text


def test_fortiagent_install_keeps_user_skills_and_updates_old_toolkit_copies(monkeypatch, tmp_path):
    import json

    from fsr_agentic_toolkit import skills_cmd

    rt = tmp_path / "runtime.json"
    rt.write_text(json.dumps({"host": "127.0.0.1", "port": 1, "token": "t"}))
    monkeypatch.setenv("FORTIAGENT_RUNTIME", str(rt))
    calls = []

    def fake(_rt, method, path, body=None):
        calls.append((method, path, body))
        if path == "/skills":
            return {"skills": [{"id": "prove-the-work", "tags": ["fsr-toolkit", "fsr-toolkit-v0-0-1"]},
                               {"id": "box-onboarding", "tags": ["mine"]}]}
        if path == "/skills/import":
            return {"proposalId": "p1", "status": "pending", "revision": 1}
        return {}

    monkeypatch.setattr(skills_cmd, "_engine", fake)
    out = {line.split()[1]: line.split()[0] for line in skills_cmd.install_fortiagent()}
    assert out["prove-the-work"] == "updated"
    assert out["box-onboarding"] == "kept"
    assert out["module-building"] == "installed"
    assert ("POST", "/skills/proposals/p1/apply", {"expectedRevision": 1}) in calls


def test_call_exit_code_ignores_a_null_error_field(capsys):
    from fsr_agentic_toolkit.cli import _print_result
    assert _print_result({"module": "m", "error": None}, True) == 0
    assert _print_result({"error": {"type": "PermissionError"}}, True) == 1


def test_offset_pages_a_typed_result():
    # describe_module returns a pyfsr ApiResult model; offset must page it like a dict.
    from pyfsr.models import ApiResult

    from fsr_agentic_toolkit.verbs import tools

    class Desc(ApiResult):
        module: str
        fields: list[dict]

    out = tools._skip(tools.to_jsonable(Desc(module="alerts", fields=[{"name": f"f{i}"} for i in range(5)])), 3)
    assert [f["name"] for f in out["fields"]] == ["f3", "f4"] and out["offset"] == 3


def test_describe_module_filters():
    from fsr_agentic_toolkit.verbs import tools

    class C:
        def describe_module(self, m):
            return {"module": m, "fields": [
                {"name": "sourceIp", "title": "Source IP", "type": "string", "required": False},
                {"name": "name", "title": "Name", "type": "string", "required": True},
                {"name": "severity", "title": "Severity", "type": "picklists", "picklist_name": "Severity", "required": False}]}

    assert [f["name"] for f in tools._h_describe_module(C(), module="alerts", match="ip")["fields"]] == ["sourceIp"]
    assert [f["name"] for f in tools._h_describe_module(C(), module="alerts", required_only=True)["fields"]] == ["name"]
    # compact keeps the picklist's name, so a picklist field says which list it is bound to
    assert tools._h_describe_module(C(), module="alerts", match=["sever"], compact=True)["fields"] == [
        {"name": "severity", "picklist_name": "Severity"}]
    assert len(tools._h_describe_module(C(), module="alerts")["fields"]) == 3


def test_reference_finds_triggers_and_batches_topics():
    from fsr_agentic_toolkit.verbs import tools

    for t in ("start_manual", "on_create trigger", "record trigger", "Triggers"):
        assert tools._h_playbook_yaml_reference(None, topic=t)["heading"].startswith("Triggers"), t
    assert "for_each" in tools._h_playbook_yaml_reference(None, topic="loop")["heading"]
    out = tools._h_playbook_yaml_reference(None, topics=["Triggers", "update_record", "no-such-topic"])["sections"]
    assert out[0]["heading"].startswith("Triggers") and "update_record" in out[1]["heading"] and "closest topics" in out[2]["error"]


def test_connector_operations_and_runs_filter():
    from fsr_agentic_toolkit.verbs import tools

    class Op(dict):
        pass

    class C:
        class connectors:
            @staticmethod
            def operations(c, version=None):
                return [Op(operation="block_ip", title="Block IP", description="Block an IP", parameters=[]),
                        Op(operation="get_status", title="Get Status", description="", parameters=[])]

        class playbooks:
            @staticmethod
            def execution_history(playbook=None, limit=20):
                return [{"pk": "1", "name": "a", "status": "failed", "error_message": "boom", "debug": True},
                        {"pk": "2", "name": "b", "status": "finished", "debug": True}]

    assert [o["operation"] for o in tools._h_list_connector_operations(C(), connector="x", match="block")["operations"]] == ["block_ip"]
    assert tools._h_list_connector_operations(C(), connector="x", names_only=True)["operations"][1] == {"operation": "get_status", "title": "Get Status"}
    runs = tools._h_list_playbook_runs(C(), status="failed", compact=True)
    assert runs["runs"] == [{"pk": "1", "name": "a", "status": "failed", "error_message": "boom"}] and runs["count"] == 1


def test_query_refuses_an_unknown_field_with_close_names():
    import pytest

    from fsr_agentic_toolkit.verbs import tools

    class C:
        def describe_module(self, m):
            return {"fields": [{"name": "sourceIp"}, {"name": "destinationIp"}, {"name": "name"}]}

    with pytest.raises(ValueError, match="no field 'hostIPAddress'.*sourceIp|no field 'hostIPAddress'"):
        tools._check_filter_fields(C(), "alerts", [{"field": "hostIPAddress", "operator": "eq", "value": "x"}])
    tools._check_filter_fields(C(), "alerts", [{"field": "name.itemValue", "operator": "eq", "value": "x"}])
    tools._check_filter_fields(C(), "alerts", [{"logic": "OR", "filters": [{"field": "sourceIp", "operator": "eq", "value": "x"}]}])


def test_reference_trigger_names_and_tenant_step():
    from fsr_agentic_toolkit.verbs import tools

    assert tools._h_playbook_yaml_reference(None, topic="start_on_create")["heading"].startswith("Triggers")
    try:
        r = tools._h_playbook_yaml_reference(None, topic="trigger_tenant_playbook")
    except ValueError:
        r = {}
    assert not str(r.get("heading", "")).startswith("Triggers")  # a tenant hand-off step, not a playbook trigger


def test_the_investigation_skill_ships_its_reference_file():
    from fsr_agentic_toolkit.skills_cmd import bundled

    assert (bundled()["investigation"] / "reference.md").is_file()


def test_fortiagent_import_ships_the_whole_skill_folder_as_an_archive_with_its_references(monkeypatch, tmp_path):
    import base64
    import io
    import json
    import tarfile

    from fsr_agentic_toolkit import skills_cmd

    rt = tmp_path / "runtime.json"
    rt.write_text(json.dumps({"host": "127.0.0.1", "port": 1, "token": "t"}))
    monkeypatch.setenv("FORTIAGENT_RUNTIME", str(rt))
    bodies = {}

    def fake(_rt, method, path, body=None):
        if path == "/skills":
            return {"skills": []}
        if path == "/skills/import":
            bodies[body.get("archiveBase64", "skillMd")] = body
            return {"proposalId": "p", "status": "pending", "revision": 1}
        return {}

    monkeypatch.setattr(skills_cmd, "_engine", fake)
    skills_cmd.install_fortiagent()
    assert all("skillMd" not in body for body in bodies.values()), "every import is an archive now"
    archives = {}
    for b64 in bodies:
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(b64)), mode="r:gz") as tar:
            archives[b64] = tar.getnames()
    mine = next(n for n in archives.values() if any(x.startswith("widget-building/") for x in n))
    assert "widget-building/SKILL.md" in mine
    assert "widget-building/references/footguns.md" in mine
    assert "widget-building/references/rules.md" in mine
    b64 = next(k for k, n in archives.items() if n is mine)
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(b64)), mode="r:gz") as tar:
        manifest = tar.extractfile("widget-building/SKILL.md").read().decode()
    wa = skills_cmd.bundled()["widget-building"]
    assert manifest.startswith("---\n") and "ftnt-ai-agent:" in manifest and "    - fortisoar" in manifest
    assert manifest.count("\n---\n") >= 1 and "autoLoad: true" in manifest
    assert (wa / "references" / "footguns.md").is_file()


def test_the_manifest_helper_keeps_the_frontmatter_closed_and_rejects_a_file_without_one():
    from fsr_agentic_toolkit.skills_cmd import _fortiagent_manifest

    out = _fortiagent_manifest("---\nname: x\ndescription: y\n---\nbody\n", ["fortisoar"])
    assert out.index("ftnt-ai-agent:") < out.index("\n---\n") + 4 and out.endswith("body\n")
    with pytest.raises(ValueError):
        _fortiagent_manifest("no frontmatter here", ["fortisoar"])
