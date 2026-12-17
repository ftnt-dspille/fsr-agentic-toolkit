"""Re-render a playbook's step arguments against a run's recorded context, without the decompiler.

The library's own run diagnosis (``why_did_playbook_fail``) needs the playbook's YAML, and it gets that by
decompiling the live playbook; the decompiler is not in the published library, so on a box that call comes
back ``no_definition`` and no render happens. This module does the same render from the definition JSON
(``get_definition``), the run's recorded context (``run_env``) and the box's own renderer (``render_jinja``).

Only what the box recorded can be checked: a run that kept no step outputs yields no render (the caller
then explains the box's log settings). Secrets never enter the render context: the run's ``request`` (headers
incl. authorization) and ``auth_info`` are dropped, and a template that reads them is withheld, not rendered.
``globalVars`` (the box's dynamic variables) are injected, because a run supplies them at runtime.
"""

from __future__ import annotations

import json
import re
from typing import Any

#: Run-env keys that carry transport or auth material. Never sent to the box renderer or returned.
SECRET_ENV_KEYS = frozenset({"request", "auth_info"})

#: Upper bounds that keep the cost of one diagnosis bounded.
MAX_TEMPLATES = 150
MAX_CONTEXT_BYTES = 256_000

_JINJA_BLOCK = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.DOTALL)
_STEP_REF = re.compile(r"vars\.steps\.([A-Za-z0-9_]+)")
_BARE_STEPS = re.compile(r"\bsteps\b")
_SECRET_REF = re.compile(r"vars\.(request|auth_info)\b")
_GLOBAL_REF = re.compile(r"globalVars\b")
_METHOD_OBJECT = re.compile(r"<(?:built-in|bound) method ")
_EMPTY_RENDERS = frozenset({"", "None", "null"})


def _empty(value: Any) -> bool:
    return value in (None, {}, [], "")


def strip_env(env: dict[str, Any] | None) -> dict[str, Any]:
    """The run env without its secret keys."""
    return {k: v for k, v in (env or {}).items() if k not in SECRET_ENV_KEYS}


def _definition_steps(definition: Any) -> list[dict[str, Any]]:
    """The steps of a definition as a list of dicts (the wire shape may be a list or an id-keyed mapping)."""
    raw = definition.get("steps") if hasattr(definition, "get") else None
    if isinstance(raw, dict):
        raw = list(raw.values())
    return [s for s in (raw or []) if isinstance(s, dict)]


def _walk(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Every string leaf of a step's arguments that carries Jinja, with its dotted path."""
    out: list[tuple[str, str]] = []
    if isinstance(value, str):
        if _JINJA_BLOCK.search(value):
            out.append((prefix or "(root)", value))
    elif isinstance(value, dict):
        for k, v in value.items():
            out.extend(_walk(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            out.extend(_walk(v, f"{prefix}[{i}]"))
    return out


def global_vars(client: Any) -> dict[str, Any] | None:
    """The box's dynamic (global) variables as ``{name: value}``; ``None`` when they cannot be read."""
    try:
        rows = client.wf_tools.dynamic_variables()
    except Exception:  # noqa: BLE001 -- a render without globals is reported as skipped, never as a failure
        return None
    out: dict[str, Any] = {}
    for row in rows or []:
        name = row.get("name") if hasattr(row, "get") else getattr(row, "name", None)
        if not name:
            continue
        value = row.get("value") if hasattr(row, "get") else getattr(row, "value", None)
        if value is None:
            value = row.get("default_value") if hasattr(row, "get") else getattr(row, "default_value", None)
        out[str(name)] = value
    return out


def _render_context(template: str, env: dict[str, Any], steps: dict[str, Any],
                    globals_: dict[str, Any] | None) -> dict[str, Any]:
    """The render context for one template: only the steps it reads (all of them for a bare ``steps``)."""
    refs = set(_STEP_REF.findall(template))
    if not refs and _BARE_STEPS.search(template):
        picked = dict(steps)
    else:
        picked = {k: steps[k] for k in refs if k in steps}
    values: dict[str, Any] = {"vars": {**env, "steps": picked}}
    if globals_ is not None:
        values["globalVars"] = globals_
    return values


# The jinja-editor endpoint runs arrow 1.x, where Arrow.timestamp is a method; the playbook runtime on
# FortiSOAR 8.0.1 runs an older arrow, where it is an int property. An uncalled `.timestamp` is correct in a
# real run (shipped playbooks and the Current_Date global use it), so render it the way the runtime does.
_UNCALLED_TIMESTAMP = re.compile(r"\.timestamp\b(?!\s*\()")


def runtime_equivalent(template: str) -> str:
    """The template as the 8.0.1 playbook runtime evaluates it, for the jinja-editor endpoint."""
    return _UNCALLED_TIMESTAMP.sub(".int_timestamp", template)


def _diag(step: str, path: str, template: str, code: str, **extra: Any) -> dict[str, Any]:
    row = {"step": step, "arg_path": path, "template": template, "code": code,
           "ok": code == "ok"}
    row.update(extra)
    return row


def _classify(template: str, result: Any) -> tuple[str, str]:
    """``(code, text)`` for one rendered result. ``None`` (a null) and blank text are empty renders."""
    text = "None" if result is None else str(result)
    if _METHOD_OBJECT.search(text):
        return "method_object", text
    # Only a template that prints an expression can come out "empty"; a bare {% if %} statement that
    # does its work by side effect is expected to print nothing.
    if "{{" in template and (result is None or text.strip() in _EMPTY_RENDERS | {""}):
        return "empty_render", text
    return "ok", text


def render_run(client: Any, pk: str) -> dict[str, Any]:
    """Re-render every Jinja argument of the run's playbook against the run's recorded context.

    Returns ``{"ok", "pb_execution", "run_status", "playbook_name", "outputs_kept", "step_diagnostics",
    "summary", "hints"}``, or ``{"ok": False, "code", "message"}`` when the run or its definition cannot be read.
    ``outputs_kept`` is False (and nothing is rendered) when the run recorded no step output.
    """
    try:
        env_view = client.playbooks.run_env(str(pk))
    except Exception as exc:  # noqa: BLE001 -- reported as the reason, never raised
        return {"ok": False, "code": "run_env_unavailable", "message": f"{type(exc).__name__}: {exc}"[:300]}
    name = getattr(env_view, "name", None)
    status = getattr(env_view, "status", None)
    run_steps = dict(getattr(env_view, "steps", None) or {})
    recorded = {k.replace(" ", "_"): getattr(s, "result", None) for k, s in run_steps.items()}
    outputs_kept = any(not _empty(v) for v in recorded.values())
    base: dict[str, Any] = {"ok": True, "pb_execution": str(pk), "run_status": status, "playbook_name": name,
                            "outputs_kept": outputs_kept, "step_diagnostics": [], "hints": []}
    if not outputs_kept:
        base["summary"] = {"reason": "the run recorded no step output", "total_templates": 0}
        return base
    if not name:
        return {"ok": False, "code": "no_playbook_name", "message": "the run does not name its playbook"}
    try:
        definition = client.playbooks.get_definition(name, relationships=True)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": "no_definition", "message": f"{type(exc).__name__}: {exc}"[:300]}

    env = strip_env(getattr(env_view, "env", None))
    globals_ = global_vars(client)
    failed_keys = {k.replace(" ", "_") for k, s in run_steps.items() if str(getattr(s, "status", "")).lower() == "failed"}

    # Collect every template: failed steps first (the likely cause), then the rest, capped.
    work: list[tuple[str, str, str]] = []
    for step in _definition_steps(definition):
        step_name = str(step.get("name") or "")
        key = step_name.replace(" ", "_")
        if key not in recorded:
            continue  # the step did not run in this run: nothing to check
        for path, leaf in _walk(step.get("arguments") or {}):
            work.append((key, path, leaf))
    work.sort(key=lambda w: w[0] not in failed_keys)
    skipped = {"over_cap": max(0, len(work) - MAX_TEMPLATES)}
    work = work[:MAX_TEMPLATES]

    cache: dict[str, Any] = {}
    diags: list[dict[str, Any]] = []
    rendered_n = 0
    for step_key, path, leaf in work:
        if _SECRET_REF.search(leaf):
            skipped["withheld_secret_context"] = skipped.get("withheld_secret_context", 0) + 1
            continue
        if _GLOBAL_REF.search(leaf) and globals_ is None:
            skipped["globals_unreadable"] = skipped.get("globals_unreadable", 0) + 1
            continue
        missing = [k for k in _STEP_REF.findall(leaf) if k not in recorded]
        if missing:
            diags.append(_diag(step_key, path, leaf, "step_missing",
                               message=f"vars.steps.{missing[0]} has no record in this run: that step did not "
                                       "run (skipped or unreached) or its name in the playbook differs"))
            continue
        unrecorded = [k for k in _STEP_REF.findall(leaf) if _empty(recorded.get(k))]
        if unrecorded:
            skipped["output_not_recorded"] = skipped.get("output_not_recorded", 0) + 1
            continue
        context = _render_context(leaf, env, recorded, globals_)
        if len(json.dumps(context, default=str)) > MAX_CONTEXT_BYTES:
            skipped["context_too_large"] = skipped.get("context_too_large", 0) + 1
            continue
        if leaf not in cache:
            # render_raw keeps the box's typed result: render_jinja turns a null or empty result into its JSON
            # envelope, which reads as text and hides an empty render.
            try:
                raw = client.wf_tools.render_raw(runtime_equivalent(leaf), context)
                cache[leaf] = ("error", str(raw.get("error"))[:400]) if raw.get("error") else (
                    "ok", raw.get("result"))
            except Exception as exc:  # noqa: BLE001 -- the render error is the finding
                cache[leaf] = ("error", f"{type(exc).__name__}: {exc}"[:400])
        kind, value = cache[leaf]
        rendered_n += 1
        if kind == "error":
            diags.append(_diag(step_key, path, leaf, "render_error", message=value))
            continue
        code, text = _classify(leaf, value)
        diags.append(_diag(step_key, path, leaf, code, rendered=text[:400]))

    bad = [d for d in diags if d["code"] != "ok"]
    base["step_diagnostics"] = diags
    base["summary"] = {
        "total_templates": len(work),
        "rendered": rendered_n,
        "render_failures": len(bad),
        "skipped": {k: v for k, v in skipped.items() if v},
        "steps_recorded": len(recorded),
        "failed_steps": sorted(failed_keys),
    }
    for d in diags:
        if d["code"] == "step_missing":
            base["hints"].append(f"step {d['step']!r} argument {d['arg_path']} reads a step that did not run in "
                                 "this run; the route may skip it or the name differs")
    return base
