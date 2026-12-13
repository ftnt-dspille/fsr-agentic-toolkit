"""search_records / find_records never echo the search term into the output, so an absence check cannot match its own echo.

Absence is proven by a count (match_count / total, or find_records count_only), never a substring check on the JSON.
"""
from __future__ import annotations

import json

import pytest
from pyfsr.pagination import HydraPage

from fsr_agentic_toolkit.verbs import tools

TERM = "core-switch-0917"


def _page(members):
    return HydraPage(members=members, total=len(members), page=1, limit=30, raw={})


class _Records:
    def __init__(self, store, hits):
        self.store = store
        self.hits = hits

    def search(self, term="", limit=30):
        self.store.setdefault("searched", []).append(term)
        return _page([])  # the index has nothing

    def query(self, body):
        self.store.setdefault("bodies", []).append(body)
        members = self.hits if any(
            f["operator"] == "like" and f["value"].strip("%") in ("web", TERM) for f in body.get("filters", [])) else []
        return _page(list(members))

    def count(self, body):
        self.store["count_body"] = body
        return len(self.hits)

    def where_body(self, where, sort=None):
        return {"filters": [{"field": "name", "operator": "eq", "value": where.split("=", 1)[1]}], "logic": "AND"}


class _Client:
    def __init__(self, hits=(), fields=None):
        self.store = {}
        self.hits = list(hits)
        self._fields = fields if fields is not None else [{"name": "name", "type": "text"}]

    def records(self, module):
        return _Records(self.store, self.hits)

    def describe_module(self, module):
        return {"module": module, "fields": self._fields}


def _echoed(out) -> bool:
    return TERM in json.dumps(out, default=str)


def test_search_miss_output_does_not_echo_the_term():
    out = tools.dispatch(_Client(), "search_records", {"module": "agentlab_assets", "term": TERM})
    assert out["total"] == 0 and out["match_count"] == 0
    assert not _echoed(out)
    assert out["search"]["strategy"] == "index+field_match"
    assert out["search"]["field_match"]["searched_fields"] == ["name"]


def test_search_hit_output_does_not_echo_the_term():
    rec = {"@id": "/api/3/agentlab_assets/u1", "uuid": "u1", "name": "web-01"}
    out = tools.dispatch(_Client(hits=[rec]), "search_records", {"module": "agentlab_assets", "term": "web"})
    assert out["total"] == 1 and out["match_count"] == 1
    assert out["search"] == {"strategy": "index+field_match", "index_total": 0,
                             "field_match": {"searched_fields": ["name"], "total": 1}}


def test_search_with_no_text_fields_says_skipped_and_does_not_echo():
    out = tools.dispatch(_Client(fields=[]), "search_records", {"module": "agentlab_assets", "term": TERM})
    assert out["match_count"] == 0
    assert "skipped" in out["search"]["field_match"]
    assert not _echoed(out)


def test_count_only_puts_the_predicate_under_query_and_is_an_absence_proof():
    c = _Client(hits=[])
    out = tools.dispatch(c, "find_records", {"module": "agentlab_assets", "where": f"name={TERM}", "count_only": True})
    assert out == {"module": "agentlab_assets", "query": {"where": f"name={TERM}"}, "count": 0}
    assert out["count"] == 0


def test_count_only_filters_form_puts_filters_under_query():
    f = [{"field": "name", "operator": "eq", "value": TERM}]
    out = tools._h_find_records(_Client(hits=[]), module="agentlab_assets", filters=f, count_only=True)
    assert out["query"] == {"filters": f}
    assert not _echoed({"count": out["count"]})


@pytest.mark.parametrize("tool", ["search_records", "find_records"])
def test_queues_hint_points_at_fsr_queues(tool):
    class _Box:
        def list_modules(self):
            return [{"type": "fsr_queues", "label": "Queues"}, {"type": "alerts", "label": "Alerts"}]

        def records(self, module):
            raise RuntimeError("403 Client Error: Access Denied")

    call = tools._h_search_records if tool == "search_records" else tools._h_find_records
    kw = {"term": "x"} if tool == "search_records" else {"where": "name=x"}
    with pytest.raises(ValueError, match=r"did you mean 'fsr_queues'"):
        call(_Box(), module="queues", **kw)
