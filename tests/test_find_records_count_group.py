"""find_records(group_by=..., count_only=true) returns the counts per value, not only the total."""
from types import SimpleNamespace

from fsr_agentic_toolkit.verbs import tools as T


def test_count_only_with_group_by_keeps_the_groups(monkeypatch):
    import fsr_agentic_toolkit.query_tools as Q

    monkeypatch.setattr(Q, "_h_count_by", lambda client, **k: {"groups": {"Open": 3, "Closed": 1}, "field": k["field"]})
    monkeypatch.setattr(T, "_h_count_records", lambda *a, **k: {"count": 4})
    out = T._h_find_records(SimpleNamespace(), module="alerts", group_by="status", count_only=True)
    assert out["groups"] == {"Open": 3, "Closed": 1}
