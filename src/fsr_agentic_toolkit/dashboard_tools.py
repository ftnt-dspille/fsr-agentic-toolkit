"""Dashboard, report and view-template layout tools, as thin wrappers over pyfsr.

The logic lives in pyfsr (``client.dashboards``, ``client.reporting``, ``client.view_templates`` and
``pyfsr.layout.Layout``), where a dashboard, a report and a module's detail or list template are one
tree of rows, columns and tiles. These tools only shape arguments and results for an agent.

The easy path for an agent: ``widget_config_fields`` (what a widget needs, where it may go, where it is
already configured), then a dry run (wireframe plus every tile still missing a required
setting) through ``create_dashboard`` with ``dry_run``, then the same call without it (refuses tiles that
would show empty).
"""
from __future__ import annotations

import copy
from typing import Any

from pyfsr.layout import Layout

from .filters import resolve_rows, resolve_set_widget_actions, resolve_tile_config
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
    layout = Layout(cfg)
    return {"uuid": rec.uuid, "name": rec.displayName, "is_default": bool(getattr(rec, "isDefault", False)),
            "rows": layout.summary(), "wireframe": layout.wireframe()}


LAYOUT_NAMES = ("one-column", "two-columns", "three-columns", "four-columns", "narrow-left", "narrow-right",
                "split-left", "split-right")


def _widget_entries(client, widgets: list[Any] | None) -> list[Any]:
    """Widget entries with each given config's count queries resolved (picklist labels to IRIs)."""
    out = []
    for w in widgets or []:
        if isinstance(w, dict) and isinstance(w.get("config"), dict):
            w = {**w, "config": resolve_tile_config(client, w["config"])}
        out.append(w)
    return out


def _sections(client, sections: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not sections:
        return None
    return [{"layout": s.get("layout"), "widgets": _widget_entries(client, s.get("widgets"))} for s in sections]


def _needs(client, api, plan, name: str | None) -> list[dict[str, Any]]:
    """Each flagged tile with what the agent needs to fix it: labels, and where a configured copy exists."""
    out = []
    for t in plan.needs_config:
        head = t.type.rpartition("-")[0] or t.type
        spec = client.widgets.config_fields(head)
        labels = {f.name: f.label for f in spec.fields}
        copies = sorted({c.record for c in api.configured_tiles(head, exclude=name) if c.record})
        item: dict[str, Any] = {"row": t.row, "column": t.column, "type": t.type, "title": t.title}
        if t.wrong_page:
            item["problem"] = f"built for {', '.join(t.wrong_page)} only: pick another widget"
        else:
            item["missing"] = [{"name": k, "label": labels.get(k)} for k in t.missing]
            item["fix"] = ("set config_from: true (copies a configured tile from " + ", ".join(copies[:3]) + ")"
                           if copies else "give config with the missing settings (widget_config_fields lists them)")
        out.append(item)
    return out


def _h_widget_config_fields(client, *, widget: str, kind: str = "dashboard") -> Any:
    try:
        spec = client.widgets.config_fields(widget)
    except ValueError:
        return _not_installed(client, widget)
    api = _api(client, kind)
    copies = api.configured_tiles(widget)
    page = {"dashboard": "Dashboard", "report": "Reports"}[kind]
    return {"widget": widget, "version": spec.version, "pages": spec.pages,
            "fits_here": not spec.pages or page in spec.pages,
            "required": spec.required,
            "fields": [{"name": f.name, "required": f.required, "control": f.control, "label": f.label} for f in spec.fields],
            "configured_on": sorted({c.record for c in copies if c.record})[:10],
            "example_config": copies[0].config if copies else None}


def _not_installed(client, widget: str) -> dict[str, Any]:
    """A widget this box does not have: say whether the Content Hub catalogue has it and name installed near misses.

    Blind eval agents picked a catalogue-only widget from find_widgets, met a bare "no widget named" and retried it."""
    import difflib

    try:
        catalogue = {getattr(w, "name", None) or (w.get("name") if isinstance(w, dict) else None)
                     for w in client.content_hub.search_available_widgets(widget, limit=50)}
    except Exception:  # noqa: BLE001 - the answer stands without the catalogue check
        catalogue = set()
    try:
        installed = sorted(r.name for r in client.widgets.list())
    except Exception:  # noqa: BLE001
        installed = []
    near = difflib.get_close_matches(widget, installed, n=5, cutoff=0.4)
    where = ("it is in the Content Hub catalogue but not installed on this box" if widget in catalogue
             else "no widget by that name is installed or in the catalogue")
    return {"widget": widget, "installed": False,
            "error": f"{widget!r}: {where}, so its settings cannot be read and a dashboard cannot use it",
            "installed_near_matches": near,
            "next": "pick an installed widget (find_widgets(installed_only=true)); installing a catalogue widget is "
                    "done in Content Hub by an admin, no tool here does it"}


def _h_plan_dashboard(client, *, widgets: list[Any] | None = None, layout: str = "two-columns",
                      sections: list[dict[str, Any]] | None = None, name: str = "", kind: str = "dashboard") -> Any:
    api = _api(client, kind)
    plan = api.plan(_widget_entries(client, widgets), layout=layout, rows=_sections(client, sections), name=name or None)
    needs = _needs(client, api, plan, name or None)
    return {"ready": plan.ready, "wireframe": plan.wireframe, "needs": needs,
            "next": "create_dashboard with the same arguments, without dry_run" if plan.ready else
                    "fix each entry in needs (config_from or config, or another widget), then dry_run again"}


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


#: Dashboards this process created: replacing your own needs no proof of a read.
_MADE: set[str] = set()


def _norm(wireframe: str | None) -> str:
    return "\n".join(line.rstrip() for line in str(wireframe or "").strip().splitlines())


def _current(api, name: str) -> dict[str, Any] | None:
    """The existing dashboard with exactly this name, or None."""
    try:
        return _summary(api.get(name))
    except Exception:  # noqa: BLE001 -- not found (or ambiguous: build refuses that itself)
        return None


def _h_create_dashboard(client, *, name: str, widgets: list[Any] | None = None, layout: str = "two-columns",
                        sections: list[dict[str, Any]] | None = None, replace: bool = False,
                        allow_unconfigured: bool = False, dry_run: bool = False, rows: list[dict[str, Any]] | None = None,
                        tiles: list[dict[str, Any]] | None = None, kind: str = "dashboard",
                        expect_wireframe: str | None = None) -> Any:
    api = _api(client, kind)
    if widgets or sections:
        if replace:
            current = _current(api, name)
            if current is not None and dry_run:
                out = _h_plan_dashboard(client, widgets=widgets, layout=layout, sections=sections, name=name, kind=kind)
                return {**out, "current_wireframe": current["wireframe"],
                        "next": "show the user the current and the new wireframe; to replace, call again without "
                                "dry_run and with expect_wireframe=<current_wireframe>"}
            if current is not None and current["uuid"] not in _MADE and _norm(expect_wireframe) != _norm(current["wireframe"]):
                return {"created": False, "name": name, "current_wireframe": current["wireframe"],
                        "refused": "replace rewrites a dashboard this session did not create",
                        "next": "dry_run=true first, show the user the current and the new wireframe, and replace only "
                                "after their yes, passing expect_wireframe=<current_wireframe> (proves you read it)"}
        if rows or tiles:
            raise ValueError("give widgets/sections, or rows/tiles, not both")
        if dry_run:
            return _h_plan_dashboard(client, widgets=widgets, layout=layout, sections=sections, name=name, kind=kind)
        if allow_unconfigured:
            # allow_unconfigured covers missing settings only: a widget built for another page never works here.
            plan = api.plan(_widget_entries(client, widgets), layout=layout, rows=_sections(client, sections), name=name)
            wrong = [n for n in _needs(client, api, plan, name) if n.get("problem")]
            if wrong:
                return {"created": False, "name": name, "wireframe": plan.wireframe, "needs": wrong,
                        "next": "a widget built for another page cannot go here, even with allow_unconfigured: "
                                "pick another widget (find_widgets installed_only=true) or tell the user"}
        try:
            rec = api.build(name, _widget_entries(client, widgets), layout=layout, rows=_sections(client, sections),
                            if_exists="replace" if replace else "error", strict=not allow_unconfigured)
        except ValueError as exc:
            if "need settings" not in str(exc):
                raise
            plan = api.plan(_widget_entries(client, widgets), layout=layout, rows=_sections(client, sections), name=name)
            return {"created": False, "name": name, "wireframe": plan.wireframe, "needs": _needs(client, api, plan, name),
                    "next": "fix each entry in needs, then call create_dashboard again"}
        _MADE.add(rec.uuid)
        return {**_summary(rec), "created": True}
    if not rows and not tiles:
        raise ValueError("give widgets (+ layout) or sections; rows and tiles are the low-level forms")
    # Typed rows: a picklist label in a tile's count query is saved as its IRI (refused when unknown, before any write).
    all_rows = resolve_rows(client, list(rows or [])) + (_tiles_as_rows(api, tiles) if tiles else [])
    wrong = _wrong_page_tiles(client, all_rows, kind)  # allow_unconfigured does not cover a widget for another page
    if dry_run or wrong:
        out: dict[str, Any] = {"created": False, "name": name, "wireframe": Layout({"rows": all_rows}).wireframe(),
                               "rows": all_rows}
        if wrong:
            out["needs"] = wrong
            out["next"] = "replace each widget in needs with one built for this page (find_widgets installed_only=true)"
        return out
    made = api.create(name, all_rows)
    _MADE.add(made.uuid)
    return {**_summary(made), "created": True}


def _wrong_page_tiles(client, rows: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """Custom widgets placed in rows that their info.json says are not built for this kind of page (they show
    empty or a placeholder there). Built-in tiles and widgets with no pages list pass."""
    page = "Reports" if kind in ("report", "reporting") else "Dashboard"
    out = []
    for ri, row in enumerate(rows):
        for ci, col in enumerate(row.get("columns") or []):
            for w in col.get("widgets") or []:
                wtype = str(w.get("type") or "")
                widget, _, version = wtype.rpartition("-")
                if not widget or not version[:1].isdigit():
                    continue
                try:
                    spec = client.widgets.config_fields(widget, version=version)
                except Exception:  # noqa: BLE001, S112 - not an installed custom widget (a built-in tile): nothing to check
                    continue
                pages = list(getattr(spec, "pages", None) or [])
                if pages and page not in pages:
                    out.append({"row": ri, "column": ci, "type": wtype,
                                "problem": f"built for {', '.join(pages)}, not {page}"})
    return out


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

_WIDGET_ENTRY = {"description": "A widget name (newest installed version), a built-in tile type, or "
                                 "{widget, version?, title?, config?, config_from?}. config_from: true copies the settings "
                                 "of a tile of that widget already configured on the box.",
                 "anyOf": [{"type": "string"}, {"type": "object", "properties": {
                     "widget": {"type": "string"}, "version": {"type": "string"}, "title": {"type": "string"},
                     "config": {"type": "object"}, "config_from": {"type": ["boolean", "string"]}},
                     "required": ["widget"]}]}
_LAYOUT = {"type": "string", "enum": list(LAYOUT_NAMES),
           "description": "Row layout, as the layout editor's Structure buttons: equal columns (one to four), "
                          "narrow-left 25/75, narrow-right 75/25, split-left/split-right (25/75, 75/25, narrow pane "
                          "collapsible). Widgets fill columns left to right; extra widgets start a new row."}
_SECTIONS = {"type": "array", "description": "Rows with different layouts, top to bottom: [{layout, widgets}].",
             "items": {"type": "object", "properties": {"layout": _LAYOUT, "widgets": {"type": "array", "items": _WIDGET_ENTRY}},
                       "required": ["widgets"]}}

DASHBOARD_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "widget_config_fields",
        "What a widget needs before it shows anything: the settings its edit form asks for (required ones listed), "
        "the pages it is built for (fits_here says if it can go on a dashboard), the dashboards where it is already "
        "configured, and one configured example. Call it for each widget before create_dashboard.",
        _obj({"widget": {"type": "string", "description": "Widget name, e.g. recordDistribution."}, "kind": _KIND},
             ["widget"]),
        _h_widget_config_fields,

    ),
    ToolSpec(
        "list_dashboards",
        "List dashboards (or reports, kind=report): uuid, name, whether it is the default, and what kinds of tile "
        "each holds.",
        _obj({"kind": _KIND, "limit": {"type": "integer", "description": "Max items (default 100)."}}),
        _h_list_dashboards,

    ),
    ToolSpec(
        "get_dashboard",
        "Read one dashboard or report by name or uuid as a text wireframe plus rows, columns and tiles with each "
        "tile's type, title and wid. Pass full=true for the stored config, which is the way to copy a built-in tile's settings (Card "
        "Count, Chart, ...) into a new tile.",
        _obj({"dashboard": {"type": "string", "description": "Name or uuid."}, "kind": _KIND,
              "full": {"type": "boolean", "description": "Include the stored config."}}, ["dashboard"]),
        _h_get_dashboard,

    ),
    ToolSpec(
        "create_dashboard",
        "Create a dashboard (or report) from widget names and a layout: widgets + layout for one layout, or sections "
        "for rows with different layouts. Call it first with dry_run=true: it returns the text wireframe and needs, "
        "every tile that would show empty (missing required settings, with the fix) or is built for another page, "
        "and writes nothing; ready=true means the same call without dry_run will save. Without dry_run it still "
        "refuses such tiles and returns needs (created=false). replace=true rewrites an "
        "existing dashboard's rows in place. Returns the stored wireframe. tiles (copy whole tiles from other "
        "dashboards) and rows (raw rows of {type, config}) are the low-level forms.",
        _obj({"name": {"type": "string", "description": "Name of the dashboard or report."}, "kind": _KIND,
              "widgets": {"type": "array", "items": _WIDGET_ENTRY,
                          "description": "The widgets in reading order, placed by layout."}, "layout": _LAYOUT, "sections": _SECTIONS,
              "dry_run": {"type": "boolean", "description": "Return the wireframe and needs; write nothing."},
              "replace": {"type": "boolean", "description": "Rewrite the rows of an existing dashboard with this name. "
                          "On a dashboard this session did not create, needs expect_wireframe (from a dry run)."},
              "expect_wireframe": {"type": "string", "description": "With replace: the current_wireframe a dry_run "
                                   "returned. The replace is refused when it does not match the dashboard as it is now."},
              "allow_unconfigured": {"type": "boolean", "description": "Save even with tiles missing required "
                                     "settings (they show empty until someone configures them). Never covers a widget built for "
                                     "another page (a View Panel widget): that is always refused."},
              "tiles": {"type": "array", "items": _TILE_FROM,
                        "description": "Low-level form: copy the first tile of other dashboards. Prefer widgets."},
              "rows": {"type": "array", "items": {"type": "object", "properties": {"columns": {"type": "array", "items": _COLUMN}}},
                       "description": "Low-level form: exact rows, columns and tile configs. Prefer widgets or sections."}},
             ["name"]),
        _h_create_dashboard,
        mutating=True,
        destructive_when=lambda args: args.get("replace") is True,  # rewrites an existing dashboard's rows

    ),
    ToolSpec(
        "update_dashboard",
        "Change a dashboard or report by actions applied to the stored record, so nothing it holds is lost: "
        + _ACTIONS + ". Take wids from get_dashboard. All actions are checked before anything is written.",
        _obj({"dashboard": {"type": "string", "description": "Name or uuid."}, "kind": _KIND,
              "actions": {"type": "array", "description": "Changes to apply in order; the tool's description lists them.",
                          "items": {"type": "object", "properties": {"action": {"type": "string"}},
                                                      "required": ["action"]}}}, ["dashboard", "actions"]),
        _h_update_dashboard,
        mutating=True,

    ),
    ToolSpec(
        "delete_dashboard",
        "Permanently delete a dashboard or report by name or uuid. Refuses the default one and an ambiguous name.",
        _obj({"dashboard": {"type": "string", "description": "Name or uuid."}, "kind": _KIND}, ["dashboard"]),
        _h_delete_dashboard,
        mutating=True,
        destructive=True,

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
              "view": {"type": "string", "enum": ["detail", "list"], "description": "Which page of the module: one record, or the list."},
              "actions": {"type": "array", "description": "Changes to apply in order; the tool's description lists them.",
                          "items": {"type": "object", "properties": {"action": {"type": "string"}},
                                                      "required": ["action"]}}}, ["template", "actions"]),
        _h_update_view_layout,
        mutating=True,  # same actions as update_dashboard, which is mutating only: a tile removal is a layout edit

    ),
)
