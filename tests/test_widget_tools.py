"""find_widgets, deploy_widget and verify_widget: thin, honest wrappers over pyfsr."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools


def rec(name, version, installed=True, draft=False, pages=None):
    return SimpleNamespace(name=name, version=version, title=name.title(), installed=installed,
                           draft=draft, metadata={"pages": pages} if pages else {})


class Widgets:
    def __init__(self, records):
        self.records, self.deployed = records, None

    def list(self, *, installed=None, name=None):
        return [r for r in self.records if name is None or r.name == name]

    def deploy(self, path, *, replace=True, wait=True, timeout=60.0):
        self.deployed = (path, replace, wait, timeout)
        return rec("multiModuleCount", "1.0.1", pages=["Dashboard"])


def client(records=()):
    hub = SimpleNamespace(search_available_widgets=lambda q, limit=30: [
        {"name": "w1", "label": "W One", "version": "1.0.0", "description": "d", "junk": 1}])
    return SimpleNamespace(widgets=Widgets(list(records)), content_hub=hub)


def test_the_three_tools_are_registered_with_the_right_tiers():
    assert not tools.REGISTRY["find_widgets"].mutating
    assert not tools.REGISTRY["verify_widget"].mutating
    d = tools.REGISTRY["deploy_widget"]
    assert d.mutating and d.destructive  # ships code: confirm-gated like install_connector


def test_find_widgets_returns_compact_rows():
    out = tools.dispatch(client(), "find_widgets", {"query": "count"})
    assert out["count"] == 1 and out["widgets"] == [
        {"name": "w1", "label": "W One", "version": "1.0.0", "description": "d"}]


def test_deploy_requires_confirm_and_then_reports_live(tmp_path):
    from fsr_agentic_toolkit.widget_kit import scaffold_widget_dir
    w = tmp_path / "w"
    scaffold_widget_dir(w, "openAlertCount", "Open Alert Count")
    c = client()
    refused = tools.dispatch(c, "deploy_widget", {"path": str(w)})
    assert refused["error"]["type"] == "confirmation_required"
    assert c.widgets.deployed is None
    out = tools.dispatch(c, "deploy_widget", {"path": str(w), "confirm": True})
    assert c.widgets.deployed[0] == str(w / "widget") and c.widgets.deployed[2] is True
    assert out["live"] is True and out["version"] == "1.0.1" and out["deployed"] is True


def test_verify_ok_when_the_expected_version_is_live():
    c = client([rec("a", "1.0.0"), rec("a", "1.0.1", pages=["Dashboard", "Reports"])])
    out = tools.dispatch(c, "verify_widget", {"name": "a", "expect_version": "1.0.1"})
    assert out["ok"] and out["problems"] == []
    assert [v["version"] for v in out["versions"]] == ["1.0.0", "1.0.1"]


def test_verify_fails_loudly_for_a_draft_a_wrong_version_and_a_missing_widget():
    c = client([rec("a", "1.0.1", draft=True)])
    out = tools.dispatch(c, "verify_widget", {"name": "a", "expect_version": "1.0.1"})
    assert not out["ok"] and any("no version is live" in p for p in out["problems"])
    c = client([rec("a", "1.0.0")])
    out = tools.dispatch(c, "verify_widget", {"name": "a", "expect_version": "1.0.1"})
    assert not out["ok"] and "1.0.1" in out["problems"][0]
    out = tools.dispatch(client(), "verify_widget", {"name": "nope"})
    assert out["found"] is False and out["ok"] is False


# ---------------------------------------------------------------- findings from a cold-agent run

def test_deploy_accepts_the_repo_root_like_lint_does(tmp_path):
    from fsr_agentic_toolkit.widget_kit import scaffold_widget_dir
    from fsr_agentic_toolkit.widget_tools import _h_deploy_widget

    scaffold_widget_dir(tmp_path / "w", "openAlertCount", "Open Alert Count")
    seen = {}

    class _Widgets:
        def list(self, **kw):
            return []

        def deploy(self, path, **kw):
            seen["path"] = path
            return SimpleNamespace(name="openAlertCount", version="1.0.0", title="t", installed=True, draft=False, metadata={})

    out = _h_deploy_widget(SimpleNamespace(widgets=_Widgets()), path=str(tmp_path / "w"))
    assert out["deployed"] and seen["path"].endswith("/w/widget")
    assert 'expect_version: "1.0.0"' in out["next"]


def test_the_scaffold_next_step_names_the_exact_arguments(tmp_path):
    from fsr_agentic_toolkit.widget_tools import _h_scaffold_widget

    out = _h_scaffold_widget(None, directory=str(tmp_path / "w"), name="openAlertCount", title="T")
    assert "expect_version" in out["next"] and "npx jest" in out["next"] and "confirm: true" in out["next"]


class _Records:
    def where_body(self, where):
        return {"logic": "AND", "filters": [{"field": "status", "operator": "neq", "value": "Closed"}]}


class _GroupClient:
    def __init__(self, members, fields):
        self._members, self._fields, self.sent = members, fields, None

    def describe_module(self, module):
        return {"fields": self._fields}

    def records(self, module):
        return _Records()

    def post(self, path, body):
        self.sent = (path, body)
        return {"hydra:member": self._members}


def test_count_by_groups_a_picklist_by_its_value_and_sorts_largest_first():
    from fsr_agentic_toolkit.query_tools import _h_count_by

    c = _GroupClient([{"grp": "Low", "total": 17}, {"grp": "High", "total": 18}, {"grp": None, "total": 2}],
                     [{"name": "severity", "type": "picklists", "form_type": "picklist"}])
    out = _h_count_by(c, module="alerts", field="severity", where="status!=Closed")
    agg = c.sent[1]["aggregates"]
    assert {"operator": "groupby", "field": "severity.itemValue", "alias": "grp"} in agg
    assert c.sent[1]["logic"] == "AND" and c.sent[1]["filters"], "the where clause is sent with its logic"
    assert [g["value"] for g in out["groups"]] == ["High", "Low", None] and out["total"] == 37
    assert "empty" in out["note"]


def test_count_by_uses_the_plain_field_for_a_text_field_and_rejects_a_missing_field():
    from fsr_agentic_toolkit.query_tools import _h_count_by

    c = _GroupClient([{"grp": "x", "total": 1}], [{"name": "type", "type": "string", "form_type": "text"}])
    _h_count_by(c, module="alerts", field="type")
    assert c.sent[1]["aggregates"][1]["field"] == "type"
    with pytest.raises(ValueError, match="no field 'nope'"):
        _h_count_by(c, module="alerts", field="nope")


def test_count_by_says_when_the_platform_truncated_the_groups():
    from fsr_agentic_toolkit.query_tools import _h_count_by

    c = _GroupClient([{"grp": str(i), "total": 1} for i in range(5000)], [{"name": "type", "type": "string"}])
    assert _h_count_by(c, module="alerts", field="type")["truncated"] is True


def test_count_by_merges_null_and_blank_into_one_empty_group_and_honours_top():
    from fsr_agentic_toolkit.query_tools import _h_count_by

    c = _GroupClient([{"grp": "a", "total": 5}, {"grp": None, "total": 2}, {"grp": "", "total": 3},
                      {"grp": "b", "total": 1}, {"grp": "c", "total": 1}],
                     [{"name": "type", "type": "string", "form_type": "text"}])
    out = _h_count_by(c, module="alerts", field="type", top=2)
    assert [(g["value"], g["count"]) for g in out["groups"]] == [("a", 5), (None, 5)]
    assert out["total"] == 12 and out["omitted_groups"] == 2 and out["omitted_count"] == 2


def test_place_widget_adds_a_row_to_a_new_or_existing_dashboard_and_keeps_wid():
    from fsr_agentic_toolkit.widget_tools import _h_place_widget

    log = {}

    class _C:
        def __init__(self, existing=None):
            self.existing = existing

        def get(self, path, params=None):
            if path == "/api/3/dashboard":
                return {"hydra:member": [self.existing] if self.existing else []}
            return self.existing

        def post(self, path, body):
            log["post"] = body
            return {"uuid": "u1", **body}

        def put(self, path, body):
            log["put"] = body
            return body

    out = _h_place_widget(_C(), dashboard="Eval", widget="openAlertCount", version="1.0.0", title="Open")
    w = log["post"]["config"]["rows"][0]["columns"][0]["widgets"][0]
    assert w["type"] == "openAlertCount-1.0.0" and w["config"]["wid"] == out["wid"] and w["config"]["title"] == "Open"
    assert out["created"] and out["uuid"] == "u1"
    existing = {"uuid": "u2", "displayName": "Eval", "config": {"rows": [{"columns": [], "wid": "r0"}]}}
    out = _h_place_widget(_C(existing), dashboard="Eval", widget="openAlertCount", version="1.0.0")
    assert len(log["put"]["config"]["rows"]) == 2 and not out["created"]


def test_read_dashboard_widget_tells_a_dropped_wid_and_empty_settings_from_a_good_save():
    from fsr_agentic_toolkit.widget_tools import _h_read_dashboard_widget

    def dash(cfg):
        row = {"columns": [{"widgets": [{"type": "w-1.0.0", "config": cfg}]}]}
        return {"uuid": "d", "displayName": "D", "config": {"rows": [row]}}

    class _C:
        def __init__(self, d):
            self.d = d

        def get(self, path, params=None):
            return {"hydra:member": [self.d]} if path == "/api/3/dashboard" else self.d

    good = _h_read_dashboard_widget(_C(dash({"wid": "x", "module": "alerts"})), dashboard="D", widget="w")
    assert good["placements"][0]["has_wid"] and good["placements"][0]["has_settings"]
    bad = _h_read_dashboard_widget(_C(dash({"wid": "x"})), dashboard="D", widget="w")
    assert bad["placements"][0]["has_wid"] and not bad["placements"][0]["has_settings"]
    assert _h_read_dashboard_widget(_C(dash({})), dashboard="Nope", widget="w")["found"] is False


def test_deploy_does_not_leave_its_package_in_the_source_folder(tmp_path):
    from fsr_agentic_toolkit.widget_kit import scaffold_widget_dir
    from fsr_agentic_toolkit.widget_tools import _h_deploy_widget

    scaffold_widget_dir(tmp_path / "w", "openAlertCount", "Open Alert Count")
    (tmp_path / "w" / "widget" / "mine.tgz").write_bytes(b"keep me")

    class _Widgets:
        def list(self, **kw):
            return []

        def deploy(self, path, **kw):
            (Path(path).parent / "openAlertCount-1.0.0.tgz").write_bytes(b"x")  # where packing writes it
            (Path(path) / "openAlertCount-1.0.0.tgz").write_bytes(b"x")
            return SimpleNamespace(name="openAlertCount", version="1.0.0", title="t", installed=True, draft=False, metadata={})

    _h_deploy_widget(SimpleNamespace(widgets=_Widgets()), path=str(tmp_path / "w"))
    assert not list((tmp_path / "w" / "widget").glob("openAlertCount-*.tgz"))
    assert (tmp_path / "w" / "widget" / "mine.tgz").exists(), "a file that was there before is never deleted"


def test_count_by_asks_for_every_group_because_the_platform_returns_only_30_by_default():
    from fsr_agentic_toolkit.query_tools import _h_count_by

    c = _GroupClient([{"grp": "a", "total": 1}], [{"name": "type", "type": "string", "form_type": "text"}])
    _h_count_by(c, module="alerts", field="type")
    assert "$limit=5000" in c.sent[0], c.sent[0]


class _Installed:
    """A box that already has these widget versions installed and records what gets deployed."""

    def __init__(self, versions):
        self.versions, self.deployed = versions, []

    def list(self, name=None):
        return [SimpleNamespace(name=name, version=v, title="t", installed=True, draft=False, metadata={}) for v in self.versions]

    def deploy(self, path, **kw):
        self.deployed.append(path)
        version = (Path(path) / "info.json").read_text()
        import json as _j
        return SimpleNamespace(name="openAlertCount", version=_j.loads(version)["version"], title="t", installed=True, draft=False, metadata={})


def test_deploy_bumps_by_itself_when_the_box_already_has_that_version_and_says_so(tmp_path):
    from fsr_agentic_toolkit.widget_kit import scaffold_widget_dir
    from fsr_agentic_toolkit.widget_tools import _h_deploy_widget

    scaffold_widget_dir(tmp_path / "w", "openAlertCount", "Open Alert Count")
    box = SimpleNamespace(widgets=_Installed(["1.0.0"]))
    out = _h_deploy_widget(box, path=str(tmp_path / "w"))
    assert out["deployed"] and out["version"] == "1.0.1" and out["bumped_from"] == "1.0.0"
    assert '"version": "1.0.1"' in (tmp_path / "w/widget/info.json").read_text()


def test_deploy_does_not_bump_a_version_the_box_does_not_have_or_when_told_not_to(tmp_path):
    from fsr_agentic_toolkit.widget_kit import scaffold_widget_dir
    from fsr_agentic_toolkit.widget_tools import _h_deploy_widget

    scaffold_widget_dir(tmp_path / "a", "openAlertCount", "Open Alert Count")
    out = _h_deploy_widget(SimpleNamespace(widgets=_Installed([])), path=str(tmp_path / "a"))
    assert out["version"] == "1.0.0" and "bumped_from" not in out
    scaffold_widget_dir(tmp_path / "b", "openAlertCount", "Open Alert Count")
    out = _h_deploy_widget(SimpleNamespace(widgets=_Installed(["1.0.0"])), path=str(tmp_path / "b"), bump="none")
    assert out["version"] == "1.0.0" and "bumped_from" not in out
    scaffold_widget_dir(tmp_path / "c", "openAlertCount", "Open Alert Count")
    out = _h_deploy_widget(SimpleNamespace(widgets=_Installed([])), path=str(tmp_path / "c"), bump="minor")
    assert out["version"] == "1.1.0" and out["bumped_from"] == "1.0.0"


def test_bump_widget_is_a_registered_tool_that_changes_files():
    spec = next(t for t in tools.enabled_tools() if t.name == "bump_widget")
    assert spec.mutating and not spec.destructive
