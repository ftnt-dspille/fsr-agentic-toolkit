"""Record filters as FortiSOAR evaluates them, on every path the toolkit sends to /api/query or saves into a tile.

Two platform behaviours fail silently (no error, a wrong answer):

- /api/query DROPS a leaf filter that has no ``type`` (``primitive`` for a scalar, ``object`` for an IRI)
  and a body with no ``logic``, and returns every record. So every body the toolkit posts is typed.
- A picklist field compares by its IRI (``/api/3/picklists/<uuid>``), not by its label: ``status neq
  "Closed"`` matches nothing, so a "not Closed" count counts every record. A dashboard tile or widget
  config is saved once and read on every load, so its labels become IRIs before they are written.
"""
from __future__ import annotations

import copy
from typing import Any

_IRI_PREFIX = "/api/"
_ITEM_VALUE = ".itemValue"

#: Operators whose value is a picklist value (a label or an IRI); other operators are left as given.
PICKLIST_OPERATORS = frozenset({"eq", "neq", "in", "nin"})


class PicklistLabelError(ValueError):
    """A picklist filter value that is neither an IRI nor one of the picklist's labels."""


def is_iri(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(_IRI_PREFIX)


def _type_of(value: Any) -> str:
    """``object`` for an IRI (or a list of IRIs), ``primitive`` for anything else."""
    if isinstance(value, list):
        return "object" if value and all(is_iri(v) for v in value) else "primitive"
    return "object" if is_iri(value) else "primitive"


def typed_filters(filters: Any) -> list[Any]:
    """The filter list with ``type`` on every leaf that lacks one, and ``logic`` on every group."""
    out: list[Any] = []
    for f in filters or []:
        if not isinstance(f, dict):
            out.append(f)
        elif isinstance(f.get("filters"), list):
            out.append({**f, "logic": str(f.get("logic") or "AND").upper(), "filters": typed_filters(f["filters"])})
        elif f.get("type"):
            out.append(f)
        else:
            out.append({**f, "type": _type_of(f.get("value"))})
    return out


def typed_body(body: dict[str, Any]) -> dict[str, Any]:
    """A /api/query body with ``logic`` set and every leaf filter typed. Returns a new dict."""
    return {**body, "logic": str(body.get("logic") or "AND").upper(), "filters": typed_filters(body.get("filters") or [])}


def _get(item: Any, key: str) -> Any:
    return item.get(key) if isinstance(item, dict) else getattr(item, key, None)


def resolve_label(client: Any, module: str, field: str, picklist: str, value: Any) -> Any:
    """The IRI of one picklist value: an IRI passes through; a label must be one of the picklist's labels.

    The label match is exact first, then case-insensitive when that is unique. Anything else is refused
    with the valid labels, never sent as given (sent as given, the filter matches nothing).
    """
    if value is None or is_iri(value):
        return value
    pairs = [(_get(it, "itemValue"), _get(it, "iri")) for it in client.picklists.values(picklist)]
    if isinstance(value, str):
        exact = [iri for label, iri in pairs if label == value and iri]
        if exact:
            return exact[0]
        folded = [iri for label, iri in pairs if isinstance(label, str) and label.casefold() == value.casefold() and iri]
        if len(folded) == 1:
            return folded[0]
    valid = sorted(str(label) for label, _ in pairs if label is not None)
    raise PicklistLabelError(
        f"{module}.{field} is a picklist ({picklist}), and {value!r} is not one of its labels. "
        f"Valid labels: {', '.join(valid) or 'none'}. Pass one of these labels exactly, or the value's IRI "
        "(/api/3/picklists/<uuid>)."
    )


def resolve_picklist_filters(client: Any, module: str, filters: Any) -> list[Any]:
    """The filter list with each picklist label (single or in a list, for eq/neq/in/nin) turned into its IRI.

    A bare picklist field is compared by IRI, so ``status.itemValue`` (a label path) is rewritten to ``status``
    with the IRI. Relationship paths and non-picklist fields are left as given. Nested groups are walked.
    """
    out: list[Any] = []
    for f in filters or []:
        if not isinstance(f, dict):
            out.append(f)
            continue
        if isinstance(f.get("filters"), list):
            out.append({**f, "filters": resolve_picklist_filters(client, module, f["filters"])})
            continue
        field, op = f.get("field"), f.get("operator")
        base = field[: -len(_ITEM_VALUE)] if isinstance(field, str) and field.endswith(_ITEM_VALUE) else field
        if not isinstance(base, str) or "." in base or op not in PICKLIST_OPERATORS:
            out.append(f)
            continue
        picklist = client.picklists.for_field(module, base)
        if not picklist:
            out.append(f)
            continue
        value = f.get("value")
        if isinstance(value, list):
            new_value: Any = [resolve_label(client, module, base, picklist, v) for v in value]
        else:
            new_value = resolve_label(client, module, base, picklist, value)
        out.append({**f, "field": base, "value": new_value})
    return out


def resolve_tile_config(client: Any, config: Any) -> Any:
    """A tile's settings with each count query in ``sources`` resolved (picklist IRIs) and typed.

    ``sources`` is a list of ``{module, query: {logic, filters}}``, one per module, which is how a count
    widget keeps its query. Other keys are passed through unchanged. A source without a module is left as given.
    """
    if not isinstance(config, dict) or not isinstance(config.get("sources"), list):
        return config
    out = copy.deepcopy(config)
    sources = []
    for s in config["sources"]:
        if isinstance(s, dict) and isinstance(s.get("query"), dict) and s.get("module"):
            q = s["query"]
            filters = resolve_picklist_filters(client, str(s["module"]), q.get("filters") or [])
            sources.append({**s, "query": typed_body({**q, "filters": filters})})
        else:
            sources.append(s)
    out["sources"] = sources
    return out


def resolve_rows(client: Any, rows: Any) -> Any:
    """Every widget config in a dashboard's rows (rows > columns > widgets > config) resolved as a tile config."""
    out = copy.deepcopy(rows)
    for row in out or []:
        for col in (row or {}).get("columns") or []:
            for widget in (col or {}).get("widgets") or []:
                if isinstance(widget, dict) and isinstance(widget.get("config"), dict):
                    widget["config"] = resolve_tile_config(client, widget["config"])
    return out


def resolve_set_widget_actions(client: Any, actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The dashboard actions with each set_widget_config's settings resolved. Other actions are unchanged."""
    out = []
    for a in actions:
        if isinstance(a, dict) and a.get("action") == "set_widget_config" and isinstance(a.get("config"), dict):
            out.append({**a, "config": resolve_tile_config(client, a["config"])})
        else:
            out.append(a)
    return out
