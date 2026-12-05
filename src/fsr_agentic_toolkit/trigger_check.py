"""Pure checks behind debug_playbook_run's record-trigger check: why a record trigger did (not) fire.

The handler fetches the playbook definition, the record and the playbook's runs; this module
holds the logic that reads them, so it is testable without a box. A filter whose operator is not
one this module knows is reported as ``cannot evaluate`` (result ``None``), never guessed.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any

#: Operators this module evaluates. Anything else (e.g. ``changed``, which needs the record's
#: prior value from the audit trail) is ``cannot evaluate``.
KNOWN_OPERATORS = frozenset({"eq", "neq", "like", "in", "nin", "isnull", "gt", "lt", "gte", "lte", "contains"})

_RECORD_TRIGGERS = {"cybersponse.post_create": "create", "cybersponse.post_update": "update"}


def trigger_kind(step_type: str | None) -> str:
    """``create`` | ``update`` | ``manual`` | ``referenced`` | ``api`` | ``scheduled`` | ``other``."""
    name = str(step_type or "")
    if name in _RECORD_TRIGGERS:
        return _RECORD_TRIGGERS[name]
    if name == "cybersponse.action":
        return "manual"
    if name == "cybersponse.abstract_trigger":
        return "referenced"
    if name == "cybersponse.api_call":
        return "api"
    if "schedul" in name:
        return "scheduled"
    return "other"


def find_trigger_step(playbook: dict[str, Any]) -> dict[str, Any] | None:
    """The trigger step: ``triggerStep`` (an IRI or an inlined object) matched against ``steps``."""
    ts = playbook.get("triggerStep")
    steps = [s for s in (playbook.get("steps") or []) if isinstance(s, dict)]
    if isinstance(ts, dict):
        return ts
    if isinstance(ts, str):
        for s in steps:
            if s.get("@id") == ts or str(s.get("@id", "")).rstrip("/").endswith(ts.rstrip("/").split("/")[-1]):
                return s
    return None


def _norm_text(value: Any) -> str:
    return str(value).strip().lower()


def _picklist_parts(value: Any) -> tuple[str | None, str | None]:
    """(iri, itemValue) of a picklist value, whichever shape the record or the filter carries it in."""
    if isinstance(value, dict):
        iri = value.get("@id")
        item = value.get("itemValue")
        return (str(iri) if iri else None, str(item) if item is not None else None)
    if isinstance(value, str) and value.startswith("/api/3/"):
        return value, None
    return None, None if value is None else str(value)


def _equal(actual: Any, expected: Any) -> bool:
    """Equality that understands picklists: the expected ``_value`` is {itemValue, @id}."""
    if isinstance(expected, dict) and ("@id" in expected or "itemValue" in expected):
        e_iri, e_item = _picklist_parts(expected)
        a_iri, a_item = _picklist_parts(actual)
        if e_iri and a_iri and e_iri == a_iri:
            return True
        return bool(e_item is not None and a_item is not None and _norm_text(e_item) == _norm_text(a_item))
    if isinstance(actual, dict):
        a_iri, a_item = _picklist_parts(actual)
        return _norm_text(a_item) == _norm_text(expected) or (a_iri is not None and a_iri == str(expected))
    if isinstance(actual, bool) or isinstance(expected, bool) or str(expected).lower() in ("true", "false"):
        return _norm_text(actual) == _norm_text(expected)
    return _norm_text(actual) == _norm_text(expected)


def _expected_value(f: dict[str, Any]) -> Any:
    """The filter's expected value: its picklist ``_value`` when it has one, else ``value``."""
    v = f.get("_value")
    if isinstance(v, dict) and (v.get("@id") or v.get("itemValue")):
        return v
    return f.get("value")


def _like(actual: Any, pattern: Any) -> bool:
    rx = "^" + "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in str(pattern)) + "$"
    return re.match(rx, "" if actual is None else str(actual), re.IGNORECASE | re.DOTALL) is not None


def _number(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def evaluate_leaf(f: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    """One filter against one record: ``result`` is True, False, or None (cannot evaluate)."""
    field = str(f.get("field") or "")
    op = str(f.get("operator") or "").strip().lower()
    actual = get_path(record, field)
    expected = _expected_value(f)
    row: dict[str, Any] = {"field": field, "operator": op, "expected": expected, "actual": actual,
                           "result": None, "detail": ""}
    if op not in KNOWN_OPERATORS:
        row["detail"] = f"cannot evaluate operator {op!r} from the record alone (it needs the prior value)"
        return row
    if op == "isnull":
        want_null = str(f.get("value")).strip().lower() not in ("false", "0", "no")
        row["result"] = (actual is None or actual == "") == want_null
        row["detail"] = "must be empty" if want_null else "must be set"
        if isinstance(f.get("value"), bool):
            # The box fires isnull only on the text value ("false"); a stored boolean never fires,
            # whatever the field holds. Re-publish the playbook (the compiler now writes the text).
            row["result"] = False
            row["detail"] = ("stored as a boolean, which the box never matches: re-publish so the "
                             "value is the text " + ('"true"' if f.get("value") else '"false"'))
        return row
    if op in ("eq", "neq"):
        same = _equal(actual, expected)
        row["result"] = same if op == "eq" else not same
    elif op == "like":
        row["result"] = _like(_picklist_parts(actual)[1] or actual, expected)
        row["detail"] = "SQL LIKE (% and _ wildcards), case-insensitive"
    elif op in ("in", "nin"):
        items = expected if isinstance(expected, list) else [x.strip() for x in str(expected or "").split(",")]
        hit = any(_equal(actual, x) for x in items)
        row["result"] = hit if op == "in" else not hit
    elif op == "contains":
        row["result"] = _norm_text(expected) in _norm_text(_picklist_parts(actual)[1] or actual or "")
    else:  # gt, lt, gte, lte
        a, e = _number(actual), _number(expected)
        if a is None or e is None:
            row["detail"] = "cannot evaluate: the comparison needs numbers"
            return row
        row["result"] = {"gt": a > e, "lt": a < e, "gte": a >= e, "lte": a <= e}[op]
    if not row["detail"] and row["result"] is False:
        row["detail"] = f"record value {actual!r} does not satisfy {op} {expected!r}"
    return row


def get_path(record: dict[str, Any], path: str) -> Any:
    cur: Any = record
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def evaluate_group(group: dict[str, Any] | None, record: dict[str, Any]) -> tuple[bool | None, list[dict[str, Any]]]:
    """A fieldbasedtrigger group: its filters and nested group joined by its logic (AND/OR).

    Returns (result, rows). An empty group matches every record (the trigger has no conditions).
    """
    if not group or not (group.get("filters") or group.get("nested")):
        return True, []
    logic = str(group.get("logic") or "AND").upper()
    rows: list[dict[str, Any]] = []
    results: list[bool | None] = []
    for f in group.get("filters") or []:
        if not isinstance(f, dict):
            continue
        row = evaluate_leaf(f, record)
        rows.append(row)
        results.append(row["result"])
    nested = group.get("nested")
    for sub in (nested if isinstance(nested, list) else [nested] if isinstance(nested, dict) else []):
        sub_result, sub_rows = evaluate_group(sub, record)
        rows.extend(sub_rows)
        results.append(sub_result)
    if logic == "OR":
        if any(r is True for r in results):
            return True, rows
        return (None if any(r is None for r in results) else False), rows
    if any(r is False for r in results):
        return False, rows
    return (None if any(r is None for r in results) else True), rows


def _epoch(value: Any) -> float | None:
    """A FortiSOAR date as epoch seconds: record dates are floats, run dates and playbook dates ISO strings."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        text = str(value).replace("Z", "+00:00")
        d = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.UTC)
    return d.timestamp()


def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return _dt.datetime.fromtimestamp(epoch, _dt.UTC).isoformat(timespec="seconds")


def diagnose(*, playbook: dict[str, Any], record: dict[str, Any], record_module: str,
             runs: list[dict[str, Any]], requested_module: str | None = None) -> dict[str, Any]:
    """The checks, the failing filter, and the verdict. ``runs`` are this playbook's run rows."""
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool | None, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    active = playbook.get("isActive")
    check("playbook_active", bool(active) if isinstance(active, bool) else None,
          "isActive is true" if active else "playbook is INACTIVE: FortiSOAR starts no run for it")

    step = find_trigger_step(playbook)
    if step is None:
        check("trigger_step", False, "the playbook has no trigger step")
        return {"verdict": "the playbook has no trigger step", "checks": checks, "filters": [], "runs_after_record": []}
    args = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
    st = step.get("stepType") if isinstance(step.get("stepType"), dict) else {}
    kind = trigger_kind(st.get("name"))
    trig_module = str(args.get("resource") or "").strip() or None
    if trig_module is None and isinstance(args.get("resources"), list) and args["resources"]:
        trig_module = str(args["resources"][0])
    check("trigger_kind", None if kind in ("create", "update") else False,
          f"trigger is {kind} ({st.get('name')})"
          + ("" if kind in ("create", "update") else ": it does not fire on record create or update"))

    mod_ok = trig_module is None or trig_module == record_module
    if requested_module and requested_module != record_module:
        mod_ok = False
    check("module", mod_ok, f"trigger module {trig_module!r} vs record module {record_module!r}")

    created = _epoch(record.get("createDate"))
    modified = _epoch(record.get("modifyDate") or record.get("lastModifyDate"))
    if kind == "create":
        check("record_created", True, f"record created {_iso(created) or 'at an unknown time'}")
    if kind == "update":
        updated = modified is not None and created is not None and modified > created + 2
        check("record_updated", updated,
              f"record last modified {_iso(modified)}" if updated else
              "the record was never updated after creation: an on-update trigger fires on an update, not on create")

    pb_changed = _epoch(playbook.get("modifyDate") or playbook.get("lastModifyDate"))
    if created is not None and pb_changed is not None and pb_changed > created:
        check("playbook_changed_after_record", None,
              f"the playbook was last changed {_iso(pb_changed)}, after the record was created: if it was "
              "inactive or different then, no run was started for this record")

    group = args.get("fieldbasedtrigger") if isinstance(args.get("fieldbasedtrigger"), dict) else None
    result, rows = evaluate_group(group, record)
    failing = [r for r in rows if r["result"] is False]
    unknown = [r for r in rows if r["result"] is None]
    if not rows:
        check("conditions", True, "no field conditions: every record matches")
    elif failing:
        f = failing[0]
        check("conditions", False, f"filter on {f['field']} {f['operator']}: {f['detail']}")
    elif unknown:
        check("conditions", None, f"{len(unknown)} condition(s) could not be evaluated from the record")
    else:
        check("conditions", True, "every condition matches the record")

    created_iso = _iso(created)
    after = []
    for r in runs:
        started = _epoch(r.get("created"))
        if created is not None and started is not None and started >= created:
            after.append({"pk": r.get("pk"), "status": r.get("status"), "created": r.get("created")})
    if created is not None:
        check("run_after_record", bool(after),
              f"{len(after)} run(s) of this playbook started after the record was created ({created_iso})"
              if after else "no run of this playbook started after the record was created")

    verdict, cause = _verdict(kind=kind, active=active, mod_ok=mod_ok, result=result, failing=failing,
                              unknown=unknown, after=after, has_created=created is not None)
    return {"verdict": verdict, "likely_cause": cause, "checks": checks,
            "filters": rows, "runs_after_record": after, "trigger": kind,
            "trigger_module": trig_module, "conditions_match": result}


def _verdict(*, kind: str, active: Any, mod_ok: bool, result: bool | None, failing: list, unknown: list,
             after: list, has_created: bool) -> tuple[str, str | None]:
    """The one-line answer. A run of the playbook after the record is not proof that THIS record fired it
    (runs carry no record link here), so a false condition for this record wins over such a run."""
    if active is False:
        return ("did not fire: the playbook is inactive", "activate the playbook (it starts no run while inactive)")
    if not mod_ok:
        return ("did not fire: the trigger is for another module", "the playbook's trigger module is not the record's module")
    if kind not in ("create", "update"):
        return ("did not fire from a record save: its trigger is not a record trigger",
                f"the trigger is {kind}; run it with run_playbook instead")
    if failing:
        f = failing[0]
        return ("did not fire: a trigger condition is false for this record",
                f"{f['field']} {f['operator']} {f['expected']!r}: record has {f['actual']!r}")
    if after:
        msg = ("a run of this playbook started after the record; all conditions match this record, so it "
               "probably fired for it (the run's own input record is not read here)")
        return msg, None
    if unknown:
        return ("cannot tell: a condition could not be evaluated from the record", None)
    if not has_created:
        return ("cannot tell: the record has no create date", None)
    msg = ("no run after the record, and every condition matches: the trigger did not run, so check the "
           "playbook's activity history at the time the record was saved")
    return msg, None


# Input values a run sends as `inputs=` land only in `vars.inputs.<name>`; the trigger's own values
# (`env=`, the Execute dialog, a parent playbook) land in `vars.input.params.<name>`. Declared inputs
# are read as params on every start path, so a runner sends each declared value both ways.
RESERVED_INPUT_NAMES = frozenset({"input", "inputs", "steps", "request", "params", "records", "record"})


def declared_input_names(trigger_args: dict | None, parameters=None) -> set[str]:
    """Names a trigger declares: its `inputVariables` (dicts or bare names) plus playbook `parameters`."""
    names: set[str] = set()
    for iv in (trigger_args or {}).get("inputVariables") or []:
        name = iv.get("name") if isinstance(iv, dict) else iv
        if isinstance(name, str) and name:
            names.add(name)
    if isinstance(parameters, dict):
        names.update(k for k in parameters if isinstance(k, str))
    elif isinstance(parameters, list):
        names.update(p for p in parameters if isinstance(p, str))
    return names - RESERVED_INPUT_NAMES


def input_env_mirror(inputs: dict | None, declared: set[str]) -> dict:
    """The declared subset of `inputs`, to send as top-level trigger values as well (`env=`)."""
    return {k: v for k, v in (inputs or {}).items() if k in declared}
