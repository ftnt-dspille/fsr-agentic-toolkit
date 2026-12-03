"""count_by: a grouped count in one call, so nobody hand-writes the group-by aggregate.

The platform's group-by is easy to get wrong in ways that look fine: a ``groupby`` key on the query
body is silently ignored and returns one total, and a group-by aggregate on a picklist field name
(without ``.itemValue``) is an HTTP 500. This tool builds the form that works.
"""
from __future__ import annotations

from typing import Any

from pyfsr.projection import to_jsonable

from .spec import ToolSpec, _obj

_MODULE = {"type": "string", "description": "Module type, e.g. 'alerts' or 'incidents'. Use list_modules to discover."}
_GROUP_LIMIT = 5000  # the platform truncates a group-by result here, silently


def _field(client, module: str, name: str) -> dict[str, Any]:
    desc = to_jsonable(client.describe_module(module))
    fields = desc.get("fields") or []
    for f in fields:
        if f.get("name") == name:
            return f
    names = ", ".join(sorted(str(f.get("name")) for f in fields)[:40])
    raise ValueError(f"module {module!r} has no field {name!r}. Fields include: {names}")


def _h_count_by(client, *, module: str, field: str, where: str = "") -> Any:
    f = _field(client, module, field)
    picklist = str(f.get("form_type") or "").lower() == "picklist" or str(f.get("type") or "").lower().startswith("picklist")
    key = f"{field}.itemValue" if picklist else field
    body = dict(client.records(module).where_body(where)) if where else {"logic": "AND", "filters": []}
    body["aggregates"] = [{"operator": "countdistinct", "field": "*", "alias": "total"},
                          {"operator": "groupby", "field": key, "alias": "grp"}]
    resp = client.post(f"/api/query/{module}", body)
    members = (resp or {}).get("hydra:member") or []
    groups = [{"value": m.get("grp") if m.get("grp") not in (None, "") else None, "count": int(m.get("total") or 0)}
              for m in members]
    groups.sort(key=lambda g: (-g["count"], str(g["value"])))
    out = {"module": module, "field": field, "where": where or None, "groups": groups,
           "total": sum(g["count"] for g in groups), "count_of_groups": len(groups)}
    if len(members) >= _GROUP_LIMIT:
        out["truncated"] = True
        out["warning"] = f"the platform truncates a group-by at {_GROUP_LIMIT} groups; this result is partial"
    if any(g["value"] is None for g in groups):
        out["note"] = "value null means the field is empty on those records"
    return out


QUERY_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "count_by",
        "Count records grouped by a field in one call, without pulling rows: for example open alerts by "
        "severity. field is a field name (a picklist is grouped by its value); where uses the same terse "
        "predicate as count_records and find_records (status!=Closed). Returns {groups: [{value, count}], "
        "total}. Use it as the independent check for a widget that shows a breakdown, and to learn the real "
        "values before you build the widget's query.",
        _obj({"module": _MODULE,
              "field": {"type": "string", "description": "Field to group by, e.g. severity."},
              "where": {"type": "string", "description": "Terse predicate; empty counts all."}},
             ["module", "field"]),
        _h_count_by,
    ),
)
