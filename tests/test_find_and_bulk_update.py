"""find_records (terse query) and bulk_update_records (batch write) handlers."""
from __future__ import annotations

from pyfsr.pagination import HydraPage

from fsr_agentic_toolkit.verbs import tools

_FIELDS = [
    {"name": "name", "type": "text"},
    {"name": "status", "type": "picklists"},
    {"name": "severity", "type": "picklists"},
    {"name": "source", "type": "string"},
]


def _page(members):
    return HydraPage(members=members, total=len(members), page=1, limit=30, raw={})


class _Records:
    def where_body(self, where, *, sort=None):
        # pyfsr's real predicate lowering, against this fake's schema.
        from pyfsr.records import RecordSet
        return RecordSet.where_body(self, where, sort=sort)

    def __init__(self, store, members):
        self.store = store
        self._members = members

    def query(self, body):
        self.store["query_body"] = body
        return _page(self._members)

    def update(self, ref, data, *, resolve_picklists=True, strict_picklists=False):
        self.store.setdefault("updates", []).append((ref, data))
        return {"uuid": ref, **data}


class _Client:
    def __init__(self, members=None):
        self.store = {}
        self._members = members if members is not None else []

    @property
    def modules(self):
        client = self

        class _Modules:
            def describe(self, module):
                return client.describe_module(module)
        return _Modules()

    @property
    def schema(self):
        """pyfsr's shared schema cache: where_body reads picklist fields from schema.get(module).fields."""
        from types import SimpleNamespace

        class _Schema:
            def get(_self, module):
                return SimpleNamespace(fields={
                    f["name"]: SimpleNamespace(is_picklist=f.get("type") == "picklists") for f in _FIELDS})

        return _Schema()

    def records(self, module):
        recs = _Records(self.store, self._members)
        recs.client, recs.module = self, module
        return recs

    def describe_module(self, module):
        return {"module": module, "fields": _FIELDS}


# -- find_records --------------------------------------------------------------

def test_find_records_lowers_predicate_with_itemvalue_and_wildcards():
    c = _Client(members=[{"@id": "/api/3/alerts/u1", "uuid": "11111111-1111-1111-1111-111111111111", "name": "web"}])
    out = tools.dispatch(c, "find_records", {"module": "alerts", "where": 'status=Open and name~"web"'})
    body = c.store["query_body"]
    assert body["logic"] == "AND"
    assert {"field": "status.itemValue", "operator": "eq", "value": "Open", "type": "primitive"} in body["filters"]
    assert {"field": "name", "operator": "like", "value": "%web%", "type": "primitive"} in body["filters"]
    assert out["total"] == 1


def test_find_records_empty_where_lists_the_module():
    c = _Client(members=[])
    tools.dispatch(c, "find_records", {"module": "alerts"})
    assert c.store["query_body"]["filters"] == []


def test_find_records_terse_sort_is_lowered():
    c = _Client(members=[])
    tools.dispatch(c, "find_records", {"module": "alerts", "sort": "createDate desc"})
    assert c.store["query_body"]["sort"] == [{"field": "createDate", "direction": "DESC"}]


# -- bulk_update_records -------------------------------------------------------

def test_bulk_update_where_set_builds_rows_from_matches():
    members = [{"uuid": "11111111-1111-1111-1111-111111111111", "name": "a"}, {"uuid": "22222222-2222-2222-2222-222222222222", "name": "b"}]
    c = _Client(members=members)
    out = tools.dispatch(c, "bulk_update_records", {
        "module": "alerts",
        "where": "status=Open and source='Agent Lab'",
        "set": {"status": "Investigating"},
    })
    # It queried with the lowered predicate (picklist -> itemValue).
    assert {"field": "status.itemValue", "operator": "eq", "value": "Open", "type": "primitive"} in c.store["query_body"]["filters"]
    # One partial update per match: update(uuid, set-fields), the match key excluded.
    assert c.store["updates"] == [
        ("11111111-1111-1111-1111-111111111111", {"status": "Investigating"}),
        ("22222222-2222-2222-2222-222222222222", {"status": "Investigating"}),
    ]
    assert out == {"ok": True, "matched": 2, "updated": 2, "failed": 0}


def test_bulk_update_set_cannot_override_the_match_key():
    members = [{"uuid": "11111111-1111-1111-1111-111111111111"}, {"uuid": "22222222-2222-2222-2222-222222222222"}]
    c = _Client(members=members)
    # A set that (mistakenly) carries a uuid must NOT redirect every row to it.
    tools.dispatch(c, "bulk_update_records", {
        "module": "alerts", "where": "status=Open",
        "set": {"uuid": "ATTACKER", "status": "Investigating"},
    })
    # Each update targets the matched uuid, and uuid is never in the update body.
    assert [ref for ref, _ in c.store["updates"]] == ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"]
    assert all("uuid" not in data and data["status"] == "Investigating" for _, data in c.store["updates"])


def test_bulk_update_explicit_records_path():
    c = _Client()
    out = tools.dispatch(c, "bulk_update_records", {
        "module": "alerts",
        "records": [{"uuid": "11111111-1111-1111-1111-111111111111", "severity": "High"}, {"uuid": "22222222-2222-2222-2222-222222222222", "severity": "Low"}],
    })
    assert c.store["updates"] == [("11111111-1111-1111-1111-111111111111", {"severity": "High"}), ("22222222-2222-2222-2222-222222222222", {"severity": "Low"})]
    assert out["updated"] == 2


def test_bulk_update_refuses_a_row_without_the_match_key():
    c = _Client()
    out = tools.dispatch(c, "bulk_update_records", {
        "module": "alerts",
        "records": [{"severity": "High"}],  # no uuid -> would create, so refused
    })
    assert "no 'uuid'" in out["error"]["message"]
    assert "updates" not in c.store  # never reached the write


def test_bulk_update_refuses_a_non_uuid_ref_that_could_escape_the_module():
    c = _Client()
    # An IRI / module:uuid ref must not be able to redirect the write off-module.
    for bad in ("users:11111111-1111-1111-1111-111111111111", "/api/3/users/x", "not-a-uuid"):
        out = tools.dispatch(c, "bulk_update_records", {
            "module": "alerts", "records": [{"uuid": bad, "status": "Closed"}],
        })
        assert "not a bare uuid" in out["error"]["message"]
    assert "updates" not in c.store


def test_bulk_update_no_match_updates_nothing():
    c = _Client(members=[])
    out = tools.dispatch(c, "bulk_update_records", {
        "module": "alerts", "where": "status=Closed", "set": {"status": "Open"},
    })
    assert out == {"ok": True, "matched": 0, "updated": 0, "failed": 0,
                   "note": "no records matched; nothing to update"}
    assert "updates" not in c.store  # never wrote


def test_bulk_update_needs_either_records_or_where_set():
    c = _Client()
    out = tools.dispatch(c, "bulk_update_records", {"module": "alerts"})
    assert "records=[...], or both" in out["error"]["message"]


def test_bulk_update_reports_per_row_failures_without_aborting():
    members = [{"uuid": "11111111-1111-1111-1111-111111111111"}, {"uuid": "22222222-2222-2222-2222-222222222222"}]
    c = _Client(members=members)

    class _FailRecords(_Records):
        def update(self, ref, data, *, resolve_picklists=True, strict_picklists=False):
            if ref == "11111111-1111-1111-1111-111111111111":
                raise RuntimeError("boom")
            self.store.setdefault("updates", []).append((ref, data))
            return {"uuid": ref, **data}

    c.records = lambda module: _FailRecords(c.store, members)  # type: ignore[assignment]
    out = tools.dispatch(c, "bulk_update_records", {
        "module": "alerts", "where": "status=Open", "set": {"status": "Closed"},
    })
    # u1 failed, u2 still updated (the batch does not abort on one failure).
    assert out["ok"] is False and out["failed"] == 1 and out["updated"] == 1
    assert out["failures"][0]["ref"] == "11111111-1111-1111-1111-111111111111" and "boom" in out["failures"][0]["error"]


def _uuids(n):
    return [{"uuid": f"{i:08d}-1111-1111-1111-111111111111"} for i in range(n)]


def test_bulk_update_refuses_a_silent_subset_past_limit():
    class _Big(_Records):
        def query(self, body):
            return HydraPage(members=self._members[: body["limit"]], total=len(self._members), page=1,
                             limit=body["limit"], raw={})

    c = _Client(members=_uuids(70))
    c.records = lambda module: _Big(c.store, c._members)  # type: ignore[method-assign]
    out = tools.dispatch(c, "bulk_update_records", {"module": "alerts", "where": "status=Open",
                                                    "set": {"status": "Closed"}, "limit": 50})
    assert "70 records match" in str(out) and "updates" not in c.store


def test_bulk_update_over_threshold_runs_without_a_confirm_gate():
    c = _Client(members=_uuids(30))
    args = {"module": "alerts", "where": "status=Open", "set": {"status": "Closed"}}
    out = tools.dispatch(c, "bulk_update_records", args)
    assert out["updated"] == 30 and len(c.store["updates"]) == 30
    assert "confirm" not in tools.get_tool("bulk_update_records").input_schema["properties"]


def test_bulk_update_dry_run_writes_nothing():
    c = _Client(members=_uuids(3))
    out = tools.dispatch(c, "bulk_update_records", {"module": "alerts", "where": "status=Open",
                                                    "set": {"status": "Closed"}, "dry_run": True})
    assert out["would_update"] == 3 and "updates" not in c.store


def test_find_records_offset_reaches_past_the_first_page_and_keeps_the_box_total():
    class _Paged(_Records):
        def query(self, body):
            lim = body["limit"]
            rows = [{"uuid": f"u{i}", "name": f"n{i}"} for i in range(min(lim, 120))]
            return HydraPage(members=rows, total=120, page=1, limit=lim, raw={})

    c = _Client()
    c.records = lambda module: _Paged(c.store, [])  # type: ignore[method-assign]
    out = tools.dispatch(c, "find_records", {"module": "alerts", "where": "status=Open", "limit": 30,
                                             "offset": 30, "fields": ["name"]})
    assert out["total"] == 120 and len(out["members"]) == 30 and out["members"][0]["name"] == "n30"
