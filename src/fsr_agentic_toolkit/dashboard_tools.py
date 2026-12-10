"""Dashboard, report and view-template layout tools, as thin wrappers over pyfsr.

The logic lives in pyfsr (``client.dashboards``, ``client.reporting``, ``client.view_templates`` and
``pyfsr.layout.Layout``), where a dashboard, a report and a module's detail or list template are one
tree of rows, columns and tiles. These tools only shape arguments and results for an agent.

The tile configs the platform's own tiles use (Card Count, Chart, ...) are large and tuned, so there are
no presets: read a tile that exists with ``get_dashboard`` (full) and reuse its config.
"""
from __future__ import annotations

import copy
from typing import Any

from pyfsr.layout import Layout

from .filters import resolve_rows, resolve_set_widget_actions
from .spec import ToolSpec, _obj

_KINDS = {"dashboard": "dashboards", "report": "reporting"}
_KIND = {"type": "string", "enum": ["dashboard", "report"],
         "description": "dashboard (default) or report: both are rows of columns of tiles."}


def _api(client, kind: str):
    if kind not in _KINDS:
        raise ValueError(f"kind must be 'dashboard' or 'report', not {kind!r}")
    return getattr(client, _KINDS[kind])


def _summary(rec) -> dict[str, Any]:
    cfg = rec.config if isinstance(rec.config, dict) else {}
    return {"uuid": rec.uuid, "name": rec.displayName, "is_default": bool(getattr(rec, "isDefault", False)),
            "rows": Layout(cfg).summary()}


def _h_list_dashboards(client, *, kind: str = "dashboard", limit: int = 100) -> Any:
    out = []
    for rec in _api(client, kind).list({"$limit": limit}):
        cfg = rec.config if isinstance(rec.config, dict) else {}
        types = [t.type for t in Layout(cfg).tiles()]
        out.append({"uuid": rec.uuid, "name": rec.displayName, "is_default": bool(getattr(rec, "isDefault", False)),
                    "tiles": len(types), "tile_types": sorted({str(t) for t in types})})
    return {"kind": kind, "items": out, "count": len(out)}


def _h_get_dashboard(client, *, dashboard: str, kind: str = "dashboard", full: bool = False) -> Any:
    rec = _api(client, kind).get(dashboard)
    out = _summary(rec)
    if full:
        out["config"] = rec.config
    return out


def _tiles_as_rows(api, tiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows from ``tiles`` entries: each copies the first tile of the dashboard it names (its type and settings, read on the
    box, so no config is typed by the agent). Entries with the same ``row`` share one row, in order; others get a row each."""
    rows: list[dict[str, Any]] = []
    shared: dict[Any, dict[str, Any]] = {}
    for t in tiles:
        if not isinstance(t, dict) or not t.get("copy_from"):
            raise ValueError("each tiles entry needs copy_from: the name or uuid of a dashboard whose first tile it copies")
        src = api.get(str(t["copy_from"]))
        found = list(Layout(src.config if isinstance(src.config, dict) else {}).tiles())
        if not found:
            raise ValueError(f"{t['copy_from']} has no tile to copy")
        config = copy.deepcopy(found[0].widget.get("config") or {})
        config.pop("wid", None)   # a copied wid would make two tiles share one id; each new tile gets its own
        col = {"style": t.get("style") or "col-lg-12", "widgets": [{"type": found[0].type, "config": config}]}
        key = t.get("row")
        if key is not None and key in shared:
            shared[key]["columns"].append(col)
        else:
            row = {"columns": [col]}
            rows.append(row)
            if key is not None:
                shared[key] = row
    return rows


def _h_create_dashboard(client, *, name: str, rows: list[dict[str, Any]] | None = None, tiles: list[dict[str, Any]] | None = None,
                        kind: str = "dashboard") -> Any:
    api = _api(client, kind)
    if not rows and not tiles:
        raise ValueError("give tiles (the easy way: copy each tile from its own dashboard) or rows (a full layout)")
    # Typed rows: a picklist label in a tile's count query is saved as its IRI (refused when unknown, before any write).
    all_rows = resolve_rows(client, list(rows or [])) + (_tiles_as_rows(api, tiles) if tiles else [])
    return {**_summary(api.create(name, all_rows)), "created": True}


def _h_update_dashboard(client, *, dashboard: str, actions: list[dict[str, Any]], kind: str = "dashboard") -> Any:
    api = _api(client, kind)
    actions = resolve_set_widget_actions(client, actions)
    change = api.update(dashboard, actions)
    out = {**_summary(change.record), "changed": change.changed, "done": change.done}
    # Every set_widget_config is read back: a key the box did not keep, or a wid it does not know, is named.
    from .widget_tools import config_check
    checks = [{"wid": a.get("wid"), **config_check(api, dashboard, a.get("wid"), a["config"])}
              for a in actions if a.get("action") == "set_widget_config" and isinstance(a.get("config"), dict)]
    if checks:
        out["config_checks"] = checks
    return out


def _h_delete_dashboard(client, *, dashboard: str, kind: str = "dashboard") -> Any:
    gone = _api(client, kind).delete(dashboard)
    return {"deleted": gone.deleted, "uuid": gone.uuid, "name": gone.name}


def _h_update_view_layout(client, *, template: str, actions: list[dict[str, Any]], module: str = "", view: str = "") -> Any:
    actions = resolve_set_widget_actions(client, actions)
    change = client.view_templates.update_layout(template, actions, module=module or None, view=view or None)
    cfg = change.record.config if isinstance(change.record.config, dict) else {}
    return {"uuid": change.record.uuid, "name": change.record.name, "module": change.record.module,
            "view": change.record.viewOptions, "changed": change.changed, "done": change.done,
            "rows": Layout(cfg).summary()}


_TILE = {"type": "object", "properties": {"type": {"type": "string"}, "config": {"type": "object"}}, "required": ["type"]}
_TILE_FROM = {"type": "object", "properties": {
    "copy_from": {"type": "string", "description": "Name or uuid of the dashboard whose first tile this copies."},
    "style": {"type": "string", "description": "Column width, e.g. col-lg-6 (two per row) or col-lg-12 (default)."},
    "row": {"type": "integer", "description": "Tiles with the same number share one row. Leave out for one tile per row."}},
    "required": ["copy_from"]}
_COLUMN = {"type": "object", "properties": {"style": {"type": "string", "description": "e.g. col-lg-6 (12 columns wide)"},
                                             "widgets": {"type": "array", "items": _TILE}}}
_ACTIONS = ("rename {name}; add_row {columns, index?}; remove_row {wid}; move_row {wid, index}; "
            "set_widget_config {wid, config} (merged into the tile's settings, its wid is kept, and read back as "
            "config_checks: config_missing names any key not kept; a count widget's query goes in config.sources); "
            "remove_widget {wid}")

DASHBOARD_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "list_dashboards",
        "List dashboards (or reports, kind=report): uuid, name, whether it is the default, and what kinds of tile "
        "each holds.",
        _obj({"kind": _KIND, "limit": {"type": "integer", "description": "Max items (default 100)."}}),
        _h_list_dashboards,
        group="dashboards",
    ),
    ToolSpec(
        "get_dashboard",
        "Read one dashboard or report by name or uuid as rows, columns and tiles with each tile's type, title and "
        "wid. Pass full=true for the stored config, which is the way to copy a built-in tile's settings (Card "
        "Count, Chart, ...) into a new tile.",
        _obj({"dashboard": {"type": "string", "description": "Name or uuid."}, "kind": _KIND,
              "full": {"type": "boolean", "description": "Include the stored config."}}, ["dashboard"]),
        _h_get_dashboard,
        group="dashboards",
    ),
    ToolSpec(
        "create_dashboard",
        "Create a dashboard (or report) with the tiles you name, each copied from an existing dashboard's tile. Give "
        "tiles: one entry per tile, {copy_from: the dashboard it is on, style: col-lg-6 for half width, row: a number "
        "to share a row with the other tiles that have that number}. Refuses a name that already exists. Rows (a full "
        "layout of {type, config} tiles) is the advanced form: copy a config with get_dashboard full=true.",
        _obj({"name": {"type": "string"}, "kind": _KIND,
              "tiles": {"type": "array", "items": _TILE_FROM},
              "rows": {"type": "array", "items": {"type": "object", "properties": {"columns": {"type": "array", "items": _COLUMN}}}}},
             ["name"]),
        _h_create_dashboard,
        mutating=True,
        group="dashboards",
    ),
    ToolSpec(
        "update_dashboard",
        "Change a dashboard or report by actions applied to the stored record, so nothing it holds is lost: "
        + _ACTIONS + ". Take wids from get_dashboard. All actions are checked before anything is written.",
        _obj({"dashboard": {"type": "string", "description": "Name or uuid."}, "kind": _KIND,
              "actions": {"type": "array", "items": {"type": "object", "properties": {"action": {"type": "string"}},
                                                      "required": ["action"]}}}, ["dashboard", "actions"]),
        _h_update_dashboard,
        mutating=True,
        group="dashboards",
    ),
    ToolSpec(
        "delete_dashboard",
        "Permanently delete a dashboard or report by name or uuid. Refuses the default one and an ambiguous name.",
        _obj({"dashboard": {"type": "string", "description": "Name or uuid."}, "kind": _KIND}, ["dashboard"]),
        _h_delete_dashboard,
        mutating=True,
        destructive=True,
        group="dashboards",
    ),
    ToolSpec(
        "update_view_layout",
        "Change the layout of a module's detail or list template (the page an analyst sees for a record) by the "
        "same actions as update_dashboard (no rename): " + _ACTIONS.split("; ", 1)[1] + ". Template names repeat "
        "across modules and views, so give module and view ('detail' or 'list') or the template's uuid. "
        "Everything else in the template (action buttons, workspace) is kept. This changes what every analyst "
        "sees: use it on an experimental box and say what you changed.",
        _obj({"template": {"type": "string", "description": "Template name or uuid."},
              "module": {"type": "string", "description": "e.g. alerts"},
              "view": {"type": "string", "enum": ["detail", "list"]},
              "actions": {"type": "array", "items": {"type": "object", "properties": {"action": {"type": "string"}},
                                                      "required": ["action"]}}}, ["template", "actions"]),
        _h_update_view_layout,
        mutating=True,  # same actions as update_dashboard, which is mutating only: a tile removal is a layout edit
        group="dashboards",
    ),
)
