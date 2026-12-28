"""orient: what this box has for a goal, in one call.

The real field names and picklist values of the modules involved, whether the
caller can reach each module (and if not, which break it is), and the
connectors that are configured and healthy for the goal. Removes the
guessed-field-name and silent-zero-results failure class.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fsr_playbooks.mcp_server import _shared
from fsr_playbooks.mcp_server._record_lookup import live_request

from ..verbs.admin_tools import caller_roles, module_access
from ..verbs.lanes import login_key
from . import access as A
from .log_config import FIX_CALL
from .result import WorkflowResult, WorkflowRun


def _permissions(client: Any, module: str, roles: list[str] | None) -> dict[str, Any]:
    """create/update/delete for the caller on ``module``, from the roles' module permissions."""
    got = module_access(client, module, roles)
    return {k: (None if got.get(k) is None else bool(got[k])) for k in ("read", "create", "update", "delete")} | {
        "granted_by": got.get("granted_by")}

_PICKLIST_VALUES = 5  # picklist fields per module whose values are listed
_ALL_FIELDS_UP_TO = 30  # a module with more fields shows only the goal's and the required ones


def _relevant_fields(attrs: list[dict], goal: str, module: str = "") -> dict[str, Any]:
    """The fields a goal's words name (field name or title), plus required fields, as name -> type. The module's own
    name is not a field word ("alerts" in the goal matched every alertXxx field)."""
    own = {module.lower(), module.lower().rstrip("s")}
    words = {w for w in (goal or "").lower().replace("-", " ").replace(",", " ").split()
             if len(w) > 2 and w not in _STOP and w.rstrip("s") not in own and w not in own}
    out: dict[str, Any] = {}
    for a in attrs:
        name = a.get("name")
        if not name:
            continue
        hay = f"{name} {a.get('title') or ''}".lower().replace("_", " ")
        stems = {w.rstrip("s") for w in words}
        if (a.get("validation") or {}).get("required") or a.get("required") or any(w in hay for w in stems):
            out[name] = a.get("type")
    return out


def _module_meta(client: Any, module: str) -> tuple[dict | None, int | None]:
    r = live_request("get", client, f"{client.base_url}/api/3/model_metadatas"
                     f"?type={quote(module)}&$relationships=true&$limit=1")
    status = getattr(r, "status_code", None)
    if status != 200:
        return None, status
    members = (r.json() or {}).get("hydra:member") or []
    return (members[0] if members else None), status


_STOP = frozenset({"a", "an", "and", "the", "to", "of", "on", "in", "for", "with", "when", "then",
                  "send", "get", "create", "make", "new", "from", "that", "this", "is", "it"})


def _connectors(client: Any, goal: str, listed: list | None = None) -> dict[str, Any]:
    """Connectors with a saved configuration on THIS box, read through the bound client.

    The library's own lister builds its client from FSR_BASE_URL, so on a multi-instance
    server it answered for whichever box the environment named (or none), and healthchecked
    every connector serially (50-80s). One paged listing is ~6s and answers for the
    instance the caller asked about. Health is not probed here: ``healthcheck_connector``
    does that for the few the caller picks."""
    rows = []
    for c in listed if listed is not None else client.connectors.list_configured(refresh=True):
        if (c.config_count or 0) > 0:
            rows.append({"name": c.name, "label": c.label, "version": c.version,
                         "config_count": c.config_count, "status": c.status})
    words = {w for w in (goal or "").lower().replace("-", " ").split() if len(w) > 2 and w not in _STOP}
    matches = [r["name"] for r in rows
               if words & set(f"{r['name']} {r['label'] or ''}".lower().replace("_", " ")
                              .replace("-", " ").split())]
    return {"connectors": rows, "matches": matches}


def _goal_words(goal: str) -> set[str]:
    words = {w.strip(".,;:!?'\"()") for w in (goal or "").lower().replace("-", " ").split()}
    return {w[:-1] if w.endswith("s") and len(w) > 4 else w for w in words if len(w) > 2 and w not in _STOP}


def _goal_matches(run: Any, goal: str, pre: Any) -> bool:
    """With a goal and no modules: the modules and playbook collections whose names hold the goal's words.

    A survey that only said "no modules were named" left a vague request ("clean up the phishing stuff") with
    nothing to go on; the module and collection names usually point at where the work is."""
    words = _goal_words(goal)
    if not words:
        return False

    def hit(*names: Any) -> bool:
        text = " ".join(str(n or "").lower().replace("_", " ") for n in names)
        return any(w in text for w in words)

    listed = [(getattr(m, "type", None) or (m.get("type") if isinstance(m, dict) else None),
               getattr(m, "label", None) or (m.get("label") if isinstance(m, dict) else None))
              for m in (pre.get_or_none("module_list") or [])]
    mods = [{"type": t, "name": lab or t} for t, lab in listed if t and hit(t, lab)]
    cols = [c.name for c in (pre.get_or_none("collections") or []) if hit(getattr(c, "name", ""))]
    if not mods and not cols:
        return False
    run.data["goal_matches"] = {"modules": mods[:10], "collections": cols[:10]}
    ev = run.evidence("op", "module and collection names matching the goal",
                      f"{len(mods)} modules, {len(cols)} collections")
    if mods:
        run.finding("modules whose name matches the goal: " + ", ".join(m["type"] for m in mods[:10]), [ev], "medium")
        run.next(f"survey_box(goal=..., modules={[m['type'] for m in mods[:3]]})",
                 "describe the matching modules: fields, picklists, access", 1)
    if cols:
        run.finding("playbook collections whose name matches the goal: " + ", ".join(cols[:10]), [ev], "medium")
        run.next(f"list_playbooks(collection='{cols[0]}')", "the playbooks in the matching collection", 1)
    return True


class _Prefetch:
    """Every independent read a survey needs, started at once on a thread pool.

    The survey used to read the version, FortiAI, MCP servers, log settings, the caller's roles, the
    connector listing and, per module, its schema and a read probe one after another (2.5s with no
    module on an 8.0.1 box, plus ~1s per module). ``get`` returns a read's value or raises its error,
    so the rendering code keeps its per-read best-effort handling.
    """

    def __init__(self, client: Any, modules: list[str], *, connectors: bool = True, goal: str = "") -> None:
        from concurrent.futures import ThreadPoolExecutor

        tasks: dict[str, Any] = {
            "version": lambda: client.version(),
            "ai_enabled": lambda: client.ai.features_enabled(),
            "mcp_servers": lambda: client.ai.list_mcp_servers(),
            "log_config": lambda: client.system_settings.get_playbook_log_config(),
        }
        if modules:
            tasks["roles"] = lambda: caller_roles(client)
        elif goal:  # no modules named: the goal's words are matched against module and collection names
            tasks["module_list"] = lambda: client.list_modules()
            tasks["collections"] = lambda: client.workflow_collections.list()
        if connectors:
            tasks["connectors"] = lambda: list(client.connectors.list_configured(refresh=True))
        for m in modules:
            if A._IDENT.fullmatch(m or ""):
                tasks[f"meta:{m}"] = lambda m=m: _module_meta(client, m)
                tasks[f"probe:{m}"] = lambda m=m: A.probe_read(m, client)
        self._ex = ThreadPoolExecutor(max_workers=min(8, len(tasks)), thread_name_prefix="survey")
        self._f = {k: self._ex.submit(fn) for k, fn in tasks.items()}
        self._ex.shutdown(wait=False)

    def get(self, key: str) -> Any:
        return self._f[key].result()

    def get_or_none(self, key: str) -> Any:
        """The value, or None when the read failed (the caller then reads it itself and reports that error)."""
        try:
            return self.get(key)
        except Exception:  # noqa: BLE001
            return None


_CACHE_SECONDS = 120.0
_cache: dict[tuple, tuple[float, WorkflowResult]] = {}


def _box_context(client: Any, run: WorkflowRun, pre: _Prefetch | None = None) -> None:
    """Version, FortiAI state and registered MCP servers: the facts an agent
    otherwise rebuilds over a dozen calls. Each read is best-effort."""
    pre = pre or _Prefetch(client, [])
    box: dict[str, Any] = {}
    try:
        box["version"] = str(pre.get("version"))
    except Exception as exc:  # noqa: BLE001
        run.unknown(f"version could not be read: {exc}")
    try:
        box["ai_enabled"] = pre.get("ai_enabled")
        servers = pre.get("mcp_servers") or []
        box["mcp_servers"] = [s.get("name") if isinstance(s, dict) else getattr(s, "name", str(s))
                              for s in servers]
    except Exception as exc:  # noqa: BLE001 - FortiAI may not be installed
        run.unknown(f"FortiAI configuration could not be read: {exc}")
    logs_on = None
    try:
        # One read of the playbook log level: whether a failed run keeps its step errors (a failed run with DEBUG
        # off has no error text to debug from).
        cfg = pre.get("log_config")
        logs_on = bool(cfg.debug or cfg.failed_workflow)
        box["playbook_logs"] = (f"debug={str(bool(cfg.debug)).lower()}, "
                                f"failed_workflow={str(bool(cfg.failed_workflow)).lower()}, "
                                f"allow_pb_to_override={str(bool(cfg.allow_pb_to_override)).lower()}")
    except Exception as exc:  # noqa: BLE001
        run.unknown(f"playbook log settings could not be read: {exc}")
    if box:
        # The finding below already names the servers; the evidence keeps only what it does not repeat.
        ev = run.evidence("op", "box context", ", ".join(f"{k}={v}" for k, v in box.items() if k != "mcp_servers")
                          + (f", mcp_servers={len(box['mcp_servers'])}" if box.get("mcp_servers") else ""))
        parts = []
        if "version" in box:
            parts.append(f"FortiSOAR {box['version']}")
        if "ai_enabled" in box:
            parts.append(f"FortiAI {'enabled' if box['ai_enabled'] else 'disabled'}")
        if box.get("mcp_servers"):
            parts.append(f"{len(box['mcp_servers'])} registered MCP servers")
        if logs_on is False:
            parts.append("failed runs keep no step errors (playbook logs at INFO)")
            run.next(FIX_CALL, "failed runs on this box keep no step errors; this turns on DEBUG logging for "
                     "failed runs only", 2)
        run.finding("; ".join(parts) or "box context read", [ev], "high")
    run.data["box"] = box


_warming: set[str] = set()


def _warm_in_background(client: Any, modules: list[str] | None = None) -> None:
    """Start a full warm of this box's catalog (modules, fields, picklists, connectors, their operations,
    configurations and health) on a daemon thread, unless one is running for the box. The survey does not
    wait for it: the tools an agent calls next (describe_module, picklists, connector lookups, compile)
    read the warmed catalog. Best effort: a failed warm leaves those tools on live reads."""
    import threading

    base = str(getattr(client, "base_url", "") or "")
    if not base or base in _warming:
        return
    _warming.add(base)

    def work() -> None:
        try:
            from ..verbs.tools import warm_read_caches

            warm_read_caches(client, modules)
        except Exception:  # noqa: BLE001,S110 -- the read tools read live instead
            pass
        try:
            from fsr_playbooks.warmup import box_catalog  # type: ignore[import-not-found]

            box_catalog(client)  # re-reads only what changed since its last warm
        except Exception:  # noqa: BLE001,S110 -- a failed warm only leaves the read tools on live reads
            pass
        finally:
            _warming.discard(base)

    threading.Thread(target=work, name="survey-warm", daemon=True).start()


def orient(goal: str = "", modules: list[str] | None = None,
           connectors: bool = True, fresh: bool = False) -> WorkflowResult:
    import time

    client = _shared._live_client()
    key = (login_key(client), goal, tuple(modules or []), connectors)
    hit = _cache.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    result = _orient(client, goal, modules, connectors)
    if result.status != "blocked":
        _cache[key] = (time.monotonic(), result)
    return result


def _orient(client: Any, goal: str, modules: list[str] | None, connectors: bool) -> WorkflowResult:
    run = WorkflowRun("survey_box")
    if client is None:
        run.unknown("no FortiSOAR instance is configured")
        return run.result("blocked")
    pre = _Prefetch(client, list(modules or []), connectors=connectors, goal=goal)
    _warm_in_background(client, list(modules or []))
    _box_context(client, run, pre)
    run.data["modules"] = {}
    if not modules and goal and _goal_matches(run, goal, pre):
        pass
    elif not modules:
        # An empty dict reads as "the box has no modules"; say why it is empty.
        run.unknown("no modules were named, so none were described; "
                    "list_modules lists every module, survey_box(modules=[...]) describes some")
        run.next("list_modules()", "every module on the box, by display name and API type", 2)

    roles_for_access = pre.get("roles") if modules else None
    for module in modules or []:
        if not A._IDENT.fullmatch(module or ""):
            run.unknown(f"{module!r} is not a module name")
            continue
        meta, status = pre.get(f"meta:{module}")
        if meta is None:
            run.evidence("schema", module, f"HTTP {status}", ok=False)
            run.unknown(f"{module}: no published or staged schema found (HTTP {status})")
            continue
        attrs = [a for a in meta.get("attributes") or [] if isinstance(a, dict)]
        fields = {a["name"]: a.get("type") for a in attrs if a.get("name")}
        from fsr_playbooks.mcp_server.tools_verify import note_live_module
        note_live_module(module, fields)
        # Every survey of a big module overflowed the 4000-char cap (live: 21 of 21 clipped, alerts = 121 fields sent three
        # times). Send the fields the goal or a required flag points at; a big module points at describe_module(match=...).
        shown = _relevant_fields(attrs, goal, module) if len(fields) > _ALL_FIELDS_UP_TO else fields
        schema_ev = run.evidence("schema", module,
                                 f"{len(fields)} fields, {len(shown)} shown (names and types are in the finding and data)")
        info: dict[str, Any] = {"field_count": len(fields), "fields": shown, "picklists": {}}
        if len(shown) < len(fields):
            info["fields_note"] = (f"{len(shown)} of {len(fields)} fields: the ones the goal names, plus required ones. "
                                   f"describe_module(module='{module}', match='<word>', compact=true) finds any other.")
            run.next(f"describe_module(module='{module}', match='<word>', compact=true)",
                     f"find a field of {module} the goal did not name (cheaper than the full {len(fields)})", 1)
        from fsr_playbooks.mcp_server.tools_records import (
            _field_picklist,
            _picklist_items,
        )
        for a in attrs:
            pl = _field_picklist(a)
            # The picklists of the fields shown (the goal's), not the module's first five.
            if pl and a.get("name") in shown and len(info["picklists"]) < _PICKLIST_VALUES:
                info["picklists"][a["name"]] = [i["itemValue"] for i in _picklist_items(client, pl)]
        run.finding(f"{module} has {len(fields)} fields: " + ", ".join(fields) if len(shown) == len(fields)
                    else f"{module} has {len(fields)} fields; relevant to the goal: {', '.join(shown) or 'none named'}",
                    [schema_ev], "high")
        if info["picklists"]:
            run.finding(f"{module} picklist values: " + "; ".join(
                f"{k}={v}" for k, v in info["picklists"].items()), [schema_ev], "high")

        acc, code, _excerpt = pre.get(f"probe:{module}")
        acc_ev = run.evidence("permission", f"/api/3/{module}", f"HTTP {code}")
        info["access"] = {"read": acc}
        if acc == "ok":
            run.finding(f"the caller can read {module}", [acc_ev], "high")
        elif acc != "unknown":
            run.finding(f"the caller cannot read {module}: {acc} ({A.fix_for(acc)})",
                        [acc_ev], "high")
            run.next(f"provision_module(module='{module}')" if acc != "team"
                     else "update_record(...)", A.fix_for(acc), 3)
        else:
            run.unknown(f"{module}: read access could not be determined (HTTP {code})")
        # create/update/delete come from the caller's roles' module permissions (read, never written).
        perm = _permissions(client, module, roles_for_access)
        info["access"].update({k: perm[k] for k in ("create", "update", "delete")})
        if perm["granted_by"] is not None:
            info["access"]["granted_by"] = perm["granted_by"]
            run.evidence("permission", f"roles -> {module}",
                         f"create={perm['create']} update={perm['update']} delete={perm['delete']} "
                         f"via {', '.join(perm['granted_by']) or 'no role'}")
            missing = [k for k in ("create", "update") if perm[k] is False]
            if missing:
                run.finding(f"the caller cannot {' or '.join(missing)} {module} records (its roles grant "
                            f"{', '.join(k for k in ('read', 'create', 'update', 'delete') if info['access'].get(k)) or 'nothing'}); "
                            f"an admin grants it in Settings > Roles", [acc_ev], "high")
        run.data["modules"][module] = info

    if connectors:
        try:
            out = _connectors(client, goal, pre.get_or_none("connectors"))
            rows = out["connectors"]
            names = [r["name"] for r in rows]
            ev = run.evidence("op", "configured connectors", f"{len(set(names))} configured; first: "
                              + ", ".join(map(str, list(dict.fromkeys(names))[:6])))
            run.finding(f"{len(set(names))} connectors have a saved configuration on this box "
                        "(health not probed)", [ev], "high")
            if goal and out["matches"]:
                out["matches"] = list(dict.fromkeys(out["matches"]))  # one name per connector, not per configuration
                mev = run.evidence("op", "connectors matching the goal", f"{len(out['matches'])} matched")
                run.finding(f"configured connectors whose name or label matches the goal: "
                            f"{', '.join(out['matches'])}", [mev], "medium")
                run.next(f"healthcheck_connector(connector='{out['matches'][0]}')",
                         "confirm the connector you will use is reachable", 1)
                run.next(f"list_connector_operations(connector='{out['matches'][0]}')",
                         "the operations it offers, read live from this box", 1)
            elif goal:
                run.unknown(f"no configured connector's name or label matches {goal!r}; "
                            "list_connectors shows everything installed")
            # The full rows are ~1.8k chars; the matches (if any) and the names answer "what can I use".
            # The matched rows answer "what can I use"; a box with 29 configured connectors does not need all 29 named
            # again (list_connectors does that). Names are unique: a connector with two configurations is one name.
            unique = list(dict.fromkeys(names))
            run.data["connectors"] = {"configured_count": len(unique),
                                      "matches": [r for r in rows if r["name"] in out["matches"]],
                                      "list_all": "list_connectors"}
        except Exception as exc:  # noqa: BLE001
            run.unknown(f"connectors could not be listed: {exc}")
    return run.result()
