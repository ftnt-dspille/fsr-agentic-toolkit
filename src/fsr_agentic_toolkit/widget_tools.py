"""Widget tools: find, scaffold, lint, install and read back.

An agent that ships a widget through the toolkit needs no other tooling. ``scaffold_widget``
writes a widget that already follows the platform's patterns, ``lint_widget`` is the offline
check for the bugs that pass every unit test and still fail on a box, and ``deploy_widget``
refuses to upload anything that fails it. ``verify_widget`` reads the install back.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pyfsr.projection import to_jsonable

from .filters import resolve_tile_config
from .spec import ToolSpec, _obj
from .widget_kit import _widget_root, bump_widget_dir, lint_widget_dir, scaffold_widget_dir


def _installed_widgets(client) -> dict[str, Any]:
    """The newest live (installed, not draft) record per widget name on this box."""
    newest: dict[str, Any] = {}
    for r in client.widgets.list(installed=True):
        if not r.installed or r.draft:
            continue
        cur = newest.get(r.name)
        if cur is None or _version_key(r.version) > _version_key(cur.version):
            newest[r.name] = r
    return newest


def _version_key(v: Any) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in str(v or "0").split("."))


def _h_find_widgets(client, *, query: str = "", limit: int = 20, installed_only: bool = False) -> Any:
    try:
        installed = _installed_widgets(client)
    except Exception:  # noqa: BLE001 - the catalogue answer is still useful without the box's widget list
        installed = None
    q = query.lower().strip()
    if installed_only:
        if installed is None:
            raise RuntimeError("could not read this box's installed widgets (GET /api/3/widgets)")
        rows = [{"name": r.name, "title": r.title, "version": r.version, "installed": True,
                 **({"pages": p} if (p := (r.metadata or {}).get("pages")) else {})}
                for r in sorted(installed.values(), key=lambda r: r.name.lower())
                if not q or q in r.name.lower() or q in str(r.title or "").lower()]
        return {"query": query, "installed_only": True, "widgets": rows[:limit],
                "total": len(rows)}
    # The whole catalogue match (~50 widgets, one fast read), so `total` is the same on every page: a count of the
    # rows fetched read 20, 30, 46 on successive pages in blind eval runs.
    found = list(client.content_hub.search_available_widgets(query, limit=1000))
    total = len(found)
    found = found[:limit]
    rows = []
    for w in found:
        d = w if isinstance(w, dict) else to_jsonable(w)
        row = {k: d.get(k) for k in ("name", "label", "version", "description") if d.get(k)}
        if installed is not None:
            r = installed.get(row.get("name"))
            row["installed"] = r is not None
            if r is not None:
                row["installed_version"] = r.version
                if p := (r.metadata or {}).get("pages"):
                    row["pages"] = p
        rows.append(row)
    out: dict[str, Any] = {"query": query, "widgets": rows, "total": total}
    if installed is not None and any(not r.get("installed") for r in rows):
        out["note"] = ("installed=false rows are in the Content Hub catalogue only: a dashboard cannot use them "
                       "until they are installed. installed_only=true lists what this box has.")
    return out


def _record(r: Any) -> dict[str, Any]:
    pages = ((r.metadata or {}).get("pages") if getattr(r, "metadata", None) else None) or None
    return {
        "name": r.name, "version": r.version, "title": r.title,
        "installed": bool(r.installed), "draft": bool(r.draft),
        "live": bool(r.installed) and not bool(r.draft),
        **({"pages": pages} if pages else {}),
    }


def _h_lint_widget(client, *, path: str) -> Any:
    """Offline checks on a widget folder or .tgz: no appliance, nothing written."""
    return lint_widget_dir(path)


def _h_scaffold_widget(client, *, directory: str, name: str, title: str = "") -> Any:
    """Write a working, lint-clean widget into an empty directory."""
    out = scaffold_widget_dir(directory, name, title or name)
    out["next"] = ("edit the widget, run lint_widget after every change (path: the folder you gave), "
                   "run `npm install` then `npx jest` in that folder for the logic tests, then "
                   f"deploy_widget {{path: <that folder>}} and verify_widget "
                   f"{{name: \"{out['name']}\", expect_version: \"{out['version']}\"}}")
    return out


def _h_bump_widget(client, *, path: str, part: str = "patch") -> Any:
    """Raise the widget's version and rename its controllers to match. Writes files only."""
    out = bump_widget_dir(path, part)
    out["next"] = "call lint_widget, then deploy_widget (it installs the new version beside the old one)"
    return out


def _auto_bump(client, target: Path, bump: str) -> dict[str, Any]:
    """Bump a folder before upload when asked to, or (auto) when the box already has its version."""
    if bump == "none" or not target.is_dir():
        return {}
    root = _widget_root(target)
    if root is None:
        return {}
    info = json.loads((root / "info.json").read_text(encoding="utf-8"))
    if bump == "auto":
        have = {r.version for r in client.widgets.list(name=info["name"])}
        if info["version"] not in have:
            return {}
        bump = "patch"
    done = bump_widget_dir(root, bump)
    return {"bumped_from": done["from"]}


def _h_deploy_widget(client, *, path: str, replace: bool = True, timeout: float = 60.0, bump: str = "auto") -> Any:
    """Lint, then pack (a folder) or take (a .tgz), upload, publish and wait until it is live.

    A widget with any lint error is never uploaded: it comes back with the findings instead.
    """
    if bump not in ("auto", "none", "patch", "minor", "major"):
        raise ValueError("bump must be auto, none, patch, minor or major")
    bumped = _auto_bump(client, Path(path).expanduser(), bump)
    lint = lint_widget_dir(path)
    if not lint["ok"]:
        return {"deployed": False, "ok": False, "lint": lint,
                "message": f"not uploaded: {len(lint['errors'])} lint error(s). Fix them and call deploy_widget again."}
    target = Path(path).expanduser()
    if target.is_dir():  # the repo that holds widget/ is accepted, as lint_widget accepts it
        target = _widget_root(target) or target
    # Packing a folder writes a .tgz beside or inside it; remove only what this call created, so it
    # never lands in a commit and a file that was already there is never touched.
    watch = [d for d in {target, target.parent} if d.is_dir()]
    before = {f for d in watch for f in d.glob("*.tgz")}
    try:
        rec = client.widgets.deploy(str(target), replace=replace, wait=True, timeout=timeout)
    finally:
        for d in watch:
            for f in d.glob("*.tgz"):
                if f not in before:
                    f.unlink(missing_ok=True)
    out = _record(rec)
    out["deployed"] = True
    out.update(bumped)
    if lint["warnings"]:
        out["lint_warnings"] = lint["warnings"]
    out["next"] = (f"call verify_widget {{name: \"{out['name']}\", expect_version: \"{out['version']}\"}} to "
                   "read it back, then check the number or view it shows against an independent count "
                   "(find_records with group_by or count_only), and look at it on a real dashboard")
    return out


_MISSING = object()


def _contains(stored: Any, sent: Any) -> bool:
    """Whether the stored value keeps everything that was sent (dicts by key, lists item by item)."""
    if isinstance(sent, dict):
        return isinstance(stored, dict) and all(k in stored and _contains(stored[k], v) for k, v in sent.items())
    if isinstance(sent, list):
        return isinstance(stored, list) and len(stored) == len(sent) and all(_contains(a, b) for a, b in zip(stored, sent))
    return stored == sent


def config_check(api: Any, dashboard: str, wid: str, sent: dict[str, Any]) -> dict[str, Any]:
    """Read the tile's stored config back and name every key that was sent but not kept.

    The box keeps whatever keys it is given, so a kept key proves the save, not that the widget reads it.
    The check catches a dropped key or a wrong wid; a widget that ignores a key it does not read shows as
    an empty tile, which verify_widget with render=true reports.
    """
    try:
        layout = api.layout(dashboard)
        tile = next((t for t in layout.tiles() if t.wid == wid), None)
    except ValueError:
        tile = None
    if tile is None:
        return {"config_saved": False, "config_missing": sorted(sent), "config_note": "no tile with this wid on the dashboard"}
    stored = tile.widget.get("config") or {}
    missing = sorted(k for k, v in sent.items() if not _contains(stored.get(k, _MISSING), v))
    return {"config_saved": not missing, "config_missing": missing}


def _h_place_widget(client, *, dashboard: str, widget: str, version: str, title: str = "",
                    config: dict[str, Any] | None = None, kind: str = "dashboard") -> Any:
    """Add an installed widget to a dashboard or report (created when missing) as a new row.

    The placement carries a fresh ``wid``, the key the platform uses to match a saved setting to
    its widget. Returns the record's uuid and the wid so the saved settings can be read back later.
    """
    api = client.reporting if kind == "report" else client.dashboards
    # Typed config: picklist labels in its count query become IRIs before anything is saved (refused when unknown).
    config = resolve_tile_config(client, config) if config else config
    existed = True
    try:
        api.get(dashboard)
    except ValueError:
        existed = False
    rec, wid = api.place_widget(dashboard, widget, version, title=title or None, config=config)
    out = {"dashboard": dashboard, "uuid": rec.uuid, "wid": wid, "type": f"{widget}-{version}", "created": not existed,
           "next": "open it, open the widget's settings, save them, then reload: the widget must show its data and "
                   "read_dashboard_widget must show its settings with this wid still in place"}
    if config:
        out.update(config_check(api, dashboard, wid, config))
    return out


def _h_read_dashboard_widget(client, *, dashboard: str, widget: str, kind: str = "dashboard") -> Any:
    """What the dashboard actually stored for a widget (its type and config), to prove settings persisted."""
    api = client.reporting if kind == "report" else client.dashboards
    try:
        layout = api.layout(dashboard)
    except ValueError:
        return {"found": False, "dashboard": dashboard}
    hits = [t for t in layout.tiles() if str(t.type or "").startswith(f"{widget}-")]
    return {"found": True, "placements": [
        {"type": t.type, "config": t.widget.get("config") or {}, "has_wid": bool(t.wid),
         "has_settings": any(k not in ("wid", "title") for k in (t.widget.get("config") or {}))} for t in hits]}


def _h_verify_widget(client, *, name: str, expect_version: str | None = None, render: bool = False,
                     dashboard: str | None = None, width: int = 1440, edit: bool = False) -> Any:
    records = client.widgets.list(name=name)
    if not records:
        return {"name": name, "found": False, "ok": False,
                "problem": "no widget with this name is on the box"}
    rows = sorted((_record(r) for r in records), key=lambda d: d["version"] or "")
    live = [d for d in rows if d["live"]]
    problems = []
    if not live:
        problems.append("no version is live (installed and not a draft)")
    if expect_version and not any(d["version"] == expect_version and d["live"] for d in rows):
        problems.append(f"version {expect_version} is not live; live versions: "
                        f"{[d['version'] for d in live] or 'none'}")
    out = {"name": name, "found": True, "ok": not problems, "problems": problems,
           "versions": rows,
           "note": "live means installed and not a draft; the box reports no separate active flag"}
    if render:
        from .widget_render import render_widget

        shown = render_widget(client, name, dashboard=dashboard, width=width, edit=edit)
        out["render"] = shown
        if not shown.get("rendered") or not shown.get("ok"):
            out["ok"] = False
            if not shown.get("rendered"):
                out["problems"].append(shown.get("problem") or "the page did not render")
            elif shown.get("widget_problems") or (not shown.get("ok") and not shown.get("legibility_failing")):
                out["problems"].append("the widget made a failing request or logged an error on the dashboard: "
                                       "see render.widget_problems")
            if shown.get("rendered") and shown.get("legibility_failing"):
                out["problems"].append(f"{shown['legibility_failing']} text element(s) below 3:1 contrast on the page: "
                                       "see render.illegible_text (a light section in the dark theme)")
    return out


WIDGET_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "find_widgets",
        "Search for an existing widget before building one. By default searches the Content Hub catalogue and "
        "marks each row installed (true/false) on this box; installed_only=true lists only the widgets this box "
        "has (the ones a dashboard can use), with the pages each is built for. The built-in dashboard widgets "
        "each bind to one module, so search for what the user wants (for example 'count', 'summary'). Returns "
        "{widgets: [{name, label|title, version, installed, installed_version?, pages?}], count}.",
        _obj({"query": {"type": "string", "description": "Search text (name or description)."},
              "limit": {"type": "integer", "description": "Max results (default 20)."},
              "installed_only": {"type": "boolean",
                                 "description": "Only the widgets installed on this box (default false)."}}),
        _h_find_widgets,

    ),
    ToolSpec(
        "scaffold_widget",
        "Start a new widget: writes a working, lint-clean single-module count widget into an empty "
        "directory (info.json, view and edit controllers and templates, a pure logic file, a jest "
        "test). It already follows the platform's patterns: version-digit controller names, the "
        "saved config carried through the edit modal, the platform filter builder. Change the "
        "logic and templates from there; call lint_widget after every change.",
        _obj({"directory": {"type": "string", "description": "An empty or new directory, as an absolute path: a relative one resolves against this server's folder, which may not be yours. The result gives the absolute path."},
              "name": {"type": "string", "description": "camelCase widget name, e.g. 'openAlertCount'."},
              "title": {"type": "string", "description": "Display title (default: the name)."}},
             ["directory", "name"]),
        _h_scaffold_widget,
        mutating=True,  # writes files, so FSR_MCP_READONLY must block it

    ),
    ToolSpec(
        "lint_widget",
        "Check a widget before it is installed: a widget folder (or the repo holding widget/) or a "
        "packaged .tgz. Offline and fast; run it after every change. Catches bugs that pass unit "
        "tests and fail on a box: a settings save that never persists, controller names that do "
        "not match the version, a query whose filters the platform silently drops, a broken edit "
        "modal. {ok, errors[], warnings[]}; every finding has a rule, file, line and the fix. "
        "deploy_widget will not upload a widget that has errors.",
        _obj({"path": {"type": "string", "description": "Widget folder, repo root, or .tgz."}}, ["path"]),
        _h_lint_widget,  # offline and read-only, so it is always listed (no widgets group needed)
    ),
    ToolSpec(
        "bump_widget",
        "Raise a widget folder's version (patch, minor or major) and rename both controllers to match, in "
        "every file. Never edit a version or a controller name by hand: they must move together or the "
        "widget breaks on the box. deploy_widget does this by itself when the box already has the version; "
        "call this to choose a minor or major bump or to bump before a release.",
        _obj({"path": {"type": "string", "description": "Widget folder (or the repo holding widget/)."},
              "part": {"type": "string", "enum": ["patch", "minor", "major", "repair"],
                       "description": "Which part to raise (default patch). repair keeps the version and renames the "
                                      "controllers to match it, after someone edited the version by hand."}},
             ["path"]),
        _h_bump_widget,
        mutating=True,

    ),
    ToolSpec(
        "deploy_widget",
        "Install a widget on the appliance: pass a widget folder (it is packed first) or a .tgz. "
        "Runs lint_widget first and uploads nothing that has a lint error (the findings come "
        "back instead). Then uploads, publishes and waits until the new version is live. Ships "
        "executable code to the appliance and must never target a customer or demo box. With bump=none it can "
        "overwrite an installed version in place. Follow with verify_widget.",
        _obj({"path": {"type": "string", "description": "Widget folder or .tgz on this machine."},
              "replace": {"type": "boolean", "description": "Replace an existing same-version install (default true)."},
              "timeout": {"type": "number", "description": "Max seconds to wait for it to go live (default 60)."},
              "bump": {"type": "string", "enum": ["auto", "none", "patch", "minor", "major"],
                       "description": "auto (default): raise the patch version first when the box already has "
                                      "this version, so you never edit a version by hand. none: deploy as is."}},
             ["path"]),
        _h_deploy_widget,
        mutating=True,
        # auto (default) and patch/minor/major install a new version beside the old one; bump=none can replace
        # an installed version of the same number, so that call is destructive
        destructive_when=lambda args: args.get("bump") == "none" and args.get("replace", True) is True,

    ),
    ToolSpec(
        "place_widget",
        "Put an installed widget on a dashboard as a new row (the dashboard is created when it does not "
        "exist). Use it to see a widget in the real platform: it returns the dashboard and the placement's "
        "wid. config is read back: config_saved is false and config_missing names each key the box did not "
        "keep. A widget that counts records keeps its query in config.sources: a list of {module, query: "
        "{logic, filters: [{field, operator, value}]}}, one entry per module (the open-work count widget is "
        "configured this way); a top-level key the widget does not read leaves its tile empty. Open it, set "
        "the widget's settings, save, reload; then call read_dashboard_widget to confirm the settings persisted "
        "with the wid intact. Changes a dashboard: use a test dashboard on an experimental box.",
        _obj({"dashboard": {"type": "string", "description": "Dashboard name."},
              "widget": {"type": "string", "description": "Widget name, e.g. 'openAlertCount'."},
              "version": {"type": "string", "description": "Installed version, e.g. '1.0.0'."},
              "title": {"type": "string", "description": "Optional tile title."},
              "config": {"type": "object", "description": "Optional initial config for the widget."},
              "kind": {"type": "string", "enum": ["dashboard", "report"], "description": "Default dashboard."}},
             ["dashboard", "widget", "version"]),
        _h_place_widget,
        mutating=True,

    ),
    ToolSpec(
        "read_dashboard_widget",
        "Read what a dashboard actually stored for a widget: its placements, each with config, whether the "
        "wid is still there and whether any settings are saved. This is the check that a settings save "
        "persisted (a save that drops the wid leaves only the wid or nothing).",
        _obj({"dashboard": {"type": "string", "description": "Dashboard name."},
              "widget": {"type": "string", "description": "Widget name."}}, ["dashboard", "widget"]),
        _h_read_dashboard_widget,

    ),
    ToolSpec(
        "verify_widget",
        "Read an installed widget back from the appliance: which versions exist, which are "
        "live (installed and not a draft), and its pages. Pass expect_version to check that "
        "the version you just deployed is the live one. With render=true it also opens the widget on its "
        "dashboard in a real browser and reports what the page shows and every error the widget caused: "
        "use it after every deploy, since a widget can pass lint, unit tests and an API count and still "
        "fail on the page. {ok, problems[], versions[], render?}.",
        _obj({"name": {"type": "string", "description": "Widget name, e.g. 'multiModuleCount'."},
              "render": {"type": "boolean", "description": "Also open the dashboard that holds it in a headless "
                         "browser, logged in like a user: returns the page text, a screenshot path, and every console "
                         "error and failed request the widget caused (from_widget). Needs the render extra and a "
                         "username/password connection; place the widget first."},
              "dashboard": {"type": "string", "description": "Dashboard name or uuid (default: the first that holds it)."},
              "width": {"type": "integer", "description": "Browser width in px (try 600 for a narrow tile)."},
              "edit": {"type": "boolean", "description": "With render: also open the widget's settings form and "
                       "return its screenshot and text (closed and reverted, nothing saved)."},
              "expect_version": {"type": "string", "description": "Version that must be live."}},
             ["name"]),
        _h_verify_widget,

    ),
)
