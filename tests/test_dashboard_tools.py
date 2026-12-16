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
    _h_widget_config_fields,
)
from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.widget_tools import _h_place_widget, _h_read_dashboard_widget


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


PICKLISTS = {"AlertStatus": [{"itemValue": "Open", "iri": "/api/3/picklists/p-open"},
                             {"itemValue": "Closed", "iri": "/api/3/picklists/p-closed"}]}


def make_client(dash=(), reports=(), templates=()):
    boxes = (Box("/api/3/dashboard", rows=dash), Box("/api/3/reporting", rows=reports),
             Box("/api/3/system_view_templates", key="name", rows=templates))
    router = SimpleNamespace(boxes=boxes)
    # the module's picklist bindings and catalog (pyfsr's client.picklists), so a label in a saved query resolves
    router.picklists = SimpleNamespace(
        for_field=lambda module, field: "AlertStatus" if (module, field) == ("alerts", "status") else None,
        values=lambda name: PICKLISTS[name])

    def pick(path):
        return next(b for b in boxes if path.startswith(b.base))

    router.get = lambda path, params=None: pick(path).get(path, params)
    router.post = lambda path, data=None: pick(path).post(path, data)
    router.put = lambda path, data=None: pick(path).put(path, data)
    router.delete = lambda path: pick(path).delete(path)
    router.dashboards, router.reporting, router.view_templates = DashboardsAPI(router), ReportingAPI(router), ViewTemplatesAPI(router)
    router.widgets = FakeWidgets()
    return router


class FakeWidgets:
    """Installed widgets and what their edit forms require (pyfsr's client.widgets)."""

    FORMS = {"gauge": (["resource"], ["Dashboard"]), "panelOnly": ([], ["View Panel"]), "cards": ([], ["Dashboard"])}

    def list(self, installed=None, name=None):
        from pyfsr.models import WidgetRecord
        return [WidgetRecord.model_validate({"name": n, "version": "1.0.0", "installed": True}) for n in self.FORMS]

    def config_fields(self, name, version=None):
        from pyfsr.models import WidgetConfigField, WidgetConfigSpec
        req, pages = self.FORMS[name]
        return WidgetConfigSpec(widget=name, version="1.0.0", pages=pages,
                                fields=[WidgetConfigField(name=k, required=True, label="Data Source") for k in req])


COLS = [{"style": "col-lg-6", "widgets": [{"type": "cardCount", "config": {"title": "Open"}}]}]


def test_the_tools_are_registered_with_the_right_safety_flags():
    specs = {t.name: t for t in tools.enabled_tools()}
    for name in ("create_dashboard", "update_dashboard", "place_widget", "update_view_layout"):
        assert specs[name].mutating, name
    assert specs["delete_dashboard"].destructive
    # same actions as update_dashboard (mutating only): a tile removal is a layout edit, not a delete
    assert not specs["update_view_layout"].destructive and not specs["update_dashboard"].destructive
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


OPEN_SOURCES = [{"module": "alerts", "query": {"logic": "AND", "filters": [{"field": "status", "operator": "nin", "value": ["Closed"]}]}}]
# What the box stores for OPEN_SOURCES: the label is the picklist IRI, and the filter carries its type.
OPEN_SOURCES_SAVED = [{"module": "alerts", "query": {"logic": "AND", "filters": [
    {"field": "status", "operator": "nin", "value": ["/api/3/picklists/p-closed"], "type": "object"}]}}]


def test_place_widget_reads_its_config_back_and_keeps_the_sources():
    c = make_client()
    placed = _h_place_widget(c, dashboard="Open", widget="openWorkCount", version="1.0.0", title="Open work",
                             config={"sources": OPEN_SOURCES})
    assert placed["config_saved"] is True and placed["config_missing"] == []
    stored = _h_read_dashboard_widget(c, dashboard="Open", widget="openWorkCount")["placements"][0]["config"]
    assert stored["sources"] == OPEN_SOURCES_SAVED


def test_config_check_names_each_key_the_box_did_not_keep():
    from types import SimpleNamespace

    from fsr_agentic_toolkit.widget_tools import config_check

    class Layout:
        def tiles(self):
            return [SimpleNamespace(wid="w1", widget={"config": {"title": "Open", "modules": ["alerts"]}})]

    api = SimpleNamespace(layout=lambda dashboard: Layout())
    out = config_check(api, "D", "w1", {"title": "Open", "sources": OPEN_SOURCES, "modules": ["alerts"]})
    assert out == {"config_saved": False, "config_missing": ["sources"]}
    assert config_check(api, "D", "w2", {"title": "Open"}) == {"config_saved": False, "config_missing": ["title"],
                                                              "config_note": "no tile with this wid on the dashboard"}


def test_a_sources_list_must_keep_its_length_and_its_items():
    from fsr_agentic_toolkit.widget_tools import _contains
    assert _contains({"sources": OPEN_SOURCES, "title": "T"}, {"sources": OPEN_SOURCES})
    assert not _contains({"sources": []}, {"sources": OPEN_SOURCES})
    assert not _contains({"sources": [{"module": "incidents"}]}, {"sources": [{"module": "alerts"}]})


def test_update_dashboard_reads_each_set_widget_config_back():
    c = make_client()
    placed = _h_place_widget(c, dashboard="Ops", widget="openWorkCount", version="1.0.0", title="Open")
    out = _h_update_dashboard(c, dashboard="Ops", actions=[
        {"action": "set_widget_config", "wid": placed["wid"], "config": {"sources": OPEN_SOURCES}}])
    assert out["config_checks"] == [{"wid": placed["wid"], "config_saved": True, "config_missing": []}]
    with pytest.raises(ValueError, match="no tile with wid"):
        _h_update_dashboard(c, dashboard="Ops", actions=[
            {"action": "set_widget_config", "wid": "no-such-wid", "config": {"sources": OPEN_SOURCES}}])


def test_create_dashboard_copies_each_tile_from_its_source_side_by_side():
    # The agent names the dashboards its tiles sit on; the settings are read on the box, not typed by the agent.
    src_open = {"uuid": "d1", "displayName": "Open", "config": {"rows": [{"columns": [{"style": "col-lg-12", "widgets": [
        {"type": "openWorkCount-1.0.0", "config": {"wid": "w-old", "title": "Open work", "sources": OPEN_SOURCES}}]}]}]}}
    src_sev = {"uuid": "d2", "displayName": "Severity", "config": {"rows": [{"columns": [{"style": "col-lg-12", "widgets": [
        {"type": "alertsSeverityBars-1.0.0", "config": {"wid": "w-old2", "title": "Bars"}}]}]}]}}
    c = make_client(dash=[src_open, src_sev])
    made = _h_create_dashboard(c, name="Overview", tiles=[
        {"copy_from": "Open", "style": "col-lg-6", "row": 1}, {"copy_from": "Severity", "style": "col-lg-6", "row": 1}])
    assert made["created"]
    stored = _h_get_dashboard(c, dashboard="Overview", full=True)["config"]["rows"]
    assert len(stored) == 1, "two tiles with one row number share a row"
    cols = stored[0]["columns"]
    assert [col["widgets"][0]["type"] for col in cols] == ["openWorkCount-1.0.0", "alertsSeverityBars-1.0.0"]
    assert cols[0]["widgets"][0]["config"]["sources"] == OPEN_SOURCES and cols[0]["widgets"][0]["config"]["title"] == "Open work"
    wids = [col["widgets"][0]["config"]["wid"] for col in cols]
    assert len(set(wids)) == 2 and "w-old" not in wids and "w-old2" not in wids, "copied tiles get their own wids"


def test_create_dashboard_tiles_without_a_row_number_get_a_row_each_and_bad_input_is_named():
    src = {"uuid": "d1", "displayName": "Open", "config": {"rows": [{"columns": [{"style": "col-lg-12", "widgets": [
        {"type": "cardCount", "config": {"title": "Open"}}]}]}]}}
    c = make_client(dash=[src])
    _h_create_dashboard(c, name="Stack", tiles=[{"copy_from": "Open"}, {"copy_from": "Open"}])
    assert len(_h_get_dashboard(c, dashboard="Stack", full=True)["config"]["rows"]) == 2
    with pytest.raises(ValueError, match="copy_from"):
        _h_create_dashboard(c, name="Bad", tiles=[{"style": "col-lg-6"}])
    with pytest.raises(ValueError, match="has no tile"):
        _tiles_check(c)
    with pytest.raises(ValueError, match="give widgets .* or sections"):
        _h_create_dashboard(c, name="Nothing")


def _tiles_check(c):
    c.boxes[0].store["e"] = {"uuid": "e", "displayName": "Blank", "config": {"rows": []}}
    return _h_create_dashboard(c, name="Empty", tiles=[{"copy_from": "Blank"}])


GAUGE_DASH = {"uuid": "g1", "displayName": "Ops", "config": {"rows": [{"columns": [{"style": "col-lg-12", "widgets": [
    {"type": "gauge-1.0.0", "config": {"wid": "w1", "resource": "alerts", "title": "Load"}}]}]}]}}


def test_widget_config_fields_says_what_is_required_and_where_a_copy_lives():
    out = _h_widget_config_fields(make_client(dash=[GAUGE_DASH]), widget="gauge")
    assert out["required"] == ["resource"] and out["fits_here"] and out["configured_on"] == ["Ops"]
    assert out["example_config"]["resource"] == "alerts"
    assert not _h_widget_config_fields(make_client(), widget="panelOnly")["fits_here"]


def test_dry_run_then_create_from_widget_names_and_a_layout():
    c = make_client(dash=[GAUGE_DASH])
    plan = _h_create_dashboard(c, name="Wall", widgets=["gauge", "cards", "panelOnly"], layout="three-columns", dry_run=True)
    assert not plan["ready"] and "4/12" in plan["wireframe"]
    by_type = {n["type"]: n for n in plan["needs"]}
    assert by_type["gauge-1.0.0"]["missing"] == [{"name": "resource", "label": "Data Source"}]
    assert "config_from" in by_type["gauge-1.0.0"]["fix"] and "Ops" in by_type["gauge-1.0.0"]["fix"]
    assert "View Panel" in by_type["panelOnly-1.0.0"]["problem"]

    refused = _h_create_dashboard(c, name="Wall", widgets=["gauge", "cards"], layout="two-columns")
    assert refused["created"] is False and refused["needs"][0]["type"] == "gauge-1.0.0"
    assert _h_list_dashboards(c)["count"] == 1  # nothing saved

    made = _h_create_dashboard(c, name="Wall", sections=[
        {"layout": "split-right", "widgets": [{"widget": "gauge", "config_from": True}, "cards"]}])
    assert made["created"] and "3/12 >>" in made["wireframe"]
    tile = made["rows"][0]["columns"][0]["tiles"][0]
    assert tile["type"] == "gauge-1.0.0" and tile["title"] == "Load"

    again = _h_create_dashboard(c, name="Wall", widgets=["cards"], layout="one-column", replace=True)
    assert again["created"] and again["uuid"] == made["uuid"] and "12/12" in again["wireframe"]


def test_create_dashboard_replace_is_destructive_only_when_asked():
    spec = {t.name: t for t in tools.enabled_tools()}["create_dashboard"]
    assert spec.destructive_when({"replace": True}) and not spec.destructive_when({})


def test_the_low_level_rows_form_honours_dry_run_and_the_page_check():
    c = make_client()
    rows = [{"columns": [{"style": "col-lg-6", "widgets": [{"type": "panelOnly-1.0.0", "config": {"wid": "a"}}]},
                         {"style": "col-lg-6", "widgets": [{"type": "cards-1.0.0", "config": {"wid": "b"}}]}]}]
    dry = _h_create_dashboard(c, name="Low", rows=[{"columns": [rows[0]["columns"][1]]}], dry_run=True)
    assert dry["created"] is False and "cards" in dry["wireframe"]
    assert _h_list_dashboards(c)["count"] == 0  # a dry run saves nothing

    refused = _h_create_dashboard(c, name="Low", rows=rows)
    assert refused["created"] is False and refused["needs"][0]["type"] == "panelOnly-1.0.0"
    assert "View Panel" in refused["needs"][0]["problem"] and _h_list_dashboards(c)["count"] == 0

    forced = _h_create_dashboard(c, name="Low", rows=rows, allow_unconfigured=True)
    assert forced["created"] is False and forced["needs"][0]["type"] == "panelOnly-1.0.0"


def test_allow_unconfigured_never_places_a_widget_built_for_another_page():
    c = make_client()
    out = _h_create_dashboard(c, name="W", widgets=["panelOnly", "cards"], layout="two-columns", allow_unconfigured=True)
    assert out["created"] is False and "another page" in out["next"] and _h_list_dashboards(c)["count"] == 0
    ok = _h_create_dashboard(c, name="W", widgets=["gauge", "cards"], layout="two-columns", allow_unconfigured=True)
    assert ok["created"] is True, ok  # a missing setting is still overridable


def test_replace_of_a_dashboard_this_session_did_not_make_needs_the_current_wireframe():
    from fsr_agentic_toolkit import dashboard_tools as d
    c = make_client()
    made = _h_create_dashboard(c, name="Theirs", widgets=["cards"], layout="one-column")
    d._MADE.discard(made["uuid"])  # as if someone else made it
    refused = _h_create_dashboard(c, name="Theirs", widgets=["cards", "cards"], layout="two-columns", replace=True)
    assert refused["created"] is False and "expect_wireframe" in refused["next"]
    assert _h_get_dashboard(c, dashboard="Theirs")["wireframe"] == made["wireframe"]  # untouched
    dry = _h_create_dashboard(c, name="Theirs", widgets=["cards", "cards"], layout="two-columns", replace=True,
                              dry_run=True)
    assert dry["current_wireframe"] == made["wireframe"]
    wrong = _h_create_dashboard(c, name="Theirs", widgets=["cards", "cards"], layout="two-columns", replace=True,
                                expect_wireframe="+ nothing +")
    assert wrong["created"] is False
    ok = _h_create_dashboard(c, name="Theirs", widgets=["cards", "cards"], layout="two-columns", replace=True,
                             expect_wireframe=dry["current_wireframe"])
    assert ok["created"] is True, ok
