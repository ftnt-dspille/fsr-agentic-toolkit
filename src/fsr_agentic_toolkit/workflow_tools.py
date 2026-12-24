"""The workflows as tools: one spec each, served by every surface.

The MCP server, the CLI and the SDK verbs share :mod:`fsr_agentic_toolkit.verbs.tools`'
registry and gate; the workflows join it here. :func:`register_into_framework`
also offers them to a host that runs fsr_playbooks' in-product dispatch (the SOC
assistant connector), withheld from its model until the host opts in.

Tiers follow fsr_playbooks' model: 1 is a read, 2 a write, 3 a destructive write (it deletes or
irreversibly replaces state). No tool here asks for a confirmation argument: the MCP client's approval
prompt is the gate (on-box, fsr_playbooks shows an approval card).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from pyfsr.projection import to_jsonable

from .spec import ToolSpec, _obj, legacy_data
from .spec import legacy_map as _legacy

# name -> static tier. provision_module writes schema, publishes and grants a
# role, so it is the one that needs a human yes.
WORKFLOW_TIERS: dict[str, int] = {
    "debug_playbook_run": 1,
    "verify_write": 1,
    "survey_box": 1,
    "set_playbook_log_config": 2,  # changes the box's playbook log level; the client's approval gates it
    "provision_module": 2,  # creates and publishes a module; publish_only is high-impact per call
    "repair_playbook": 1,  # edits a playbook's YAML; pushing it is a separate call
    "investigate_alert": 1,
    "build_playbook": 1,  # checks a playbook's YAML; pushing it is a separate call
    "build_connector": 1,  # scaffolds+validates locally; deploy is a separate pyfsr call
    "run_playbook_yaml": 2,  # publishes and runs a playbook; deletes only what it created
    "setup_connector": 2,  # installs/configures a connector; secrets by reference only
    "share_to_soarshelf": 2,  # exports from the box, pre-checks, and opens a PR to the public soarshelf repo
}
WORKFLOW_TOOLS: tuple[str, ...] = tuple(WORKFLOW_TIERS)

# Former workflow names, kept as hidden dispatch aliases after a rename so saved
# MCP calls, scripts and skills using the old name keep working. current -> olds.
WORKFLOW_ALIASES: dict[str, tuple[str, ...]] = {
    "debug_playbook_run": ("debug_run", "diagnose_playbook_run", "diagnose_run", "diagnose_trigger",
                           "diagnose_schedule", "schedule_audit"),
    "verify_write": ("verify_effect",),
    "survey_box": ("orient",),
    "provision_module": ("create_module", "publish_module_changes", "publish"),
    "setup_connector": ("create_connector_configuration", "update_connector_configuration",
                        "upsert_connector_configuration", "validate_connector_config",
                        "get_default_connector_config", "default_connector_config",
                        "set_default_connector_config"),
}


def _bind(client: Any) -> None:
    """Point fsr_playbooks' live-client seam at the caller's client."""
    if client is None:
        return
    from fsr_playbooks.mcp_server import _shared

    _shared.set_live_client(client)


def _wf(run: Callable[..., Any]) -> Callable[..., dict[str, Any]]:
    def handler(client: Any, **kwargs: Any) -> dict[str, Any]:
        _bind(client)
        return run(**kwargs).to_tool()

    handler.__name__ = getattr(run, "__name__", "workflow")
    return handler


def _verify_effect(*, module: str = "", uuid: str = "", fields: dict | None = None,
                   assertions: list | None = None):
    from .workflows.verify import verify_effect

    return verify_effect(module=module, uuid=uuid, fields=fields, assertions=assertions)


def _orient(*, goal: str = "", modules: list | None = None, fresh: bool = False):
    from .workflows.orient import orient

    return orient(goal=goal, modules=modules, fresh=fresh)


#: survey_box findings that only restate a value already in ``data`` (the version line, field names, picklists, the
#: read check passing, connector counts and matches). A finding that is not one of these is a problem or a gap.
_RESTATES_DATA = re.compile(
    r"^(FortiSOAR \d|\S+ has \d+ fields|\S+ picklist values:|the caller can read |\d+ connectors have a saved "
    r"configuration|configured connectors whose name or label matches)"
)


def _orient_tool(client: Any, *, goal: str = "", modules: list | None = None, fresh: bool = False,
                 detail: bool = False) -> dict[str, Any]:
    """survey_box: ``data`` is the answer; the rest only when it adds something.

    Each fact was written as a finding, again as evidence and again in ``data`` (a survey of one module ran 6k
    characters against a 4k cap). The default is ``data`` plus the unknowns, the next calls, and any finding that
    is a problem (a module the caller cannot read, a missing grant) with its fix. ``detail=true`` is the full
    result with every finding and its evidence.
    """
    _bind(client)
    out = _orient(goal=goal, modules=modules, fresh=fresh).to_tool(detail=detail)
    if detail or not isinstance(out, dict):
        return out
    kept = [f for f in out.get("findings") or [] if not _RESTATES_DATA.match(str(f.get("claim") or ""))]
    cited = {i for f in kept for i in f.get("evidence") or []}
    out["findings"] = kept
    out["evidence"] = {i: v for i, v in (out.get("evidence") or {}).items() if i in cited}
    if not out["evidence"]:
        out.pop("evidence")
    if not kept:
        out.pop("findings")
    box = (out.get("data") or {}).get("box")
    if isinstance(box, dict) and isinstance(box.get("mcp_servers"), list):
        box["mcp_servers"] = len(box["mcp_servers"])
    return out


_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _live(client: Any) -> Any:
    """The caller's client, or the configured live one when the call came in without one (SOC assistant)."""
    if client is not None:
        return client
    from fsr_playbooks.mcp_server import _shared

    live = _shared._live_client()
    if live is None:
        raise ValueError("no FortiSOAR instance is configured")
    return live


def _set_log_config_tool(client: Any, *, failed_runs: bool | None = None, debug: bool | None = None,
                         allow_playbook_override: bool | None = None) -> dict[str, Any]:
    """set_playbook_log_config: the playbook log level, only the settings named, read back."""
    from .workflows.log_config import set_log_config

    client = _live(client)
    _bind(client)
    return set_log_config(client, failed_runs=failed_runs, debug=debug,
                          allow_playbook_override=allow_playbook_override).to_tool()


def _debug_playbook_run(client: Any, *, playbook_or_id: str = "", yaml_text: str | None = None,
                        run: str = "", schedule: str = "", record: str = "", module: str = "",
                        run_limit: int = 10, wait_for_fire: bool = False, timeout: int = 360) -> dict[str, Any]:
    """Why a playbook did or did not run, in one call. The latest run (a failed one first) is diagnosed;
    definition_vs_run diffs the playbook's steps against that run. When no run has started since the
    record, the record trigger is evaluated (trigger); a schedule is audited (schedule). Each check's
    evidence stays under data."""
    from .verbs.diagnosis_tools import _h_diagnose_trigger, _parse_record
    from .verbs.tools import _h_diagnose_run, _h_schedule_audit
    from .workflows.debug import debug_run
    from .workflows.result import WorkflowRun

    if not (playbook_or_id or run or schedule or record):
        raise ValueError("give playbook_or_id (a playbook name or a run pk), run, schedule or record")
    if record:
        _parse_record(record, module or None)  # a bare uuid without module is refused before anything runs
    client = _live(client)
    _bind(client)
    run_ref = run or (playbook_or_id if str(playbook_or_id).isdigit() else "")
    pb_uuid = str(playbook_or_id) if _UUID_RE.fullmatch(str(playbook_or_id or "")) else ""
    audit = None
    subs: dict[str, Any] = {}
    errors: dict[str, str] = {}
    if schedule:
        try:
            audit = _h_schedule_audit(client, name=schedule, run_limit=run_limit,
                                      wait_for_fire=wait_for_fire, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - a check that cannot run is reported, not raised
            errors["schedule"] = str(exc)
    pb = "" if str(playbook_or_id).isdigit() else str(playbook_or_id or "")
    if not pb and audit:
        pb = str(audit.get("workflow_name") or "")
    if pb_uuid and not run_ref:
        # debug_run reads a bare uuid as a run id; a playbook given by uuid is debugged by its name
        try:
            pb = str(client.playbooks.get_definition(pb_uuid, relationships=False).get("name") or "")
        except Exception as exc:  # noqa: BLE001
            errors["playbook"] = f"could not read playbook {pb_uuid}: {exc}"
    target = run_ref or pb
    out = None
    if target:
        try:
            out = debug_run(target, yaml_text=yaml_text).to_tool()
        except Exception as exc:  # noqa: BLE001 - the sub-checks below still run and say what they found
            errors["debug"] = str(exc)
    if out is None:
        wr = WorkflowRun("debug_playbook_run")
        if audit is not None:
            ev = wr.evidence("op", f"schedule {schedule}", f"workflow {audit.get('workflow_name')!r}")
            problems = list(audit.get("problems") or [])
            for p in problems:
                wr.finding(str(p), [ev], "high")
            if not problems:
                wr.finding(f"schedule {schedule!r} is enabled and its target workflow exists", [ev], "high")
        out = wr.result().to_tool()
    if pb or pb_uuid or run_ref:
        try:
            subs["definition_vs_run"] = to_jsonable(_h_diagnose_run(
                client, playbook=(pb or None) if not pb_uuid or pb else None,
                playbook_uuid=pb_uuid or None, run=run_ref or None))
        except Exception as exc:  # noqa: BLE001
            errors["definition_vs_run"] = str(exc)
    if record:
        if not (pb or pb_uuid):
            errors["trigger"] = "the record trigger needs the playbook (its name or uuid)"
        else:
            try:
                trig = _h_diagnose_trigger(client, playbook=pb or pb_uuid, record=record, module=module or None)
                after = trig.get("runs_after_record") or []
                # The trigger check runs only when no run has started since the record; otherwise the record fired.
                subs["trigger"] = trig if not after else {
                    "fired": True, "runs_after_record": after,
                    "note": "a run started after the record, so its trigger fired; the trigger check was skipped"}
            except Exception as exc:  # noqa: BLE001
                errors["trigger"] = str(exc)
    if audit is not None:
        subs["schedule"] = audit
        out.setdefault("workflow", "debug_playbook_run")
    if errors:
        subs["errors"] = errors
    out["data"] = {**(out.get("data") or {}), **subs}
    return out


_BARE_TRIGGER_OUTPUT = re.compile(r"^\{'debug': True, 'task_id': '[^']*', 'force_debug': True\}$")


def _drop_empty(obj: Any) -> Any:
    """``obj`` without None / empty values at any depth (a null says nothing)."""
    if isinstance(obj, dict):
        cleaned = {k: _drop_empty(v) for k, v in obj.items()}
        return {k: v for k, v in cleaned.items() if v not in (None, "", [], {})}
    if isinstance(obj, list):
        return [_drop_empty(v) for v in obj]
    return obj


def _lean_debug_data(data: dict[str, Any]) -> dict[str, Any]:
    """debug_playbook_run's data with each fact stated once.

    The run id, its status and its error were each written three or four times (the run block, the step digest, the
    definition diff, the resolution note), and the step list twice (once with errors, once with step types). The
    finding already carries the error; the digest carries each step's status; the diff keeps only what is new.
    """
    d = dict(data)
    run_pk = str(d.get("pb_execution") or "")
    steps = [dict(r) for r in d.get("steps") or [] if isinstance(r, dict)]
    diff = dict(d.get("definition_vs_run") or {})
    # step types live on the digest rows; the definition's own list repeated names and statuses
    types = {r.get("name"): r.get("step_type") for r in diff.pop("definition_steps", None) or [] if isinstance(r, dict)}
    for r in steps:
        if types.get(r.get("name")):
            r["step_type"] = types[r["name"]]
        err, out = str(r.get("error") or ""), r.get("output")
        if isinstance(out, str) and (_BARE_TRIGGER_OUTPUT.match(out) or (err and err in out)):
            r.pop("output")  # the trigger's bare debug stub, or the error text again
    d["steps"] = steps
    run = diff.get("run")
    if isinstance(run, dict) and str(run.get("pk") or "") == run_pk:
        diff.pop("run")  # its pk, name and status are pb_execution, playbook and run_status
    if diff.get("verdict") == d.get("run_status"):
        diff.pop("verdict")
    if diff.get("error_message") and any(r.get("error") == diff["error_message"] for r in steps):
        diff.pop("error_message")  # the failing step's row already has it
    diff.pop("summary", None)  # a sentence made of the run id, status, failing step and step counts above
    pb = diff.get("playbook")
    if isinstance(pb, dict) and pb.get("name") == (d.get("resolved") or {}).get("playbook"):
        d["playbook"] = pb["name"]
        d["playbook_uuid"] = pb.get("uuid")
        diff.pop("playbook")
    if "definition_vs_run" in d:
        d["definition_vs_run"] = diff
    res = d.get("resolved")
    if isinstance(res, dict):
        d["resolved"] = res.get("chosen")  # its playbook and run_status were already stated
        d.setdefault("playbook", res.get("playbook"))
    for k in ("steps", "definition_vs_run"):
        if k in d:
            d[k] = _drop_empty(d[k])  # the schedule and trigger blocks keep their keys: a false or empty there is an answer
    return {k: v for k, v in d.items() if v not in (None, "")}


def _provision_module_tool(client: Any, *, module: str = "", label: str = "", plural: str = "",
                           fields: list | None = None, roles: list | None = None, probe_record: dict | None = None,
                           check_only: bool = False, timeout: float = 600.0, picklists: dict | None = None,
                           stage_only: bool = False, publish_only: bool = False, grant_to: Any = None,
                           options: dict | None = None, poll_interval: float = 10.0,
                           precheck: bool = True) -> Any:
    """provision_module, and the two former tools it absorbed: stage_only (create_module: schema staged,
    nothing published) and publish_only (publish_module_changes: commit the staged changes)."""
    from .verbs.tools import _h_create_module, _h_publish

    if publish_only:
        return _h_publish(_live(client), timeout=timeout, poll_interval=poll_interval, precheck=precheck)
    if not module:
        raise ValueError("provision_module needs module (the module to create)")
    if stage_only:
        return _h_create_module(_live(client), module=module, fields=fields, label=label or None,
                                plural=plural or None, grant_to=grant_to, options=options)
    return _wf(_provision_module)(client, module=module, label=label, plural=plural, fields=fields, roles=roles,
                                  probe_record=probe_record, check_only=check_only, timeout=timeout,
                                  picklists=picklists)


def _provision_module(*, module: str, label: str = "", plural: str = "",
                      fields: list | None = None, roles: list | None = None,
                      probe_record: dict | None = None, check_only: bool = False,
                      timeout: float = 600.0, picklists: dict | None = None):
    from .workflows.provision import provision_module

    return provision_module(module, label=label, plural=plural, fields=fields, roles=roles,
                            probe_record=probe_record, check_only=check_only, timeout=timeout,
                            picklists=picklists)


def _share_to_soarshelf(client: Any, **kwargs: Any) -> dict[str, Any]:
    from .workflows.share import share_to_soarshelf

    return share_to_soarshelf(client, **kwargs)


def _repair_playbook(*, follow_up: str, yaml_text: str):
    from .workflows.repair import repair_playbook

    return repair_playbook(follow_up, yaml_text)


def _schema_params(schema: Any) -> list[str]:
    props = schema.get("properties") if isinstance(schema, dict) else None
    return [str(k) for k in props] if isinstance(props, dict) else []


def _mcp_inventory(client: Any) -> list[dict[str, Any]]:
    """The box's registered MCP servers and the tools each advertises (best effort; a server that
    cannot be listed is skipped, so the investigation reports the gap instead of failing)."""
    from .verbs.lookups import mcp_tool_read_only

    try:
        servers = client.ai.list_mcp_servers()
    except Exception:  # noqa: BLE001 -- no MCP listing means no MCP candidates
        return []
    from concurrent.futures import ThreadPoolExecutor

    names = [n for n in (getattr(s, "name", None) or (s.get("name") if isinstance(s, dict) else None)
                         for s in servers or []) if n]

    def tools_of(name: str) -> list[Any]:
        try:
            return list(client.ai.list_registered_tools(name) or [])
        except Exception:  # noqa: BLE001
            return []

    with ThreadPoolExecutor(max_workers=max(1, min(6, len(names))), thread_name_prefix="mcp-inventory") as ex:
        listed = list(zip(names, ex.map(tools_of, names), strict=True))
    out = []
    for name, tools in listed:
        out.append({"server": name, "tools": [
            {"name": getattr(t, "name", None), "description": getattr(t, "description", None),
             "read_only": mcp_tool_read_only(t), "params": _schema_params(getattr(t, "inputSchema", None))}
            for t in tools or []]})
    return out


class _ConnectorLookups:
    """Read-only operations on configured connectors that can look up an indicator of a given kind, kept
    only when the connector is healthy (checked live, at most ``probe_limit`` connectors per kind).

    One instance serves one investigation: the configured connectors and their operations are read once and
    each connector is healthchecked at most once, whatever the number of indicator kinds. Rebuilding both per
    kind cost 265 calls and hit the 120s tool limit on an 8.0.1 box with 56 connectors.
    """

    def __init__(self, client: Any, *, probe_limit: int = 8) -> None:
        self.client = client
        self.probe_limit = probe_limit
        self._ops: list[dict[str, Any]] | None = None
        self._healthy: dict[str, bool] = {}

    def _read_only_ops(self) -> list[dict[str, Any]]:
        from .verbs.lookups import is_read_only_operation, operation_meta

        if self._ops is not None:
            return self._ops
        from concurrent.futures import ThreadPoolExecutor

        from .verbs.tools import cached_operations, configured_connectors

        self._ops = []
        try:
            configured = configured_connectors(self.client)
        except Exception:  # noqa: BLE001 -- no listing means no connector lookups
            return self._ops

        def ops_of(c: Any) -> list[Any]:
            try:
                return cached_operations(self.client, c.name, c.version)
            except Exception:  # noqa: BLE001 -- a connector that cannot list its operations offers no lookup
                return []

        # one detail read per connector, at once (45 serial reads were ~25s on an 8.0.1 box); cached per version
        with ThreadPoolExecutor(max_workers=8, thread_name_prefix="lookup-ops") as ex:
            listed = list(zip(configured, ex.map(ops_of, configured), strict=True))
        for c, ops in listed:
            name = c.name
            for op in ops:
                meta = operation_meta(op)
                if not meta["operation"]:
                    continue
                read_only, _ = is_read_only_operation(meta["operation"], annotation=meta["annotation"],
                                                      category=meta["category"])
                if not read_only:
                    continue
                raw = op.get("parameters") if isinstance(op, dict) else getattr(op, "parameters", None)
                params = [p.get("name") if isinstance(p, dict) else getattr(p, "name", None) for p in raw or []]
                self._ops.append({"connector": name, "operation": meta["operation"], "title": meta["title"],
                                  "params": [p for p in params if p]})
        return self._ops

    def _is_healthy(self, name: str) -> bool:
        if name not in self._healthy:
            try:
                from .verbs.tools import cached_healthcheck

                status = str(getattr(cached_healthcheck(self.client, name), "status", "") or "")
            except Exception:  # noqa: BLE001 -- an unreachable connector is not a lookup
                status = "error"
            self._healthy[name] = status == "Available"
        return self._healthy[name]

    def __call__(self, kind: str) -> list[dict[str, Any]]:
        from .workflows.investigate import _has_param, _rank

        rows = [dict(r, rank=_rank(kind, str(r["operation"]), str(r["title"] or "")))
                for r in self._read_only_ops() if _has_param(kind, r["params"])]
        probe = list(dict.fromkeys(r["connector"] for r in rows))[: self.probe_limit]
        healthy = {name: self._is_healthy(name) for name in probe}
        return sorted((r for r in rows if healthy.get(r["connector"])), key=lambda r: r.pop("rank"))


def _connector_lookups(client: Any, kind: str, *, probe_limit: int = 8) -> list[dict[str, Any]]:
    """One-shot form of :class:`_ConnectorLookups` (kept for callers outside an investigation)."""
    return _ConnectorLookups(client, probe_limit=probe_limit)(kind)


def _investigate_alert(client: Any, *, iri: str):
    from .workflows.investigate import investigate_alert

    _bind(client)
    # read lazily: an alert with no indicators never needs the MCP servers' tool lists
    return investigate_alert(iri, mcp_inventory=lambda: _mcp_inventory(client),
                             connector_lookups=_ConnectorLookups(client)).to_tool()


def _build_playbook(*, goal: str, yaml_text: str = "", modules: list | None = None):
    from .workflows.build import build_playbook

    return build_playbook(goal, yaml_text=yaml_text, modules=modules)


def _build_connector(*, directory: str):
    from .workflows.connector import build_connector

    return build_connector(directory)


def _run_playbook_yaml(*, yaml_text: str, playbook: str = "", inputs: dict | None = None,
                  env: dict | None = None, record_uuid: str = "", module: str = "",
                  answers: dict | None = None, timeout: float = 120,
                  overwrite_changed: bool = False, cleanup: bool = False):
    from .workflows.run import run_playbook_yaml

    return run_playbook_yaml(yaml_text, playbook=playbook, inputs=inputs, env=env,
                              record_uuid=record_uuid, module=module, answers=answers,
                        timeout=timeout, overwrite_changed=overwrite_changed, cleanup=cleanup)


def _setup_connector(*, connector: str, config_name: str = "", fields: dict | None = None,
                     secrets: dict | None = None, version: str = "", make_default: bool = False,
                     install: bool = False, check_only: bool = False, healthcheck: bool = True,
                     delete: bool = False, config_id: str = "",
                     agent: str = "", exist_ok: bool = True, autofill: bool = True, validate: bool = True):
    from .workflows.connector_setup import setup_connector

    return setup_connector(connector, config_name=config_name, fields=fields, secrets=secrets,
                           version=version, make_default=make_default, install=install,
                           check_only=check_only, healthcheck=healthcheck, delete=delete,
                           config_id=config_id, agent=agent,
                           exist_ok=exist_ok, autofill=autofill, validate=validate)


def _setup_connector_tool(client: Any, *, connector: str, get_default: bool = False, default_only: bool = False,
                          config_name: str = "", config_id: str = "", version: str = "", **kwargs: Any) -> Any:
    """setup_connector, and the configuration tools it absorbed: get_default (the default config template),
    default_only (promote an existing configuration, changing nothing else), and everything else is a save."""
    from .verbs.tools import _h_default_connector_config, _h_set_default_connector_config

    if get_default:
        return _h_default_connector_config(_live(client), connector=connector, version=version or None)
    if default_only:
        return _h_set_default_connector_config(_live(client), connector=connector, config_id=config_id or None,
                                               name=config_name or None)
    return _wf(_setup_connector)(client, connector=connector, config_name=config_name, config_id=config_id,
                                 version=version, **kwargs)


_STR = {"type": "string"}
TYPES_FOR_TOOL = ("playbook", "solution-pack", "connector", "widget")
_STRS = {"type": "array", "items": {"type": "string"}}

WORKFLOW_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "debug_playbook_run",
        "Explain why a playbook did or did not do what it should, with evidence, in one call. Give a playbook "
        "name (its latest failed run, else its latest run) or a run pk, and it reads that run: the failing step "
        "and its error, any step argument that does not render against the run's own vars (the likely root "
        "cause), and definition_vs_run (which defined steps ran, did not run or failed). When no run has started "
        "since the record, it also checks the trigger (record=<uuid> with module: why the record trigger did not "
        "fire); a schedule (schedule=<name>) is audited: enabled, its target still exists, and whether beat fired "
        "it. Each check's evidence is under data. yaml_text re-renders the Jinja; pass the result id to "
        "repair_playbook.",
        _obj({"playbook_or_id": {**_STR, "description": "Playbook name, or a run pk / task id."},
              "yaml_text": {**_STR, "description": "The playbook YAML, to re-render its Jinja."},
              "run": {**_STR, "description": "A specific run (pk or task id); default the playbook's latest run."},
              "schedule": {**_STR, "description": "Schedule name: audit it (and debug its playbook when no playbook is given)."},
              "record": {**_STR, "description": "Record uuid or IRI: why its record trigger did not fire, when no run "
                         "has started since."},
              "module": {**_STR, "description": "Module of the record, when record is a uuid."},
              "run_limit": {"type": "integer", "description": "Schedule audit: recent runs to include (default 10)."},
              "wait_for_fire": {"type": "boolean", "description": "Schedule audit: poll until it has fired (or timeout)."},
              "timeout": {"type": "integer", "description": "Seconds for wait_for_fire (default 360)."}}),
        _debug_playbook_run,
        workflow=True,
        aliases=("debug_run", "diagnose_playbook_run", "diagnose_run", "diagnose_trigger",
                 "diagnose_schedule", "schedule_audit"),
        legacy_args={
            "diagnose_playbook_run": _legacy({"playbook": "playbook_or_id", "playbook_uuid": "playbook_or_id"}),
            "diagnose_run": _legacy({"playbook": "playbook_or_id", "playbook_uuid": "playbook_or_id"}),
            "diagnose_trigger": _legacy({"playbook": "playbook_or_id"}),
            "diagnose_schedule": _legacy({"name": "schedule"}),
            "schedule_audit": _legacy({"name": "schedule"}),
        },
        legacy_results={
            "diagnose_playbook_run": legacy_data("definition_vs_run"),
            "diagnose_run": legacy_data("definition_vs_run"),
            "diagnose_trigger": legacy_data("trigger"),
            "diagnose_schedule": legacy_data("schedule"),
            "schedule_audit": legacy_data("schedule"),
        },
    ),
    ToolSpec(
        "verify_write",
        "Read the box back after a write and report what actually changed. Name a record "
        "(module + uuid) and the field values the write should have set; any mismatch makes the "
        "result partial, naming the field. Use after create_record / update_record / a run.",
        _obj({"module": {**_STR, "description": "Module of the record to read back, e.g. alerts."},
              "uuid": {**_STR, "description": "The record's uuid (the bare id, not the IRI)."},
              "fields": {"type": "object", "description": "field -> expected value. A picklist value may be its label, "
                         "or {'@id': <item IRI>, 'itemValue': <label it had>} to compare by item: a same item under a "
                         "new label is reported as 'value renamed'."},
              "assertions": {"type": "array", "items": {"type": "object"},
                             "description": "Checks across records instead of one record's fields: "
                                            "{kind: record_exists | record_count | field_equals, module, filters: "
                                            "{field: value}}. record_count adds op (eq, ne, gt, gte, lt, lte) and value; "
                                            "field_equals adds field and value."}}),
        _wf(_verify_effect),
        workflow=True,
        aliases=("verify_effect",),
    ),
    ToolSpec(
        "survey_box",
        "What this box has for a goal, in one call: each named module's real field names and "
        "picklist values, whether the caller can read it (and if not, which break: unpublished, "
        "role or team, with the fix), and the configured connectors matching the goal.",
        _obj({"goal": {**_STR, "description": "What you want to do, in plain words; matched against the box's connectors."},
              "modules": {**_STRS, "description": "Modules to describe, by type name, e.g. [\"alerts\", \"incidents\"]."},
              "fresh": {"type": "boolean",
                        "description": "Skip the 2-minute cache (after you changed the box)."},
              "detail": {"type": "boolean",
                         "description": "Add the evidence block behind each finding (default false: shorter)."}}),
        _orient_tool,
        workflow=True,
        aliases=("orient",),
    ),
    ToolSpec(
        "set_playbook_log_config",
        "Set the box's playbook log level so failed runs keep their step errors. With nothing named it turns on "
        "failed_runs: DEBUG logging for failed runs only, the cheapest setting, with no per-playbook change. debug=true "
        "turns DEBUG on for EVERY run (a storage cost on every run) and is never set unless named; "
        "allow_playbook_override=true lets a playbook's own debug: true count. Only the settings named are written, "
        "and each is read back. A run that started before the change keeps no step logs: rerun the playbook after it.",
        _obj({"failed_runs": {"type": "boolean",
                              "description": "DEBUG logging for failed runs (default true when nothing is named)."},
              "debug": {"type": "boolean",
                        "description": "DEBUG logging for every run. Not set unless named: it costs storage on every run."},
              "allow_playbook_override": {"type": "boolean",
                                          "description": "Honour a playbook's own debug: true."}}),
        _set_log_config_tool,
        workflow=True,
        mutating=True,  # it writes a box-wide setting: a client must treat it as a write and ask first
    ),
    ToolSpec(
        "provision_module",
        "Create a usable custom module in ONE call. Do NOT hand-roll a create + publish + "
        "create_record + a role grant -- this does all of it and proves it: create, publish (only "
        "when nothing else is staged; a publish already in flight is waited out and reported, so "
        "you never sleep or poll), grant the role(s) (a role that already has the access is left alone, "
        "so a re-run finishes what an interrupted call missed), then verify the caller can read and "
        "create there. A field whose picklist name does not exist is refused before anything is written "
        "(or pass picklists={name: [values]} to create it). check_only=true writes nothing and names the break "
        "(unpublished, role, team) and the fix. stage_only=true only stages the schema (no publish, no grant). "
        "publish_only=true commits ALL staged schema changes appliance-wide (every staged change "
        "ships at once, staged deletes included): say exactly what will ship before calling it.",
        _obj({"module": {**_STR, "description": "Module type, lowercase_with_underscores (not for publish_only)."},
              "label": {**_STR, "description": "Display name of one record, e.g. Lost Laptop."},
              "plural": {**_STR, "description": "Display name of the list, e.g. Lost Laptops."},
              "fields": {"type": "array", "items": {"type": "object"},
                         "description": "[{name, type[, picklist][, required][, label]}]; picklist is a "
                                        "list of values (created) or the name of an existing picklist"},
              "roles": {**_STRS, "description": "Names of existing roles that get access to the module (list_roles shows them; default: Full App Permissions)."},
              "probe_record": {"type": "object",
                               "description": "Field values for the test record that proves create works (default: built from the fields)."},
              "check_only": {"type": "boolean",
                             "description": "Write nothing: say whether the caller can use the module and what is missing."},
              "stage_only": {"type": "boolean", "description": "Stage the schema only: no publish, no role grant, no probe."},
              "publish_only": {"type": "boolean", "description": "Publish the staged schema changes (no module needed)."},
              "grant_to": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                           "description": "stage_only: role name(s) granted full CRUD on the staged module."},
              "options": {"type": "object", "description": "stage_only: extra module options (ownable, taggable, ...)."},
              "picklists": {"type": "object",
                            "description": "{picklist name: [values]}: creates each picklist that does not exist "
                                           "yet (an existing one is left as it is) so the fields can bind to it."},
              "timeout": {"type": "number",
                          "description": "Seconds to wait for the publish (default 600; the call may take "
                                         "that plus a settle)."},
              "poll_interval": {"type": "number", "description": "publish_only: poll cadence in seconds (default 10)."},
              "precheck": {"type": "boolean", "description": "publish_only: validate the playbooks before publishing (default true)."}}),
        _provision_module_tool,
        mutating=True,
        # publish_only commits every staged change, staged deletes included: destructive on that call
        destructive_when=lambda args: args.get("publish_only") is True,
        workflow=True,
        aliases=("create_module", "publish_module_changes", "publish"),
        legacy_args={
            "create_module": _legacy(stage_only=True),
            "publish_module_changes": _legacy(publish_only=True),
            "publish": _legacy(publish_only=True),
        },
    ),
    ToolSpec(
        "share_to_soarshelf",
        "Share one item from a FortiSOAR box to soarshelf, the public community site, in one call. type is "
        "playbook (a playbook collection), solution-pack, connector or widget. Give the item by name (or uuid) "
        "on the box (the call's box; with several boxes, pass instance as for any tool), or by path to a local export or connector/widget source folder. "
        "It pre-checks the item with soarshelf's own pipeline (the scrub for hosts, credentials and dates, the "
        "official-copy and provenance checks, the meta rules and the trust tier) and reports every finding with "
        "its evidence. A REJECT stops it. dry_run=true (the default) stops after the pre-check and shows the pull "
        "request it would open. dry_run=false opens that pull request from the user's GitHub fork (gh must be "
        "signed in); without gh it writes a zip with the cleaned item and the upload steps (the site's upload "
        "page needs a GitHub sign-in in the browser). rights_confirmed=true is required: the user must confirm they "
        "may share the item. test=true imports and runs the item on the box first (playbooks and packs) and "
        "records the result in the item. Nothing is pushed to soarshelf's main.",
        _obj({"type": {**_STR, "enum": list(TYPES_FOR_TOOL),
                       "description": "playbook (a playbook collection) | solution-pack | connector | widget."},
              "name": {**_STR, "description": "The item's name on the box (a collection name, pack name, connector "
                       "machine name, or widget name)."},
              "uuid": {**_STR, "description": "The item's uuid on the box (a collection or widget)."},
              "path": {**_STR, "description": "A local file (playbook .json, pack .zip, connector/widget .tgz) or, for a "
                       "connector or widget, its source folder. Instead of name/uuid."},
              "title": {**_STR, "description": "Listing title (what it does, not a product name); default the item's name."},
              "summary": {**_STR, "description": "One line, up to 160 characters."},
              "description": {**_STR, "description": "Markdown: what it does, what to tune, where to get its connectors."},
              "use_cases": {**_STRS, "description": "soarshelf use-case ids (triage, enrichment, phishing, containment, "
                            "vulnerability, identity, case-management, ingestion, notification, reporting, utility)."},
              "tags": {**_STRS, "description": "Search words shown on the item's soarshelf page."},
              "version": {**_STR, "description": "Version to publish; a re-upload of an item you own must go up."},
              "min_version": {**_STR, "description": "Minimum FortiSOAR version, e.g. 7.6.0."},
              "changes": {**_STR, "description": "What changed (for an update)."},
              "source": {**_STR, "description": "Source repository URL (a connector's code)."},
              "rights_confirmed": {"type": "boolean",
                                   "description": "The user confirms they have the right to share this item. Required to submit."},
              "dry_run": {"type": "boolean", "description": "Stop after the pre-check and show the pull request (default true)."},
              "test": {"type": "boolean", "description": "Import and run the item on the box first (playbooks and packs)."},
              "test_playbooks": {**_STRS, "description": "Playbooks to run to completion in the live test."},
              "output_dir": {**_STR, "description": "Where the cleaned item and any zip are written (default under "
                             "~/.cache/fsr-agentic-toolkit/share-to-soarshelf)."},
              "solution_packs": {"type": "array", "description": "Official Content Hub solution packs the item calls "
                                 "into, written as meta.yaml solution_packs. soarshelf covers a reference to one of "
                                 "their playbooks and asks users to install the pack first.",
                                 "items": {"type": "object", "properties": {
                                     "name": {**_STR, "description": "The pack's name on the Content Hub."},
                                     "min_version": {**_STR, "description": "The lowest pack version, e.g. 1.2.0."}},
                                     "required": ["name", "min_version"]}},
              "official_forks": {"type": "array", "description": "Playbooks that deliberately copy an official playbook, "
                                 "written as meta.yaml official_fork. Each excuses that playbook from the 'Matches an "
                                 "official playbook' REJECT; soarshelf shows the reason. Maintainers use this.",
                                 "items": {"type": "object", "properties": {
                                     "playbook": {**_STR, "description": "This item's playbook name."},
                                     "of": {**_STR, "description": "The official playbook's name in the pack."},
                                     "reason": {**_STR, "description": "What changed and why."}},
                                     "required": ["playbook", "of", "reason"]}}}, ["type"]),
        _share_to_soarshelf,
        mutating=True,
        workflow=True,
    ),
    ToolSpec(
        "repair_playbook",
        "Fix a playbook from a debug_playbook_run diagnosis: pass the debug_playbook_run result id as follow_up "
        "and the YAML. Mechanical fixes are applied and re-validated (data.yaml); the rest are "
        "listed for a hand edit. Publishing the fix is a separate call.",
        _obj({"follow_up": {**_STR, "description": "The id of the debug_playbook_run result to fix from."},
              "yaml_text": {**_STR, "description": "The playbook's current YAML (get_playbook_yaml returns it)."}},
             ["follow_up", "yaml_text"]),
        _wf(_repair_playbook),
        workflow=True,
    ),
    ToolSpec(
        "investigate_alert",
        "Gather an alert's evidence: read the record, pull its indicators, and list the connector "
        "lookups configured here and the registered MCP tools that fit each indicator (as next calls, "
        "with gaps named). It does not judge. "
        "For FortiSOAR's own native AI investigation use run_fortiai_investigation.",
        _obj({"iri": {**_STR, "description": "The alert IRI, /api/3/alerts/<uuid>."}}, ["iri"]),
        _investigate_alert,
        workflow=True,
    ),
    ToolSpec(
        "build_playbook",
        "Orient on the modules a playbook touches, then check the playbook YAML with "
        "verify_playbook and hand back the next calls (publish, then verify_write on a test "
        "record). Without yaml_text it returns the facts to write the playbook from.",
        _obj({"goal": {**_STR, "description": "What the playbook should do, in plain words."},
              "yaml_text": {**_STR, "description": "The playbook YAML to check. Leave out to get the facts to write it from."},
              "modules": {**_STRS, "description": "Modules the playbook reads or writes, e.g. [\"alerts\"]."}}, ["goal"]),
        _wf(_build_playbook),
        workflow=True,
    ),
    ToolSpec(
        "build_connector",
        "Statically validate a FortiSOAR connector directory and say what to fix next. Reads the "
        "folder only: it runs the domain gates (info.json shape, dispatch coverage, imports, class "
        "structure, code safety/robustness) and returns each blocking issue plus the next call; "
        "re-run it after each edit. For a new connector, call scaffold_connector first (it writes "
        "the skeleton), then this. To deploy, call install_connector(path=<this directory>): "
        "it packs the folder and installs it. Then setup_connector, because an "
        "installed connector without a configuration cannot healthcheck or run. Needs no box until deploy.",
        _obj({"directory": {**_STR, "description": "Connector directory to check."}},
             ["directory"]),
        _wf(_build_connector),
        workflow=True,
    ),
    ToolSpec(
        "run_playbook_yaml",
        "Run a playbook from its YAML in ONE call: compile + grounded gate, publish, trigger, "
        "wait, and read back every step's result. Do NOT chain compile_playbook_yaml, "
        "publish_playbook, schedule_playbook, trigger_schedule_now and get_playbook_run(wait=true) by "
        "hand. A failed gate deploys nothing; a failed run comes back with its diagnosis "
        "(debug_playbook_run) attached. cleanup=true deletes the collection and playbooks THIS "
        "call created (never ones that already existed), for throwaway probes. For a playbook "
        "with a manual_input/approval gate pass answers={<prompt title or variable>: <value>}; "
        "for a record-scoped trigger pass record_uuid + module.",
        _obj({"yaml_text": {**_STR, "description": "The playbook collection YAML source."},
              "playbook": {**_STR, "description": "Which playbook to run when the YAML holds several."},
              "inputs": {"type": "object",
                         "description": "Values for the playbook's declared inputs. Each one is sent both as "
                                        "vars.inputs.<name> and as a trigger value, so read it as "
                                        "vars.input.params.<name> (the form the Execute dialog and a parent "
                                        "playbook's call also fill)."},
              "env": {"type": "object",
                      "description": "Top-level trigger values; fills vars.input.params for a "
                                     "start step that declares inputVariables."},
              "record_uuid": {**_STR, "description": "The record to run on, for a playbook with a record trigger."},
              "module": {**_STR, "description": "Module of record_uuid, e.g. alerts."},
              "answers": {"type": "object",
                          "description": "Replies for manual input or approval steps: {prompt title or variable: value}."},
              "timeout": {"type": "number", "description": "Seconds to wait for the run (default 120)."},
              "overwrite_changed": {"type": "boolean",
                                    "description": "Discard live UI-edited steps the YAML lacks."},
              "cleanup": {"type": "boolean",
                          "description": "Afterwards delete the collection and playbooks this call created (default false)."}},
             ["yaml_text"]),
        _wf(_run_playbook_yaml),
        mutating=True,
        workflow=True,
    ),
    ToolSpec(
        "setup_connector",
        "Configure a connector in ONE call: (install it), save a named configuration, and "
        "healthcheck it. SECRETS NEVER GO THROUGH YOU: put plain values (server URL, port, "
        "verify_ssl) in `fields`, and for each password/API-key field give a REFERENCE in "
        "`secrets`, e.g. secrets={'api_key': {'env': 'FSR_SECRET_VIRUSTOTAL__API_KEY'}}. The operator sets "
        "that variable where the MCP server runs; this tool reads it and sends it straight to "
        "FortiSOAR. A literal value for a secret field is refused. Only variables named "
        "FSR_SECRET_<CONNECTOR>__* resolve, and only for that connector; {'file': '<connector>/<name>'} "
        "reads a file inside $FSR_SECRETS_DIR. The "
        "result names where each secret came from and never contains it. delete=true removes the named "
        "configuration and its credentials instead; the connector stays installed. check_only=true "
        "validates the fields and resolves the references without writing. install=true "
        "installs from Content Hub when the connector is missing (it runs third-party code on the box, so say so "
        "first). A configuration with the "
        "same config_name is overwritten, and the result says so (exist_ok=false refuses instead). config_id "
        "updates that configuration in place. get_default=true returns the connector's default configuration "
        "(the template to edit before saving). default_only=true makes an existing configuration (config_id or "
        "config_name) the default and changes nothing else.",
        _obj({"connector": {**_STR, "description": "Connector machine name, e.g. virustotal."},
              "config_name": {**_STR, "description": "Name of this configuration (default 'Default')."},
              "config_id": {**_STR, "description": "The existing configuration to update or promote, by id."},
              "fields": {"type": "object", "description": "Plain, NON-secret values by field name."},
              "secrets": {"type": "object",
                          "description": "Secret fields by name, each a reference: "
                                         "{'env': 'FSR_SECRET_<CONNECTOR>__<FIELD>'} or {'file': '<name>'}. Never a value."},
              "version": {**_STR, "description": "Connector version to configure or install (leave out for the installed one)."},
              "make_default": {"type": "boolean", "description": "Make this configuration the connector's default."},
              "agent": {**_STR, "description": "Save on a remote agent (its uuid); omit for the hub."},
              "exist_ok": {"type": "boolean", "description": "A configuration with this name exists: overwrite it (default true); false refuses."},
              "autofill": {"type": "boolean", "description": "Fill schema-defaulted fields the save omits (default true)."},
              "validate": {"type": "boolean", "description": "Validate the save against the schema (default true)."},
              "get_default": {"type": "boolean", "description": "Return the default configuration template instead of saving."},
              "default_only": {"type": "boolean", "description": "Promote an existing configuration to default; nothing else changes."},
              "install": {"type": "boolean", "description": "Install from Content Hub if missing (runs third-party code on the box)."},
              "check_only": {"type": "boolean", "description": "Validate and resolve; write nothing."},
              "healthcheck": {"type": "boolean", "description": "Check reachability after saving (default true)."},
              "delete": {"type": "boolean",
                         "description": "Delete the configuration named config_name (its saved credentials go with it) "
                                        "instead of saving one. The connector stays installed."}},
             ["connector"]),
        _setup_connector_tool,
        mutating=True,
        destructive_when=lambda args: args.get("delete") is True,
        workflow=True,
        aliases=("create_connector_configuration", "update_connector_configuration",
                 "upsert_connector_configuration", "validate_connector_config",
                 "get_default_connector_config", "default_connector_config", "set_default_connector_config"),
        legacy_args={
            "create_connector_configuration": _legacy({"config": "fields", "name": "config_name",
                                                       "default": "make_default"}, defaults={"exist_ok": False}),
            "update_connector_configuration": _legacy({"config": "fields", "name": "config_name",
                                                       "default": "make_default"}),
            "upsert_connector_configuration": _legacy({"config": "fields", "name": "config_name",
                                                       "default": "make_default"}, defaults={"exist_ok": True}),
            "validate_connector_config": _legacy({"config": "fields"}, check_only=True),
            "get_default_connector_config": _legacy(get_default=True),
            "default_connector_config": _legacy(get_default=True),
            "set_default_connector_config": _legacy({"name": "config_name"}, default_only=True),
        },
    ),
)

assert {s.name for s in WORKFLOW_SPECS} == set(WORKFLOW_TIERS)
assert all((WORKFLOW_TIERS[s.name] >= 3) == s.destructive for s in WORKFLOW_SPECS)


def register_into_framework(*, offer_to_model: bool = False) -> None:
    """Register the workflows into fsr_playbooks' in-product registry (the SOC
    assistant's dispatch, tiers and approval cards). Withheld from the model's
    tool list unless ``offer_to_model``; dispatchable either way. Idempotent."""
    import inspect

    from fsr_playbooks.llm import tools as fw

    for spec in WORKFLOW_SPECS:
        tier = WORKFLOW_TIERS[spec.name]
        fw.TOOL_TIERS[spec.name] = tier
        if spec.name not in fw.SAFE_TOOLS:
            fw.SAFE_TOOLS.append(spec.name)

        def fn(_spec: ToolSpec = spec, **kwargs: Any) -> dict[str, Any]:
            return _spec.handler(None, **kwargs)

        fn.__doc__ = inspect.cleandoc(spec.description)
        # The framework's arg gate SKIPS unknown-key rejection for any **kwargs
        # fn (fsr_playbooks.llm.arg_gate: a VAR_KEYWORD signature reads as
        # "accepts anything"), so a bare handler wrapper would let the model send
        # junk keys straight through -- the connector's registry contract sweep
        # (test_tool_sweep, invariant V) rightly fails such a tool. Advertise the
        # input_schema's own keys as an explicit KEYWORD_ONLY signature: the gate
        # then enforces unknown-key / required / type checks against the schema,
        # while the real call still dispatches through **kwargs unchanged.
        props = (spec.input_schema or {}).get("properties") or {}
        fn.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            [inspect.Parameter(k, inspect.Parameter.KEYWORD_ONLY, default=None)
             for k in props])
        fw.REGISTRY[spec.name] = fw.ToolSpec(
            name=spec.name, description=spec.description, input_schema=spec.input_schema,
            fn=fn, tier=tier, confirm_mode="approve" if tier >= 2 else "auto")
    fw.withhold_from_model(WORKFLOW_TOOLS, withheld=not offer_to_model)
