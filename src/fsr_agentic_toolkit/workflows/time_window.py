"""Flag a connector step that finished green but returned 0 rows from a time-window parameter.

A scheduled sweep whose window renders wrong (an ISO string where the connector wants an epoch, a
``now()`` that the box does not define) returns no rows and the run stays green. Nothing fails, so
the only signal is the empty result next to a time parameter. This module names that pairing so
``run_playbook_yaml`` and ``debug_playbook_run`` can report it as a suspect.
"""
from __future__ import annotations

import json
import re
from typing import Any

# Parameter names that carry a window or a point in time.
_TIME_KEY = re.compile(r"(?i)^(since|until|from|to|start|end|window|time|date|timestamp|epoch|"
                       r"start_time|end_time|time_from|time_to|last_\w+|fetch_start\w*)$|"
                       r"(_time|_date|_ts|_at|_since|_until)$")

# Jinja that produces a time: the forms this box renders, and the ones it does not.
_TIME_EXPR = re.compile(r"arrow\.|strftime|int_timestamp|\.timestamp|now\(\)|vars\.(last|curr|window|start|end)",
                        re.IGNORECASE)

# Result keys a connector uses for its rows. ``result`` is a key too: a JSON-RPC envelope (FortiAnalyzer's
# ``{"data": {"id": 1, "result": {"data": [...]}, "jsonrpc": "2.0"}}``) carries its rows two levels down.
_ROW_KEYS = ("data", "records", "rows", "items", "hydra:member", "results", "result")
_ROW_SEARCH_DEPTH = 4


def _time_params(params: Any) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not isinstance(params, dict):
        return out
    for k, v in params.items():
        if isinstance(v, str) and "{{" in v and _TIME_KEY.search(str(k)) and _TIME_EXPR.search(v):
            out.append((str(k), v))
    return out


def _row_lists(value: Any, depth: int = 0) -> list[list[Any]]:
    """Every row list a result carries under a row key, searched through nested envelopes.

    A ``None`` under a row key counts as an empty list (a connector that returned no rows as null).
    """
    if depth > _ROW_SEARCH_DEPTH or not isinstance(value, dict):
        return []
    found: list[list[Any]] = []
    for key in _ROW_KEYS:
        if key not in value:
            continue
        val = value[key]
        if val is None:
            found.append([])
        elif isinstance(val, list):
            found.append(val)
        elif isinstance(val, dict):
            found.extend(_row_lists(val, depth + 1))
    return found


def _zero_rows(result: Any) -> bool:
    """True when a finished connector result carries rows and none of them: an explicit empty row list, at the
    top level or inside an envelope. A result with no row list at all is not zero rows (it is unknown), so it is
    not flagged."""
    if result in (None, "", "[]", "{}"):
        return True
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return False
    if isinstance(result, list):
        return not result
    lists = _row_lists(result)
    return bool(lists) and all(not rows for rows in lists)


def zero_row_time_window_steps(yaml_text: str | None, steps: list[dict[str, Any]]) -> list[str]:
    """Human-readable suspects: connector steps with a time-window parameter that returned 0 rows.

    ``steps`` are the run's step dicts (``name``, ``status``, ``result``). Best effort: a YAML that
    does not parse yields nothing rather than a false alarm.
    """
    if not yaml_text or not steps:
        return []
    try:
        import yaml
        doc = yaml.safe_load(yaml_text) or {}
    except Exception:  # noqa: BLE001
        return []
    finished = {str(s.get("name")): s for s in steps if str(s.get("status", "")).lower() == "finished"}
    out: list[str] = []
    for pb in doc.get("playbooks") or []:
        for st in pb.get("steps") or []:
            if not isinstance(st, dict) or st.get("type") != "connector":
                continue
            name = str(st.get("name"))
            run_step = finished.get(name)
            if run_step is None:
                continue
            params = st.get("params")
            if params is None and isinstance(st.get("arguments"), dict):
                params = st["arguments"].get("params")
            hits = _time_params(params)
            if hits and _zero_rows(run_step.get("result")):
                keys = ", ".join(f"{k}={v}" for k, v in hits)
                out.append(f"connector step {name!r} returned 0 rows from a time-window parameter ({keys}). "
                           "Check the window renders to the form the connector wants: FortiSOAR has no "
                           "now(); use {{ arrow.utcnow().shift(hours=-1).int_timestamp }} for an epoch or "
                           "{{ arrow.utcnow().format('YYYY-MM-DDTHH:mm:ss') }} for ISO text")
    return out[:5]
