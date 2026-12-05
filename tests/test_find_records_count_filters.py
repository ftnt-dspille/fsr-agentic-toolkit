from fsr_agentic_toolkit.verbs import tools


def test_count_only_honours_filters(monkeypatch):
    seen = {}

    def fake_query(client, **kw):
        seen.update(kw)
        return {"members": [], "total": 0}

    monkeypatch.setattr(tools, "_h_query_records", fake_query)
    monkeypatch.setattr(tools, "_h_count_records", lambda *a, **k: {"count": 149})
    f = [{"field": "name", "operator": "like", "value": "%x%"}]
    out = tools._h_find_records(object(), module="alerts", filters=f, count_only=True)
    assert out["count"] == 0 and seen["filters"] == f


def test_group_by_with_filters_is_refused():
    import pytest
    with pytest.raises(ValueError, match="group_by"):
        tools._h_find_records(object(), module="alerts", filters=[{"field": "a", "operator": "eq", "value": 1}],
                              group_by="severity")
