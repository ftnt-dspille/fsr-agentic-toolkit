"""Diagnosis and run tools: why a record trigger did not fire, pending approvals,
duplicates, running a published playbook by name, and connector configuration names.

Kept out of ``tools.py`` (the registry is shared by several concurrent edits): the
handlers here are registered through :data:`DIAGNOSIS_SPECS`.
"""
from __future__ import annotations

import re
from typing import Any

from pyfsr.projection import to_jsonable

from ..spec import ToolSpec, _obj

_STR = {"type": "string"}
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_GROUP_LIMIT = 5000  # the platform truncates a group-by here; the same ceiling count_by uses
_SHOWN = 10  # record uuids listed per duplicate value; the count says how many there are


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict())
    return dict(to_jsonable(obj) or {})


def _get(obj: Any, name: str) -> Any:
    return obj.get(name) if hasattr(obj, "get") else getattr(obj, name, None)


# -- connector configuration names ------------------------------------------
def resolve_config_name(client: Any, connector: str, config: str) -> str:
    """The UUID of the connector configuration called ``config`` (or given by UUID).

    The server quietly checks the default configuration when it is handed a name it does
    not know and echoes the requested name back, so a typo looked like a healthy config.
    Resolve it here instead, and name the configurations that do exist when it is absent.
    """
    configs = list(client.connectors.configurations(connector) or [])
    for cfg in configs:
        if config in (getattr(cfg, "name", None), getattr(cfg, "config_id", None)):
            return str(cfg.config_id)
    if not configs:
        raise ValueError(f"connector {connector!r} has no configuration named {config!r}: it has no "
                         "configurations (create one with setup_connector or create_connector_configuration)")
    names = ", ".join(sorted(str(c.name) for c in configs if getattr(c, "name", None)))
    raise ValueError(f"connector {connector!r} has no configuration named {config!r}. "
                     f"Its configurations are: {names}")


# -- pending manual inputs (approvals) -------------------------------------
def _assignees(detail: Any) -> list[str]:
    od = _get(detail, "owner_details")
    if not isinstance(od, dict):
        return []
    names: list[str] = []
    for p in od.get("assignedToPerson") or []:
        if isinstance(p, dict):
            names.append(" ".join(x for x in (p.get("firstname"), p.get("lastname")) if x) or str(p.get("iri")))
    for t in od.get("assignedToTeam") or []:
        if isinstance(t, dict):
            names.append(f"team {t.get('teamname') or t.get('iri')}")
    return names


def _option_labels(detail: Any) -> list[str]:
    """The labels of a prompt's options (``response_mapping.options[].option``), dict or model."""
    rm = _get(detail, "response_mapping")
    labels = []
    for opt in _get(rm, "options") or []:
        label = _get(opt, "option")
        if label is not None:
            labels.append(str(label))
    return labels


def _input_row(item: Any, detail: Any) -> dict[str, Any]:
    assigned = _get(item, "assignment_type")
    return {"input_id": _get(item, "id"), "title": _get(item, "title"),
            "is_approval": bool(_get(item, "is_approval")), "run": str(_get(detail, "workflow") or "") or None,
            "step_id": _get(detail, "step_id") or _get(item, "step_id"),
            "assigned": None if assigned in (None, "", "none") else assigned,
            "assignees": _assignees(item) or _assignees(detail),
            "options": _option_labels(detail), "created": _get(item, "created")}


def pending_inputs(client: Any, *, run_pk: str | None = None, playbook: str | None = None,
                   assigned_to: str = "all", limit: int = 200) -> list[dict[str, Any]]:
    """The pending manual inputs (approvals and prompts), optionally for one run or one playbook.

    The inbox (``list_wfinput``, POST) is the source. Its rows carry an encrypted run token, so a
    row is matched to a run through its detail (``retrieve``: the numeric run pk and the options).
    The run-scoped GET is added as a second source for a run, since either listing alone has
    under-reported a waiting input on some builds.
    """
    mi = client.manual_input
    template = None
    if playbook:
        iri = client.playbooks.resolve_iri(playbook)
        template = str(iri).rsplit("/", 1)[-1] if iri else None
        if template is None:
            return []
    rows: dict[Any, dict[str, Any]] = {}
    run_cache: dict[str, str | None] = {}

    def run_template(run_id: str) -> str | None:
        if run_id not in run_cache:
            try:
                full = client.playbooks.get_execution(run_id)
                tpl = _get(full, "template_iri")
                run_cache[run_id] = str(tpl).rsplit("/", 1)[-1] if tpl else None
            except Exception:  # noqa: BLE001 -- a run that cannot be read cannot be matched to the playbook
                run_cache[run_id] = None
        return run_cache[run_id]

    for item in mi.list(assigned_to=assigned_to, limit=None)[:limit]:
        try:
            detail = mi.retrieve(_get(item, "id"))
        except Exception:  # noqa: BLE001 -- keep the row; it still shows as pending
            detail = item
        row = _input_row(item, detail)
        if run_pk and row["run"] != str(run_pk):
            continue
        if template and (row["run"] is None or run_template(row["run"]) != template):
            continue
        rows[row["input_id"]] = row
    if run_pk:
        for m in mi.pending_for_pk(str(run_pk)) or []:
            if _get(m, "id") not in rows:
                rows[_get(m, "id")] = _input_row(m, m)
    return list(rows.values())


def _h_list_pending_inputs(client, *, playbook=None, run=None) -> Any:
    rows = pending_inputs(client, run_pk=str(run) if run else None, playbook=playbook)
    out: dict[str, Any] = {"inputs": rows, "count": len(rows)}
    if not rows:
        out["note"] = ("none pending in the inbox (assigned_to=all). A playbook paused on a manual input "
                       "shows here; a team-assigned input is visible to members of that team")
    return out


def _h_answer_input(client, *, input_id, option, inputs=None) -> Any:
    labels = _option_labels(client.manual_input.retrieve(input_id))
    choice: int | str = int(option) if str(option).lstrip("-").isdigit() else str(option)
    if isinstance(choice, str) and labels and choice.lower() not in (x.lower() for x in labels):
        raise ValueError(f"input {input_id} has no option {choice!r}; its options are: {', '.join(labels)}")
    res = client.manual_input.answer(input_id=int(input_id), option=choice, inputs=inputs or None)
    return {"input_id": int(input_id), "option": choice, "resumed": to_jsonable(res)}


# -- run a published playbook -------------------------------------------------
def _trigger_step(definition: dict[str, Any]) -> dict[str, Any] | None:
    from ..trigger_check import find_trigger_step

    return find_trigger_step(definition)


def _parse_record(record: str, module: str | None) -> tuple[str, str]:
    """``(module, uuid)`` from a record uuid (with ``module``) or an IRI ``/api/3/<module>/<uuid>``."""
    text = str(record).strip()
    if text.startswith("/api/3/"):
        parts = [p for p in text.split("/") if p]
        if len(parts) >= 4:
            return parts[2], parts[3]
    if not _UUID.fullmatch(text):
        raise ValueError(f"record {record!r} is neither a uuid nor an IRI like /api/3/alerts/<uuid>")
    if not module:
        raise ValueError("a record uuid needs module=<module>, or pass the record as its IRI")
    return module, text


def _h_run_playbook(client, *, playbook, record=None, module=None, inputs=None, wait=True, timeout=300) -> Any:
    definition = _as_dict(client.playbooks.get_definition(playbook, relationships=True))
    pb_uuid = str(definition.get("uuid") or "")
    if definition.get("isActive") is False:
        raise ValueError(f"playbook {playbook!r} is inactive: a run cannot start (activate it first, "
                         "e.g. by publishing its YAML with isActive)")
    from ..trigger_check import trigger_kind

    step = _trigger_step(definition) or {}
    st = step.get("stepType") if isinstance(step.get("stepType"), dict) else {}
    kind = trigger_kind(st.get("name"))
    args = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
    if kind == "manual" and record:
        # A manual record action runs on one record through its route (the record-action trigger route).
        rec_module, rec_uuid = _parse_record(record, module)
        route = args.get("route")
        if not route:
            raise ValueError(f"{playbook!r} has no route on its trigger step; cannot start it on a record")
        resp = client.playbooks.trigger_action(str(route), module=rec_module, record_uuid=rec_uuid,
                                               playbook_uuid=pb_uuid or None)
    elif kind in ("manual", "referenced") and not record:
        # The manual-execute route: a manual playbook (its Execute button) or a referenced one, with inputs.
        resp = client.playbooks.trigger(pb_uuid or playbook, inputs=inputs or None)
    elif kind == "api" and not record:
        route = args.get("route")
        if not route:
            raise ValueError(f"{playbook!r} has no API route on its trigger step")
        resp = client.playbooks.trigger_by_name(str(route), body=inputs or None)
    elif kind == "manual":
        raise ValueError(f"{playbook!r} is a manual record action and {record!r} was given: pass record and module "
                         "only for a record run; or run it without a record")
    elif kind in ("create", "update", "scheduled", "other"):
        hint = {"create": "it runs when a record is created: create one in its module",
                "update": "it runs when a record is updated: update one in its module",
                "scheduled": "it runs on a schedule: use trigger_schedule_now for its schedule"}.get(
            kind, "its trigger is not one run_playbook can start")
        raise ValueError(f"{playbook!r} cannot be started directly ({kind} trigger): {hint}")
    else:
        raise ValueError(f"{playbook!r} is a {kind} trigger: pass a record only for a manual record action, "
                         "and a referenced playbook takes inputs")

    task = _get(resp, "task_id")
    task_id = task[0] if isinstance(task, list) and task else task
    out: dict[str, Any] = {"playbook": definition.get("name") or playbook, "trigger": kind,
                           "task_id": task_id, "started": bool(task_id)}
    if not task_id:
        out["note"] = "the box accepted the request but returned no task id; find the run with list_playbook_runs"
        return out
    if not wait:
        out["status"] = "started"
        return out
    run = client.playbooks.wait(str(task_id), timeout=float(timeout))
    out.update({"run_pk": str(_get(run, "pk") or ""), "status": _get(run, "status"),
                "error_message": _get(run, "error_message")})
    return out


# -- duplicates ---------------------------------------------------------------
def _h_find_duplicates(client, *, module, key, where=None, limit=50) -> Any:
    from ..query_tools import _field

    field = _field(client, module, key)
    picklist = str(field.get("form_type") or "").lower() == "picklist" or str(field.get("type") or "").lower().startswith("picklist")
    group_key = f"{key}.itemValue" if picklist else key
    body = dict(client.records(module).where_body(where)) if where else {"logic": "AND", "filters": []}
    agg = dict(body, aggregates=[{"operator": "count", "field": "uuid", "alias": "n"},
                                 {"operator": "groupby", "field": group_key, "alias": "grp"}])
    resp = client.post(f"/api/query/{module}?$limit={_GROUP_LIMIT}", agg)
    groups: dict[Any, int] = {}
    for m in (resp or {}).get("hydra:member") or []:
        v = m.get("grp")
        if v is None or (isinstance(v, str) and not v.strip()):
            continue  # an empty key is not a duplicate of anything
        groups[v] = groups.get(v, 0) + int(m.get("n") or 0)
    dups = sorted(((v, n) for v, n in groups.items() if n > 1), key=lambda t: (-t[1], str(t[0])))
    out_groups = []
    for value, count in dups[:limit]:
        flt = {"field": group_key, "operator": "eq", "value": value}
        rows = client.post(f"/api/query/{module}?$limit={_SHOWN}",
                           dict(body, filters=[*(body.get("filters") or []), flt]) if body.get("filters") else
                           {"logic": "AND", "filters": [flt]})
        members = (rows or {}).get("hydra:member") or []
        out_groups.append({"value": value, "count": count,
                           "records": [{"uuid": m.get("uuid"), "@id": m.get("@id"), "createDate": m.get("createDate")}
                                       for m in members[:_SHOWN]],
                           **({"more": count - _SHOWN} if count > _SHOWN else {})})
    out: dict[str, Any] = {"module": module, "key": key, "where": where or None,
                           "duplicate_keys": len(dups), "duplicate_records": sum(n for _, n in dups),
                           "groups": out_groups}
    if len(dups) > limit:
        out["omitted_keys"] = len(dups) - limit
    if not dups:
        out["note"] = "no key value occurs more than once"
    return out


# -- diagnose_trigger ---------------------------------------------------------
def _h_diagnose_trigger(client, *, playbook, record, module=None) -> Any:
    from ..trigger_check import diagnose

    rec_module, rec_uuid = _parse_record(record, module)
    definition = _as_dict(client.playbooks.get_definition(playbook, relationships=True))
    rec = _as_dict(client.records(rec_module).get(rec_uuid))
    pb_uuid = str(definition.get("uuid") or "")
    history = client.playbooks.execution_history(playbook_uuid=pb_uuid, limit=100) if pb_uuid else []
    runs = [{"pk": _get(r, "pk"), "status": _get(r, "status"), "created": _get(r, "created")} for r in history or []]
    out = diagnose(playbook=definition, record=rec, record_module=rec_module, runs=runs, requested_module=module)
    out.update({"playbook": definition.get("name") or playbook, "record": {"module": rec_module, "uuid": rec_uuid}})
    return out


# -- specs --------------------------------------------------------------------
DIAGNOSIS_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "diagnose_trigger",
        "Explain why a record trigger did not fire for a record. Checks, in order: the playbook is active; "
        "the trigger is a record trigger (create or update) and its module is the record's module; the "
        "record was created or updated as the trigger needs; each fieldbasedtrigger condition against the "
        "record (the first false one is named with the record's value and the expected value); and whether "
        "any run of the playbook started after the record was created. Operators it cannot evaluate from the "
        "record alone (e.g. 'changed') are reported as cannot evaluate, never guessed. Returns verdict, "
        "likely_cause, checks, filters and runs_after_record.",
        _obj({"playbook": {**_STR, "description": "Playbook name or uuid."},
              "record": {**_STR, "description": "Record uuid (with module) or IRI like /api/3/alerts/<uuid>."},
              "module": {**_STR, "description": "Module of the record, when the record is given as a uuid."}},
             ["playbook", "record"]),
        _h_diagnose_trigger,
    ),
    ToolSpec(
        "run_playbook",
        "Run an already-published playbook by name, and return its run pk and status. A manual playbook runs "
        "without a record, or on one record (record=<uuid>, module=<module>); a referenced playbook takes "
        "inputs={...}; an API-route playbook is called on its route with inputs as the body. A playbook "
        "triggered by a record change or a schedule is not started here (create or update a record, or use "
        "trigger_schedule_now). wait=true blocks until the run finishes.",
        _obj({"playbook": {**_STR, "description": "Playbook name or uuid."},
              "record": {**_STR, "description": "Record uuid or IRI, for a manual record action."},
              "module": {**_STR, "description": "Module of the record, when given as a uuid."},
              "inputs": {"type": "object", "description": "Input variables for a referenced playbook."},
              "wait": {"type": "boolean", "description": "Wait for the run to finish (default true)."},
              "timeout": {"type": "number", "description": "Seconds to wait when wait=true (default 300)."}},
             ["playbook"]),
        _h_run_playbook,
        mutating=True,
    ),
    ToolSpec(
        "list_pending_inputs",
        "List the playbook inputs and approvals waiting for a person (manual input and approval steps), with "
        "the run, the input id, the assignee and the options. Filter by playbook name or run pk. Answer one "
        "with answer_input.",
        _obj({"playbook": {**_STR, "description": "Only inputs of this playbook (name)."},
              "run": {**_STR, "description": "Only inputs of this run (pk)."}}),
        _h_list_pending_inputs,
    ),
    ToolSpec(
        "answer_input",
        "Answer a waiting manual input or approval by its input id and an option (its label or its index), "
        "which resumes the playbook. It acts as the caller: confirm only after the user has chosen the option.",
        _obj({"input_id": {"type": "integer", "description": "The input id from list_pending_inputs."},
              "option": {**_STR, "description": "The option label (e.g. Approve) or its index (0-based)."},
              "inputs": {"type": "object", "description": "Values for the prompt's own fields, if it has any."}},
             ["input_id", "option"]),
        _h_answer_input,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "find_duplicates",
        "Find duplicate records: the records of a module grouped by a key field, keeping the key values that "
        "occur more than once, with their record uuids. Counts on the server in one call. Use it for "
        "'it is making duplicates': the key that repeats shows which field the playbook or ingestion must match on.",
        _obj({"module": {**_STR, "description": "Module, e.g. alerts."},
              "key": {**_STR, "description": "Field the duplicates share, e.g. name or sourceId."},
              "where": {**_STR, "description": "Terse predicate to limit the records (as count_records)."},
              "limit": {"type": "integer", "description": "Most duplicate keys to list (default 50)."}},
             ["module", "key"]),
        _h_find_duplicates,
    ),
)
