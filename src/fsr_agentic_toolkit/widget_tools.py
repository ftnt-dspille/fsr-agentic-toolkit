"""Widget tools: find, scaffold, lint, install and read back.

An agent that ships a widget through the toolkit needs no other tooling. ``scaffold_widget``
writes a widget that already follows the platform's patterns, ``lint_widget`` is the offline
check for the bugs that pass every unit test and still fail on a box, and ``deploy_widget``
refuses to upload anything that fails it. ``verify_widget`` reads the install back.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from pyfsr.projection import to_jsonable

from .spec import ToolSpec, _obj
from .widget_kit import _widget_root, lint_widget_dir, scaffold_widget_dir


def _h_find_widgets(client, *, query: str = "", limit: int = 20) -> Any:
    found = client.content_hub.search_available_widgets(query, limit=limit)
    rows = []
    for w in found:
        d = w if isinstance(w, dict) else to_jsonable(w)
        rows.append({k: d.get(k) for k in ("name", "label", "version", "description") if d.get(k)})
    return {"query": query, "widgets": rows, "count": len(rows)}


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
                   f"deploy_widget {{path: <that folder>, confirm: true}} and verify_widget "
                   f"{{name: \"{out['name']}\", expect_version: \"{out['version']}\"}}")
    return out


def _h_deploy_widget(client, *, path: str, replace: bool = True, timeout: float = 60.0) -> Any:
    """Lint, then pack (a folder) or take (a .tgz), upload, publish and wait until it is live.

    A widget with any lint error is never uploaded: it comes back with the findings instead.
    """
    lint = lint_widget_dir(path)
    if not lint["ok"]:
        return {"deployed": False, "ok": False, "lint": lint,
                "message": f"not uploaded: {len(lint['errors'])} lint error(s). Fix them and call deploy_widget again."}
    target = Path(path).expanduser()
    if target.is_dir():  # the repo that holds widget/ is accepted, as lint_widget accepts it
        target = _widget_root(target) or target
    rec = client.widgets.deploy(str(target), replace=replace, wait=True, timeout=timeout)
    out = _record(rec)
    out["deployed"] = True
    if lint["warnings"]:
        out["lint_warnings"] = lint["warnings"]
    out["next"] = (f"call verify_widget {{name: \"{out['name']}\", expect_version: \"{out['version']}\"}} to "
                   "read it back, then check the number or view it shows against an independent count "
                   "(count_by or count_records), and look at it on a real dashboard")
    return out


def _h_verify_widget(client, *, name: str, expect_version: str | None = None) -> Any:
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
    return {"name": name, "found": True, "ok": not problems, "problems": problems,
            "versions": rows,
            "note": "live means installed and not a draft; the box reports no separate active flag"}


WIDGET_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "find_widgets",
        "Search Content Hub for an existing widget before building one. The built-in "
        "dashboard widgets each bind to one module, so search for what the user wants "
        "(for example 'count', 'summary', 'timeline') and report what exists. Returns "
        "{widgets: [{name, label, version, description}], count}.",
        _obj({"query": {"type": "string", "description": "Search text (name or description)."},
              "limit": {"type": "integer", "description": "Max results (default 20)."}}),
        _h_find_widgets,
    ),
    ToolSpec(
        "scaffold_widget",
        "Start a new widget: writes a working, lint-clean single-module count widget into an empty "
        "directory (info.json, view and edit controllers and templates, a pure logic file, a jest "
        "test). It already follows the platform's patterns: version-digit controller names, the "
        "saved config carried through the edit modal, the platform filter builder. Change the "
        "logic and templates from there; call lint_widget after every change.",
        _obj({"directory": {"type": "string", "description": "An empty or new directory."},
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
        _h_lint_widget,
    ),
    ToolSpec(
        "deploy_widget",
        "Install a widget on the appliance: pass a widget folder (it is packed first) or a .tgz. "
        "Runs lint_widget first and uploads nothing that has a lint error (the findings come "
        "back instead). Then uploads, publishes and waits until the new version is live. Ships "
        "executable code to the appliance, so it needs confirm=true and must never target a "
        "customer or demo box. Follow with verify_widget.",
        _obj({"path": {"type": "string", "description": "Widget folder or .tgz on this machine."},
              "replace": {"type": "boolean", "description": "Replace an existing same-version install (default true)."},
              "timeout": {"type": "number", "description": "Max seconds to wait for it to go live (default 60)."}},
             ["path"]),
        _h_deploy_widget,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "verify_widget",
        "Read an installed widget back from the appliance: which versions exist, which are "
        "live (installed and not a draft), and its pages. Pass expect_version to check that "
        "the version you just deployed is the live one. {ok, problems[], versions[]}.",
        _obj({"name": {"type": "string", "description": "Widget name, e.g. 'multiModuleCount'."},
              "expect_version": {"type": "string", "description": "Version that must be live."}},
             ["name"]),
        _h_verify_widget,
    ),
)
