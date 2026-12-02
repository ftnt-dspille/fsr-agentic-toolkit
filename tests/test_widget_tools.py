"""find_widgets, deploy_widget and verify_widget: thin, honest wrappers over pyfsr."""
from types import SimpleNamespace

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
    assert c.widgets.deployed[0] == str(w) and c.widgets.deployed[2] is True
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
