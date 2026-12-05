"""Dashboard, report and view-layout tools: thin wrappers over pyfsr, proven against a fake platform."""
from __future__ import annotations

import copy
import uuid
from types import SimpleNamespace

import pytest
from pyfsr.api.dashboards import DashboardsAPI
from pyfsr.api.reporting import ReportingAPI
from pyfsr.api.view_templates import ViewTemplatesAPI

from fsr_agentic_toolkit.dashboard_tools import (
    _h_create_dashboard,
    _h_delete_dashboard,
    _h_get_dashboard,
    _h_list_dashboards,
    _h_update_dashboard,
    _h_update_view_layout,
)
from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.widget_tools import _h_place_widget, _h_read_dashboard_widget


@pytest.fixture(autouse=True)
def _optional_groups_on(monkeypatch):
    # dashboard and widget tools are hidden by default (FSR_MCP_TOOL_GROUPS); these tests exercise them
    monkeypatch.setenv("FSR_MCP_TOOL_GROUPS", "all")


class Box:
    """One collection under a base path: GET honours ?displayName= / ?name=, PUT replaces, DELETE removes."""

    def __init__(self, base, key="displayName", rows=()):
        self.base, self.key = base, key
        self.store = {r["uuid"]: copy.deepcopy(r) for r in rows}
        self.puts, self.deleted = [], []

    def get(self, path, params=None):
        if path == self.base:
            p = params or {}
            hits = [r for r in self.store.values() if all(r.get(k) == p[k] for k in (self.key, "module", "viewOptions") if k in p)]
            return {"hydra:member": copy.deepcopy(hits)}
        return copy.deepcopy(self.store[path.rsplit("/", 1)[1]])

    def post(self, path, data=None):
        rec = {**copy.deepcopy(data), "uuid": str(uuid.uuid4())}
        self.store[rec["uuid"]] = rec
        return copy.deepcopy(rec)

    def put(self, path, data=None):
        self.puts.append(copy.deepcopy(data))
        self.store[data["uuid"]] = copy.deepcopy(data)
        return copy.deepcopy(data)

    def delete(self, path):
        self.deleted.append(path)
        self.store.pop(path.rsplit("/", 1)[1])


def make_client(dash=(), reports=(), templates=()):
    boxes = (Box("/api/3/dashboard", rows=dash), Box("/api/3/reporting", rows=reports),
             Box("/api/3/system_view_templates", key="name", rows=templates))
    router = SimpleNamespace(boxes=boxes)

    def pick(path):
        return next(b for b in boxes if path.startswith(b.base))

    router.get = lambda path, params=None: pick(path).get(path, params)
    router.post = lambda path, data=None: pick(path).post(path, data)
    router.put = lambda path, data=None: pick(path).put(path, data)
    router.delete = lambda path: pick(path).delete(path)
    router.dashboards, router.reporting, router.view_templates = DashboardsAPI(router), ReportingAPI(router), ViewTemplatesAPI(router)
    return router


COLS = [{"style": "col-lg-6", "widgets": [{"type": "cardCount", "config": {"title": "Open"}}]}]


def test_the_tools_are_registered_with_the_right_safety_flags():
    specs = {t.name: t for t in tools.enabled_tools()}
    for name in ("create_dashboard", "update_dashboard", "place_widget", "update_view_layout"):
        assert specs[name].mutating, name
    for name in ("delete_dashboard", "update_view_layout"):
        assert specs[name].destructive, name
    for name in ("list_dashboards", "get_dashboard", "read_dashboard_widget"):
        assert not specs[name].mutating, name


def test_create_get_update_list_delete_a_dashboard_through_the_tools():
    c = make_client()
    made = _h_create_dashboard(c, name="Wall", rows=[{"columns": COLS}])
    wid = made["rows"][0]["columns"][0]["tiles"][0]["wid"]
    assert made["created"] and wid
    assert _h_get_dashboard(c, dashboard="Wall", full=True)["config"]["rows"][0]["columns"][0]["widgets"][0]["config"]["title"] == "Open"
    out = _h_update_dashboard(c, dashboard="Wall", actions=[{"action": "set_widget_config", "wid": wid, "config": {"title": "Open alerts"}}])
    assert out["changed"] and out["rows"][0]["columns"][0]["tiles"][0]["title"] == "Open alerts"
    assert _h_list_dashboards(c)["items"][0]["tile_types"] == ["cardCount"]
    assert _h_delete_dashboard(c, dashboard="Wall")["deleted"] and _h_list_dashboards(c)["count"] == 0


def test_a_report_is_the_same_tools_with_kind_report():
    c = make_client()
    _h_create_dashboard(c, name="Weekly", rows=[{"columns": COLS}], kind="report")
    assert _h_list_dashboards(c)["count"] == 0 and _h_list_dashboards(c, kind="report")["count"] == 1
    with pytest.raises(ValueError, match="kind must be"):
        _h_list_dashboards(c, kind="nope")


def test_place_widget_then_read_tells_a_dropped_wid_from_a_saved_setting():
    c = make_client()
    placed = _h_place_widget(c, dashboard="Eval", widget="myWidget", version="1.0.0", title="T")
    assert placed["created"] and placed["wid"]
    read = _h_read_dashboard_widget(c, dashboard="Eval", widget="myWidget")
    assert read["placements"][0]["has_wid"] and not read["placements"][0]["has_settings"]
    _h_update_dashboard(c, dashboard="Eval", actions=[{"action": "set_widget_config", "wid": placed["wid"], "config": {"module": "alerts"}}])
    assert _h_read_dashboard_widget(c, dashboard="Eval", widget="myWidget")["placements"][0]["has_settings"]
    again = _h_place_widget(c, dashboard="Eval", widget="other", version="2.0.0")
    assert not again["created"] and _h_read_dashboard_widget(c, dashboard="Nope", widget="x") == {"found": False, "dashboard": "Nope"}


def test_update_view_layout_keeps_the_rest_of_the_template():
    tmpl = {"uuid": "t1", "name": "Custom Detail", "module": "alerts", "viewOptions": "detail", "type": "rows", "isDefault": False,
            "config": {"rows": [], "actionButtons": [{"id": "a"}]}}
    c = make_client(templates=[tmpl])
    out = _h_update_view_layout(c, template="Custom Detail", module="alerts", view="detail",
                                actions=[{"action": "add_row", "columns": COLS}])
    assert out["changed"] and out["rows"][0]["columns"][0]["tiles"][0]["type"] == "cardCount"
    assert c.boxes[2].store["t1"]["config"]["actionButtons"] == [{"id": "a"}]
