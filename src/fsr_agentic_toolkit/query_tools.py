"""The group-by count behind find_records(group_by=...): one call, so nobody hand-writes the aggregate.

The platform's group-by is easy to get wrong in ways that look fine: a ``groupby`` key on the query
body is silently ignored and returns one total, and a group-by aggregate on a picklist field name
(without ``.itemValue``) is an HTTP 500. This tool builds the form that works.
"""
from __future__ import annotations

from typing import Any

from pyfsr.projection import to_jsonable

from .filters import typed_body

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


def _h_count_by(client, *, module: str, field: str, where: str = "", top: int = 0) -> Any:
    f = _field(client, module, field)
    picklist = str(f.get("form_type") or "").lower() == "picklist" or str(f.get("type") or "").lower().startswith("picklist")
    key = f"{field}.itemValue" if picklist else field
    body = typed_body(dict(client.records(module).where_body(where))) if where else {"logic": "AND", "filters": []}
    body["aggregates"] = [{"operator": "countdistinct", "field": "*", "alias": "total"},
                          {"operator": "groupby", "field": key, "alias": "grp"}]
    # The platform returns only the first 30 groups of a group-by unless the URL asks for more, and the
    # truncated counts carry no error: ask for the most it will give.
    resp = client.post(f"/api/query/{module}?$limit={_GROUP_LIMIT}", body)
    members = (resp or {}).get("hydra:member") or []
    merged: dict[Any, int] = {}
    for m in members:  # the platform returns an empty value as null AND as "": one group to a reader
        v = m.get("grp")
        v = None if v is None or (isinstance(v, str) and not v.strip()) else v
        merged[v] = merged.get(v, 0) + int(m.get("total") or 0)
    groups = [{"value": v, "count": n} for v, n in merged.items()]
    groups.sort(key=lambda g: (-g["count"], g["value"] is None, str(g["value"])))
    total = sum(g["count"] for g in groups)
    out = {"module": module, "field": field, "where": where or None, "total": total, "count_of_groups": len(groups)}
    if top and len(groups) > top:  # the platform ignores a limit on a group-by, so cut here
        rest = groups[top:]
        groups = groups[:top]
        out["omitted_groups"] = len(rest)
        out["omitted_count"] = sum(g["count"] for g in rest)
    out["groups"] = groups
    if len(members) >= _GROUP_LIMIT:
        out["truncated"] = True
        out["warning"] = f"the platform truncates a group-by at {_GROUP_LIMIT} groups; this result is partial"
    if any(g["value"] is None for g in groups):
        out["note"] = "value null means the field is empty on those records (null and blank are merged)"
    return out
