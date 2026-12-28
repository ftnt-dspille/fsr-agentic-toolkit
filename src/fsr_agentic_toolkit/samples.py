"""Real connector output, kept so a playbook's Jinja is checked against what the operation really returns.

A connector's static ``output_schema`` is often missing or partial, and free-form results (an HTTP body, a SIEM
event list) have no schema at all. So a path like ``vars.steps.Get_Release.data.body.tagname`` compiles clean and
renders empty at run time. The cure is to look at real data before writing the Jinja:

* every successful READ-ONLY connector call made through the toolkit is recorded here (the envelope, trimmed);
* its shape is fed to ``fsr_playbooks``' grounded-shape oracle, so ``compile_playbook_yaml`` flags a path the
  operation does not return and names the closest real key;
* ``render_jinja`` renders a template on the box's own Jinja engine against a recorded sample (or data the agent
  passes), so an expression is tried before it goes into a step.

Nothing here raises into a tool call: a failure to record is logged and dropped.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: Cap on one stored sample, after trimming. A bigger result is trimmed harder, never skipped.
MAX_SAMPLE_BYTES = 200_000
#: A list longer than this keeps its first items: the shape folds items into one, so more adds nothing.
KEEP_ITEMS = 5
_MAX_STR = 2000
_ENVELOPE = ("operation", "status", "message", "data")
_loaded = False
_FILE = threading.Lock()  # calls of different logins record at the same time


def cache_dir() -> Path:
    """Where samples live (``$FSR_SAMPLES_DIR``, else the user cache)."""
    return Path(os.environ.get("FSR_SAMPLES_DIR") or (Path.home() / ".cache" / "fsr_agentic_toolkit" / "samples"))


def _key(connector: str, operation: str) -> str:
    return f"{(connector or '').strip()}:{(operation or '').strip()}"


def _trim(value: Any, items: int = KEEP_ITEMS, depth: int = 0) -> Any:
    """Cut lists and long strings so a sample stays small; the shape of the data is unchanged."""
    if depth > 14:
        return None
    if isinstance(value, dict):
        return {k: _trim(v, items, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_trim(v, items, depth + 1) for v in value[:items]]
    if isinstance(value, str) and len(value) > _MAX_STR:
        return value[:_MAX_STR] + "..."
    return value


def _envelope(result: Any) -> dict[str, Any] | None:
    """The connector envelope of a successful result, or None for an error, an empty result or a non-dict."""
    if not isinstance(result, dict) or result.get("error"):
        return None
    if str(result.get("status") or "Success").lower() != "success":
        return None
    if result.get("data") in (None, {}, []):
        return None
    return {k: result.get(k) for k in _ENVELOPE}


def _read(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text()) or {}
    except Exception:  # noqa: BLE001 -- a missing or corrupt file is an empty store
        return {}


def record(connector: str, operation: str, result: Any, params: dict | None = None) -> bool:
    """Keep a successful read-only result as the sample for ``connector:operation``. Returns whether it was kept."""
    try:
        env = _envelope(result)
        if env is None or not connector or not operation:
            return False
        trimmed = _trim(env)
        items = KEEP_ITEMS
        while len(json.dumps(trimmed, default=str)) > MAX_SAMPLE_BYTES and items > 1:
            items -= 1
            trimmed = _trim(env, items)
        d = cache_dir()
        d.mkdir(parents=True, exist_ok=True)
        path = d / "samples.json"
        with _FILE:
            store = _read(path)
            store[_key(connector, operation)] = {
                "recorded": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "params": _trim(params or {}),
                "result": trimmed,
            }
            path.write_text(json.dumps(store, indent=1, default=str, sort_keys=True))
        _observe(connector, operation, trimmed)
        return True
    except Exception as exc:  # noqa: BLE001 -- recording must never break the call it follows
        log.warning("could not record a sample for %s:%s (%s)", connector, operation, exc)
        return False


def get(connector: str, operation: str) -> dict[str, Any] | None:
    """The recorded sample (``{"recorded", "params", "result"}``) for an operation, or None."""
    row = _read(cache_dir() / "samples.json").get(_key(connector, operation))
    return row if isinstance(row, dict) else None


def listing() -> list[dict[str, Any]]:
    """Every recorded sample, newest first: the key, when it was recorded and the top-level ``data`` keys."""
    rows = []
    for k, v in _read(cache_dir() / "samples.json").items():
        data = ((v or {}).get("result") or {}).get("data")
        rows.append(
            {
                "sample": k,
                "recorded": (v or {}).get("recorded"),
                "data_keys": sorted(data) if isinstance(data, dict) else type(data).__name__,
            }
        )
    return sorted(rows, key=lambda r: r["recorded"] or "", reverse=True)


def _observe(connector: str, operation: str, envelope: dict[str, Any]) -> None:
    """Fold the sample's shape into the oracle ``verify_playbook`` reads, and persist the shapes."""
    from fsr_playbooks.mcp_server import tools_verify as tv  # type: ignore[import-not-found]

    from .verbs.lanes import SHARED_STATE

    # A compile on another login may be reading the oracle: do not make this call wait for a long one.
    if not SHARED_STATE.acquire(timeout=1):
        return
    try:
        store = tv._grounded_store()
        store.observe(connector, operation, envelope)
        overlay = cache_dir() / "grounded_shapes.json"
        overlay.write_text(json.dumps(store.as_dict(), indent=1, sort_keys=True))
    finally:
        SHARED_STATE.release()


def load_into_verify() -> None:
    """Merge the shapes recorded in earlier sessions into the oracle (once per process)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        from fsr_playbooks.compiler.grounded_shapes import merge_shape  # type: ignore[import-not-found]
        from fsr_playbooks.mcp_server import tools_verify as tv  # type: ignore[import-not-found]

        store = tv._grounded_store()
        for k, shape in _read(cache_dir() / "grounded_shapes.json").items():
            prior = store._shapes.get(k)
            store._shapes[k] = shape if prior is None else merge_shape(prior, shape)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load recorded shapes (%s)", exc)


# --------------------------------------------------------------------------- render_jinja

_PATH = re.compile(r"vars\.steps\.(\w+)((?:\.\w+|\[\d+\]|\['[^']+'\]|\[\"[^\"]+\"\])*)")
_SEG = re.compile(r"\.(\w+)|\[(\d+)\]|\['([^']+)'\]|\[\"([^\"]+)\"\]")


def context_from(steps: dict[str, Any] | None, input_params: dict | None = None, record_: dict | None = None):
    """Build the Jinja context a playbook run has: ``vars.steps.<Name>`` as the connector envelope.

    A step value is one of: ``{"sample": "connector:operation"}`` (a recorded sample), a full envelope (it has
    ``data``), or the bare ``data`` payload. Returns ``(context, unresolved)``."""
    out: dict[str, Any] = {}
    unresolved: list[str] = []
    for name, val in (steps or {}).items():
        key = name.replace(" ", "_")
        if isinstance(val, dict) and isinstance(val.get("sample"), str):
            conn, _, op = val["sample"].partition(":")
            row = get(conn, op)
            if row is None:
                unresolved.append(val["sample"])
                continue
            out[key] = (row.get("result") or {})
        elif isinstance(val, dict) and "data" in val and ("status" in val or "message" in val):
            out[key] = val
        else:
            out[key] = {"operation": None, "status": "Success", "message": "", "data": val}
    ctx: dict[str, Any] = {"vars": {"steps": out}}
    if input_params:
        ctx["vars"]["input"] = {"params": input_params}
        ctx["vars"]["inputs"] = input_params
    if record_:
        ctx["vars"].setdefault("input", {})["records"] = [record_]
    return ctx, unresolved


def missing_paths(template: str, context: dict[str, Any]) -> list[dict[str, Any]]:
    """Each ``vars.steps.<Step>...`` read in ``template`` that stops short of real data, with the keys that exist."""
    steps = ((context.get("vars") or {}).get("steps")) or {}
    found = []
    for m in _PATH.finditer(template):
        step, rest = m.group(1), m.group(2)
        if step not in steps:
            found.append({"path": m.group(0), "problem": f"no step {step!r} in the supplied steps", "available": sorted(steps)})
            continue
        cur: Any = steps[step]
        walked = f"vars.steps.{step}"
        for s in _SEG.finditer(rest):
            name, idx, q1, q2 = s.groups()
            key = name or q1 or q2
            if key is not None:
                if not isinstance(cur, dict) or key not in cur:
                    avail = sorted(cur) if isinstance(cur, dict) else type(cur).__name__
                    found.append({"path": m.group(0), "problem": f"{walked} has no {key!r}", "available": avail})
                    cur = None
                    break
                cur, walked = cur[key], f"{walked}.{key}"
            else:
                i = int(idx)
                if not isinstance(cur, list) or i >= len(cur):
                    if isinstance(cur, list):
                        why, avail = f"{walked}[{i}] is past the end of the sample", f"{len(cur)} item(s) in the sample"
                    elif isinstance(cur, dict):
                        why, avail = f"{walked} is an object, not a list, so [{i}] is not there", sorted(cur)
                    else:
                        why, avail = f"{walked} is a {type(cur).__name__}, not a list", None
                    found.append({"path": m.group(0), "problem": why, "available": avail})
                    cur = None
                    break
                cur, walked = cur[i], f"{walked}[{i}]"
    return found
