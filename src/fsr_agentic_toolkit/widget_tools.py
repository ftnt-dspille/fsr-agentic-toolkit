"""Widget tools: find one on Content Hub, install a built one, read the install back.

Building a widget is local work (the widget devkit's scaffold, tests and lint). These
three are the appliance side of it, so an agent never hand-rolls the upload, publish
and settle sequence or guesses whether the install took.
"""
from __future__ import annotations

from typing import Any

from pyfsr.projection import to_jsonable

from .spec import ToolSpec, _obj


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


def _h_deploy_widget(client, *, path: str, replace: bool = True, timeout: float = 60.0) -> Any:
    """Pack (a folder) or take (a .tgz), upload, publish and wait until it is live."""
    rec = client.widgets.deploy(path, replace=replace, wait=True, timeout=timeout)
    out = _record(rec)
    out["next"] = ("call verify_widget with this name and version to read it back, then "
                   "check the number or view it shows against an independent count")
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
        "deploy_widget",
        "Install a built widget on the appliance: pass a widget folder (it is packed first) "
        "or a .tgz. Uploads, publishes and waits until the new version is live. Ships "
        "executable code to the appliance, so it needs confirm=true and must never target "
        "a customer or demo box. Follow with verify_widget. Building, testing and linting "
        "the widget is local work covered by the widget-building skill.",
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
