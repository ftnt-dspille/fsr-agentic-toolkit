"""Dashboard, report and view-template layout tools, as thin wrappers over pyfsr.

The logic lives in pyfsr (``client.dashboards``, ``client.reporting``, ``client.view_templates`` and
``pyfsr.layout.Layout``), where a dashboard, a report and a module's detail or list template are one
tree of rows, columns and tiles. These tools only shape arguments and results for an agent.

The tile configs the platform's own tiles use (Card Count, Chart, ...) are large and tuned, so there are
no presets: read a tile that exists with ``get_dashboard`` (full) and reuse its config.
"""
from __future__ import annotations

from typing import Any

from pyfsr.layout import Layout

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


def _h_create_dashboard(client, *, name: str, rows: list[dict[str, Any]] | None = None, kind: str = "dashboard") -> Any:
    return {**_summary(_api(client, kind).create(name, rows or [])), "created": True}


def _h_update_dashboard(client, *, dashboard: str, actions: list[dict[str, Any]], kind: str = "dashboard") -> Any:
    api = _api(client, kind)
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
    change = client.view_templates.update_layout(template, actions, module=module or None, view=view or None)
    cfg = change.record.config if isinstance(change.record.config, dict) else {}
    return {"uuid": change.record.uuid, "name": change.record.name, "module": change.record.module,
            "view": change.record.viewOptions, "changed": change.changed, "done": change.done,
            "rows": Layout(cfg).summary()}


_TILE = {"type": "object", "properties": {"type": {"type": "string"}, "config": {"type": "object"}}, "required": ["type"]}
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
        "Create a dashboard (or report) of rows of columns of tiles. Every tile gets a wid. A tile is {type, config}: a "
        "built-in type such as 'cardCount' (copy its config from get_dashboard full=true on one that has it) or an "
        "installed widget as '<name>-<version>'. Refuses a name that already exists.",
        _obj({"name": {"type": "string"}, "kind": _KIND,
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
        "Permanently delete a dashboard or report by name or uuid. Refuses the default one and an ambiguous name. "
        "Needs confirm=true.",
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
        mutating=True,
        destructive=True,
        group="dashboards",
    ),
)
