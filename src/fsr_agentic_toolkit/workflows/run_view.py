"""Run-level facts shared by debug_playbook_run and get_playbook_run.

A run is read once (``get_execution(step_detail=True)``) and reduced to what an agent
needs: the run's status, a per-step digest with each step's output (a connector step can
"succeed" with a 401 in its data when return_on_error keeps the run going), whether a step
is a connector call, and the class of error a connector step reports (auth, unreachable,
missing configuration). Classification is by pattern on the box's own error text; anything
that matches none of the patterns is left unclassified rather than guessed.
"""
from __future__ import annotations

import re
from typing import Any

#: Run statuses that mean a step or the run failed (pyfsr's failure set, plus the run-level terminal error).
FAILED_STATUSES = frozenset({"failed", "failure", "error", "errored", "finished with error", "aborted"})
#: Step statuses that mean the step paused for a human (a manual_input / approval gate).
_AWAITING = re.compile(r"await|paused|waiting|pending[ _-]?input|input[ _-]?required", re.IGNORECASE)
_SUCCESS = frozenset({"finished", "success", "succeeded", "completed"})
_HTTP_ERROR = re.compile(r"\bstatus code (\d{3})\b|\bHTTP (\d{3})\b|\b(401|403)\b.*(unauthori|forbidden)", re.IGNORECASE)

_AUTH = re.compile(r"\b401\b|\b403\b|unauthori[sz]ed|forbidden|invalid (credentials|api[ _-]?key|token|password)"
                   r"|authentication (failed|error)|access denied|permission denied|login failed", re.IGNORECASE)
_CONFIG = re.compile(r"does not exists?|does not exist|not installed|not configured|no configuration|"
                     r"configuration (not found|missing|is missing)|config(uration)? .*not (found|set)|"
                     r"missing (required )?(config|configuration|parameter)|required (field|parameter)|"
                     r"is required|no-config|ConnectorConfigNotFound", re.IGNORECASE)
_UNREACHABLE = re.compile(r"name or service not known|nodename nor servname|getaddrinfo|\bDNS\b|"
                          r"failed to establish a new connection|connection refused|connection (timed out|reset)|"
                          r"timed? ?out|timeout|no route to host|unreachable|max retries exceeded|"
                          r"could not connect|cannot connect", re.IGNORECASE)


def status_kind(status: Any) -> str:
    """``failed`` | ``awaiting`` | ``finished`` | ``running`` | ``other`` for a run or step status."""
    s = str(status or "").strip().lower()
    if not s:
        return "other"
    if s in FAILED_STATUSES:
        return "failed"
    if _AWAITING.search(s):
        return "awaiting"
    if s in ("finished", "success", "completed", "succeeded"):
        return "finished"
    if s in ("incipient", "pending", "running", "started", "in progress", "inprogress", "processing"):
        return "running"
    return "other"


def step_error(step: dict[str, Any]) -> str | None:
    """The error text a failed step reports (its result's Error message / error / message)."""
    res = step.get("result")
    if isinstance(res, dict):
        for key in ("Error message", "error", "message"):
            val = res.get(key)
            if val:
                return str(val).strip()
    return None


def _find_status_code(value: Any, depth: int = 0) -> int | None:
    """An HTTP status code the step's output carries, searched a few levels deep."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        code = value.get("status_code")
        if isinstance(code, int) and 100 <= code <= 599:
            return code
        if isinstance(code, str) and code.isdigit() and 100 <= int(code) <= 599:
            return int(code)
        for v in value.values():
            found = _find_status_code(v, depth + 1)
            if found is not None:
                return found
    elif isinstance(value, list):
        for v in value[:20]:
            found = _find_status_code(v, depth + 1)
            if found is not None:
                return found
    return None


def output_status_code(step: dict[str, Any]) -> int | None:
    """An HTTP error code in a step's output or its error text (``None`` when there is none)."""
    code = _find_status_code(step.get("result"))
    if code is not None and code >= 400:
        return code
    text = step_error(step) or ""
    m = _HTTP_ERROR.search(text)
    if m:
        return int(next(g for g in m.groups() if g))
    return None


def classify_error(text: str | None) -> str | None:
    """``auth`` | ``config`` | ``unreachable`` for a connector error text, else ``None``.

    Auth is checked first (a 401 can also mention a configuration), then a missing
    configuration or connector, then reachability.
    """
    if not text:
        return None
    if _AUTH.search(text):
        return "auth"
    if _CONFIG.search(text):
        return "config"
    if _UNREACHABLE.search(text):
        return "unreachable"
    return None


def connector_of(step: dict[str, Any]) -> dict[str, str] | None:
    """``{connector, operation, config}`` when the step is a connector call, else ``None``."""
    args = step.get("args") if isinstance(step.get("args"), dict) else step.get("arguments")
    if not isinstance(args, dict):
        return None
    conn, op = args.get("connector"), args.get("operation")
    if not conn:
        return None
    out = {"connector": str(conn), "operation": str(op or "")}
    if args.get("config") and isinstance(args.get("config"), str):
        out["config"] = str(args["config"])
    return out


def digest(steps: list[Any], *, limit: int = 60) -> list[dict[str, Any]]:
    """One row per step: name, status, its connector (if any), its error, its output (truncated)."""
    rows: list[dict[str, Any]] = []
    for step in steps[:limit]:
        if not isinstance(step, dict):
            continue
        row: dict[str, Any] = {"name": step.get("name"), "status": step.get("status")}
        conn = connector_of(step)
        if conn:
            row["connector"] = conn["connector"]
            row["operation"] = conn["operation"]
        err = step_error(step)
        if err:
            row["error"] = err[:400]
        code = output_status_code(step)
        if code is not None:
            row["status_code"] = code
        if step.get("result") not in (None, {}, []):
            # Short for every step (the whole envelope must fit the output cap); longer for a step that failed
            # or reported an HTTP error, since that output is the evidence.
            row["output"] = str(step.get("result"))[: 400 if (err or code is not None) else 160]
        rows.append(row)
    if len(steps) > limit:
        rows.append({"name": f"... {len(steps) - limit} more steps not shown"})
    return rows


def run_summary(full: Any) -> dict[str, Any]:
    """The run-level view of a full run record (``get_execution(step_detail=True)``)."""
    steps = [s for s in (full.get("steps") or []) if isinstance(s, dict)] if full is not None else []
    return {"status": full.get("status") if full is not None else None,
            "kind": status_kind(full.get("status") if full is not None else None),
            "steps": steps,
            "digest": digest(steps)}
