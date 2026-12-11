"""System fields (createDate, modifyDate) filter like module fields, and an epoch on them is sent as ISO-8601."""
import pytest

from fsr_agentic_toolkit.verbs import tools as T


def test_system_fields_pass_the_field_check():
    class C:
        def describe_module(self, m):
            return {"fields": [{"name": "name"}]}

    T._check_filter_fields(C(), "alerts", [{"field": "createDate", "operator": "gte", "value": 1}])
    with pytest.raises(ValueError):
        T._check_filter_fields(C(), "alerts", [{"field": "nosuch", "operator": "eq", "value": 1}])


@pytest.mark.parametrize("value", [1796920471, 1796920471000, "1796920471"])
def test_epoch_dates_become_iso(value):
    out = T._iso_system_dates([{"logic": "AND", "filters": [{"field": "createDate", "operator": "gte", "value": value}]}])
    assert out[0]["filters"][0]["value"] == "2026-12-10T16:34:31.000Z"


def test_iso_and_other_fields_untouched():
    f = [{"field": "modifyDate", "value": "2026-12-10T00:00:00.000Z"}, {"field": "severity", "value": 5}]
    assert T._iso_system_dates(f) == f


def test_picklist_sort_uses_order_index(monkeypatch):
    monkeypatch.setattr(T, "_picklist_fields", lambda c, m: {"severity"})
    out = T._picklist_sort(None, "alerts", [{"field": "severity", "direction": "ASC"}, {"field": "createDate", "direction": "DESC"}])
    assert out == [{"field": "severity.orderIndex", "direction": "ASC"}, {"field": "createDate", "direction": "DESC"}]
