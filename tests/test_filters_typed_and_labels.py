"""Picklist labels in a saved query become IRIs, and every query body the toolkit posts carries type and logic.

Both fail silently on the platform: a label compares as nothing (a "not Closed" count counts everything), and an
untyped filter or a body without logic is dropped (every record comes back). These tests pin the toolkit's side.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from pyfsr.pagination import HydraPage

from fsr_agentic_toolkit.dashboard_tools import _h_update_dashboard
from fsr_agentic_toolkit.filters import (
    PicklistLabelError,
    resolve_label,
    resolve_picklist_filters,
    resolve_tile_config,
    typed_body,
    typed_filters,
)
from fsr_agentic_toolkit.query_tools import _h_count_by
from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.widget_tools import _h_place_widget

OPEN_IRI = "/api/3/picklists/p-open"
CLOSED_IRI = "/api/3/picklists/p-closed"
RESOLVED_IRI = "/api/3/picklists/p-resolved"

# The picklist catalog: one picklist per field, values as pyfsr returns them (dict-style items).
CATALOG = {
    "AlertStatus": [
        {"itemValue": "Open", "iri": OPEN_IRI},
        {"itemValue": "Closed", "iri": CLOSED_IRI},
        {"itemValue": "Resolved", "iri": RESOLVED_IRI},
    ],
    "Severity": [{"itemValue": "Critical", "iri": "/api/3/picklists/p-crit"},
                 {"itemValue": "High", "iri": "/api/3/picklists/p-high"}],
}
BINDINGS = {("alerts", "status"): "AlertStatus", ("alerts", "severity"): "Severity"}


class FakePicklists:
    def __init__(self):
        self.reads = []

    def for_field(self, module, field):
        return BINDINGS.get((module, field))

    def values(self, name):
        self.reads.append(name)
        return CATALOG[name]


class FakeRecords:
    """where_body is pyfsr's real predicate lowering; query and count record the body they were sent."""

    def __init__(self, client, module):
        self.client, self.module = client, module

    def where_body(self, where, *, sort=None):
        from pyfsr.records import RecordSet

        return RecordSet.where_body(self, where, sort=sort)

    def query(self, body):
        self.client.bodies.append(("query", self.module, body))
        return HydraPage(members=[], total=0, page=1, limit=30, raw={})

    def count(self, body=None, **_):
        self.client.bodies.append(("count", self.module, body))
        return 0


class FakeClient:
    def __init__(self):
        self.picklists = FakePicklists()
        self.bodies: list = []
        self.posted: list = []
        self.schema_fields = [{"name": "status", "type": "picklists"}, {"name": "severity", "type": "picklists"},
                              {"name": "name", "type": "string"}]

    @property
    def schema(self):
        """pyfsr's shared schema cache: where_body reads picklist fields from schema.get(module).fields."""
        from types import SimpleNamespace

        client = self

        class _Schema:
            def get(self, module):
                return SimpleNamespace(fields={
                    f["name"]: SimpleNamespace(is_picklist=f["type"] == "picklists") for f in client.schema_fields})

        return _Schema()

    @property
    def modules(self):
        client = self

        class _Modules:
            def describe(self, module, **_):
                return {"module": module, "fields": client.schema_fields}

        return _Modules()

    def describe_module(self, module):
        return {"module": module, "fields": self.schema_fields}

    def records(self, module):
        return FakeRecords(self, module)

    def post(self, path, body=None, **_):
        self.posted.append((path, body))
        return {"hydra:member": []}


# -- label -> IRI ----------------------------------------------------------------------------------------------

def test_a_single_label_resolves_to_its_iri():
    c = FakeClient()
    assert resolve_label(c, "alerts", "status", "AlertStatus", "Closed") == CLOSED_IRI


def test_a_label_list_resolves_item_by_item_for_in_and_nin():
    c = FakeClient()
    out = resolve_picklist_filters(c, "alerts", [
        {"field": "status", "operator": "nin", "value": ["Closed", "Resolved"]},
        {"field": "status", "operator": "in", "value": [OPEN_IRI]},
    ])
    assert out[0]["value"] == [CLOSED_IRI, RESOLVED_IRI]
    assert out[1]["value"] == [OPEN_IRI], "an IRI inside a list passes through"


def test_eq_and_neq_resolve_a_single_label_and_keep_the_operator():
    c = FakeClient()
    out = resolve_picklist_filters(c, "alerts", [
        {"field": "status", "operator": "neq", "value": "Closed"},
        {"field": "status", "operator": "eq", "value": "Open"},
    ])
    assert out == [{"field": "status", "operator": "neq", "value": CLOSED_IRI},
                   {"field": "status", "operator": "eq", "value": OPEN_IRI}]


def test_an_unknown_label_is_refused_and_the_valid_labels_are_named():
    c = FakeClient()
    with pytest.raises(PicklistLabelError) as err:
        resolve_picklist_filters(c, "alerts", [{"field": "status", "operator": "neq", "value": "Shut"}])
    msg = str(err.value)
    assert "'Shut'" in msg and "Closed" in msg and "Open" in msg and "Resolved" in msg
    with pytest.raises(PicklistLabelError, match="Valid labels: Closed, Open, Resolved"):
        resolve_picklist_filters(c, "alerts", [{"field": "status", "operator": "nin", "value": ["Closed", "Shut"]}])


def test_an_iri_value_is_left_exactly_as_given():
    c = FakeClient()
    f = {"field": "status", "operator": "eq", "value": CLOSED_IRI, "type": "object"}
    assert resolve_picklist_filters(c, "alerts", [f]) == [f]


def test_a_label_match_is_case_insensitive_only_when_unambiguous():
    c = FakeClient()
    assert resolve_label(c, "alerts", "status", "AlertStatus", "closed") == CLOSED_IRI
    with pytest.raises(PicklistLabelError):
        resolve_label(c, "alerts", "status", "AlertStatus", "")


def test_a_dotted_item_value_path_becomes_the_bare_field_with_the_iri():
    c = FakeClient()
    out = resolve_picklist_filters(c, "alerts", [{"field": "status.itemValue", "operator": "eq", "value": "Open"}])
    assert out == [{"field": "status", "operator": "eq", "value": OPEN_IRI}]


def test_non_picklist_fields_relationship_paths_and_other_operators_are_untouched():
    c = FakeClient()
    filters = [
        {"field": "name", "operator": "eq", "value": "Closed"},
        {"field": "alert.status", "operator": "eq", "value": "Closed"},
        {"field": "status", "operator": "like", "value": "%Clo%"},
    ]
    assert resolve_picklist_filters(c, "alerts", filters) == filters


def test_nested_groups_are_resolved_too():
    c = FakeClient()
    out = resolve_picklist_filters(c, "alerts", [
        {"logic": "OR", "filters": [{"field": "status", "operator": "eq", "value": "Resolved"}]}])
    assert out[0]["filters"][0]["value"] == RESOLVED_IRI


def test_a_tile_config_resolves_each_source_and_types_its_query():
    c = FakeClient()
    cfg = {"title": "Open work", "sources": [
        {"module": "alerts", "query": {"filters": [{"field": "status", "operator": "nin", "value": ["Closed", "Resolved"]}]}}]}
    out = resolve_tile_config(c, cfg)
    assert out["title"] == "Open work"
    assert out["sources"][0]["query"] == {"logic": "AND", "filters": [
        {"field": "status", "operator": "nin", "value": [CLOSED_IRI, RESOLVED_IRI], "type": "object"}]}
    assert cfg["sources"][0]["query"]["filters"][0]["value"] == ["Closed", "Resolved"], "the input is not mutated"


# -- typed body ------------------------------------------------------------------------------------------------

def test_a_scalar_is_primitive_an_iri_is_object_and_a_list_of_iris_is_object():
    out = typed_filters([
        {"field": "name", "operator": "eq", "value": "web"},
        {"field": "status", "operator": "eq", "value": OPEN_IRI},
        {"field": "status", "operator": "nin", "value": [OPEN_IRI, CLOSED_IRI]},
        {"field": "severity", "operator": "in", "value": ["Critical", "High"]},
        {"field": "count", "operator": "gte", "value": 0},
    ])
    assert [f["type"] for f in out] == ["primitive", "object", "object", "primitive", "primitive"]


def test_an_explicit_type_is_kept_and_a_group_gets_logic():
    out = typed_filters([
        {"field": "createDate", "operator": "gte", "value": "2026-01-01T00:00:00.000Z", "type": "datetime"},
        {"filters": [{"field": "name", "operator": "eq", "value": "x"}]},
    ])
    assert out[0]["type"] == "datetime"
    assert out[1]["logic"] == "AND" and out[1]["filters"][0]["type"] == "primitive"


def test_typed_body_sets_logic_when_the_body_has_none():
    body = typed_body({"filters": [{"field": "name", "operator": "eq", "value": "x"}]})
    assert body == {"logic": "AND", "filters": [{"field": "name", "operator": "eq", "value": "x", "type": "primitive"}]}
    assert typed_body({"logic": "or", "filters": []})["logic"] == "OR"


def test_count_by_posts_a_typed_body_with_logic():
    c = FakeClient()
    _h_count_by(c, module="alerts", field="severity", where="status=Open")
    path, body = c.posted[0]
    assert path.startswith("/api/query/alerts")
    assert body["logic"] == "AND"
    assert all("type" in f for f in body["filters"]) and body["filters"]
    assert body["filters"][0]["field"] == "status.itemValue" and body["filters"][0]["type"] == "primitive"


def test_find_records_posts_typed_filters_for_a_label_and_a_raw_filter_list():
    c = FakeClient()
    tools.dispatch(c, "find_records", {"module": "alerts", "where": "status=Open"})
    tools.dispatch(c, "find_records", {"module": "alerts", "filters": [
        {"field": "name", "operator": "eq", "value": "web"}], "logic": "OR"})
    (_, _, first), (_, _, second) = c.bodies[0], c.bodies[1]
    assert first["logic"] == "AND" and first["filters"][0]["type"] == "primitive"
    assert second["logic"] == "OR" and second["filters"] == [{"field": "name", "operator": "eq", "value": "web",
                                                               "type": "primitive"}]


def test_count_records_posts_a_typed_body():
    c = FakeClient()
    tools.dispatch(c, "find_records", {"count_only": True, "module": "alerts", "where": "status=Open"})
    _, _, body = c.bodies[-1]
    assert body["logic"] == "AND" and body["filters"][0]["type"] == "primitive"


# -- saved tile settings ---------------------------------------------------------------------------------------

class _Layout:
    """A dashboard reader for config_check: the tiles that the fake dashboard holds."""

    def __init__(self, tiles):
        self._tiles = tiles

    def tiles(self):
        return self._tiles


def _tile_api(store):
    """The dashboards API the tool uses: place_widget stores a tile, layout reads it back."""

    def place_widget(dashboard, widget, version, title=None, config=None):
        wid = f"wid-{len(store)}"
        store.setdefault(dashboard, []).append(SimpleNamespace(wid=wid, widget={"type": f"{widget}-{version}",
                                                                              "config": {"wid": wid, **(config or {})}}))
        return SimpleNamespace(uuid="u1"), wid

    def layout(dashboard):
        return _Layout(store.get(dashboard, []))

    def get(dashboard):
        if dashboard not in store:
            raise ValueError("no dashboard")
        return SimpleNamespace(uuid="u1")

    return SimpleNamespace(place_widget=place_widget, layout=layout, get=get)


def test_place_widget_saves_the_label_as_an_iri_and_reads_it_back():
    c = FakeClient()
    store: dict = {}
    c.dashboards = _tile_api(store)
    c.reporting = _tile_api({})
    cfg = {"sources": [{"module": "alerts", "query": {"logic": "AND", "filters": [
        {"field": "status", "operator": "nin", "value": ["Closed", "Resolved"]}]}}]}
    out = _h_place_widget(c, dashboard="Open", widget="openWorkCount", version="1.0.0", config=cfg)
    saved = store["Open"][0].widget["config"]["sources"][0]["query"]["filters"][0]
    assert saved == {"field": "status", "operator": "nin", "value": [CLOSED_IRI, RESOLVED_IRI], "type": "object"}
    assert out["config_saved"] is True


def test_place_widget_refuses_an_unknown_label_before_anything_is_placed():
    c = FakeClient()
    store: dict = {}
    c.dashboards = _tile_api(store)
    cfg = {"sources": [{"module": "alerts", "query": {"filters": [
        {"field": "status", "operator": "neq", "value": "Shut"}]}}]}
    with pytest.raises(PicklistLabelError, match="Valid labels"):
        _h_place_widget(c, dashboard="Open", widget="openWorkCount", version="1.0.0", config=cfg)
    assert store == {}, "no tile was placed"


def test_update_dashboard_resolves_set_widget_config_labels_before_writing():
    c = FakeClient()
    seen = []

    class Api:
        def get(self, dashboard):
            return SimpleNamespace(uuid="u1", config={}, displayName=dashboard)

        def update(self, dashboard, actions):
            seen.append(actions)
            raise AssertionError("the write must not happen for an unknown label")

    c.dashboards = Api()
    action = {"action": "set_widget_config", "wid": "w1",
              "config": {"sources": [{"module": "alerts", "query": {"filters": [
                  {"field": "status", "operator": "eq", "value": "Nope"}]}}]}}
    with pytest.raises(PicklistLabelError):
        _h_update_dashboard(c, dashboard="Ops", actions=[action])
    assert seen == [], "the refusal comes before api.update"


def test_update_dashboard_sends_the_resolved_settings_to_the_api():
    c = FakeClient()
    seen = []

    class Api:
        def update(self, dashboard, actions):
            seen.append(actions)
            return SimpleNamespace(record=SimpleNamespace(uuid="u1", name=dashboard, config={}, displayName=dashboard),
                                   changed=True, done=True)

        def layout(self, dashboard):
            return _Layout([SimpleNamespace(wid="w1", widget={"config": {"sources": []}})])

    c.dashboards = Api()
    action = {"action": "set_widget_config", "wid": "w1",
              "config": {"sources": [{"module": "alerts", "query": {"filters": [
                  {"field": "status", "operator": "eq", "value": "Resolved"}]}}]}}
    _h_update_dashboard(c, dashboard="Ops", actions=[action])
    sent = seen[0][0]["config"]["sources"][0]["query"]["filters"][0]
    assert sent == {"field": "status", "operator": "eq", "value": RESOLVED_IRI, "type": "object"}
