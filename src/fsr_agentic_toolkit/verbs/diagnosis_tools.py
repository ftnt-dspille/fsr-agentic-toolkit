"""Diagnosis and run tools: why a record trigger did not fire, pending approvals,
duplicates, running a published playbook by name, and connector configuration names.

Kept out of ``tools.py`` (the registry is shared by several concurrent edits): the
handlers here are registered through :data:`DIAGNOSIS_SPECS`.
"""
from __future__ import annotations

import re
from typing import Any

from pyfsr.projection import to_jsonable

from ..filters import typed_body
from ..spec import ToolSpec, _obj

_STR = {"type": "string"}
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_GROUP_LIMIT = 5000  # the platform truncates a group-by here; the same ceiling the group-by count uses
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
                         "configurations (create one with setup_connector)")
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
    # The prompt's title is its schema title (the step's `title:`); a pending row from the run-scoped listing
    # carries it only there.
    title = _get(item, "title") or _get(_prompt_schema(detail), "title") or _get(_prompt_schema(item), "title")
    return {"input_id": _get(item, "id"), "title": title,
            "is_approval": bool(_get(item, "is_approval")), "run": str(_get(detail, "workflow") or "") or None,
            "step_id": _get(detail, "step_id") or _get(item, "step_id"),
            "assigned": None if assigned in (None, "", "none") else assigned,
            "assignees": _assignees(item) or _assignees(detail),
            "options": _option_labels(detail), "fields": _field_names(detail),
            "field_info": _field_info(detail), "created": _get(item, "created")}


def _prompt_schema(detail: Any) -> Any:
    """The prompt's ``input.schema`` (title, description, inputVariables): a dict from the raw record, or a
    pyfsr model (``schema_``). A pydantic model's ``schema`` is a method, so it is never taken."""
    form = _get(detail, "input")
    for name in ("schema_", "schema"):
        cand = _get(form, name)
        if cand is not None and not callable(cand):
            return cand
    return None


def _input_variables(detail: Any) -> list[Any]:
    """The form fields a prompt declares. The box keeps them at ``input.schema.inputVariables`` (the wire
    shape the Manual Input step writes). The flat ``inputs`` list is read only as a fallback: the box never
    returns it on a prompt, which is why a comment textarea showed as ``fields: []``."""
    variables = _get(_prompt_schema(detail), "inputVariables") or _get(detail, "inputs") or []
    return [v for v in variables if v is not None]


def _field_info(detail: Any) -> list[dict[str, Any]]:
    """Each declared field: its ``name`` (the key answer_input takes), label, form kind and whether it is required.
    Empty for an options-only gate."""
    out: list[dict[str, Any]] = []
    for f in _input_variables(detail):
        name = _get(f, "name")
        if not name:
            continue
        row: dict[str, Any] = {"name": str(name), "label": _get(f, "label") or str(name),
                               "kind": _get(f, "formType") or _get(f, "type") or None,
                               "required": bool(_get(f, "required"))}
        out.append(row)
    return out


def _field_names(detail: Any) -> list[str]:
    """The names of the form fields a prompt asks for, empty for an options-only gate."""
    return [str(f["name"]) for f in _field_info(detail)]


def _pending_from_full_rows(client: Any, *, run_pk: str | None, limit: int) -> list[dict[str, Any]] | None:
    """Every pending input from the filterable GET (``manual_input.find``), or None when it cannot be read.

    One request (one page per 30 rows) instead of two inbox reads plus a ``retrieve`` per input: its rows
    are full (numeric ``workflow`` run pk, ``input.schema`` with the title and fields, ``response_mapping``
    with the options, ``owner_details``) and it lists the unauthenticated inputs too. A run is filtered on
    the server (``workflow=<pk>``). On an 8.0.1 box with 23 pending inputs: 26 calls / 6.2s down to one.
    """
    try:
        found = client.manual_input.find(workflow=run_pk) if run_pk else client.manual_input.find()
    except Exception:  # noqa: BLE001 -- fall back to the inbox listing (a run the filter rejects, an older build)
        return None
    return [_input_row(m, m) for m in list(found)[:limit]]


def _template_of(client: Any, run_id: str, cache: dict[str, str | None]) -> str | None:
    """The playbook (template) uuid a run belongs to, cached per run."""
    if run_id not in cache:
        try:
            tpl = _get(client.playbooks.get_execution(run_id), "template_iri")
            cache[run_id] = str(tpl).rsplit("/", 1)[-1] if tpl else None
        except Exception:  # noqa: BLE001 -- a run that cannot be read cannot be matched to the playbook
            cache[run_id] = None
    return cache[run_id]


def pending_inputs(client: Any, *, run_pk: str | None = None, playbook: str | None = None,
                   assigned_to: str = "all", limit: int = 200) -> list[dict[str, Any]]:
    """The pending manual inputs (approvals and prompts), optionally for one run or one playbook.

    The inbox (``list_wfinput``, POST) is the source. Its rows carry an encrypted run token, so a
    row is matched to a run through its detail (``retrieve``: the numeric run pk and the options).
    The inbox is read twice, with ``unauthenticated_input`` off and on: a record-linked prompt
    (a Manual Input step with ``record:``, e.g. an external email recipient's approval) is listed
    only by the ``True`` read, so the ``False`` read alone drops it. Each row is opened with the
    same flag it was listed under. The run-scoped GET is added as a second source for a run, since
    either listing alone has under-reported a waiting input on some builds.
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

    if assigned_to == "all":
        fast = _pending_from_full_rows(client, run_pk=run_pk, limit=limit)
        if fast is not None:
            return [r for r in fast if not template or (r["run"] and _template_of(client, r["run"], run_cache) == template)]

    def run_template(run_id: str) -> str | None:
        if run_id not in run_cache:
            try:
                full = client.playbooks.get_execution(run_id)
                tpl = _get(full, "template_iri")
                run_cache[run_id] = str(tpl).rsplit("/", 1)[-1] if tpl else None
            except Exception:  # noqa: BLE001 -- a run that cannot be read cannot be matched to the playbook
                run_cache[run_id] = None
        return run_cache[run_id]

    listed: list[tuple[Any, bool]] = []
    seen: set[Any] = set()
    for unauthenticated in (False, True):
        for item in mi.list(assigned_to=assigned_to, limit=None, unauthenticated_input=unauthenticated):
            if _get(item, "id") not in seen:
                seen.add(_get(item, "id"))
                listed.append((item, unauthenticated))

    for item, unauthenticated in listed[:limit]:
        try:
            detail = mi.retrieve(_get(item, "id"), unauthenticated_input=unauthenticated)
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


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _run_pk(client: Any, run: Any) -> str | None:
    """The numeric run pk for ``run``: a pk as given, or the top-level run a task_id (uuid) belongs to.
    None when neither reads (a typo, or a run the log no longer lists)."""
    text = str(run).strip()
    if text.isdigit():
        return text
    if not _UUID.fullmatch(text):
        return None
    try:
        resp = client.playbooks.log_list(task_id=text, limit=50)
    except Exception:  # noqa: BLE001 -- a task id the log cannot read has no pk to report
        return None
    # log_list answers a Hydra collection of RunSummary rows (a child run shares its parent's task_id,
    # so the top-level row, the one with no parent_wf, is the run).
    members = list(getattr(resp, "members", None) or (resp.get("hydra:member") if isinstance(resp, dict) else []) or [])
    root = next((m for m in members if not _get(m, "parent_wf")), members[0] if members else None)
    if root is None:
        return None
    pk = str(_get(root, "pk") or "")
    if pk.isdigit():
        return pk
    tail = str(_get(root, "@id") or "").rstrip("/").rsplit("/", 1)[-1]
    return tail if tail.isdigit() else None


def _run_status(client: Any, pk: str) -> str | None:
    """The run's status (finished, terminated, ...) from its execution record, or None when the pk reads nothing."""
    try:
        status = _get(client.playbooks.get_execution(str(pk)), "status")
    except Exception:  # noqa: BLE001 -- a pk the box does not know has no status to report
        return None
    return str(status) if status else None


def _is_bad_run_choice(exc: Exception) -> bool:
    """True for the 400 the box answers to a run filter whose pk is not a run it can list
    (a run that is no longer listed, a typo): its ``workflow`` filter is a choice field, and the
    choice is "Select a valid choice"."""
    resp = getattr(exc, "response", None)
    body = str(getattr(resp, "text", "") or "") + str(exc)
    return getattr(resp, "status_code", None) == 400 and "Select a valid choice" in body


def _h_list_pending_inputs(client, *, playbook=None, run=None) -> Any:
    """Pending inputs, optionally for one run (its pk, or its task_id). A run with nothing waiting (finished,
    terminated or unknown) is an empty list with the run's status, never a raw 400."""
    if not run:
        rows = pending_inputs(client, playbook=playbook)
        out: dict[str, Any] = {"inputs": rows, "count": len(rows)}
        if not rows:
            out["note"] = ("none pending in the inbox (assigned_to=all). A playbook paused on a manual input "
                           "shows here; a team-assigned input is visible to members of that team")
        return out
    pk = _run_pk(client, run)
    if pk is None:
        return {"inputs": [], "count": 0, "run": str(run), "run_status": "not found",
                "note": f"no run {run} on this box; pass the run's numeric pk (or its task_id)"}
    try:
        rows = pending_inputs(client, run_pk=pk, playbook=playbook)
    except Exception as exc:  # only the run-filter 400 is an answer; anything else is a real error
        if not _is_bad_run_choice(exc):
            raise
        rows = []
    status = _run_status(client, pk)
    out = {"inputs": rows, "count": len(rows), "run": pk, "run_status": status or "not found"}
    if str(run) != pk:
        out["task_id"] = str(run)
    if not rows:
        if status is None:
            out["note"] = f"run {pk} is not readable on this box; check the pk"
        else:
            out["note"] = f"run {pk} is {status}; no manual input is waiting on it"
    return out


def _h_answer_input(client, *, input_id, option, inputs=None) -> Any:
    prompt = client.manual_input.retrieve(input_id)
    labels = _option_labels(prompt)
    choice: int | str = int(option) if str(option).lstrip("-").isdigit() else str(option)
    if isinstance(choice, str) and labels and choice.lower() not in (x.lower() for x in labels):
        raise ValueError(f"input {input_id} has no option {choice!r}; its options are: {', '.join(labels)}")
    fields = _field_info(prompt)
    names = [f["name"] for f in fields]
    values = dict(inputs or {})
    unknown = [k for k in values if k not in names]
    if unknown:
        have = ", ".join(names) if names else "none (this prompt has no form fields; answer with option only)"
        raise ValueError(f"input {input_id} has no field(s) {unknown}; its fields are: {have}")
    missing = [f["name"] for f in fields if f["required"] and values.get(f["name"]) in (None, "")]
    if missing:
        raise ValueError(f"input {input_id} needs a value for required field(s) {missing}: pass inputs={{...}}")
    res = client.manual_input.answer(input_id=int(input_id), option=choice, inputs=values or None)
    out: dict[str, Any] = {"input_id": int(input_id), "option": choice, "resumed": to_jsonable(res)}
    if values:
        out["fields"] = sorted(values)
    return out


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


def _run_pk_for_task(client, task_id: str, attempts: int = 3, delay: float = 1.0) -> str | None:
    """The run pk the box created for a trigger's task id. The run row can lag the trigger by a moment,
    so a few short tries; ``None`` if it is not there yet (the caller still has the task id)."""
    import time

    for i in range(attempts):
        try:
            page = client.playbooks.log_list(task_id=task_id, limit=1)
            for member in getattr(page, "members", None) or []:
                pk = _get(member, "pk")
                if pk:
                    return str(pk)
        except Exception:  # noqa: BLE001 -- a read hiccup only costs the pk, never the run
            return None
        if i < attempts - 1:
            time.sleep(delay)
    return None


def _collection_name(client, coll: Any) -> str:
    """A collection's display name from the definition's ``collection`` (a dict, or an IRI to look up)."""
    if isinstance(coll, dict):
        return str(coll.get("name") or coll.get("uuid") or "?")
    text = str(coll or "")
    uuid = text.rstrip("/").rsplit("/", 1)[-1]
    try:
        return str(_as_dict(client.records("workflow_collections").get(uuid)).get("name") or uuid)
    except Exception:  # noqa: BLE001 -- the name is a courtesy; the uuid still tells the collections apart
        return uuid or "?"


def _resolve_playbook(client, playbook: str, collection: str | None) -> dict[str, Any]:
    """The playbook definition, found by name (and collection) before anything runs.

    Live: 18 of 778 playbook names on one box are in more than one collection, and a bare name silently took the
    first. A name that is not unique now stops with the collections it is in; ``collection=`` picks one.
    """
    ref = str(playbook).strip()
    if _UUID.fullmatch(ref) or ref.startswith("/api/3/"):
        return _as_dict(client.playbooks.get_definition(ref, relationships=True))
    found = _as_dict(client.playbooks.resolve(ref, collection=collection)) if collection else None
    if collection and not found:
        raise ValueError(f"no playbook named {ref!r} in collection {collection!r}; check both names (list_playbook_runs or "
                         "find_records on workflows shows names)")
    if not collection:
        finder = getattr(client.playbooks, "find", None)
        if finder is None:  # a client without a search: let the definition lookup resolve the name
            return _as_dict(client.playbooks.get_definition(ref, relationships=True))
        rows = [_as_dict(w) for w in finder(name=ref, limit=20)]
        if not rows:
            raise ValueError(f"no playbook named {ref!r}: names are exact; pass collection= to scope the lookup")
        if len(rows) > 1:
            where = sorted({_collection_name(client, r.get("collection")) for r in rows})
            raise ValueError(f"{len(rows)} playbooks are named {ref!r} (collections: {', '.join(where)}): "
                             "pass collection=<name> to pick one")
        found = rows[0]
    return _as_dict(client.playbooks.get_definition(str(found.get("uuid")), relationships=True))


def _declared_inputs(args: dict[str, Any], parameters: Any) -> dict[str, dict[str, Any]]:
    """The inputs a trigger declares, by name: its inputVariables rows, plus bare playbook ``parameters``."""
    out: dict[str, dict[str, Any]] = {}
    for iv in (args or {}).get("inputVariables") or []:
        if isinstance(iv, dict) and isinstance(iv.get("name"), str) and iv["name"]:
            out[iv["name"]] = iv
        elif isinstance(iv, str) and iv:
            out[iv] = {}
    names = parameters.keys() if isinstance(parameters, dict) else (parameters or [])
    for n in names:
        if isinstance(n, str) and n and n not in out:
            out[n] = {}
    return out


def _check_inputs(playbook: str, declared: dict[str, dict[str, Any]], inputs: dict[str, Any] | None) -> dict[str, Any]:
    """Fail before the run on an input the playbook does not declare or a required one that is missing.

    Returns the values to send: what was given, plus any declared plain-text default that was not given (the
    designer's default is not applied on a record run, so a playbook read an empty value).
    """
    given = dict(inputs or {})
    if not declared and given:
        raise ValueError(f"{playbook!r} declares no inputs, but inputs {sorted(given)} were passed: drop inputs=, or add "
                         "the input to the playbook's start step first")
    unknown = [k for k in given if k not in declared]
    if unknown:
        import difflib

        hints = {k: difflib.get_close_matches(k, list(declared), n=1) for k in unknown}
        near = "; ".join(f"{k!r} (did you mean {v[0]!r}?)" for k, v in hints.items() if v)
        raise ValueError(f"{playbook!r} has no input(s) {unknown}; it declares: {', '.join(sorted(declared))}"
                         + (f". {near}" if near else ""))
    send = dict(given)
    missing = []
    for name, spec in declared.items():
        if send.get(name) not in (None, ""):
            continue
        default = spec.get("defaultValue")
        if isinstance(default, str) and default and "{{" not in default:
            send[name] = default
        elif spec.get("required") is True:
            missing.append(name)
    if missing:
        raise ValueError(f"{playbook!r} needs input(s) {missing}: pass inputs={{...}}")
    return send


def _h_run_playbook(client, *, playbook, record=None, module=None, inputs=None, wait=True, timeout=300,
                     answers=None, collection=None) -> Any:
    if answers and not wait:
        raise ValueError("answers= needs wait=true: the gates are answered while the run is waited on")
    definition = _resolve_playbook(client, playbook, collection)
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
        if not module and not str(record).startswith("/api/3/"):
            mods = [m for m in (args.get("resources") or []) if isinstance(m, str)]
            if len(mods) == 1:
                module = mods[0]  # the playbook's trigger names its one module, so a bare uuid is enough
            elif len(mods) > 1:
                raise ValueError(f"{playbook!r} runs on {', '.join(mods)}: pass module=<one of them>, or the record as an IRI")
        rec_module, rec_uuid = _parse_record(record, module)
        resources = [m for m in (args.get("resources") or []) if isinstance(m, str)]
        if resources and rec_module not in resources:
            raise ValueError(f"{playbook!r} runs on {', '.join(resources)}, not {rec_module}: use a record of that module")
        route = args.get("route")
        if not route:
            raise ValueError(f"{playbook!r} has no route on its trigger step; cannot start it on a record")
        send = _check_inputs(str(definition.get("name") or playbook),
                             _declared_inputs(args, definition.get("parameters")), inputs)
        try:
            if hasattr(client, "records"):
                client.records(rec_module).get(rec_uuid)
        except Exception as exc:
            if "404" in str(exc) or "not found" in str(exc).lower():
                raise ValueError(f"no {rec_module} record {rec_uuid}: check the uuid (find_records finds it by name)") from exc
            raise
        # A record-action trigger takes its input values as env= (they land in vars.input.params); inputs= is refused.
        resp = client.playbooks.trigger_action(str(route), module=rec_module, record_uuid=rec_uuid,
                                               playbook_uuid=pb_uuid or None, env=send or None)
    elif kind in ("manual", "referenced") and not record:
        # The manual-execute route: a manual playbook (its Execute button) or a referenced one, with inputs.
        # Declared inputs go both as inputs= (vars.inputs) and as trigger values (vars.input.params).
        from ..trigger_check import declared_input_names, input_env_mirror
        send = _check_inputs(str(definition.get("name") or playbook),
                             _declared_inputs(args, definition.get("parameters")), inputs)
        mirror = input_env_mirror(send, declared_input_names(args, definition.get("parameters")))
        resp = client.playbooks.trigger(pb_uuid or playbook, inputs=send or None, env=mirror or None)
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
                "scheduled": "it runs on a schedule: schedule_playbook(action=\"run_now\") fires its schedule"}.get(
            kind, "its trigger is not one run_playbook can start")
        raise ValueError(f"{playbook!r} cannot be started directly ({kind} trigger): {hint}")
    else:
        raise ValueError(f"{playbook!r} is a {kind} trigger: pass a record only for a manual record action, "
                         "and a referenced playbook takes inputs")

    task = _get(resp, "task_id")
    task_id = task[0] if isinstance(task, list) and task else task
    # A bare start (designer "Referenced", cybersponse.abstract_trigger) is started by a person through the same
    # Execute route as a manual one, so it is reported as manual; the designer's own type rides along as trigger_step.
    out: dict[str, Any] = {"playbook": definition.get("name") or playbook,
                           "trigger": "manual" if kind in ("manual", "referenced") else kind,
                           "trigger_step": st.get("name"), "task_id": task_id, "started": bool(task_id)}
    if pb_uuid:
        out["playbook_uuid"] = pb_uuid
    if "send" in locals() and send:
        out["inputs_sent"] = send
    if not task_id:
        out["note"] = "the box accepted the request but returned no task id; find the run with list_playbook_runs"
        return out
    if not wait:
        out["status"] = "started"
        run_pk = _run_pk_for_task(client, str(task_id))
        if run_pk:
            out["run_pk"] = run_pk  # the pk list_pending_inputs(run=...) and get_playbook_run(run_pk=...) take
        return out
    return _wait_or_pause(client, out, str(task_id), timeout=float(timeout), answers=answers)


_PAUSE_HINT = ("the run is waiting on a person: ask the user which option to choose (show them the prompt and "
               "options below), then call answer_input(input_id=<id>, option=<chosen>) and read the "
               "run back with get_playbook_run. Do not answer the gate without the user's choice.")


def _wait_or_pause(client, out: dict[str, Any], task_id: str, *, timeout: float,
                   answers: dict[str, Any] | None) -> dict[str, Any]:
    """Wait for a started run. Stop early when it pauses at a manual_input/approval gate: report the open
    gates inline (answer them with answer_input, never here) unless ``answers`` decides them up front."""
    from pyfsr.api.playbooks import match_answer

    state: dict[str, Any] = {"run_pk": None, "paused": [], "answered": []}

    def on_poll(_progress: Any) -> bool | None:
        if state["run_pk"] is None:
            state["run_pk"] = _run_pk_for_task(client, task_id, attempts=1)
        if state["run_pk"] is None:
            return None
        try:
            pending = pending_inputs(client, run_pk=state["run_pk"])
        except Exception:  # noqa: BLE001 -- an unreadable inbox must not end the wait; the run is still waited on
            return None
        if not pending:
            return None
        if answers:
            unmatched = []
            for row in pending:
                key, value = match_answer(answers, row.get("title"), [])
                if key is None:
                    unmatched.append(row)
                    continue
                client.manual_input.answer(input_id=int(row["input_id"]), option=value)
                state["answered"].append({"input_id": row["input_id"], "title": row.get("title"), "chose": value,
                                          "matched_key": key})
            if not unmatched:
                return None  # every open gate was decided here; keep waiting for the run to finish
            state["paused"] = unmatched
            return False  # pyfsr stops the wait on False
        state["paused"] = pending
        return False  # pyfsr stops the wait on False: a person has to choose

    try:
        client.playbooks.wait_for_task(task_id, timeout=timeout, on_poll=on_poll)
    except TimeoutError:
        out.update({"run_pk": state["run_pk"] or "", "status": "timed out",
                    "note": f"no terminal state within {timeout:g}s"})
        return out
    if state["answered"]:
        out["answered"] = state["answered"]
    if state["paused"]:
        out.update({"run_pk": state["run_pk"] or "", "status": "awaiting input",
                    "pending_inputs": [{k: r.get(k) for k in ("input_id", "title", "options", "is_approval",
                                                               "assigned", "fields")}
                                       for r in state["paused"]],
                    "hint": _PAUSE_HINT})
        return out
    run = client.playbooks.wait(task_id, timeout=timeout)
    out.update({"run_pk": str(_get(run, "pk") or state["run_pk"] or ""), "status": _get(run, "status"),
                "error_message": _get(run, "error_message")})
    return out


# -- duplicates ---------------------------------------------------------------
def _h_find_duplicates(client, *, module, key, where=None, limit=50, min_count=2) -> Any:
    from ..query_tools import _field

    field = _field(client, module, key)
    picklist = str(field.get("form_type") or "").lower() == "picklist" or str(field.get("type") or "").lower().startswith("picklist")
    group_key = f"{key}.itemValue" if picklist else key
    body = typed_body(dict(client.records(module).where_body(where))) if where else {"logic": "AND", "filters": []}
    agg = dict(body, aggregates=[{"operator": "count", "field": "uuid", "alias": "n"},
                                 {"operator": "groupby", "field": group_key, "alias": "grp"}])
    resp = client.post(f"/api/query/{module}?$limit={_GROUP_LIMIT}", agg)
    groups: dict[Any, int] = {}
    for m in (resp or {}).get("hydra:member") or []:
        v = m.get("grp")
        if v is None or (isinstance(v, str) and not v.strip()):
            continue  # an empty key is not a duplicate of anything
        groups[v] = groups.get(v, 0) + int(m.get("n") or 0)
    dups = sorted(((v, n) for v, n in groups.items() if n >= min_count), key=lambda t: (-t[1], str(t[0])))
    out_groups = []
    for value, count in dups[:limit]:
        flt = {"field": group_key, "operator": "eq", "value": value}
        rows = client.post(f"/api/query/{module}?$limit={_SHOWN}",
                           typed_body({**body, "filters": [*(body.get("filters") or []), flt]}))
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
        out["note"] = ("no key value occurs more than once" if min_count == 2
                       else f"no key value occurs in {min_count} or more records")
    return out


# -- record-trigger check (debug_playbook_run's trigger) ---------------------------------------------------------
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


def _h_terminate_playbook_run(client, *, run_pk) -> Any:
    """Cancel a run that is parked on a person and will never resume (its playbook was deleted or its gate is
    stale): the UI's Terminate, then a read-back of the run and of the pending inputs it left. An input the
    terminated run still holds is deleted, since nothing can answer it any more."""
    from ..workflows.run_view import status_kind

    pk = str(run_pk).strip()
    before = _get(client.playbooks.get_execution(pk), "status")
    if status_kind(before) not in ("awaiting", "running"):
        raise ValueError(f"run {pk} is {before!r}: only a run that is awaiting or running can be terminated")
    resp = client.playbooks.terminate(pk)
    after = str(_get(client.playbooks.get_execution(pk), "status") or "")
    leftover = pending_inputs(client, run_pk=pk)
    deleted: list[Any] = []
    for row in leftover:
        client.manual_input.delete(int(row["input_id"]))
        deleted.append(row["input_id"])
    still = pending_inputs(client, run_pk=pk) if deleted else leftover
    return {"run_pk": pk, "status_before": before, "status_after": after, "terminate": to_jsonable(resp),
            "inputs_deleted": deleted, "pending_after": [r["input_id"] for r in still],
            "verified": after.lower() in ("terminated", "cancelled", "canceled", "failed", "finished") and not still}


# -- specs --------------------------------------------------------------------
DIAGNOSIS_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "run_playbook",
        "Run an already-published playbook by name, and return its run pk and status. Names are the way in: "
        "playbook=<name> with collection=<name> (a name in more than one collection must say which). A manual "
        "playbook runs without a record, or on one record (record=<uuid or /api/3/alerts/<uuid>>; module is read "
        "from the playbook's trigger when it names one); a referenced playbook takes "
        "inputs={...}; an API-route playbook is called on its route with inputs as the body. inputs are checked "
        "before the run: an undeclared name or a missing required one stops with the declared names, and a "
        "declared default is filled in. A playbook "
        "triggered by a record change or a schedule is not started here (create or update a record, or use "
        "schedule_playbook action='run_now'). wait=true blocks until the run finishes.",
        _obj({"playbook": {**_STR, "description": "Playbook name (preferred) or uuid."},
              "collection": {**_STR, "description": "Collection name, to pick the playbook when its name is in "
                             "more than one collection."},
              "record": {**_STR, "description": "Record uuid or IRI, for a manual record action."},
              "module": {**_STR, "description": "Module of the record, when given as a uuid."},
              "inputs": {"type": "object", "description": "Input values for a referenced playbook. A declared input "
                         "reads as vars.input.params.<name> (the form every start path fills); vars.inputs.<name> "
                         "is filled too."},
              "answers": {"type": "object", "description": "Decide the run's manual_input/approval gates up front, "
                          "keyed by the prompt's title (or a \"re:<pattern>\" key). Use only when the user has already "
                          "chosen the option. Needs wait=true. Without it a paused run returns its open gates for "
                          "the user to decide."},
              "wait": {"type": "boolean", "description": "Wait for the run to finish (default true). A run that "
                       "pauses at a gate returns its pending inputs instead of waiting."},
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
        "terminate_playbook_run",
        "Cancel a playbook run that is awaiting a person (or running) and will never resume, for example one whose "
        "playbook was deleted. Terminates the run, reads it back, and deletes any pending input it left. A run "
        "that has finished is refused. Use answer_input instead when the run can still resume and the user has "
        "chosen an option.",
        _obj({"run_pk": {**_STR, "description": "The run's pk (from list_pending_inputs or get_playbook_run)."}},
             ["run_pk"]),
        _h_terminate_playbook_run,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "answer_input",
        "Answer a waiting manual input or approval by its input id and an option (its label or its index), "
        "which resumes the playbook. It acts as the caller: answer only after the user has chosen the option.",
        _obj({"input_id": {"type": "integer", "description": "The input id from list_pending_inputs."},
              "option": {**_STR, "description": "The option label (e.g. Approve) or its index (0-based)."},
              "inputs": {"type": "object", "description": "Values for the prompt's form fields, keyed by field name "
                         "(list_pending_inputs lists them under fields, e.g. {\"comment\": \"...\"}). Unknown names "
                         "are refused; a required field must be given."}},
             ["input_id", "option"]),
        _h_answer_input,
        mutating=True,  # resumes a run; it deletes and replaces nothing, so not destructive
    ),
)
