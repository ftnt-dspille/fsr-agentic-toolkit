"""debug_run: why a playbook run did what it did.

Resolves the run (playbook name -> its latest failed run, or a run pk/task id),
reads the runtime failure (failing step + error) through the one run-failure
implementation, re-renders every Jinja block of the playbook against the run's
own vars, and returns findings that cite the run and the steps. The first render
failure upstream of the failing step is reported as the likely root cause; the
runtime error is the symptom.
"""
from __future__ import annotations

import re
from typing import Any

from fsr_playbooks.mcp_server import _shared
from fsr_playbooks.run_failure import failure_of

from .log_config import diagnose_into, outputs_report, run_has_no_step_text
from .rerender import render_run
from .result import WorkflowResult, WorkflowRun
from .run_view import (
    classify_error,
    connector_of,
    output_status_code,
    run_summary,
    status_kind,
    step_error,
)
from .time_window import zero_row_time_window_steps

# Diagnostic codes from diagnose_yaml_against_pb_execution that mean a template
# did not produce a value.
_BAD_RENDER = frozenset({"render_error", "render_threw", "empty_render", "step_missing",
                         "attribute_missing", "method_object"})

# Diagnosis codes that mean "a failed run exists but the library could not
# decompile/enrich it" (its decompiler lives in the dev `tooling/` tree, absent
# from the published library). These -- and only these -- warrant reading the
# failure straight off the run record by name. Terminal codes like
# `no_failed_runs` mean there is nothing to debug and must block.
# `no_failed_run_provider`: the MCP server never registers fsr_playbooks' by-name
# run lookup, so "debug the 'X' playbook" blocked and the agent had to find the pk
# itself (live: FortiAgent on 0.3.1). The by-name read below needs no provider.
_DECOMPILE_UNUSABLE_CODES = frozenset({"decompile_import_failed", "decompile_failed",
                                       "no_failed_run_provider"})


#: Empty renders listed as findings per run (the rest are counted, not listed).
_EMPTY_RENDER_FINDINGS = 5

_DOUBLE_IRI = re.compile(r"/api/3/[A-Za-z0-9_]+/+/?api/3/")
_STEP_REF = re.compile(r"vars\.steps\.([A-Za-z0-9_]+)")


def _connector_ops_by_key(yaml_text: str | None) -> dict[str, tuple[str, str]]:
    """Map each step's jinja key (name, spaces->underscores) to its
    (connector, operation), for connector steps only. Empty on any failure."""
    if not yaml_text:
        return {}
    try:
        import yaml
        doc = yaml.safe_load(yaml_text) or {}
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, tuple[str, str]] = {}
    for pb in (doc.get("playbooks") or []):
        for s in (pb.get("steps") or []):
            if s.get("type") in ("connector", "connector_op"):
                conn, op = s.get("connector"), s.get("operation")
                if conn and op:
                    out[str(s.get("name", "")).strip().replace(" ", "_")] = (conn, op)
    return out


def _reference_fix(template: object, by_key: dict[str, tuple[str, str]]) -> dict | None:
    """If a failing template reads a connector step's output, the grounded,
    resolvable paths for that op (so the fix rides along with the diagnosis)."""
    if not isinstance(template, str) or not by_key:
        return None
    for key in _STEP_REF.findall(template):
        if key in by_key:
            connector, op = by_key[key]
            try:
                from fsr_playbooks.output_shape import grounded_help
                help_ = grounded_help(connector, op, step_name=key)
            except Exception:  # noqa: BLE001
                return None
            if help_.get("grounded") and help_.get("suggested_references"):
                return {"step": key, "connector": connector, "operation": op,
                        "paths": [r["path"] for r in help_["suggested_references"][:4]]}
    return None


def _safe_grounded_help(connector: str, op: str, step_name: str) -> dict:
    """grounded_help for an op, or {} if the oracle is unavailable or errors."""
    try:
        from fsr_playbooks.output_shape import grounded_help
        return grounded_help(connector, op, step_name=step_name) or {}
    except Exception:  # noqa: BLE001 -- best effort; never raise out of a diagnosis
        return {}


_PREFIXED_JINJA = re.compile(r"/api/3/[A-Za-z0-9_]+/\{\{")


def _prefixed_templates(yaml_text: str, step_name: str) -> list[str]:
    """String arguments of ``step_name`` that put /api/3/<module>/ in front of Jinja."""
    import yaml

    try:
        doc = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError:
        return []
    found: list[str] = []

    def walk(v: Any) -> None:
        if isinstance(v, str) and _PREFIXED_JINJA.search(v):
            found.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    for pb in doc.get("playbooks") or []:
        for step in pb.get("steps") or []:
            if isinstance(step, dict) and step.get("name") == step_name:
                walk({k: v for k, v in step.items() if k not in ("name", "type", "next")})
    return found


def _static_prerun_findings(run, yaml_text: str) -> int:
    """Diagnose a playbook that has not run yet, from the grounded oracle, with no run to read.

    Two sources: the gate's required_fixes (a step-output reference that would
    render empty at run time -- precise when the library is current), and the
    resolvable paths for every connector output the playbook references (works from
    the grounded store alone). Returns how many findings were added."""
    produced = 0
    try:
        from fsr_playbooks.mcp_server.tools_verify import verify_playbook
        fixes = [f for f in (verify_playbook(yaml_text).get("required_fixes") or [])
                 if isinstance(f, dict)]
    except Exception:  # noqa: BLE001 -- optional/older library; fall back to path help
        fixes = []
    for fx in fixes[:10]:
        ev = run.evidence("playbook", str(fx.get("step") or "playbook"),
                          str(fx.get("message") or "")[:300])
        run.finding(str(fx.get("message") or fx), [ev], "high")
        produced += 1
    by_key = _connector_ops_by_key(yaml_text)
    for key in dict.fromkeys(_STEP_REF.findall(yaml_text)):  # referenced, order-stable, unique
        if key not in by_key:
            continue
        connector, op = by_key[key]
        help_ = _safe_grounded_help(connector, op, key)
        if help_.get("grounded") and help_.get("suggested_references"):
            paths = [r["path"] for r in help_["suggested_references"][:4]]
            ev = run.evidence("step", key, f"{connector}.{op} grounded output shape")
            run.finding(f"{key!r} is {connector}.{op}; its output resolves at: "
                        f"{', '.join(paths)}", [ev], "medium")
            produced += 1
    return produced


def _add_fix(run, step: object, template: object, evidence: list[str]) -> None:
    """Attach a machine-applicable edit, so repair_playbook applies it rather than
    re-parsing the finding's prose."""
    if not isinstance(template, str):
        return
    from .repair import _PREFIX_BEFORE_JINJA
    new = _PREFIX_BEFORE_JINJA.sub("", template, count=1)
    if new != template:
        run.data.setdefault("fixes", []).append(
            {"kind": "replace", "step": str(step), "old": template, "new": new,
             "label": "Fixed the doubled IRI", "evidence": evidence,
             "why": "dropped the /api/3/<module>/ prefix; the value is already a full IRI"})


def _implicated(rendered: Any, error: str | None) -> bool:
    """A rendered argument value that shows up inside the runtime error (a URL,
    an id) is the argument the failing call was built from."""
    if not error or not isinstance(rendered, str):
        return False
    val = rendered.strip()
    return len(val) >= 8 and val in error


def _diagnose(playbook_or_id: str, yaml_text: str | None) -> dict[str, Any]:
    from fsr_playbooks.mcp_server.tools_recipe import why_did_playbook_fail
    return why_did_playbook_fail(playbook_or_id, yaml_text=yaml_text)


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _pk_of(run: Any) -> str | None:
    pk = run.get("pk") if hasattr(run, "get") else None
    if pk is None:
        pk = getattr(run, "pk", None)
    return str(pk) if pk not in (None, "") else None


def _resolve_target(playbook_or_id: str) -> tuple[str, dict[str, Any]]:
    """A run to debug: a run pk or task id stays as given; a playbook NAME resolves to its
    latest FAILED run, else its latest run. Without a live client the input passes through
    unchanged (the library then resolves it, or reports why it cannot)."""
    if not playbook_or_id or playbook_or_id.isdigit() or _UUID.fullmatch(playbook_or_id):
        return playbook_or_id, {}
    client = _shared._live_client()
    if client is None:
        return playbook_or_id, {}
    try:
        runs = list(client.playbooks.execution_history(playbook=playbook_or_id, limit=20))
    except Exception:  # noqa: BLE001 -- resolution is a convenience; the library reports what it can
        return playbook_or_id, {}
    if not runs:
        return playbook_or_id, {"no_runs": True, "playbook": playbook_or_id}
    failed = [r for r in runs if status_kind(_field(r, "status")) == "failed"]
    pick = failed[0] if failed else runs[0]
    pk = _pk_of(pick)
    if not pk:
        return playbook_or_id, {}
    return pk, {"playbook": playbook_or_id, "chosen_run": pk,
                "chosen": "latest failed run" if failed else "latest run",
                "run_status": _field(pick, "status")}


def _field(obj: Any, name: str) -> Any:
    return obj.get(name) if hasattr(obj, "get") else getattr(obj, name, None)


def _run_view(pk: str) -> dict[str, Any]:
    """The run read once with its per-step outputs; ``{}`` when it cannot be read."""
    client = _shared._live_client()
    if client is None or not str(pk).isdigit():
        return {}
    try:
        full = client.playbooks.get_execution(str(pk), step_detail=True)
    except Exception:  # noqa: BLE001 -- the diagnosis works from whatever the run record gave
        return {}
    return run_summary(full)


def _failure_by_name(playbook_or_id: str) -> dict[str, Any] | None:
    """Read a run's failure straight off the run record, by run id or playbook name.

    The library's by-name path renders the playbook's Jinja against the run,
    which means decompiling the live playbook -- and that decompiler lives in the
    dev `tooling/` tree, not the published library, so a name lookup there can
    come back `decompile_import_failed` (No module named 'cli'). The Jinja
    re-render is a bonus; the core diagnosis (failing step + error) comes straight
    off the run record via the client we already hold, so fall back to that rather
    than surface an import error to the analyst.
    """
    if not playbook_or_id:
        return None
    client = _shared._live_client()
    if client is None:
        return None
    # A run id reads that run; a name reads the playbook's latest run.
    key = {"pk": playbook_or_id} if playbook_or_id.isdigit() else {"playbook": playbook_or_id}
    try:
        return failure_of(getattr(client, "playbooks", None), **key)
    except Exception:  # noqa: BLE001 -- best effort; never raise out of a fallback
        return None


def _connector_route(conn: dict[str, str], cls: str, step: str, code: int | None) -> dict[str, Any]:
    return {"connector": conn, "class": cls, "step": step, "code": code}


def _classify_output(code: int | None, text: str | None) -> str | None:
    """The connector error class for a step: an HTTP 401/403 is auth; otherwise the text decides."""
    if code in (401, 403):
        return "auth"
    return classify_error(text)


_ROUTE_WHAT = {"auth": "authentication (the service refused the credentials)",
               "unreachable": "reachability (the host did not answer: DNS, timeout or refused)",
               "config": "configuration (the connector, or its configuration, is missing)"}


def _route_connector(run: WorkflowRun, route: dict[str, Any], run_ev: str) -> None:
    """A connector error is answered by the connector tools, never by editing the playbook."""
    conn = route["connector"]
    ev = run.evidence("step", str(route["step"]),
                      f"{conn['connector']}.{conn['operation']} error class={route['class']}"
                      + (f" HTTP {route['code']}" if route.get("code") else ""))
    run.finding(f"The step {route['step']!r} is a connector call ({conn['connector']}."
                f"{conn['operation']}) and its failure is a connector {_ROUTE_WHAT[route['class']]} "
                "problem, not a playbook problem", [ev, run_ev], "high")
    name = conn["connector"]
    cfg = conn.get("config")
    if route["class"] == "config":
        run.next(f"setup_connector(connector={name!r})",
                 "the connector or its configuration is missing: install and configure it", 2)
        run.next(f"healthcheck_connector(connector={name!r})", "confirm it answers after setup", 1)
        return
    args = f"connector={name!r}" + (f", config={cfg!r}" if cfg else "")
    run.next(f"healthcheck_connector({args})",
             "check the configuration reaches the service before touching the playbook", 1)
    run.next(f"setup_connector(connector={name!r}, config_id=<uuid>)",
             "fix the credentials or the host in the configuration (never the playbook)", 2)


def _pending_text(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    first = rows[0]
    who = first.get("assigned") or "unassigned"
    return f" (input id {first.get('input_id')}, assigned to {who})" + (f": {first.get('title')}" if first.get("title") else "")


def _static_pending(run_pk: str) -> list[dict[str, Any]]:
    from ..verbs.diagnosis_tools import pending_inputs

    client = _shared._live_client()
    if client is None:
        return []
    try:
        return pending_inputs(client, run_pk=run_pk)
    except Exception:  # noqa: BLE001 -- the finding still names the awaited step without the input id
        return []


def debug_run(playbook_or_id: str, yaml_text: str | None = None) -> WorkflowResult:
    run = WorkflowRun("debug_playbook_run")
    target, resolved = _resolve_target(playbook_or_id)
    if resolved.get("no_runs") and not yaml_text:
        run.unknown(f"playbook {playbook_or_id!r} has no runs (or no playbook has that exact name: check it with "
                    f"find_records on module workflows), so there is no run to debug")
        run.next("run_playbook(playbook=...)", "start a run, then debug it by its pk", 2)
        return run.result("blocked")
    raw = _diagnose(target, yaml_text)
    unusable = not isinstance(raw, dict) or (raw.get("ok") is False and not raw.get("pb_execution"))
    code = raw.get("code") if isinstance(raw, dict) else None
    # Only read the failure off the run record when the library could not
    # DECOMPILE/enrich the run -- its decompiler is unshipped (No module named
    # 'cli'). A clean "no failed run" / "not found" means there is genuinely
    # nothing to debug: it must block, not trigger a by-name scrape that could
    # latch onto some other run (env-dependent, so it hid in hermetic CI).
    if unusable and (code in _DECOMPILE_UNUSABLE_CODES or not isinstance(raw, dict)):
        rf = _failure_by_name(target)
        if rf and (rf.get("failing_step") or rf.get("error_message")):
            raw = {"ok": True, "pb_execution": str(rf.get("pk") or ""),
                   "playbook_name": playbook_or_id, "run_status": rf.get("status"),
                   "failing_step": rf.get("failing_step"),
                   "error_message": rf.get("error_message"),
                   "step_diagnostics": [], "hints": []}
            unusable = False
    if unusable and target.isdigit():
        # A finished or still-running run has no failure to name: read its status, so it is
        # reported as what it is instead of as "no cause found".
        view = _run_view(target)
        if view.get("status"):
            raw = {"ok": True, "pb_execution": target, "playbook_name": resolved.get("playbook") or playbook_or_id,
                   "run_status": view.get("status"), "failing_step": None, "error_message": None,
                   "step_diagnostics": [], "hints": []}
            unusable = False
    if unusable:
        # No run to read (author-first flow: the playbook was never run). Don't just
        # block -- diagnose statically from the grounded oracle when we have the
        # YAML, so debug_run is useful BEFORE the first run, not only after a
        # failure. This is the same analysis the gate runs; surfacing it here
        # means debug_run works whichever way the agent arrives.
        if yaml_text and _static_prerun_findings(run, yaml_text):
            run.data["mode"] = "static_prerun"
            run.next(f"repair_playbook(follow_up='{run.id}')",
                     "fix the reference(s) above, then re-check the playbook", 1)
            run.next("run the playbook, then debug_playbook_run by its run pk",
                     "to catch failures only a real run can show (connector/platform)", 1)
            return run.result("partial")
        msg = (raw or {}).get("message") or (raw or {}).get("error") or "could not resolve the run"
        run.unknown(f"{(raw or {}).get('code') or 'unresolved'}: {msg}")
        run.next("list_playbook_runs(playbook=...)", "find the run to debug by pk", 1)
        return run.result("blocked")

    pk = str(raw.get("pb_execution") or "")
    view = _run_view(pk)
    # No decompiled YAML (the library's render diagnostics are absent): re-render the playbook's arguments from
    # its definition JSON against the run's own recorded context, on the box. Runs that kept no outputs render
    # nothing and are explained by the box's log settings below.
    client = _shared._live_client()
    rerender: dict[str, Any] | None = None
    if pk.isdigit() and not raw.get("step_diagnostics") and client is not None:
        rerender = render_run(client, pk)
        if rerender.get("ok") and rerender.get("outputs_kept"):
            raw["step_diagnostics"] = rerender.get("step_diagnostics") or []
            raw["hints"] = [*(raw.get("hints") or []), *(rerender.get("hints") or [])]
    status = view.get("status") or raw.get("run_status")
    kind = status_kind(status)
    failing_step = raw.get("failing_step")
    error = raw.get("error_message")
    if not (failing_step or error) and pk.isdigit():
        # A run-id input skips the by-name enrichment; read the run itself.
        client = _shared._live_client()
        rf = failure_of(getattr(client, "playbooks", None), pk=pk)
        if rf:
            failing_step = failing_step or rf["failing_step"]
            error = error or rf["error_message"]
            status = status or rf["status"]
            kind = status_kind(status)
    steps = view.get("steps") or []
    if kind == "finished" and not failing_step:
        error = None  # a finished run's top-level result text is not a failure (the box keeps old error text there)
    run.data.update({"pb_execution": pk, "playbook": raw.get("playbook_name"),
                     "run_status": status, "steps": view.get("digest") or []})
    if rerender is not None and rerender.get("ok") and rerender.get("summary"):
        run.data["render"] = rerender["summary"]
    if resolved.get("chosen"):
        run.data["resolved"] = {k: v for k, v in resolved.items() if k != "chosen_run"}

    run_ev = run.evidence("run", pk or target,
                          f"status={status}" + (f"; error={error}" if error else ""))
    step_ev: str | None = None
    failing_rec = next((s for s in steps if s.get("name") == failing_step), None) if failing_step else None
    if failing_step:
        step_ev = run.evidence("step", str(failing_step), str(error or "")[:400])
        run.finding(f"The run failed at step {failing_step!r}"
                    + (f": {error}" if error else ""), [run_ev, step_ev], "high")
    elif kind == "failed":
        run.finding(f"The run ended {status} without naming a failing step",
                    [run_ev], "medium")
    elif kind == "finished":
        run.finding(f"The run finished ({len(steps)} steps); no step is marked failed",
                    [run_ev], "high")
    elif kind == "awaiting":
        waiting = next((s for s in steps if status_kind(s.get("status")) == "awaiting"), None)
        where = str(waiting.get("name")) if waiting else "a manual input step"
        rows = _static_pending(pk)
        ev = run.evidence("step", where, f"status={waiting.get('status') if waiting else status}")
        run.finding(f"The run is awaiting input at step {where!r}" + _pending_text(rows), [run_ev, ev], "high")
        run.data["pending_inputs"] = rows
        if rows:
            run.next(f"answer_input(input_id={rows[0].get('input_id')}, option=<label or index>)",
                     "answer the waiting input (after the user says which option)", 3)
        run.next(f"list_pending_inputs(run={pk!r})", "see the prompt's options and assignee", 1)
    elif kind == "running":
        run.unknown(f"the run is still {status}: it has not finished, so there is no failure to read yet")
    # A green run whose connector read a time window and got 0 rows: name the window as the suspect.
    for suspect in zero_row_time_window_steps(yaml_text, steps):
        run.unknown(suspect)

    connector_route: dict[str, Any] | None = None
    # A connector call that "succeeded" with a 401 in its output (return_on_error keeps the run going).
    for step in steps:
        if status_kind(step.get("status")) != "finished":
            continue
        code_out = output_status_code(step)
        if code_out is None:
            continue
        ev = run.evidence("step", str(step.get("name")),
                          f"status finished; output HTTP {code_out}: {str(step.get('result'))[:200]}")
        run.finding(f"The step {step.get('name')!r} finished, but its output reports HTTP {code_out}: the call "
                    "failed and the run went on (return_on_error)", [ev, run_ev], "high")
        conn = connector_of(step)
        cls = _classify_output(code_out, step_error(step))
        if conn and cls and connector_route is None:
            connector_route = _connector_route(conn, cls, str(step.get("name")), code_out)

    if failing_step:
        conn = connector_of(failing_rec) if failing_rec else None
        if conn is None and yaml_text:
            by_key = _connector_ops_by_key(yaml_text)
            hit = by_key.get(str(failing_step).strip().replace(" ", "_"))
            if hit:
                conn = {"connector": hit[0], "operation": hit[1]}
        text = error or (step_error(failing_rec) if failing_rec else None)
        cls = _classify_output(output_status_code(failing_rec) if failing_rec else None, text)
        if conn and cls:
            connector_route = _connector_route(conn, cls, str(failing_step), output_status_code(failing_rec or {}))
    if connector_route:
        _route_connector(run, connector_route, run_ev)
    elif failing_step:
        # A playbook's own write to a module refused with 403: the playbook engine's role has no grant there.
        from . import access as A

        denied = A.denied_module(error or (step_error(failing_rec) if failing_rec else None))
        if denied:
            ev = run.evidence("step", str(failing_step), f"403 Access Denied on a write to /api/3/{denied}/")
            fix = A.PLAYBOOK_GRANT_FIX.format(module=denied)
            run.finding(f"The step {failing_step!r} was refused (403) writing to module {denied!r}: the playbook "
                        f"engine's role has no access to it. Fix: {fix}", [ev, run_ev], "high")
            run.next(fix, f"grant the playbook runtime role ({A.PLAYBOOK_RUNTIME_ROLE!r}) on {denied}, then "
                          "re-run the playbook", 3)

    by_key = _connector_ops_by_key(yaml_text)
    bad = [d for d in (raw.get("step_diagnostics") or [])
           if isinstance(d, dict) and d.get("code") in _BAD_RENDER]
    # A render that errors, misses a step or yields a method object is a defect; an empty render is often a
    # legitimate empty value (a skipped branch, an unset input), so empties are listed as capped low suspects.
    serious = [d for d in bad if d.get("code") != "empty_render"]
    empties = [d for d in bad if d.get("code") == "empty_render"]
    for i, d in enumerate(serious):
        ev = run.evidence("step", f"{d.get('step')}:{d.get('arg_path')}",
                          f"{d.get('code')}: {d.get('message') or d.get('rendered') or ''}"
                          f" | template {str(d.get('template'))[:200]}")
        cites = [ev] + ([step_ev] if step_ev else [])
        # The first bad render upstream of the failure is the likely cause (module docstring); a finished run's
        # bad renders are suspects.
        role = "suspect" if kind == "finished" else ("likely root cause" if i == 0 else "also wrong")
        run.finding(f"Step {d.get('step')!r} argument {d.get('arg_path')} does not render "
                    f"against the run's vars ({d.get('code')}): {role}", cites,
                    "high" if i == 0 and kind != "finished" else "medium")
        # If the template reads a connector step's output, ride the actual
        # resolvable paths along with the diagnosis -- the shape the compiler
        # can't infer but the grounded oracle measured from a real run.
        fix = _reference_fix(d.get("template"), by_key)
        if fix:
            run.finding(
                f"{fix['step']!r} is {fix['connector']}.{fix['operation']}; its output "
                f"resolves at: {', '.join(fix['paths'])}", [ev], "high")
    for d in empties[:_EMPTY_RENDER_FINDINGS]:
        ev = run.evidence("step", f"{d.get('step')}:{d.get('arg_path')}",
                          f"empty_render | template {str(d.get('template'))[:200]}")
        run.finding(f"Step {d.get('step')!r} argument {d.get('arg_path')} renders empty against the run's vars: "
                    "suspect (often a legitimate empty value; check the input it reads)",
                    [ev] + ([step_ev] if step_ev else []), "low")
        fix = _reference_fix(d.get("template"), by_key)
        if fix:
            run.finding(f"{fix['step']!r} is {fix['connector']}.{fix['operation']}; its output "
                        f"resolves at: {', '.join(fix['paths'])}", [ev], "high")
    if len(empties) > _EMPTY_RENDER_FINDINGS:
        run.finding(f"{len(empties) - _EMPTY_RENDER_FINDINGS} more arguments render empty; their values are in the "
                    "run data", [run_ev], "low")
    # Templates that rendered "fine" but produced the bad value the runtime error
    # names (live: an IRI pasted into a path that already had the module prefix,
    # giving /api/3/alerts//api/3/alerts/<uuid> and a 404).
    for d in raw.get("step_diagnostics") or []:
        if not isinstance(d, dict) or d.get("code") in _BAD_RENDER:
            continue
        rendered = d.get("rendered")
        doubled = isinstance(rendered, str) and bool(_DOUBLE_IRI.search(rendered))
        if not (doubled or _implicated(rendered, error)):
            continue
        ev = run.evidence("step", f"{d.get('step')}:{d.get('arg_path')}",
                          f"renders {str(rendered)[:200]!r} | template "
                          f"{str(d.get('template'))[:200]}")
        cites = [ev] + ([step_ev] if step_ev else [])
        if doubled:
            claim = (f"Step {d.get('step')!r} argument {d.get('arg_path')} builds a doubled "
                     f"IRI ({str(rendered)[:120]!r}): the template prefixes /api/3/<module>/ "
                     f"to a value that is already a full IRI; use the IRI as-is: likely root cause")
        else:
            claim = (f"Step {d.get('step')!r} argument {d.get('arg_path')} renders the exact "
                     f"value the failing call reports ({str(rendered)[:120]!r}): likely root cause")
        run.finding(claim, cites, "high")
        if doubled:
            _add_fix(run, d.get("step"), d.get("template"), cites)
        bad.append(d)
    # Without the library's render diagnostics (its run-env probes are unshipped), the
    # same doubled IRI is still provable from two facts: the failing call's own URL is
    # doubled, and the failing step's YAML prefixes /api/3/<module>/ to a Jinja value.
    if (failing_step and yaml_text and not any("doubled IRI" in f.claim for f in run._findings)
            and _DOUBLE_IRI.search(str(error or ""))):
        for template in _prefixed_templates(yaml_text, str(failing_step)):
            ev = run.evidence("step", f"{failing_step}:yaml", f"template {template}")
            run.finding(f"Step {failing_step!r} builds a doubled IRI: the template prefixes "
                        f"/api/3/<module>/ to a value that is already a full IRI, and the failing "
                        f"call's URL is doubled; use the IRI as-is: likely root cause",
                        [ev] + ([step_ev] if step_ev else []), "high")
            _add_fix(run, failing_step, template, [ev] + ([step_ev] if step_ev else []))
            break
    # A failed run with no step error or output: the box may not be storing step logs (workflow_log_config).
    # The settings are read only now, and only for this case (never on a run that already has a cause).
    hidden = False
    if kind == "failed" and not error and connector_route is None and not bad and run_has_no_step_text(steps):
        name = resolved.get("playbook") or raw.get("playbook_name") or (
            None if (pk.isdigit() or _UUID.fullmatch(playbook_or_id or "")) else playbook_or_id)
        hidden = diagnose_into(run, _shared._live_client(), playbook=name, yaml_text=yaml_text, run_ev=run_ev)
    # The run kept no step outputs (or only the failing step's): no render was possible. Name the box setting
    # that is off, when the settings show it is; a run with logging on and an empty step is not a logging fault.
    gap = rerender is not None and rerender.get("ok") and not rerender.get("outputs_kept")
    if gap and not hidden:
        rep = outputs_report(client, kind=kind, playbook=raw.get("playbook_name") or resolved.get("playbook"),
                             yaml_text=yaml_text)
        ev = run.evidence("op", "workflow_log_config", rep["cause"])
        run.unknown(f"no step output was recorded for this run, so the Jinja re-render could not run: {rep['cause']}")
        if rep.get("fix"):
            run.finding(rep["cause"], [ev, run_ev], "high")
            run.next(rep["fix"], "keep step outputs for runs that start after this change", 2)
            run.next("run_playbook(...), then debug_playbook_run on the new run's pk",
                     "a run started before the setting changed keeps no outputs", 1)
    elif rerender is not None and not rerender.get("ok"):
        run.unknown(f"the Jinja re-render could not run ({rerender.get('code')}): {rerender.get('message')}")
    for h in raw.get("hints") or []:
        run.finding(str(h), [run_ev], "medium")

    if kind == "failed" and not failing_step and not bad and connector_route is None and not hidden:
        run.unknown("neither the run record nor a Jinja re-render names a cause: the run failed without "
                    "naming a step, so the cause is inside a connector operation or the platform")
    if run._findings and connector_route is None and kind == "failed" and not hidden:
        run.next(f"repair_playbook(follow_up='{run.id}')",
                 "edit the step(s) named above, then verify", 1)
    return run.result()
