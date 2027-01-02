"""Framework-agnostic tool registry for driving FortiSOAR from an LLM agent.

This is the foundation of pyfsr's AI/agent surface: a declarative catalogue of
the core FortiSOAR operations (record CRUD, discovery, picklists, connectors,
playbook runs) as JSON-Schema tool definitions, plus a :func:`dispatch` that
executes a tool call against a live :class:`~pyfsr.client.FortiSOAR` client and
returns JSON-serializable, token-trimmed results.

It is deliberately transport-neutral -- no MCP, no provider SDK -- so it can feed:

- the optional bundled MCP server (``python -m fsr_agentic_toolkit.verbs.mcp``, a thin consumer),
- Anthropic tool-use (:func:`to_anthropic_tools`),
- OpenAI-style function calling (:func:`to_openai_tools`),
- or any home-grown agent loop (:func:`tool_schemas` + :func:`dispatch`).

Example::

    from pyfsr import FortiSOAR
    from fsr_agentic_toolkit.verbs.tools import to_anthropic_tools, dispatch

    client = FortiSOAR("soar.example.com", token=api_key)
    tools = to_anthropic_tools()                       # feed to Claude
    # ... model decides to call a tool ...
    result = dispatch(client, "find_records",
                      {"module": "alerts", "summary": True, "limit": 10})

Every result is JSON-safe and every failure is returned as a structured
``{"error": {...}}`` dict (never a raised exception), so an agent can read the
message and self-correct.
"""

from __future__ import annotations

import contextlib
import dataclasses
import difflib
import json
import logging
import os
import re
import tarfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pyfsr.exceptions import (
    ConfigurationExistsError,
    ConfigValidationError,
    ConnectorConfigNotFoundError,
    FortiSOARException,
    PicklistResolutionError,
    ResourceNotFoundError,
    UnsupportedAuthOperationError,
)
from pyfsr.exceptions import PermissionError as FortiSOARPermissionError
from pyfsr.projection import project, to_jsonable
from pyfsr.schema import OwnershipNotSupported
from pyfsr.utils.validation import is_uuid

# --------------------------------------------------------------------------- spec
from ..filters import typed_body
from ..spec import ToolSpec, _obj
from .archetypes import map_use_case
from .lanes import INDEPENDENT_TOOLS, bind, login_key, same_box

# Reusable schema fragments -------------------------------------------------

_MODULE = {
    "type": "string",
    "description": "Module type, e.g. 'alerts' or 'incidents'. Use list_modules to discover.",
}
_REF = {
    "type": "string",
    "description": "Record reference: bare uuid, 'module:uuid' shorthand, or full /api/3/... IRI.",
}
_FIELDS = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Return only these fields (the record's @id/uuid are always kept).",
}
_SUMMARY = {
    "type": "boolean",
    "description": "Return a compact identity + triage summary instead of the full record(s).",
}
_LIMIT = {"type": "integer", "description": "Maximum number of records to return.", "minimum": 1}
_CONNECTOR = {
    "type": "string",
    "description": "Connector name, e.g. 'virustotal' or 'code-snippet'. Use list_connectors to discover.",
}
_CONFIG = {
    "type": "object",
    "description": "Connector configuration field values (the connector's own field map). "
    "Use setup_connector(get_default=true) to get a complete, schema-valid starting point.",
}
_CONFIG_NAME = {
    "type": "string",
    "description": "A label for this configuration (required; what the UI shows).",
}
_CONFIG_ID = {
    "type": "string",
    "description": "A configuration UUID (the config_id). Reusing an existing one updates it.",
}
_PLAYBOOK = {
    "type": "string",
    "description": "Playbook name. Scope to one playbook by its display name.",
}
_ENTITY_UUID = {
    "type": "string",
    "description": "Record UUID to trace in the audit log (the primary filter).",
}


# --------------------------------------------------------------------------- handlers


def _h_delete_playbook_collection(client, *, collection: str, hard: bool = False) -> Any:
    """Delete one playbook collection by exact name or uuid, with every playbook in it."""
    # By name: a server-side name filter (the unfiltered list is ~1s on a box with ~90
    # collections), re-checked for an exact name. By uuid: one direct read.
    if is_uuid(collection):
        try:
            rows = [client.workflow_collections.get(collection, relationships=False)]
        except ResourceNotFoundError:
            rows = []
    else:
        rows = [c for c in client.workflow_collections.list(name=collection) if c.name == collection]
    if not rows:
        raise ValueError(f"no playbook collection named {collection!r}")
    if len(rows) > 1:
        raise ValueError(f"{len(rows)} collections are named {collection!r}; pass the uuid: "
                         + ", ".join(str(c.uuid) for c in rows))
    col = rows[0]
    client.workflow_collections.delete(col.uuid, hard=hard)
    gone = not client.workflow_collections.exists(col.uuid, show_deleted=hard)
    return {"deleted": gone, "name": col.name, "uuid": col.uuid,
            "where": "removed for good" if hard else "in the recycle bin (restorable)"}


def _h_list_roles(client, *, match: str | None = None, module: str | None = None) -> Any:
    """Roles on the box (name, description), optionally filtered by name; with ``module``, each role's rights on it."""
    roles = client.roles.list()
    if match:
        roles = [r for r in roles if match.lower() in str(r.name or "").lower()]
    rows: list[dict[str, Any]] = []
    for r in roles:
        row: dict[str, Any] = {"name": r.name}
        if r.description:
            row["description"] = str(r.description)[:120]
        if module:
            mod = module.strip("/").split("/")[-1]
            rights: set[str] = set()
            for p in client.roles.module_permissions(r.uuid):
                d = to_jsonable(p)
                m = d.get("module")
                if (m.get("type") if isinstance(m, dict) else str(m or "").strip("/").split("/")[-1]) == mod:
                    rights |= {k[3:].lower() for k in ("canCreate", "canRead", "canUpdate", "canDelete", "canExecute")
                               if d.get(k)}
            row["rights"] = sorted(rights)
        rows.append(row)
    return {"roles": rows, "count": len(rows)}


def _h_list_modules(client) -> Any:
    """List modules as ``name`` (what to show a human) + ``type`` (the API id).

    ``list_modules()`` returns ``{type, label, plural}``, but ``type`` is a slug
    (``c_v_es``, ``mitre_sub_techniques``) and ``plural`` almost always just
    echoes it, while ``label`` is the real display name (``CVE``, ``Sub-technique``).
    So we surface the label as ``name`` -- the field an agent should show when a
    user asks what modules exist -- and keep ``type`` for the calls that need the
    id (``find_records`` etc.). ``name`` is emitted only when it differs from
    ``type`` (many core modules already read cleanly: ``alerts``, ``incidents``),
    which also keeps the payload under the MCP output cap so no module is dropped.
    Shape: ``{"modules": [{"name"?, "type"}], "count"}``.
    """
    slim: list[dict[str, str]] = []
    for m in client.list_modules():
        t = m.get("type")
        entry: dict[str, str] = {"type": t}
        name = m.get("label") or m.get("plural")
        if name and name != t:
            entry = {"name": name, "type": t}
        slim.append(entry)
    return {"modules": slim, "count": len(slim)}


def _require_module(client, module: str) -> None:
    """Refuse a module that is not on the box, naming the closest real ones.

    FortiSOAR answers a query on a module that does not exist with 403 "Access Denied", which reads as a
    permission problem (an agent that guessed ``agent_lab_assets`` for ``agentlab_assets`` then reports
    that the user lacks access). Only checked when the record call itself was refused, so a good call
    costs nothing extra.
    """
    try:
        mods = client.list_modules()
    except Exception:  # noqa: BLE001 - the check is a hint; never mask the real error with it
        return
    types = {m.get("type"): (m.get("label") or m.get("plural") or "") for m in mods if m.get("type")}
    if module in types:
        return
    norm = lambda v: re.sub(r"[^a-z0-9]", "", str(v).lower())
    want = norm(module)
    exact = [t for t, lbl in types.items() if want and want in (norm(t), norm(lbl))]
    keys = {norm(t): t for t in types} | {norm(lbl): t for t, lbl in types.items() if lbl}
    near = exact or [keys[k] for k in difflib.get_close_matches(want, list(keys), n=3, cutoff=0.6)]
    near = list(dict.fromkeys(near))
    hint = ", ".join(f"{t!r} ({types[t]})" if types[t] and types[t] != t else repr(t) for t in near)
    raise ValueError(
        f"no module named {module!r} on this box"
        + (f"; did you mean {hint}?" if hint else "; list_modules shows every module name")
    )


def _h_search_records(client, *, module, **kw) -> Any:
    try:
        return _h_search_records_raw(client, module=module, **kw)
    except Exception as exc:
        if re.search(r"\b403\b|access denied", str(exc), re.IGNORECASE):
            _require_module(client, module)
        raise


def _h_find_records(client, *, module, **kw) -> Any:
    try:
        return _h_find_records_raw(client, module=module, **kw)
    except Exception as exc:
        if re.search(r"\b403\b|access denied", str(exc), re.IGNORECASE):
            _require_module(client, module)
        raise


#: Names that look like modules but are the picklist store (not a module type).
_PICKLIST_STORES = {"picklist_names": "picklists", "picklists": "picklists"}


def _taggable(client, module: str) -> bool:
    """Whether the module carries tags (``recordTags``). Read from the module's metadata; False if unknown."""
    try:
        r = client.get(f"/api/3/model_metadatas?type={module}&$limit=1")
        members = (r or {}).get("hydra:member") or []
        return bool(members and members[0].get("taggable"))
    except Exception:  # noqa: BLE001 - tags are a hint, never a reason to fail a describe
        return False


#: ``form_type`` values that just restate ``type`` (a plain text box, a picklist, a relation...): not worth a key.
_PLAIN_FORM_TYPES = {"text", "picklist", "integer", "object", "checkbox", "manyToMany"}


def _slim_field(f: Any) -> Any:
    """One field row without the boilerplate repeated on every row of a 100-field module.

    Dropped: ``required: false`` (a row with no ``required`` key is optional), a null ``picklist_name``, an empty
    ``picklist_values``, a ``title`` that is just the name spelled out, and a ``form_type`` that restates ``type``.
    Kept when they say something: ``form_type`` datetime/richtext/textarea/email/file/lookup..., ``required: true``,
    a picklist's name and values (they replace its ``type: picklists``), a title that differs from the name.
    """
    if not isinstance(f, dict):
        return f
    squash = lambda t: re.sub(r"[^a-z0-9]", "", str(t).lower())
    out = {}
    for k, v in f.items():
        if k == "required" and not v:
            continue
        if k in ("picklist_name", "picklist_values") and not v:
            continue
        if k == "title" and squash(v) == squash(f.get("name")):
            continue
        if k == "form_type" and (v in _PLAIN_FORM_TYPES or v is None):
            continue
        if k == "type" and v == "picklists" and f.get("picklist_name"):
            continue  # picklist_name + picklist_values already say it
        out[k] = v
    return out


def _h_describe_module(client, *, module: str, match=None, required_only=False, compact=False) -> Any:
    if module in _PICKLIST_STORES:
        return {
            "module": None,
            "fields": [],
            "error": None,
            "not_a_module": True,
            "note": f"{module!r} is the picklist store, not a module. Use picklists (no name lists them), "
            f"picklists(name=...) or describe_module on the module whose field is "
            "a picklist (its fields show picklist_name and picklist_values).",
        }
    # with_values: each picklist field carries its allowed values, so a picklist field is readable here.
    _drop_live_read_caches(client)
    modules_api = getattr(client, "modules", None)
    out = to_jsonable(
        modules_api.describe(module, refresh=False, with_values=True)
        if modules_api is not None
        else client.describe_module(module)
    )
    if not isinstance(out, dict):
        return out
    if not out.get("error") and _taggable(client, module):
        fields = list(out.get("fields") or [])
        if not any(isinstance(f, dict) and f.get("name") == "recordTags" for f in fields):
            fields.append(
                {
                    "name": "recordTags",
                    "title": "Tags",
                    "type": "tags",
                    "required": False,
                    "note": "the record's tags (a list); read it on the record, set it with update_record",
                }
            )
        out = {**out, "fields": fields, "tags": "recordTags"}
    out = {k: v for k, v in out.items() if k not in ("error", "available") or v}  # empty = nothing to say
    out = {**out, "fields": [_slim_field(f) for f in out.get("fields") or []]}
    if not (match or required_only or compact) or not isinstance(out, dict):
        return out
    terms = [str(t).lower() for t in ([match] if isinstance(match, str) else (match or [])) if str(t).strip()]
    keys = ("name", "title", "type", "form_type", "picklist_name")

    def keep(f: dict) -> bool:
        if required_only and not f.get("required"):
            return False
        return not terms or any(t in str(f.get(k) or "").lower() for t in terms for k in keys)

    fields = [f for f in out.get("fields") or [] if isinstance(f, dict) and keep(f)]
    if compact:
        fields = [
            {
                k: f.get(k)
                for k in ("name", "title", "type", "required", "picklist_name", "picklist_values")
                if k in f and f.get(k) not in (None, [])
            }
            for f in fields
        ]
    return {
        **out,
        "fields": fields,
        "matched": len(fields),
        "filter": {"match": terms or None, "required_only": bool(required_only), "compact": bool(compact)},
    }


_IRI_RE = re.compile(r"^/api/3/([A-Za-z0-9_]+)/([^/?#]+)$")


def _module_from_ref(module, ref) -> str:
    """The module a ref names: the caller's, or the one inside an IRI ref."""
    if module:
        return module
    m = _IRI_RE.match(str(ref or ""))
    if not m:
        raise ValueError("pass module, or a full IRI ref such as /api/3/alerts/<uuid>")
    return m.group(1)


def _h_get_record(client, *, ref, module=None, fields=None, summary=False) -> Any:
    rec = client.records(_module_from_ref(module, ref)).get(ref)
    return project(rec, fields=fields, summary=summary)


_TEXT_TYPES = {
    "string",
    "text",
    "textarea",
    "richtext",
    "html",
    "email",
    "url",
    "domain",
    "ipv4",
    "ipv6",
    "filehash",
    "phone",
}


def _text_fields(client, module) -> list[str]:
    try:
        desc = client.describe_module(module)
    except Exception:  # noqa: BLE001 - no schema means no fallback, not a failed search
        return []
    return [
        f["name"]
        for f in (desc.get("fields") or [])
        if str(f.get("type") or "").lower() in _TEXT_TYPES or str(f.get("form_type") or "").lower() in _TEXT_TYPES
    ]


_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)


def _h_search_records_raw(client, *, module, term="", limit=30, fields=None, summary=True) -> Any:
    """Free-text search. The output never repeats ``term``: a caller that checks a record is gone by looking for the
    term in this JSON would match its own echo, so the proof of absence is ``match_count`` / ``total`` (or
    find_records count_only), never a substring check."""
    page = client.records(module).search(term, limit=limit)
    out = project(page, fields=fields, summary=summary)  # a typed pyfsr Projection
    if not term or out.total:
        return to_jsonable(out) | {"match_count": out.total or 0, "search": {"strategy": "index"}}
    # $search uses the box's search index, which can miss records (a new or
    # custom module that is not indexed yet). Retry as a substring match on the
    # module's text fields, and say which strategy ran so a 0 is never silent.
    ran: dict[str, Any] = {"strategy": "index+field_match", "index_total": 0}
    names = _text_fields(client, module)
    if names:
        body = typed_body({
            "logic": "OR",
            "limit": limit,
            "filters": [{"field": n, "operator": "like", "value": f"%{term}%"} for n in names],
        })
        out = project(client.records(module).query(body), fields=fields, summary=summary)
        ran["field_match"] = {"searched_fields": names, "total": out.total or 0}
    else:
        ran["field_match"] = "skipped: no text fields found for this module"
    return to_jsonable(out) | {"match_count": out.total or 0, "search": ran}


def _picklist_fields(client, module) -> set[str]:
    try:
        desc = client.describe_module(module)
    except Exception:  # noqa: BLE001 - no schema: leave the filters as given
        return set()
    rows = getattr(desc, "fields", None) or (desc.get("fields") if isinstance(desc, dict) else None) or []
    out = set()
    for f in rows:
        get = f.get if isinstance(f, dict) else (lambda k, f=f: getattr(f, k, None))
        if "picklist" in str(get("type") or "").lower() or "picklist" in str(get("form_type") or "").lower():
            out.add(get("name"))
    return out


def _module_field_names(client, module) -> set[str]:
    try:
        desc = client.describe_module(module)
    except Exception:  # noqa: BLE001 - no schema: do not second-guess the filters
        return set()
    rows = getattr(desc, "fields", None) or (desc.get("fields") if isinstance(desc, dict) else None) or []
    return {(f.get("name") if isinstance(f, dict) else getattr(f, "name", None)) for f in rows} - {None}


def _filter_fields(filters) -> list[str]:
    out: list[str] = []
    for f in filters or []:
        if isinstance(f, dict) and isinstance(f.get("filters"), list):
            out += _filter_fields(f["filters"])
        elif isinstance(f, dict) and f.get("field"):
            out.append(str(f["field"]).split(".")[0])
    return out


# Every record carries these, but describe_module lists only the module's own attributes.
_SYSTEM_FIELDS = ("@id", "uuid", "id", "createDate", "modifyDate", "createUser", "modifyUser")


def _check_filter_fields(client, module, filters) -> None:
    """Refuse a filter on a field the module does not have, with the closest real names. Live (8.0.1): a query on
    alerts.hostIPAddress came back as an opaque "Internal Server Error" (HTTP 400), and the agent could not tell why."""
    used = [f for f in _filter_fields(filters) if f not in _SYSTEM_FIELDS]
    if not used:
        return
    names = _module_field_names(client, module)
    bad = [f for f in used if names and f not in names]
    if bad:
        import difflib

        near = {
            b: difflib.get_close_matches(b, sorted(names), n=4, cutoff=0.5)
            or [n for n in sorted(names) if b.lower()[:4] in n.lower()][:4]
            for b in bad
        }
        raise ValueError(
            f"{module} has no field {', '.join(repr(b) for b in bad)}; closest: "
            + "; ".join(f"{b} -> {', '.join(v) or 'none'}" for b, v in near.items())
            + f". describe_module(module='{module}', match='<word>', compact=true) lists matching fields."
        )


def _iso_system_dates(filters):
    """An epoch number on createDate/modifyDate as ISO-8601 UTC. Live (8.0.1): epoch seconds matched 0 rows with no
    error, epoch milliseconds were an HTTP 500; only the ISO string matched."""
    import datetime as _dt

    def iso(v):
        if isinstance(v, str) and v.strip().lstrip("-").replace(".", "", 1).isdigit():
            v = float(v)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            secs = v / 1000 if v > 1e11 else v
            return _dt.datetime.fromtimestamp(secs, _dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return v

    out = []
    for f in filters or []:
        if isinstance(f, dict) and isinstance(f.get("filters"), list):
            f = {**f, "filters": _iso_system_dates(f["filters"])}
        elif isinstance(f, dict) and f.get("field") in ("createDate", "modifyDate"):
            v = f.get("value")
            f = {**f, "value": [iso(x) for x in v] if isinstance(v, list) else iso(v)}
        out.append(f)
    return out


def _picklist_sort(client, module, sort):
    """Sort a picklist field by its rank (``<field>.orderIndex``). Live (8.0.1): a sort on a bare picklist field
    (severity) was an HTTP 500 "Internal Server Error"; ``severity.orderIndex`` sorts by the picklist's own order."""
    if not isinstance(sort, list) or not sort:
        return sort
    names = None
    out = []
    for c in sort:
        field = c.get("field") if isinstance(c, dict) else None
        if field and "." not in field:
            if names is None:
                names = _picklist_fields(client, module)
            if field in names:
                c = {**c, "field": f"{field}.orderIndex"}
        out.append(c)
    return out


def _friendly_picklist_filters(client, module, filters):
    """Point a picklist filter with a label value ("Open", ["High", "Critical"]) at
    ``<field>.itemValue``. Live-verified: ``criticality in [High, Critical]`` matched 0
    rows while ``criticality.itemValue`` matched 2, with no error either way. An IRI
    value (/api/3/picklists/...) is left on the field itself."""
    if not filters:
        return filters
    filters = _iso_system_dates(filters)
    names = None
    out = []
    for f in filters:
        if isinstance(f, dict) and isinstance(f.get("filters"), list):
            out.append({**f, "filters": _friendly_picklist_filters(client, module, f["filters"])})
            continue
        field = f.get("field") if isinstance(f, dict) else None
        vals = f.get("value") if isinstance(f, dict) else None
        vlist = vals if isinstance(vals, list) else [vals]
        labels = all(isinstance(v, str) and v and not v.startswith("/api/") for v in vlist)
        if field and "." not in field and labels:
            if names is None:
                names = _picklist_fields(client, module)
            if field in names:
                f = {**f, "field": f"{field}.itemValue"}
        out.append(f)
    return out


def _h_query_records(
    client, *, module, filters=None, logic="AND", sort=None, limit=30, fields=None, summary=True
) -> Any:
    # pyfsr's records().query refuses filters the box would widen or 500 on.
    _check_filter_fields(client, module, filters)
    body: dict[str, Any] = typed_body(
        {"logic": logic, "filters": _friendly_picklist_filters(client, module, filters or [])}
    )
    if sort:
        body["sort"] = _picklist_sort(client, module, sort)
    if limit:
        body["limit"] = limit
    page = client.records(module).query(body)
    return project(page, fields=fields, summary=summary)


def _h_find_records_raw(
    client,
    *,
    module,
    where="",
    sort=None,
    limit=30,
    fields=None,
    summary=True,
    offset=0,
    filters=None,
    logic="AND",
    count_only=False,
    group_by=None,
    top=0,
    duplicates_only=False,
    min_count=2,
) -> Any:
    """Records of a module: the terse-predicate query, plus the modes that used to be separate tools.

    count_only -> the count alone; group_by=<field> -> counts per value (count_by); group_by=<key> with
    duplicates_only -> the key values held by more than one record (find_duplicates); filters=[...] (+
    logic) -> the filter-JSON form (query_records). Otherwise the terse predicate (where).
    """
    if filters is not None and where:
        raise ValueError("give either where (the terse predicate) or filters (the JSON form), not both")
    where = _word_operators(where)
    # count_only with group_by means "the counts per value", which is what group_by returns: counting first
    # dropped the groups and answered only the total (8 of 110 blind eval runs hit it).
    if count_only and (group_by or duplicates_only):
        count_only = False
    if count_only:
        if filters is not None:
            # Counting used to drop `filters` and report the whole module's total.
            res = to_jsonable(
                _h_query_records(client, module=module, filters=filters, logic=logic, limit=1, summary=True)
            )
            total = None
            if isinstance(res, dict):
                total = res.get("total", res.get("hydra:totalItems"))
            if total is None:
                raise ValueError("the box did not return a total for these filters")
            return {"module": module, "query": {"filters": filters}, "count": total}
        return _h_count_records(client, module=module, where=where)
    if filters is not None and (group_by or duplicates_only):
        raise ValueError(
            "group_by / duplicates_only take where=<terse predicate>, not filters; "
            'write the condition as where (e.g. "name~Agent Lab")'
        )
    if group_by and duplicates_only:
        from .diagnosis_tools import _h_find_duplicates

        return _h_find_duplicates(
            client, module=module, key=group_by, where=where or None, limit=limit, min_count=min_count
        )
    if group_by:
        from ..query_tools import _h_count_by

        return _h_count_by(client, module=module, field=group_by, where=where, top=top)
    if duplicates_only:
        raise ValueError("duplicates_only needs group_by=<the key field the duplicates share>")
    if filters is not None:
        if where:
            raise ValueError("give either where (the terse predicate) or filters (the JSON form), not both")
        return _h_query_records(
            client, module=module, filters=filters, logic=logic, sort=sort, limit=limit, fields=fields, summary=summary
        )
    return _terse_find(
        client, module=module, where=where, sort=sort, limit=limit, fields=fields, summary=summary, offset=offset
    )


_WORD_OPS = {"neq": "!=", "ne": "!=", "eq": "=", "gte": ">=", "ge": ">=", "lte": "<=", "le": "<=", "gt": ">", "lt": "<",
             "contains": "~", "like": "~"}


def _word_operators(where: str) -> str:
    """``status neq Resolved`` as ``status != Resolved``: the word operators agents write from SQL/OData habit
    (live: "no operator in clause: 'status neq Resolved'"). Text inside quotes is left alone."""
    import re

    if not where:
        return where
    parts = re.split(r"""("[^"]*"|'[^']*')""", where)
    pat = re.compile(r"(?<=[\w\]])\s+(" + "|".join(_WORD_OPS) + r")\s+", re.IGNORECASE)
    return "".join(p if i % 2 else pat.sub(lambda m: f" {_WORD_OPS[m.group(1).lower()]} ", p) for i, p in enumerate(parts))


def _terse_find(client, *, module, where="", sort=None, limit=30, fields=None, summary=True, offset=0) -> Any:
    """Query a module with a terse predicate instead of filter JSON.

    pyfsr's ``where_body`` lowers ``where`` (it owns the ``like`` wildcard and
    picklist ``.itemValue`` quirks), so the agent never writes operator JSON or
    knows the Hydra schema. Empty ``where`` lists the module.
    """
    where = _word_operators(where)
    if isinstance(sort, str):
        sort = _sign_sort(sort)
    body = client.records(module).where_body(where, sort=sort if isinstance(sort, str) else None)
    if isinstance(sort, list):  # the filter form's sort clauses, [{field, direction}]
        body["sort"] = sort
    _check_filter_fields(client, module, body.get("filters") or [])
    body = typed_body({**body, "filters": _friendly_picklist_filters(client, module, body.get("filters") or [])})
    if body.get("sort"):
        body["sort"] = _picklist_sort(client, module, body["sort"])
    offset = max(0, int(offset or 0))
    if limit:
        # Paging: fetch through offset+limit and skip the first `offset` on the box's own order, so offset past the
        # first page reaches records the box has (a post-fetch slice of `limit` rows returned nothing past it).
        body["limit"] = limit + offset
    out = to_jsonable(project(client.records(module).query(body), fields=fields, summary=summary))
    if not offset and isinstance(out, dict) and not out.get("total"):
        out = _zero_with_note(out, body, module)
    if offset:
        out = _skip(out, offset)
        if isinstance(out, dict):
            key = _single_list_key(out)
            total = out.get("total")
            if key is not None and isinstance(total, int):
                # The box paged from 0 (offset+limit rows), so its page/has_next describe that page, not this one.
                out.pop("page", None)
                out["has_next"] = offset + len(out[key]) < total
    return out


def _sign_sort(sort: str) -> str | list[dict[str, str]]:
    """``-createDate`` / ``+name`` as sort clauses: the box takes a leading sign as part of the field name and
    answers 500. Plain ``field`` / ``field desc`` go to pyfsr's own lowering unchanged."""
    parts = [p.strip() for p in sort.split(",") if p.strip()]
    if not any(p[0] in "+-" for p in parts):
        return sort
    out = []
    for p in parts:
        if p[0] in "+-":
            out.append({"field": p[1:].strip(), "direction": "DESC" if p[0] == "-" else "ASC"})
        else:
            f, _, d = p.partition(" ")
            out.append({"field": f, "direction": "DESC" if d.strip().lower() == "desc" else "ASC"})
    return out


def _dotted_fields(filters) -> list[str]:
    """Every dotted (relationship-path or .itemValue) field a filter tree names, as written."""
    out: list[str] = []
    for f in filters or []:
        if isinstance(f, dict) and isinstance(f.get("filters"), list):
            out += _dotted_fields(f["filters"])
        elif isinstance(f, dict) and "." in str(f.get("field") or ""):
            out.append(str(f["field"]))
    return out


def _zero_with_note(out: Any, body: dict[str, Any], module: str) -> Any:
    """A zero from a query that used a relationship path says so: the path is compared on the box, so a
    zero means no record's related field matched the value, not that the path was ignored."""
    paths = [p for p in _dotted_fields(body.get("filters")) if not p.endswith(".itemValue")]
    if not paths or not isinstance(out, dict):
        return out
    return {
        **out,
        "note": (
            f"0 rows. {', '.join(paths)} is a relationship path on {module}: it matched "
            "no record whose related field has that value. Check the value's spelling "
            "(the related record's own name or field), or list the related module first."
        ),
    }


def _h_bulk_update_records(
    client,
    *,
    module,
    set=None,
    where="",
    records=None,
    match="uuid",
    limit=500,
    resolve_picklists=True,
    strict_picklists=True,
    dry_run=False,
) -> Any:
    """Update many records in ONE call, not N single writes.

    Two forms, exactly one required:
    - ``where`` (a terse predicate) + ``set`` (fields to apply): every matching
      record is updated with ``set``.
    - ``records``: an explicit list of rows, each carrying the ``match`` field
      (default ``uuid``) plus the fields to change.

    Rows are matched by ``match`` and written through pyfsr ``bulk_upsert``; a row
    without the match value is refused rather than silently CREATED.
    """
    if records is not None and (where or set):
        raise ValueError("pass either records=[...] OR where=<predicate> + set={...}, not both")
    if records is None:
        if not where or not set:
            raise ValueError("provide records=[...], or both where=<predicate> and set={...}")
        page = client.records(module).query(typed_body({**client.records(module).where_body(where), "limit": limit}))
        members = page.get("hydra:member") if isinstance(page, dict) else getattr(page, "members", page)
        total = page.get("hydra:totalItems") if isinstance(page, dict) else getattr(page, "total", None)
        # Never update a silent subset: more matches than `limit` is refused with the true count, not capped.
        if isinstance(total, int) and total > len(members or []):
            raise ValueError(
                f"{total} records match {where!r} but limit={limit} would update only {len(members or [])}; "
                f"pass limit={total} (or narrow the predicate) -- a bulk update never changes a silent subset"
            )
        rows = []
        for rec in members or []:
            d = rec if isinstance(rec, dict) else to_jsonable(rec)
            key = d.get(match) if isinstance(d, dict) else None
            if key:
                # The matched key always wins: a set that names the match field
                # (e.g. uuid) must not redirect the write to another record.
                rows.append({**set, match: key})
    else:
        rows = [dict(r) for r in records]

    missing = [i for i, r in enumerate(rows) if not r.get(match)]
    if missing:
        raise ValueError(
            f"{len(missing)} row(s) have no '{match}' to match an existing record "
            f"(indexes {missing[:5]}); a bulk update never creates records"
        )
    # Every ref must be a bare uuid, so the update can only ever hit
    # /api/3/<this module>/<uuid>. An IRI or a `othermodule:uuid` shorthand in a
    # ref would otherwise redirect the write to another module/record, past the
    # module the caller (and the approval) authorised.
    bad = [str(r[match]) for r in rows if not _UUID_RE.match(str(r[match]))]
    if bad:
        raise ValueError(
            f"{len(bad)} ref(s) are not a bare uuid ({bad[:3]}); bulk_update_records writes only "
            "to the given module by uuid, so an IRI or module:uuid ref is refused"
        )
    if not rows:
        return {"ok": True, "matched": 0, "updated": 0, "failed": 0, "note": "no records matched; nothing to update"}
    # dry_run=true previews: the count and a sample, no writes.
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "would_update": len(rows),
            "set": set if records is None else "per-row",
            "sample": [r[match] for r in rows[:5]],
        }

    # A true PARTIAL update per matched record (PUT /api/3/<module>/<uuid>), not a
    # bulk UPSERT: the /bulkupsert route validates each row as a whole record (it
    # rejects an update that omits a required field like `name`, live-verified on
    # 8.0.1), so it cannot carry a fields-only change. The agent still makes ONE
    # call -- the one-call benefit is at the tool-call boundary, not the
    # HTTP boundary -- so N records are changed in one tool call, as intended.
    recs = client.records(module)
    updated, failures = 0, []

    def _one(row: dict[str, Any]) -> dict[str, Any] | None:
        ref = row[match]
        data = {k: v for k, v in row.items() if k != match}
        try:
            recs.update(ref, data, resolve_picklists=resolve_picklists, strict_picklists=strict_picklists)
            return None
        except Exception as exc:  # noqa: BLE001 - collect per-row failures, don't abort the batch
            return {"ref": ref, "error": str(exc)}

    # Independent per-record PUTs: a few at a time (sequential was ~0.5 s a record, live).
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=6) as pool:
        for fail in pool.map(_one, rows):
            if fail is None:
                updated += 1
            else:
                failures.append(fail)
    out: dict[str, Any] = {
        "ok": not failures,
        "matched": len(rows),
        "updated": updated,
        "failed": len(failures),
    }
    if failures:
        out["failures"] = failures[:10]
    return out


def _prepare_write(client, module, data, *, op: str = "create") -> tuple[Any, list[str]]:
    """pyfsr's value checks, run up front so the read-back compares converted values.

    pyfsr fixes values the box would corrupt (ISO dates, epoch millis, "yes" on a
    checkbox) and refuses the rest with a ValidationError naming each field.
    ``op`` must match the write that follows ("create" checks required fields,
    "update" must not -- a partial update dict is legitimate).
    """
    records = client.records(module)
    prepare = getattr(records, "prepare_values", None)
    if prepare is None or not isinstance(data, dict):
        return data, []
    return prepare(data, op=op), list(getattr(records, "last_conversions", []))


#: Said on a write whose picklist values were sent as given because the caller cannot read the catalog.
PICKLIST_UNREADABLE_NOTE = (
    "picklist values were sent as given: this key cannot read the module's picklist bindings or the picklist "
    "catalog, so friendly values are not mapped. Pass picklist IRIs (/api/3/picklists/<uuid>) for picklist "
    "fields, or grant the role read on the picklist catalog"
)


def _picklists_readable(client, module: str) -> bool:
    """Whether this caller can read what friendly picklist values resolve against.

    Default resolution needs the module's published schema (its picklist bindings) and the picklist catalog.
    A role-limited API key is refused both (live: model_metadatas, picklist_names and picklists are all 403),
    and pyfsr's fallback to the staging listing is refused too, so the write died on a metadata read the caller
    never asked for. A refusal here means "send values as given", not "fail".
    """
    schema = getattr(client, "schema", None)
    catalog = getattr(client, "picklists", None)
    try:
        if schema is not None:
            schema.get(module)
        if catalog is not None:
            # One row, not the catalog: list() downloads every picklist value (~2.7 s on an 8.0.1 box).
            first = getattr(catalog, "first_name", None)
            if callable(first):
                first()
            else:
                catalog.list()
    except FortiSOARPermissionError:
        return False
    return True


def _write_picklist_mode(client, module: str, resolve_picklists: bool) -> tuple[bool, str | None]:
    """``(resolve_picklists, note)`` for a write: the caller's choice, unless the catalog is unreadable."""
    if not resolve_picklists or _picklists_readable(client, module):
        return resolve_picklists, None
    return False, PICKLIST_UNREADABLE_NOTE


def _write_result(rec, data, client=None, module=None, converted=None) -> Any:
    """Compact write confirmation: identity summary + the fields the caller sent.

    A full record (an alert is ~6 KB) overflows the output cap, so returning it
    raw hands the agent a truncation envelope and buries the uuid it needs for
    the read-back (live-verified on 8.0.0). The summary keeps @id/uuid plus the
    triage identity, and echoing the written fields lets the agent confirm the
    values landed without a second call.
    """
    out = project(rec, summary=True)
    if isinstance(out, dict) and isinstance(data, dict):
        rec_json = to_jsonable(rec)
        if isinstance(rec_json, dict):
            out["written"] = {k: rec_json.get(k, "<not echoed>") for k in data}
            if client is not None and module:
                ref = rec_json.get("@id") or rec_json.get("uuid")
                out["readback"] = (
                    client.records(module).verify_write(ref, data, rec_json)
                    if ref
                    else {"verified": None, "note": "the write returned no id to read back"}
                )
                dropped = _not_stored(data, rec_json)
                if dropped:
                    rb = out["readback"]
                    rb["verified"] = False
                    rb.setdefault("mismatches", {}).update(dropped)
                    rb["note"] = (
                        "the box saved a different value than was sent for "
                        + ", ".join(sorted(dropped))
                        + "; it did not report an error. Tell the user; "
                        "do not retry the same write"
                    )
        if converted:
            out["converted"] = converted
    return out


def _not_stored(sent: dict, stored: dict) -> dict[str, Any]:
    """Plain text or number fields whose stored value is not what was sent.

    FortiSOAR can drop a field from an update without an error (the write answers 200 with the old
    value), and the response and a fresh read then agree with each other. Only plain values are
    compared: a picklist or lookup (stored as an IRI or object), a date (sent as text, stored as
    epoch) or rich text (stored wrapped in markup that contains what was sent) is left to verify_write.
    """
    out: dict[str, Any] = {}
    for k, want in sent.items():
        got = stored.get(k)
        if k not in stored or isinstance(want, bool) or isinstance(got, bool):
            continue
        if isinstance(want, str) and isinstance(got, str):
            if want.startswith("/api/") or got.startswith("/api/") or not want.strip():
                continue
            if want.strip() not in got:
                out[k] = {"sent": want, "stored": got}
        elif isinstance(want, (int, float)) and isinstance(got, (int, float)) and want != got:
            out[k] = {"sent": want, "stored": got}
    return out


def _h_create_record(client, *, module, data, resolve_picklists=True, strict_picklists=True) -> Any:
    resolve_picklists, note = _write_picklist_mode(client, module, resolve_picklists)
    data, converted = _prepare_write(client, module, data)
    rec = client.records(module).create(data, resolve_picklists=resolve_picklists, strict_picklists=strict_picklists)
    return _with_picklist_note(_write_result(rec, data, client, module, converted), note)


def _h_update_record(client, *, module, ref, data, resolve_picklists=True, strict_picklists=True) -> Any:
    resolve_picklists, note = _write_picklist_mode(client, module, resolve_picklists)
    data, converted = _prepare_write(client, module, data, op="update")
    rec = client.records(module).update(
        ref, data, resolve_picklists=resolve_picklists, strict_picklists=strict_picklists
    )
    return _with_picklist_note(_write_result(rec, data, client, module, converted), note)


def _with_picklist_note(out: Any, note: str | None) -> Any:
    """Attach the sent-as-given note to a write's result, when the caller could not resolve picklists."""
    if note and isinstance(out, dict):
        out["picklists"] = note
    return out


def _h_delete_record(client, *, module, ref, hard=False) -> Any:
    client.records(module).delete(ref, hard=hard)
    return {"deleted": ref, "module": module, "hard": bool(hard)}


def _h_count_records(client, *, module, where="") -> Any:
    """Count records matching a terse predicate, without pulling any rows.

    Uses the module's ``hydra:totalItems`` (a limit=1 fetch), so "how many Open
    criticals" is a cheap decision input, not a full query that risks the output
    cap. Empty ``where`` counts the whole module.
    """
    body = None
    if where:
        # The same lowering as the row listing, so a count and its rows never disagree on one predicate.
        body = client.records(module).where_body(_word_operators(where))
        _check_filter_fields(client, module, body.get("filters") or [])
        body = typed_body({**body, "filters": _friendly_picklist_filters(client, module, body.get("filters") or [])})
    return {"module": module, "query": {"where": where or None}, "count": client.records(module).count(body)}


def _related_refs(related, related_module) -> list[str]:
    """Normalise related record refs to IRIs/``module:uuid`` that link accepts.

    A bare uuid is ambiguous (the related module usually differs), so it is only
    accepted when ``related_module`` is given to qualify it.
    """
    items = [related] if isinstance(related, str) else list(related)
    out: list[str] = []
    for r in items:
        r = str(r)
        if r.startswith("/api/") or ":" in r:
            out.append(r)
        elif related_module:
            out.append(f"{related_module}:{r}")
        else:
            raise ValueError(
                f"related ref {r!r} is a bare uuid: pass related_module, or give an "
                "IRI (/api/3/<module>/<uuid>) or module:uuid"
            )
    return out


def _h_link_records(client, *, module, ref, field, related, related_module=None) -> Any:
    """Relate one or more records to ``ref`` through its relationship ``field``
    (e.g. an alert's ``indicators`` or ``assets``). Hides the __link wire shape
    and IRI plumbing."""
    refs = _related_refs(related, related_module)
    client.records(module).link(ref, field, refs)
    return {"linked": {"module": module, "ref": ref, "field": field, "related": refs}, "count": len(refs)}


def _h_unlink_records(client, *, module, ref, field, related, related_module=None) -> Any:
    """Remove one or more related records from ``ref``'s relationship ``field``.
    The inverse of link_records; the records themselves are not deleted."""
    refs = _related_refs(related, related_module)
    client.records(module).unlink(ref, field, refs)
    return {"unlinked": {"module": module, "ref": ref, "field": field, "related": refs}, "count": len(refs)}


def _h_list_related_records(client, *, module, ref, field, limit=50, fields=None, summary=True) -> Any:
    """List the records related to ``ref`` through its relationship ``field``
    (GET /api/3/<module>/<uuid>/<field>). Returns a compact summary each."""
    from pyfsr.pagination import extract_members
    from pyfsr.records import resolve_record_path

    path = resolve_record_path(module, ref).rstrip("/") + f"/{field}"
    members = extract_members(client.get(path, params={"$limit": limit}))
    return {
        "module": module,
        "ref": ref,
        "field": field,
        "related": project(members, fields=fields, summary=summary),
        "count": len(members),
    }


def _h_add_comment(client, *, module, ref, text) -> Any:
    """Add a comment to a record (the analyst annotation trail). Hides the
    comments module and its record linkage."""
    from pyfsr.records import resolve_record_path

    created = client.comments.create(text, record=resolve_record_path(module, ref))
    cid = None
    if isinstance(created, dict):
        cid = created.get("uuid") or created.get("id") or created.get("@id")
    return {"commented": {"module": module, "ref": ref}, "comment_id": cid}


def _h_list_comments(client, *, module, ref, limit=30) -> Any:
    """List a record's comments, newest-detail compacted to {text, by, at}."""
    out: list[dict[str, Any]] = []
    for c in client.records(module).comments(ref, limit=limit):
        d = c if isinstance(c, dict) else to_jsonable(c)
        by = d.get("createUser")
        if isinstance(by, dict):
            by = by.get("name") or by.get("loginid")
        out.append({"text": d.get("comment") or d.get("content"), "by": by, "at": d.get("createDate")})
    return {"module": module, "ref": ref, "comments": out, "count": len(out)}


#: How long the in-process picklist and installed-connector caches answer reads before a read tool clears them
#: (seconds; ``FSR_MCP_READ_TTL``, 0 = clear on every read, the old behaviour). Module schemas are not on a
#: timer: they change only when the box publishes, so they are kept until its last publish time moves
#: (:data:`_PUBLISH_CHECK_SECONDS`). A toolkit write that changes modules, picklists or connectors clears all
#: of them at once, so only a change made outside the toolkit can be served stale, and only for the TTL.
_READ_TTL_DEFAULT = 600.0
_PUBLISH_CHECK_SECONDS = 30.0
_cleared_at: dict[str, float] = {}
_publish_seen: dict[str, tuple[float, Any]] = {}  # box -> (when checked, last_publish_time)


def _read_ttl() -> float:
    try:
        return max(0.0, float(os.environ.get("FSR_MCP_READ_TTL", _READ_TTL_DEFAULT)))
    except ValueError:
        return _READ_TTL_DEFAULT


def _cache_key(client) -> str:
    """Per login, not per box: two people on one box may see different things."""
    return login_key(client)


def _clear(api) -> None:
    clear = getattr(api, "clear_cache", None)
    if callable(clear):
        clear()


def _published_since(client, key: str, now: float) -> bool:
    """True when the box published since the module cache was filled (one ~0.15s read, at most every 30s).
    A box whose publish time cannot be read counts as changed only when the read TTL ran out."""
    seen = _publish_seen.get(key)
    if seen is not None and now - seen[0] < _PUBLISH_CHECK_SECONDS:
        return False
    holder = getattr(client, "modules_admin", None)
    # The public read first (pyfsr >= the last_publish_time release); the private name keeps
    # older pyfsr installs working until they upgrade.
    reader = getattr(holder, "last_publish_time", None) or getattr(holder, "_last_publish_time", None)
    try:
        current = reader() if callable(reader) else None
    except Exception:  # noqa: BLE001 -- an unreadable publish time falls back to the TTL
        current = None
    _publish_seen[key] = (now, current if current is not None else (seen[1] if seen else None))
    if current is None:
        return False
    return seen is not None and seen[1] is not None and current != seen[1]


def _drop_live_read_caches(client, *, force: bool = False) -> None:
    """pyfsr keeps picklist, module and connector reads in-process for the client's lifetime. A long-lived client
    (the MCP server) would keep answering with values from before an edit made elsewhere, so a read clears:

    - module schemas when the box has published since they were read (a schema changes only on publish);
    - picklists and the installed-connector listing once older than the read TTL (:func:`_read_ttl`).

    Clearing everything on every read made each describe_module or picklists call re-read the box (2.4-3.9s on
    an 8.0.1 box). ``force`` clears all of them now: connector execution forces it, since a configuration
    removed or re-made since (a re-run's setup) left calls going to an id the box no longer has (INTEGRATION-12).
    """
    key, now = _cache_key(client), time.monotonic()
    last = _cleared_at.get(key)
    expired = force or last is None or now - last >= _read_ttl()
    if expired or _published_since(client, key, now):
        _clear(getattr(client, "modules", None))
    if expired:
        _clear(getattr(client, "picklists", None))
        _clear(getattr(client, "connectors", None))
        _cleared_at[key] = now


def _read_cache_age(client) -> float | None:
    """Seconds since the read caches were last cleared, or None before the first clear."""
    last = _cleared_at.get(_cache_key(client))
    return None if last is None else round(time.monotonic() - last, 1)


#: Connector health answers kept for this long (seconds; ``FSR_MCP_HEALTH_TTL``). A healthcheck reaches the
#: connector's server (FortiSASE took 6s on an 8.0.1 box), and a connector that was reachable rarely stops
#: being so except on a network fault, so the answer is kept an hour. A failed connector call drops its entry
#: (:func:`forget_health`), and healthcheck_connector itself always checks live and refreshes it.
_HEALTH_TTL_DEFAULT = 3600.0
_health: dict[tuple[str, str, str], tuple[float, Any]] = {}


def cached_healthcheck(client, name: str, config: str | None = None, *, live: bool = False) -> Any:
    """``client.connectors.healthcheck(name, config)``, answered from the health cache while it is fresh."""
    try:
        ttl = float(os.environ.get("FSR_MCP_HEALTH_TTL", _HEALTH_TTL_DEFAULT))
    except ValueError:
        ttl = _HEALTH_TTL_DEFAULT
    key = (_cache_key(client), name, config or "")
    hit = _health.get(key)
    if not live and hit is not None and time.monotonic() - hit[0] < ttl:
        return hit[1]
    res = client.connectors.healthcheck(name, config=config) if config else client.connectors.healthcheck(name)
    _health[key] = (time.monotonic(), res)
    return res


#: A connector version's operation list, kept for the process: it changes only when another version is
#: installed (a new version is a new key). Keyed by box, name and version.
_ops: dict[tuple[str, str, str], list[Any]] = {}


def cached_operations(client, name: str, version: str | None = None) -> list[Any]:
    """``client.connectors.operations(name)``, kept per installed version."""
    key = (_cache_key(client), name, str(version or ""))
    if version and key in _ops:
        return _ops[key]
    ops = list(client.connectors.operations(name) or [])
    if version:
        _ops[key] = ops
    return ops


def configured_connectors(client) -> list[Any]:
    """The active connectors the configured listing returns, one row per connector (a connector with two
    configurations is listed once). Connectors that need no configuration (cyops_utilities, whois-rdap) are kept."""
    rows, seen = [], set()
    for c in client.connectors.list_configured(refresh=True):
        if c.name and c.name not in seen and getattr(c, "active", True) is not False:
            seen.add(c.name)
            rows.append(c)
    return rows


def forget_health(client, name: str) -> None:
    """Drop every cached health answer for ``name`` (its call just failed: check it live next time)."""
    base = _cache_key(client)
    for k in [k for k in list(_health) if k[0] == base and k[1] == name]:
        _health.pop(k, None)


def warm_read_caches(client, modules: list[str] | None = None) -> None:
    """Fill the read caches the next tools use: module schemas with picklist values, the configured-connector
    listing and every configured connector's health (checked in parallel). Called on a background thread by
    survey_box; each read is best effort."""
    from concurrent.futures import ThreadPoolExecutor

    _drop_live_read_caches(client, force=True)
    for m in modules or ["alerts"]:
        try:
            client.modules.describe(m, with_values=True)
        except Exception:  # noqa: BLE001,S112 -- a module that cannot be read is read live later
            continue
    try:
        rows = configured_connectors(client)
    except Exception:  # noqa: BLE001 -- no listing, no operations or health to warm
        return
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="warm-connectors") as ex:
        for c in rows:
            ex.submit(lambda c=c: cached_operations(client, c.name, c.version))
            ex.submit(lambda c=c: cached_healthcheck(client, c.name, live=True))


def _expire_read_caches(client) -> None:
    """The next read tool clears the caches (a toolkit write changed what they hold)."""
    for seen in (_cleared_at, _publish_seen):
        for key in [k for k in list(seen) if same_box(k, client)]:  # every login's: the box changed for all of them
            seen.pop(key, None)


def _h_list_picklists(client) -> Any:
    _drop_live_read_caches(client)
    return {"picklists": client.picklists.list()}


def _h_get_picklist_values(client, *, name) -> Any:
    _drop_live_read_caches(client)
    return {"name": name, "values": client.picklists.values(name)}


def _h_resolve_picklist(client, *, value, picklist=None, module=None, field=None) -> Any:
    _drop_live_read_caches(client)
    iri = client.picklists.resolve(value, picklist=picklist, module=module, field=field)
    return {"value": value, "iri": iri, "resolved": iri is not None}


#: Fields worth returning when listing connectors. The full InstalledConnector is
#: ~10 KB each -- of which ``icon_large``/``icon_small`` (base64 images) are ~93% --
#: so a 37-connector appliance serializes to ~380 KB and the MCP output cap
#: truncates most of it. An agent choosing a connector needs the machine ``name``
#: (the key every other connector tool takes), a human ``label``, the ``version``,
#: whether it's usable (``active`` + how many ``config_count``), and ``category``.
#: Everything else (icons, install/remote status blobs, timestamps, rpm metadata)
#: is dropped; call the connector-config tools for details on a specific one.
_CONNECTOR_LIST_FIELDS = ("name", "label", "version", "category", "active", "config_count")


def _h_search_content_hub(client, *, search: str = "", limit: int = 20) -> Any:
    """Connectors the box's Content Hub offers: one line each, name first (the name install_connector takes)."""
    rows = client.content_hub.search_available_connectors(search, limit=int(limit or 20))
    out = []
    for r in rows:
        d = dict(r) if not hasattr(r, "model_dump") else r.model_dump()
        line = f"{d.get('name')} -- {d.get('label')} v{d.get('version')}"
        if d.get("installed"):
            line += " [installed]"
        out.append(line)
    return {"connectors": out, "note": "install with install_connector(name=<name>, version=<version>)"}


_CONFIG_SHOWN = ("server_url", "url", "host", "hostname", "address", "port", "username", "user", "verify_ssl",
                 "authentication_type", "auth_type", "auth_method", "domain", "tenant")


def _agent_names(client) -> dict[str, str]:
    """agentId -> the node's name, so a configuration row says which remote node holds it."""
    try:
        return {a.agentId: a.name or a.agentId for a in client.agents.list() if getattr(a, "agentId", None)}
    except Exception:  # noqa: BLE001 -- a name is a nicety; the agent id still identifies the node
        return {}


def _config_rows(client, connector: str, *, include_agents: bool = True) -> list[dict]:
    """One row per saved configuration, on the hub AND on each remote node: name, default flag, where it lives,
    and the non-secret settings by value.

    The hub's own listing misses a configuration bound to a remote agent (live: a SOCaaS connector configured only
    on an agent read as "no configuration" and a user was told so). ``include_agents=False`` keeps the hub only.
    Only a short allow-list of settings is shown with its value; every other field (passwords, tokens, keys) is
    named but never valued.
    """
    location = {loc.config_id: (loc.agent or "") for loc in client.connectors.configurations_by_location(connector)}
    names = _agent_names(client) if any(location.values()) else {}
    by_id: dict[str, dict] = {}
    for cfg in client.connectors.list_configurations(page_size=500):
        d = cfg.model_dump() if hasattr(cfg, "model_dump") else dict(cfg)
        if d.get("config_id") in location:
            by_id[d["config_id"]] = d
    rows = []
    for config_id, agent in location.items():
        if agent and not include_agents:
            continue
        d = by_id.get(config_id, {})
        values = d.get("config") if isinstance(d.get("config"), dict) else {}
        rows.append({
            "name": d.get("name"),
            "default": bool(d.get("default")),
            "where": f"remote node {names.get(agent, agent)}" if agent else "hub",
            "settings": {k: values[k] for k in _CONFIG_SHOWN if k in values and values[k] not in (None, "")},
            "other_fields": sorted(k for k in values if k not in _CONFIG_SHOWN),
        })
    return sorted(rows, key=lambda r: (r["where"] != "hub", str(r["name"])))


def _h_list_connectors(client, *, match=None, limit=None, configs=False, include_agents=True, health=False) -> Any:
    """List configured connectors as one compact line each.

    The full ``InstalledConnector`` is ~10 KB apiece (93% base64 icons), so a
    37-connector box serialized to ~380 KB and the MCP cap truncated most of it.
    Even a trimmed dict-per-connector overflows once you account for indent=2
    inflation across dozens of rows, so each connector is rendered as a single
    string ``"<name> -- <label> v<version>[ (<n> configs)][ [inactive]]"``. ``name``
    (the key every other connector tool takes) leads each line. Configured/disabled
    state is shown only when it's the non-default (has configs / inactive); a
    ``config_count`` of -1 is a "not counted" sentinel (system connectors) and is
    suppressed. For a connector's operations/params, use describe/run tools.
    """
    out: list[str] = []
    for cn in client.connectors.list_configured(refresh=True):
        d = cn.model_dump() if hasattr(cn, "model_dump") else dict(cn)
        name = d.get("name") or "?"
        label = d.get("label")
        version = d.get("version")
        line = name
        if label and label != name:
            line += f" -- {label}"
        if version:
            line += f" v{version}"
        cfgs = d.get("config_count")
        if cfgs is None and isinstance(d.get("configurations"), list):
            cfgs = len(d["configurations"])
        if isinstance(cfgs, int) and cfgs > 0:
            line += f" ({cfgs} config{'s' if cfgs != 1 else ''})"
        if d.get("active") is False:
            line += " [inactive]"
        out.append(line)
    rows = sorted(out)
    terms = [str(t).lower() for t in ([match] if isinstance(match, str) else (match or [])) if str(t).strip()]
    if terms:
        rows = [r for r in rows if any(t in r.lower() for t in terms)]
    total = len(rows)
    if limit:
        rows = rows[: int(limit)]
    result = {"connectors": rows, "count": len(rows), **({"total": total} if total != len(rows) else {})}
    if configs:
        if not terms or len(rows) > 5:
            result["configurations_note"] = "configs=true needs match= narrowing to at most 5 connectors"
        else:
            result["configurations"] = {
                r.split(" ")[0]: _config_rows(client, r.split(" ")[0], include_agents=include_agents) for r in rows
            }
    if health:
        result["health"] = _connector_health(client, [r.split(" ")[0] for r in rows if "config" in r])
    return result


def _connector_health(client, names: list[str]) -> dict[str, str]:
    """Each connector's health status, from the health cache (survey_box warms it) or checked now, in parallel.
    One serial healthcheck per connector was 31 live calls on an 8.0.1 box; a cached answer costs nothing."""
    from concurrent.futures import ThreadPoolExecutor

    def status(name: str) -> str:
        try:
            res = to_jsonable(cached_healthcheck(client, name))
        except Exception as exc:  # noqa: BLE001 -- the failure is the answer for this connector
            return f"error: {str(exc)[:400]}"
        if isinstance(res, dict):
            msg = res.get("message")
            return str(res.get("status") or "unknown") + (f" ({str(msg)[:400]})" if msg and res.get("status") != "Available" else "")
        return str(res)

    with ThreadPoolExecutor(max_workers=max(1, min(8, len(names))), thread_name_prefix="health") as ex:
        return dict(zip(names, ex.map(status, names), strict=True))


def _read_probe(client, connector: str, config_id: str | None) -> dict[str, Any]:
    """One read-only operation run on the configuration, so "reachable" means the connector got an answer.

    The server's healthcheck only proves the configuration exists and the box's health endpoint answers; a
    configuration whose server does not resolve still reads "Available". The probe picks a read-only operation
    that needs no inputs (the classifier decides read-only; a required input would make the call fail for the
    wrong reason) and reports what the call returned.
    """
    from .lookups import is_read_only_operation, operation_meta, required_param_names

    try:
        raw_ops = list(client.connectors.operations(connector))
    except Exception as e:  # noqa: BLE001 -- an unlistable connector cannot be probed; say so
        return {"performed": False, "reason": f"the operations of {connector} could not be listed ({e})"}
    candidates = []
    for op in raw_ops:
        meta = operation_meta(op)
        if not meta.get("operation"):
            continue
        read_only, _why = is_read_only_operation(
            meta["operation"], annotation=meta.get("annotation"), category=meta.get("category")
        )
        # Helper operations (output-schema builders) are not lookups: one failing says nothing about the server.
        if (
            read_only
            and "schema" not in meta["operation"].lower()
            and (op.get("visible", True) if isinstance(op, dict) else True)
        ):
            candidates.append((meta["operation"], required_param_names(op)))
    if not candidates:
        return {
            "performed": False,
            "reason": f"{connector} has no read-only operation: only the configuration was checked",
        }
    ready = [name for name, required in candidates if not required]
    if not ready:
        names = ", ".join(sorted(name for name, _ in candidates))
        return {
            "performed": False,
            "reason": f"its read-only operations ({names}) all need inputs: only the configuration was checked",
        }
    operation = min(ready)
    try:
        _drop_live_read_caches(client, force=True)  # never resolve a connector configuration from a stale listing
        res = client.connectors.execute(connector, operation, params={}, config=config_id)
    except Exception as e:  # noqa: BLE001 -- the failure IS the answer: an unreachable server
        return {"performed": True, "operation": operation, "reachable": False, "error": str(e)[:500]}
    body = to_jsonable(res)
    src = (
        body
        if isinstance(body, dict)
        else {"status": getattr(res, "status", None), "message": getattr(res, "message", None)}
    )
    status = src.get("status")
    ok = str(status or "").strip().lower() == "success"
    probe = {"performed": True, "operation": operation, "reachable": ok, "status": status}
    if not ok:
        probe["message"] = src.get("message") or str(body)[:500]
    return probe


# A connector's own answer that its input was absent or malformed (a server that rejects the probe's empty call).
_INPUT_REJECTED = re.compile(
    r"not provided|is required|are required|required (parameter|field|input)|missing|"
    r"invalid (value|input|parameter)|does not match|not a valid",
    re.IGNORECASE,
)

_NETWORK_FAILURE = re.compile(
    r"resolv|name or service|getaddrinfo|connection (refused|reset|error|aborted)|connecterror|timed? ?out|"
    r"unreachable|no route|ssl|certificate|max retries|\b50[234]\b|proxy",
    re.IGNORECASE,
)


def _h_healthcheck_connector(client, *, connector, config=None) -> Any:
    from .diagnosis_tools import resolve_config_name

    # A config NAME must exist before the check: an unknown name used to fall through to the default config.
    config_id = resolve_config_name(client, connector, config) if config else None
    out = to_jsonable(cached_healthcheck(client, connector, config_id, live=True))
    # The server's reply can leave config_id null; say which configuration was checked so the agent can confirm it.
    if not isinstance(out, dict):
        return out
    out["checked_config"] = config or "default"
    if str(out.get("status") or "") != "Available":
        # Not green already (no-config, timeout, error): a read would only repeat that answer.
        out["read_check"] = {"performed": False, "reason": "the configuration check was not green; not probed"}
        return out
    probe = _read_probe(client, connector, config_id)
    out["read_check"] = probe
    if probe.get("performed") and not probe.get("reachable"):
        # "Available" from the config check is not reachability. Only a network-level failure means unreachable;
        # any other failed read (a bug in the operation, bad input) is reported as a failed read, not as a dead server.
        detail = probe.get("error") or probe.get("message") or "no answer from the server"
        out["config_status"] = out.get("status")
        out["status"] = "unreachable" if _NETWORK_FAILURE.search(str(detail)) else "read_check_failed"
        out["message"] = f"the configuration exists, but read-only operation {probe['operation']!r} failed: {detail}"
    if probe.get("performed") and not probe.get("reachable") and out.get("status") == "read_check_failed":
        # The connector answered, and said the probe's own input was missing or malformed (the probe sends
        # no parameters, but an operation may still need one the schema does not mark required). That is
        # not a dead server: keep the configuration green and say what the probe could not do.
        detail = str(probe.get("message") or probe.get("error") or "")
        if _INPUT_REJECTED.search(detail):
            out["status"] = "Available"
            out["reachable"] = True
            out["read_check"]["reachable"] = None
            out["read_check"]["note"] = (
                "the server answered; the read probe was refused for a missing or invalid "
                "input, not for connectivity, so the connector counts as reachable. "
                "Run a read operation that takes the input to confirm the data path."
            )
            out.pop("message", None)
            return out
    out["reachable"] = probe.get("reachable") if probe.get("performed") else None
    return out


def _h_republish_connector(client, *, connector) -> Any:
    # Recycle the integrations workers onto the connector's installed code (the
    # "ghost bytecode" recycle: a same-version reinstall writes the new files but
    # the long-lived uwsgi workers keep serving the previously imported module).
    return to_jsonable(client.connectors.republish(connector))


def _connector_ops(client, connector) -> list[dict[str, Any]]:
    """The connector's operations as plain metadata dicts; [] when the box cannot list them."""
    from .lookups import operation_meta

    try:
        return [operation_meta(o) for o in client.connectors.operations(connector)]
    except Exception:  # noqa: BLE001 -- an unlistable connector skips the checks; execute reports its own error
        return []


def _h_run_connector_operation(client, *, connector, operation, params=None, config=None, agent=None, fields=None) -> Any:
    # A guessed operation name reaches the box as an opaque failure; refuse it here with the real names.
    ops = _connector_ops(client, connector)
    known = [o["operation"] for o in ops if o.get("operation")]
    if known and operation not in known:
        close = difflib.get_close_matches(str(operation), known, n=3, cutoff=0.4)
        raise ValueError(
            f"{connector} has no operation {operation!r}; "
            + (f"closest: {', '.join(close)}; " if close else "")
            + f"its operations: {', '.join(sorted(known)[:40])}"
        )
    meta = next((o for o in ops if o.get("operation") == operation), None) or {"operation": operation}
    # A required input left out reaches the box as "Invalid params" with no name; name it here instead.
    _refuse_missing_required(meta, connector, operation, params)
    # ExecuteResult is a model, not a dict: keep the registry's JSON-safe promise.
    _drop_live_read_caches(client, force=True)  # a configuration made or removed since the last call must not resolve to a stale id
    out = _execute_connector(client, connector, operation, params=params, config=config, agent=agent)
    _keep_sample(connector, operation, meta, params, out)
    return _project_fields(out, fields) if fields else out


def _keep_sample(connector, operation, meta, params, out) -> None:
    """Record a successful READ-ONLY result as the sample the playbook checks and render_jinja use."""
    from .. import samples
    from . import lookups

    try:
        read_only, _why = lookups.is_read_only_operation(
            operation, annotation=(meta or {}).get("annotation"), category=(meta or {}).get("category")
        )
    except Exception:  # noqa: BLE001 -- sampling is best effort
        return
    if read_only:
        samples.record(connector, operation, out, params)


def _execute_connector(client, connector, operation, *, params=None, config=None, agent=None) -> Any:
    """Run one operation through pyfsr and return it as JSON-safe data.

    A configuration that lives on an agent (or an ``agent`` name) is run by pyfsr through a temporary playbook, so
    the result is the operation's real output. The result then says where it ran and that the playbook was removed.
    ``agent`` is passed only when given: a client without that keyword keeps the hub call it always made.
    """
    kwargs = {"agent": agent} if agent else {}
    try:
        result = client.connectors.execute(connector, operation, params=params or {}, config=config, **kwargs)
    except Exception:
        forget_health(client, connector)  # it failed: the next investigation checks it live
        raise
    out = to_jsonable(result)
    if isinstance(out, dict) and out.get("via_playbook"):
        removed = bool(out.get("playbook_removed"))
        out["note"] = (
            f"Ran on agent {out.get('agent')!r} through the temporary playbook {out['via_playbook']!r}; "
            + ("the playbook and its collection were removed." if removed else
               "WARNING: the temporary playbook could not be confirmed removed; delete it by name.")
        )
    return out


def _refuse_missing_required(meta: dict, connector: str, operation: str, params) -> None:
    """Name the unconditionally required inputs left out of ``params``, before the box is called.

    The box answers a missing input with "Parameters X have either blank value or not provided" and no
    hint at the name the agent should use; this raises the names instead."""
    missing = [p for p in (meta or {}).get("required_params") or [] if (params or {}).get(p) in (None, "")]
    if missing:
        raise ValueError(
            f"{connector}.{operation} needs {missing} in params (required inputs). Pass them in "
            "params={...}; list_connector_operations(connector=..., operation=...) lists each "
            "input with its type and options."
        )


def _h_render_jinja(client, *, template, steps=None, input=None, record=None, list_samples=False) -> Any:
    """Render a Jinja template on the box's own engine against real data, before it goes into a playbook step.

    The data is a recorded sample (``{"sample": "connector:operation"}`` from an earlier read-only call), a full
    envelope, or the bare ``data`` payload. A path that stops short of the data is named with the keys that exist."""
    from .. import samples

    if list_samples:
        return {"samples": samples.listing()}
    ctx, unresolved = samples.context_from(steps, input, record)
    if unresolved:
        return {
            "error": {
                "type": "no_sample",
                "message": f"no recorded sample for {', '.join(unresolved)}: run that read-only operation first "
                "(lookup_connector_operation), or pass the data itself.",
                "tool": "render_jinja",
            }
        }
    rendered = client.playbooks.render_jinja(template, ctx)
    missing = samples.missing_paths(template, ctx)
    text = rendered.strip()
    empty = text in ("", "None") or text.replace(" ", "").replace("\n", "") == '{"result":""}'
    out: dict[str, Any] = {"rendered": "" if empty and text != "None" else rendered, "empty": empty}
    if missing:
        out["missing"] = missing
        out["note"] = "these paths are not in the data: the step would render them empty. Fix the path from `available`."
    elif empty:
        out["note"] = "rendered empty although every path exists: the value is empty, or a filter dropped it."
    return out


def _h_find_pyfsr_method(client, *, task, limit=8) -> Any:
    """Offline search of pyfsr's own methods; needs no box (``client`` unused)."""
    try:
        from pyfsr.api_index import search
    except ImportError:
        return {"error": "this pyfsr has no method search: upgrade pyfsr (>=0.38.9)"}
    hits = search(task, limit=max(1, min(int(limit or 8), 20)))
    weak = not hits or hits[0].weak
    return {
        "task": task,
        "strong_match": not weak,
        "next_action": (
            "No pyfsr method fits: report the gap to the user. Do not build the HTTP call by hand, "
            "reuse a browser token, or read the web app's code for endpoints."
            if weak else "Call the best fit through pyfsr; read its full doc with the signature shown."
        ),
        "methods": [{"path": h.method.path, "signature": h.method.signature, "summary": h.method.summary}
                    for h in hits],
    }


def _h_lookup_connector_operation(client, *, connector, operation, params=None, config=None, agent=None, fields=None) -> Any:
    """A read-only connector operation, advertised read-only so the client does not ask for approval.

    Refuses anything that is not a lookup; run_connector_operation runs those."""
    from .lookups import is_read_only_operation

    ops = _connector_ops(client, connector)
    meta = next((o for o in ops if o.get("operation") == operation), None)
    if meta is None:
        known = [o["operation"] for o in ops if o.get("operation")]
        if known:
            raise ValueError(
                f"{connector} has no operation {operation!r}; its operations: {', '.join(sorted(known)[:40])}"
            )
        meta = {"operation": operation}
    read_only, why = is_read_only_operation(operation, annotation=meta.get("annotation"), category=meta.get("category"))
    if not read_only:
        return {
            "error": {
                "type": "not_a_lookup",
                "message": f"{connector}.{operation} is not a read-only lookup ({why}). Use "
                "run_connector_operation for it, after the user agrees to the change.",
                "tool": "lookup_connector_operation",
            }
        }
    _refuse_missing_required(meta, connector, operation, params)
    _drop_live_read_caches(client, force=True)  # never resolve a connector configuration from a stale listing
    out = _execute_connector(client, connector, operation, params=params, config=config, agent=agent)
    _keep_sample(connector, operation, meta, params, out)
    return _project_fields(out, fields) if fields else out


#: The FortiAI Agentic Assistant connector that owns the chat-session store.
#: The machine name varies by deployment/version (e.g. some boxes register it as
#: 'fortinet-fsr-playbook-builder') -- pass the ``connector`` arg to override.
_AGENT_CONNECTOR = "connector-fsr-soc-assistant"


def _h_list_agent_sessions(client, *, limit=50, connector=_AGENT_CONNECTOR) -> Any:
    _drop_live_read_caches(client, force=True)  # never resolve a connector configuration from a stale listing
    return to_jsonable(client.connectors.execute(connector, "list_sessions", params={"limit": limit}))


def _h_get_agent_session(client, *, session_id, limit=200, connector=_AGENT_CONNECTOR) -> Any:
    _drop_live_read_caches(client, force=True)  # never resolve a connector configuration from a stale listing
    return to_jsonable(
        client.connectors.execute(connector, "chat_history", params={"session_id": session_id, "limit": limit})
    )


_RUN_KEYS = ("pk", "name", "status", "created", "modified", "error_message", "parent_wf", "source")


def _playbook_in_collection(client, playbook, playbook_uuid, collection, *, strict=False):
    """``(playbook, playbook_uuid)`` with a name plus collection turned into the one playbook's uuid.

    A name can sit in several collections; a run list or a wait scoped by bare name mixes them. ``strict`` (a write,
    such as a schedule) also refuses a bare name that is not unique.
    """
    if playbook_uuid or not playbook or not (collection or strict):
        return playbook, playbook_uuid
    from .diagnosis_tools import _collection_name, _resolve_playbook

    if collection:
        return None, str(_resolve_playbook(client, playbook, collection).get("uuid") or "") or None
    finder = getattr(client.playbooks, "find", None)
    rows = list(finder(name=playbook, limit=20)) if finder else []
    if len(rows) > 1:
        where = sorted({_collection_name(client, (r.get("collection") if isinstance(r, dict) else getattr(r, "collection", None)))
                        for r in rows})
        raise ValueError(f"{len(rows)} playbooks are named {playbook!r} (collections: {', '.join(where)}): "
                         "pass collection=<name> to pick one")
    return playbook, None


def _run_rows(runs: Any) -> list:
    runs = to_jsonable(runs)
    if isinstance(runs, list):
        return runs
    if isinstance(runs, dict):
        return runs.get("members") or runs.get("hydra:member") or []
    return []


def _runs_in_collection(client, collection: str, limit: int) -> list:
    """The newest runs of every playbook in one collection (by its display name). A collection that does not
    exist is an error, never an unscoped list: an unscoped list would show other playbooks' runs as this one's."""
    cols = [c for c in client.workflow_collections.list(name=collection) if (c.get("name") or "") == collection]
    if not cols:
        raise ValueError(f"no playbook collection named {collection!r}")
    uuids = {str(c.get("uuid")) for c in cols}
    rows: list = []
    for col in uuids:
        for pb in client.playbooks.list(collection=col, limit=200):
            u = pb.get("uuid") if isinstance(pb, dict) else getattr(pb, "uuid", None)
            if u:
                rows.extend(_run_rows(client.playbooks.execution_history(playbook_uuid=str(u), limit=limit)))
    rows.sort(key=lambda r: str(r.get("created") or r.get("modified") or "") if isinstance(r, dict) else "",
              reverse=True)
    return rows[:limit]


def _h_list_playbook_runs(client, *, playbook=None, playbook_uuid=None, limit=20, status=None, compact=True,
                          collection=None) -> Any:
    if collection and not playbook and not playbook_uuid:
        rows = _runs_in_collection(client, collection, limit)
    else:
        playbook, playbook_uuid = _playbook_in_collection(client, playbook, playbook_uuid, collection)
        scope = {"playbook_uuid": playbook_uuid} if playbook_uuid else {}
        rows = _run_rows(client.playbooks.execution_history(playbook=playbook, limit=limit, **scope))
    if status:
        want = {str(x).lower() for x in ([status] if isinstance(status, str) else status)}
        rows = [r for r in rows if isinstance(r, dict) and str(r.get("status", "")).lower() in want]
    if compact:
        # 50 full runs are ~20k chars; a status list is what "did it run / did it fail" needs.
        rows = [
            {k: r[k] for k in _RUN_KEYS if isinstance(r, dict) and k in r and r[k] not in (None, "", [], {})}
            for r in rows
        ]
    return {"runs": rows, "count": len(rows), **({"status": status} if status else {})}


_RUN_TERMINAL = frozenset({"finished", "failed", "error", "cancelled", "aborted"})


def _h_get_playbook_run(
    client,
    *,
    run_pk=None,
    playbook=None,
    playbook_uuid=None,
    since=None,
    wait=False,
    timeout=120,
    poll_interval=3,
    fields=None,
    steps=None,
    record=None,
    collection=None,
) -> Any:
    """One run by pk. With wait=true: block until that run is terminal (run_pk), or until the playbook's
    newest run (optionally one newer than ``since``) is (playbook / playbook_uuid).

    ``fields`` keeps only those top-level keys of the run; ``steps`` keeps the digest rows of those step names
    and adds their full records (each step's whole output). Transport details (request headers, cookies,
    the box's host, client addresses) are removed from every path."""
    from ..output_scrub import narrow, scrub

    playbook, playbook_uuid = _playbook_in_collection(client, playbook, playbook_uuid, collection)
    if record and not run_pk:
        if not (playbook or playbook_uuid):
            raise ValueError("record needs playbook (or playbook_uuid): the run of that playbook the record started")
        out = _wait_run_for_record(
            client,
            playbook,
            playbook_uuid,
            str(record),
            timeout=timeout,
            poll_interval=poll_interval,
            steps=steps,
            wait=wait,
        )
        return narrow(out, fields) if isinstance(out, dict) else out
    if wait and not run_pk:
        if not (playbook or playbook_uuid):
            raise ValueError("give run_pk, or playbook / playbook_uuid to wait on its newest run")
        summary = to_jsonable(
            client.playbooks.wait_for_run(
                playbook=playbook,
                playbook_uuid=playbook_uuid,
                since=since,
                timeout=timeout,
                poll_interval=poll_interval,
            )
        )
        # The same shape as a run read by pk (step_digest included), so fields=["status", "step_digest"] works here too.
        pk = summary.get("pk") if isinstance(summary, dict) else None
        out = scrub(summary)
        if pk:
            try:
                out = _run_detail(client, pk, steps=steps)
            except Exception as exc:  # noqa: BLE001 -- the finished summary still answers the wait
                out["detail_unavailable"] = f"{type(exc).__name__}: {exc}"[:300]
        return narrow(out, fields) if isinstance(out, dict) else out
    if not run_pk:
        raise ValueError("give run_pk (the run's pk), or playbook with wait=true")
    deadline = time.monotonic() + float(timeout)
    while True:
        out = _run_detail(client, run_pk, steps=steps)
        if not wait or str(out.get("status") or "").lower() in _RUN_TERMINAL:
            return narrow(out, fields) if isinstance(out, dict) else out
        if time.monotonic() >= deadline:
            raise TimeoutError(f"run {run_pk} is still {out.get('status')!r} after {timeout}s")
        time.sleep(float(poll_interval))


def _run_records(full: Any) -> list[str]:
    """The @id of every record a run was started with (env.input.records)."""
    env = full.get("env") if isinstance(full, dict) else None
    recs = ((env or {}).get("input") or {}).get("records") or []
    return [str(r.get("@id")) for r in recs if isinstance(r, dict) and r.get("@id")]


def _wait_run_for_record(client, playbook, playbook_uuid, record, *, timeout, poll_interval, steps, wait) -> Any:
    """The run of this playbook that ``record`` started (matched on the run's input records), waited on until it
    finishes when ``wait``. Runs of other records are never returned, however new they are."""
    want = record.rstrip("/").rsplit("/", 1)[-1].lower()
    deadline = time.monotonic() + float(timeout)
    other: set[str] = set()  # finished runs already known to belong to another record
    while True:
        for r in client.playbooks.execution_history(playbook=playbook, playbook_uuid=playbook_uuid, limit=10):
            pk = str(getattr(r, "pk", "") or "")
            if not pk or pk in other:
                continue
            full = to_jsonable(client.playbooks.get_execution(pk, step_detail=True))
            status = str((full or {}).get("status") or "").lower()
            if any(ref.rstrip("/").rsplit("/", 1)[-1].lower() == want for ref in _run_records(full)):
                if not wait or status in _RUN_TERMINAL:
                    return _run_detail(client, pk, steps=steps)
                break  # this record's run is still going: poll again
            if status in _RUN_TERMINAL:
                other.add(pk)
        else:
            if not wait:
                raise LookupError(
                    f"no run of {playbook or playbook_uuid} among its 10 newest was started by {record}; "
                    "check the playbook's trigger matches this record, or pass wait=true if it was just created"
                )
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"no finished run of {playbook or playbook_uuid} for {record} after {timeout}s: the trigger may not "
                "match this record (debug_playbook_run with record=<uuid> checks the trigger)"
            )
        time.sleep(float(poll_interval))


def _run_detail(client, run_pk, *, steps=None) -> Any:
    # The step detail carries each step's output, so a connector step that "finished" with a 401 in its data is
    # visible here; step_digest lists the steps compactly (name, status, connector, error, HTTP status).
    from ..output_scrub import scrub
    from ..workflows.run_view import run_summary

    full = client.playbooks.get_execution(run_pk, step_detail=True)
    out = to_jsonable(full)
    if not isinstance(out, dict):
        return out
    # Scrub before anything is derived from the record: the digest and the envelope both come from the clean copy.
    clean = scrub(out)
    digest = run_summary(clean)["digest"]
    wanted = [str(s) for s in steps] if steps else None
    if wanted is not None:
        digest = [row for row in digest if row.get("name") in wanted]
    # The full step records run to ~100 KB and the output cap would cut the digest off the end, so the digest
    # comes first and the raw steps (each with its whole output) are not repeated in the envelope.
    rest = {k: v for k, v in clean.items() if k != "steps"}
    # A run record carries a copy of the playbook's whole route graph (8 KB for a 10-step playbook). The steps
    # that ran are in step_digest; the graph is the playbook's, and get_playbook_yaml reads it.
    graph = rest.pop("metadata", None)
    routes = ((graph or {}).get("metadata") or {}).get("routes") if isinstance(graph, dict) else None
    if isinstance(routes, list):
        rest["route_graph"] = f"{len(routes)} routes left out; get_playbook_yaml shows the playbook's steps and routes"
    elif graph is not None:
        rest["metadata"] = graph
    result: dict[str, Any] = {
        "step_digest": digest,
        **rest,
        "steps_note": "each step's output is cut to 300 chars in step_digest; read one step "
        "in full with steps=[<name>] or run_env",
    }
    if wanted is not None:
        by_name = {str(s.get("name")): s for s in clean.get("steps") or [] if isinstance(s, dict)}
        result["steps_detail"] = [by_name[n] for n in wanted if n in by_name]
        absent = [n for n in wanted if n not in by_name]
        if absent:
            result["steps_absent"] = absent
    # A failed run with no step error or output may be a box that does not store step logs: name the setting
    # (read only for this case, and never allowed to fail the run read itself).
    from ..workflows.log_config import hidden_logs_report, outputs_report, run_has_no_step_text

    steps = [s for s in clean.get("steps") or [] if isinstance(s, dict)]
    kind = run_summary(clean)["kind"]
    playbook = str(clean.get("playbook") or "") or None
    try:
        if kind == "failed" and run_has_no_step_text(steps):
            result["log_config"] = hidden_logs_report(client, playbook)
        elif kind in ("finished", "failed") and steps and not any(s.get("result") not in (None, {}, []) for s in steps):
            # Every step's output is empty: name the box log setting that is off, if the settings show one.
            result["log_config"] = outputs_report(client, kind=kind, playbook=playbook)
    except Exception as exc:  # noqa: BLE001 -- the run read stands without the settings check
        result["log_config"] = {"code": "unreadable", "cause": f"{type(exc).__name__}: {exc}"[:200]}
    return result


def _investigation_out(task_id, status, result=None, *, waited=None, timeout=None) -> dict[str, Any]:
    from pyfsr.api.ai import TERMINAL_STATUSES

    out: dict[str, Any] = {"investigation_task_id": task_id, "status": status}
    if status in TERMINAL_STATUSES:
        out["result"] = to_jsonable(result)
    else:
        out["finished"] = False
        out["next"] = (
            f"get_investigation_result(task_id='{task_id}', wait=true): the "
            "investigation is still running; do not compare or conclude on a partial run"
        )
        if timeout is not None:
            out["timed_out"] = True
    if waited is not None:
        out["waited_seconds"] = round(waited)
    return out


def _waited_result(client, task_id, timeout) -> dict[str, Any]:
    import time

    start = time.monotonic()
    result = client.ai.wait_for_result(task_id, timeout=float(timeout))
    return _investigation_out(task_id, result.status, result, waited=time.monotonic() - start, timeout=timeout)


def _h_run_fortiai_investigation(client, *, ref, wait=False, timeout=600) -> Any:
    started = client.ai.start_alert_investigation(ref)
    task_id = started.task_id
    if not task_id:
        raise RuntimeError("FortiAI accepted the request but returned no task id; is AI Investigation configured?")
    if not wait:
        return _investigation_out(task_id, started.status or "pending")
    return _waited_result(client, task_id, timeout)


def _h_get_investigation_result(client, *, task_id, wait=False, timeout=600) -> Any:
    if wait:
        return _waited_result(client, task_id, timeout)
    status = client.ai.get_status(task_id)
    from pyfsr.api.ai import TERMINAL_STATUSES

    return _investigation_out(task_id, status, client.ai.get_result(task_id) if status in TERMINAL_STATUSES else None)


def _attr(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _llm_row(c: Any) -> dict[str, Any]:
    """One reasoning profile: name, model, provider, default/active. Never its API key (only whether one is set),
    and none of the None fields a typed repr listed."""
    cfg = _attr(c, "config")
    row = {
        "name": _attr(c, "name"),
        "model": _attr(c, "modelname") or _attr(c, "model"),
        "provider": _attr(c, "provider"),
        "default": bool(_attr(c, "isdefault")),
        "active": bool(_attr(c, "active")),
        "uuid": _attr(c, "uuid"),
        "api_key_set": bool(_attr(c, "apikey")) and _attr(c, "apikey") != "default",
        "base_url": _attr(c, "baseurl"),
        "connector": (cfg or {}).get("connector_name") if isinstance(cfg, dict) else None,
    }
    return {k: v for k, v in row.items() if v not in (None, "")}


def _mcp_row(m: Any) -> dict[str, Any]:
    return {k: v for k, v in {"name": _attr(m, "name"), "id": _attr(m, "id")}.items() if v}


def _h_list_ai_config(client) -> Any:
    try:
        return {
            "available": True,
            "features_enabled": client.ai.features_enabled(),
            "llm_configs": [_llm_row(c) for c in client.ai.list_llm_configs()],
            "mcp_servers": [_mcp_row(m) for m in client.ai.list_mcp_servers()],
        }
    except Exception as exc:  # a FortiSOC tenant / pre-8.0 box has no /api/ai routes (live: a 404 "No route found")
        if "No route found" in str(exc) or type(exc).__name__ == "ResourceNotFoundError":
            return {"available": False, "note": "this box has no AI configuration API (a FortiSOC tenant or a box before 8.0)"}
        raise


def _h_list_registered_mcp_tools(client, *, server, token=None) -> Any:
    tools = client.ai.list_registered_tools(server, token=token)
    return {"server": server, "tools": [{"name": t.name, "description": t.description} for t in tools]}


def _h_call_registered_mcp_tool(client, *, server, tool, arguments=None, token=None) -> Any:
    result = client.ai.call_registered_tool(server, tool, arguments or {}, token=token)
    # result.ok reads FortiSOAR's own {"status": ...} envelope; a third-party server has no
    # status, so a call that came back without an error is the success signal there.
    ok = result.ok if result.status is not None else result.error is None
    error = result.error
    # The MCP protocol reports a tool's own failure inside a successful reply
    # (isError on the result); FortiSOAR's envelope does not look there.
    body = result.result
    if ok and isinstance(body, dict) and body.get("isError"):
        ok = False
        texts = [c.get("text", "") for c in body.get("content") or [] if isinstance(c, dict)]
        error = error or ("; ".join(t for t in texts if t) or "the tool reported an error")
    out = {"server": server, "tool": tool, "ok": ok, "result": body, "error": error}
    if ok and body in (None, "", [], {}):
        out["note"] = "the tool returned nothing; treat it as no answer, not as an empty result set"
    return out


# -- identity / onboarding ----------------------------------------------------
def _h_whoami(client) -> Any:
    """Who am I + where am I: the connect-and-verify handshake for an agent.

    Prefers reads that answer under any auth mode. ``users.whoami()`` enriches
    the result with the login id and person profile, but that needs the JWT-only
    DAS ``/api/auth`` route. An API-key principal has no such record -- it is an
    ``ApiKey`` actor, not a person -- so under an API key we stop at
    ``GET /api/3/actors/current`` (which answers in both auth modes) and report
    the key's self-description instead of failing. Version uses ``client.version()``
    (``/cyops_version.json`` then ``/api/3/appliances``), not the JWT-only
    ``system.version()``.
    """
    out: dict[str, Any] = {"base_url": getattr(client, "base_url", None)}
    user = client.users.identify()  # a typed CallerIdentity: auth_mode is a field, the rest is the principal
    out["auth_mode"] = user.auth_mode
    out["user"] = {k: v for k, v in to_jsonable(user).items() if k != "auth_mode"}
    out["roles"] = caller_roles(client)  # the role names; None when the principal has no People record
    if user.auth_mode == "api_key":
        # The box does not show a key its own role names (roles, teams and people are admin-only to a
        # role-limited key), so say so and report what it does show: the key's effective module access.
        out["roles_note"] = ("an API key cannot read its own role names on this box; module_access is the "
                             "key's effective access per module, as the box reports it")
        try:
            out["module_access"] = client.get("/api/3/actors/current").get("@permissions")
        except Exception as exc:  # noqa: BLE001 - access is garnish on the identity read
            out["module_access_error"] = str(exc)
    try:
        out["version"] = client.version()
    except Exception as exc:  # noqa: BLE001 - version is best-effort garnish
        out["version_error"] = str(exc)
    return out


def _h_create_user(
    client, *, loginid, firstname, lastname, email, roles, password=None, options=None, teams=None
) -> Any:
    generated = not password
    if generated:
        from pyfsr.api.users import generate_password

        password = generate_password()
    opts = dict(options or {})
    if teams:
        opts["teams"] = teams
    user, created = client.users.get_or_create(loginid, password, firstname, lastname, email, roles, **opts)
    out: dict[str, Any] = {"user": to_jsonable(user), "created": bool(created)}
    if generated and created:
        # Shown once: the box never returns it again. Hand it to the user over a
        # private channel and have them change it at first login.
        out["generated_password"] = password
        out["sensitive"] = ["generated_password"]
    return out


# -- connector install / discovery -------------------------------------------
def _parse_options(raw: Any) -> list[str]:
    """A select's options arrive as a list or as the string repr of one (\"['ASC', 'DESC']\")."""
    import ast

    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str) and raw.strip().startswith("["):
        try:
            value = ast.literal_eval(raw.strip())
        except (ValueError, SyntaxError):
            return []
        return [str(x) for x in value] if isinstance(value, (list, tuple)) else []
    return []


def _flatten_operation_params(params: list, when: str | None = None) -> list[dict[str, Any]]:
    """An operation's parameters, with the ones that only appear for a choice listed too.

    A connector parameter can open more parameters when it takes a value (`address_group_category`
    = "IPv4 Group" opens `group_name`, `add_member`, ...). Listing only the top level hid the names
    that actually do the work, so an agent guessed them and the connector ignored the guess. Each
    nested one carries `when`, the choice that opens it."""
    out: list[dict[str, Any]] = []
    for p in params:
        if not isinstance(p, dict):
            continue
        entry = {
            "name": p.get("name"),
            "title": p.get("title"),
            "type": p.get("type"),
            "required": p.get("required", False),
        }
        options = _parse_options(p.get("options"))
        if options:
            # The allowed values: a select's value must match one of these exactly (case and
            # spelling). Without them an agent guessed 'Descending' for a field that wants 'DESC'.
            entry["options"] = options
        default = p.get("value")
        if isinstance(default, str) and default.strip() and default.strip().lower() != "none":
            entry["default"] = default
        if when:
            entry["when"] = when
        out.append({k: v for k, v in entry.items() if v not in (None, "")} | {"required": entry["required"]})
        nested = p.get("onchange")
        if isinstance(nested, dict):
            for value, sub in nested.items():
                if isinstance(sub, list):
                    out.extend(_flatten_operation_params(sub, f"{p.get('name')} = {value}"))
    return out


# A named-operation answer is the thing the agent asked for, so it gets a larger floor than the generic
# 4000-char cap (FortiGate create_address alone is ~3.9k once grouped by choice). Named operations are
# paged inside this budget, so the cap never cuts one off mid-list.
_NAMED_OPS_TOOL_CAP = 8000
_NAMED_OPS_BUDGET = 7000

# Operation-level notes a FortiGate caller trips over (the connector's own schema does not say them).
_FORTIGATE_OP_NOTES = {
    "create_address_group": "members is required at creation: name at least one existing address as a "
    "starter member (for example an address you just created); an empty group "
    "is not accepted. Add more later with update_address_group.",
}


def _slim_param(p: dict[str, Any]) -> str:
    """A parameter as one line a caller can copy: ``name (type)``, a select's allowed values after a colon
    and its default after a semicolon, e.g. ``allow-routing (select: Enable|Disable)``."""
    name, kind = str(p.get("name")), str(p.get("type") or "text")
    detail = []
    options = _parse_options(p.get("options"))
    if options:
        detail.append(": " + "|".join(options))
    if kind == "datetime":
        # FortiAnalyzer and most log searches refuse a bare Z-suffixed time ("does not match format").
        detail.append(": ISO 8601 with milliseconds, e.g. 2026-12-04T00:00:00.000Z")
    default = p.get("value")
    if isinstance(default, str) and default.strip() and default.strip().lower() != "none":
        detail.append(f"; default {default}")
    return f"{name} ({kind}{''.join(detail)})"


def _operation_by_choice(params: list) -> dict[str, Any]:
    """An operation's parameters grouped by the choices that open them.

    ``always`` holds what every call needs; ``when`` holds one entry per combination of choices
    (``address_category = IPv4 Address and type = Subnet``) with the parameters that combination
    needs. Each list is split into required and optional names, so a caller can read off the
    exact set for the category it picked. Titles and descriptions are dropped: the names are the
    contract, and this stays well under the output cap even for FortiGate create_address."""
    buckets: dict[str, dict[str, list]] = {}

    def add(ps: list, chain: list[str]) -> None:
        key = " and ".join(chain)
        for p in ps:
            if not isinstance(p, dict) or not p.get("name"):
                continue
            b = buckets.setdefault(key, {"required": [], "optional": []})
            kind = "required" if str(p.get("required")).lower() in ("true", "1", "yes") else "optional"
            b[kind].append(_slim_param(p))
            for value, sub in (p.get("onchange") or {}).items() if isinstance(p.get("onchange"), dict) else []:
                if isinstance(sub, list):
                    add(sub, chain + [f"{p['name']} = {value}"])

    add(params, [])
    always = buckets.pop("", {"required": [], "optional": []})
    out: dict[str, Any] = {"always": always}
    if buckets:
        out["when"] = [{"when": when, **parts} for when, parts in buckets.items()]
    return out


def _h_list_connector_operations(
    client, *, connector, version=None, match=None, names_only=False, operation=None
) -> Any:
    ops = client.connectors.operations(connector, version=version)
    terms = [str(t).lower() for t in ([match] if isinstance(match, str) else (match or [])) if str(t).strip()]
    exact = {str(n) for n in ([operation] if isinstance(operation, str) else (operation or [])) if str(n).strip()}
    slim = []
    for op in ops:
        d = op.model_dump() if hasattr(op, "model_dump") else dict(op)
        entry = {
            "operation": d.get("operation") or d.get("name"),
            "title": d.get("title"),
            "description": d.get("description"),
            "parameters": _flatten_operation_params(d.get("parameters") or []),
        }
        if exact and entry["operation"] not in exact:
            continue
        if terms and not any(
            t in " ".join(str(entry.get(k) or "") for k in ("operation", "title", "description")).lower() for t in terms
        ):
            continue
        if exact:
            # Named operations: the parameters grouped by the choice that opens them (per category),
            # slim enough that several operations fit in one answer, plus a connector note where the
            # schema alone misleads (FortiGate address group needs a starter member).
            entry = {
                "operation": entry["operation"],
                "title": entry.get("title"),
                "description": entry.get("description"),
                "parameters": _operation_by_choice(d.get("parameters") or []),
            }
            note = (
                _FORTIGATE_OP_NOTES.get(str(entry["operation"]))
                if str(connector).lower().startswith("fortigate")
                else None
            )
            if note:
                entry["note"] = note
            slim.append({k: v for k, v in entry.items() if v not in (None, "", [], {})})
            continue
        if names_only:
            entry = {"operation": entry["operation"], "title": entry.get("title")}
        slim.append({k: v for k, v in entry.items() if v not in (None, "")})
    if terms and not exact and not names_only:
        # A match that keeps many operations, with every parameter, overflows the cap and the answer loses
        # the tail. Answer with the names and titles that matched, and say how to get the parameters.
        full = {"connector": connector, "operations": slim, "count": len(slim)}
        if _serialized_len(full) and _serialized_len(full) > _NAMED_OPS_BUDGET:
            names = [{"operation": e["operation"], "title": e.get("title")} for e in slim]
            return {
                "connector": connector,
                "operations": names,
                "count": len(names),
                "hint": (
                    f"{len(names)} operations match {terms!r}; their parameters did not fit in one answer. "
                    f"Ask for the ones you need: list_connector_operations(connector={connector!r}, "
                    f"operation=[...])"
                ),
            }
    if exact:
        # Several named operations must come back whole. The output cap would otherwise cut the
        # list from the end and silently drop the last ones asked for, so answer in request order
        # and page: what fits the budget now, and the names still owed, to ask for in a second call.
        order = [str(n) for n in ([operation] if isinstance(operation, str) else (operation or [])) if str(n).strip()]
        by_name = {e["operation"]: e for e in slim}
        shown: list[dict[str, Any]] = []
        owed: list[str] = []
        budget = _NAMED_OPS_BUDGET
        for name in order:
            if name not in by_name:
                continue
            if owed:
                owed.append(name)
                continue
            size = len(wire_dumps(by_name[name]))
            if shown and size > budget:
                owed.append(name)
                continue
            shown.append(by_name[name])
            budget -= size
        out: dict[str, Any] = {"connector": connector, "operations": shown, "count": len(shown)}
        if owed:
            out["not_shown"] = owed
            out["hint"] = (
                f"{len(owed)} named operation(s) did not fit in one answer; call "
                f"list_connector_operations(connector={connector!r}, operation={owed!r}) for them"
            )
        return out
    return {"connector": connector, "operations": slim, "count": len(slim)}


def _bundle_identity(path: str) -> tuple[str | None, str | None]:
    """(name, version) from a connector folder's info.json or a .tgz's ``<name>/info.json``; (None, None) when
    the path is not a readable connector bundle (the box judges it then)."""
    p = Path(path).expanduser()
    try:
        if p.is_dir():
            info = json.loads((p / "info.json").read_text(encoding="utf-8"))
        else:
            with tarfile.open(p, "r:*") as tar:
                member = next((m for m in tar.getmembers() if m.name.count("/") == 1 and m.name.endswith("/info.json")), None)
                if member is None:
                    return None, None
                info = json.loads(tar.extractfile(member).read().decode("utf-8"))  # type: ignore[union-attr]
    except (OSError, ValueError, tarfile.TarError, AttributeError):
        return None, None
    if not isinstance(info, dict):
        return None, None
    return (str(info.get("name") or "") or None), (str(info.get("version") or "") or None)


def _installed_versions(client, name: str) -> set[str] | None:
    """Every version of ``name`` the box lists right now (a fresh read: the client caches its listing), or None
    when the listing cannot be read."""
    try:
        client.connectors.clear_cache()
        return {c.version for c in client.connectors.list_configured(name=name) if c.name == name and c.version}
    except Exception:  # noqa: BLE001 - a failed read-back must not turn a finished install into an error
        return None


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version))


def _install_overwrites_installed(arguments: dict[str, Any]) -> bool:
    """An install replaces an installed version only with replace=true or on_existing_version='allow'. The
    default (bump_patch) installs a new patch beside the installed one, and a Content Hub install adds one."""
    return arguments.get("replace") is True or arguments.get("on_existing_version") == "allow"


def _hub_connector_version(client, name: str) -> str:
    """The Content Hub version of a connector by its exact name, for an install by name alone."""
    for row in client.content_hub.search_available_connectors(name, limit=30):
        d = row if isinstance(row, dict) else to_jsonable(row)
        if str(d.get("name") or "").lower() == name.lower() and d.get("version"):
            return str(d["version"])
    raise ValueError(f"Content Hub has no connector named {name!r}: search_content_hub for its exact name, "
                     "or pass version")


def _agent_hosts() -> dict[str, Any]:
    """SSH access to automation agents, read server-side so no key or password passes through the model.

    ``FSR_MCP_AGENT_HOSTS`` names a JSON file: ``{"<agent name>": {"host", "user", "port", "key_path", "container"}}``.
    Optional: an agent holding an older connector version is moved over the tenant API with no SSH (pyfsr 0.38.21);
    an entry here upgrades that agent in place instead, which also removes the old version's files from the node.
    """
    path = os.environ.get("FSR_MCP_AGENT_HOSTS", "").strip()
    if not path:
        return {}
    from pyfsr.api.agent_host import AgentHost

    spec = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    return {
        agent: AgentHost.ssh(
            c["host"],
            user=c.get("user", "root"),
            port=int(c.get("port", 22)),
            key_path=c.get("key_path"),
            container=c.get("container"),
            insecure_skip_host_key_check=bool(c.get("insecure_skip_host_key_check", False)),
        )
        for agent, c in spec.items()
    }


def _h_install_connector(
    client,
    *,
    name=None,
    path=None,
    agent=None,
    version=None,
    replace=False,
    wait=True,
    timeout=300.0,
    on_existing_version="bump_patch",
) -> Any:
    bundle_name, bundle_version = _bundle_identity(path) if path else (None, None)
    if agent and not path:
        raise ValueError("agent needs 'path': a Content Hub install goes to the tenant only")
    routed: dict[str, Any] = {}
    if path:
        hosts = _agent_hosts()
        if agent:
            routed["agent"] = agent
        if hosts:
            routed["agent_host"] = hosts
    before = _installed_versions(client, name or bundle_name) if (name or bundle_name) else None
    if path and Path(path).expanduser().is_dir():
        # A connector SOURCE folder (the one build_connector checks): pyfsr packs it into a
        # .tgz and uploads it in one step, so the agent needs no shell packaging command.
        if not (Path(path).expanduser() / "info.json").is_file():
            raise ValueError(f"{path} is a folder but not a connector folder (no info.json in it)")
        result = client.connectors.install_from_dir(
            str(Path(path).expanduser()),
            replace=replace,
            wait=wait,
            timeout=timeout,
            on_existing_version=on_existing_version,
            **routed,
        )
    elif path:
        result = client.connectors.install_from_file(
            path, replace=replace, wait=wait, timeout=timeout, on_existing_version=on_existing_version, **routed
        )
    elif name:
        if not version:
            version = _hub_connector_version(client, name)
        result = client.connectors.install(name, version=version, wait=wait, timeout=timeout)
    else:
        raise ValueError(
            "install_connector requires 'name' (Content Hub) or 'path' (a connector folder or a local .tgz)"
        )
    # pyfsr returns a pydantic record (not a dict): to_jsonable gives the wire fields, incl. 'bumped' when
    # pyfsr re-versioned a same-version bundle. A wait=True job answer carries no name or version.
    out: dict[str, Any] = {"install": to_jsonable(result)}
    install_json = out["install"] if isinstance(out["install"], dict) else {}
    bumped = install_json.get("bumped") or None
    readback = name or bundle_name or install_json.get("name")
    # republish/healthcheck keep their existing target: a dict result's name. pyfsr returns a pydantic record for a
    # path install, so those never reach them here (republish would drop an older side-by-side version).
    probe = name or (result.get("name") if isinstance(result, dict) else None)
    # installed_version is read back from the box after the install, never taken from the request: FortiSOAR
    # may install a different version than the bundle says (a patch bump). The new version is the one that
    # appeared; a replace of the same version leaves none new, so the bundle's own version is looked for.
    installed = None
    readback_error = None
    if readback is None:
        readback_error = "the connector's name could not be read from the bundle: call list_connectors to read it back"
    else:
        after = _installed_versions(client, readback)
        # the version the install record names (an InstalledConnector), when the bundle itself was not readable
        expected = bumped or bundle_version or install_json.get("version")
        if after is None:
            readback_error = "the box's connector listing could not be read after the install: call list_connectors"
        elif before is not None and after - before:
            installed = max(after - before, key=_version_key)
        elif expected in after:
            installed = expected
        else:
            readback_error = (
                "the box does not list the installed version yet (a wait=false install may still be running): "
                "call list_connectors to read it back"
            )
    out["installed_version"] = installed
    if readback_error:
        out["installed_version_error"] = readback_error
    if bumped:
        out["note"] = (
            f"that version was already installed, so it went up as {installed or bumped}; "
            f"run operations with version={(installed or bumped)!r} or the default config"
        )
    if probe and path:
        # A local .tgz install is a dev action: the connector's files changed under a
        # same-named module, so recycle the workers -- the long-lived uwsgi workers keep
        # serving whatever module object they imported first, across uninstall/reinstall
        # cycles too (the "ghost bytecode" bug). This used to run only with
        # on_existing_version="allow", which a fresh install after an uninstall never
        # triggers -- the stale module then outlives the reinstall (2026-12-01: correct
        # code on disk, health still executing the previous run's scaffold).
        out["republish"] = to_jsonable(client.connectors.republish(probe))
    if probe:
        try:
            out["healthcheck"] = to_jsonable(client.connectors.healthcheck(probe))
        except Exception as exc:  # noqa: BLE001 - a fresh unconfigured connector often has no config yet
            out["healthcheck_error"] = str(exc)
    return out


# -- connector authoring (local directory, no box) ----------------------------
# These are the primitives build_connector composes; they touch a connector
# DIRECTORY on disk, not the appliance, so client is unused. Prefer the
# build_connector workflow -- it scaffolds, validates and names the next call in
# one; reach for these only when you want one step on its own.
def _h_validate_connector(client, *, directory: str) -> Any:
    from pathlib import Path

    from fsr_playbooks.connectors import Severity, validate_connector

    issues = validate_connector(Path(directory))
    out: dict[str, Any] = {"errors": [], "warnings": []}
    for i in issues:
        row = {"code": i.code, "message": i.message, "file": Path(i.file).name if i.file else None}
        out["errors" if i.severity == Severity.ERROR else "warnings"].append(row)
    out["clean"] = not out["errors"]
    return out


def _h_scan_connector_code(client, *, directory: str) -> Any:
    from pathlib import Path

    from fsr_playbooks.connectors import scan

    findings = scan(Path(directory))
    return {
        "issues": [{"code": f.code, "line": f.line, "message": f.message} for f in findings],
        "clean": not findings,
    }


def _safe_connector_dir(directory: str):
    """Resolve a scaffold target and refuse anything unsafe: a symlinked path
    (symlink escape) or, when FSR_CONN_WORKSPACE is set, a path outside that
    workspace root. Returns the resolved Path or raises ValueError."""
    from pathlib import Path

    raw = Path(directory)
    # reject if the target or any ancestor is a symlink -- check the UNRESOLVED
    # path, since resolve() would follow (and hide) the symlink first
    for probe in (raw, *raw.parents):
        if probe.is_symlink():
            raise ValueError(f"refusing to scaffold through a symlink: {probe}")
    path = raw.resolve()
    root = os.environ.get("FSR_CONN_WORKSPACE", "").strip()
    if root:
        r = Path(root).resolve()
        if not (path == r or r in path.parents):
            raise ValueError(f"{path} is outside the connector workspace {r}")
    return path


def _h_scaffold_connector(client, *, directory: str, name: str = "", label: str = "", ops: list | None = None) -> Any:
    from pyfsr.connector_dev import scaffold_connector

    path = _safe_connector_dir(directory)
    cname = name or path.name
    kwargs: dict[str, Any] = {}
    if label:
        kwargs["label"] = label
    if ops is not None:
        kwargs["ops"] = ops
    written = scaffold_connector(cname, path, **kwargs)
    return {"scaffolded": cname, "directory": str(path), "files": [p.name for p in written]}


# -- playbook authoring (YAML -> box) -----------------------------------------
def _playbooks_compiler():
    """Import the optional fsr_playbooks compiler (pyfsr[playbooks] extra)."""
    try:
        from fsr_playbooks.compiler import compile_yaml as _compile  # type: ignore[import-not-found]
    except ImportError as exc:
        raise FortiSOARException(
            "playbook YAML compilation needs the optional fsr_playbooks package: pip install 'pyfsr[playbooks]'"
        ) from exc
    return _compile


def _catalog_for(yaml_text: str, client: Any = None) -> str | None:
    """The reference catalog a playbook is checked against, or None for the packaged one.

    ``FSRPB_DB`` wins when set. Otherwise the box's own catalog, warmed for THIS YAML: its connectors and their
    configurations, the modules it reads and the picklists it binds. The targeted warm re-reads those even within
    the recheck window, so a connector installed or a module provisioned a moment ago is seen, not reported
    missing. The packaged catalog (another box's) is the fallback when no box is reachable.
    """
    db_path = os.environ.get("FSRPB_DB")
    if db_path:
        return db_path
    if client is not None and getattr(client, "base_url", None):
        try:
            from fsr_playbooks.warmup import box_catalog  # type: ignore[import-not-found]

            return str(box_catalog(client, playbook=yaml_text))
        except Exception as exc:  # noqa: BLE001 - fall back to the packaged catalog, and say so
            logging.getLogger(__name__).warning("box catalog unavailable (%s); using the packaged one", exc)
    return None


def _picklist_error(e: Any) -> bool:
    """A compile error about a picklist name or value (the box's catalog may be behind the UI)."""
    text = f"{getattr(e, 'code', '')} {getattr(e, 'message', e)}".lower()
    return "picklist" in text or "is not a value of" in text


def _compile_playbook_yaml(yaml_text: str, client: Any = None):
    """Compile playbook YAML against the target box's reference catalog (see ``_catalog_for``)."""
    from pathlib import Path

    compile_yaml = _playbooks_compiler()
    db_path = _catalog_for(yaml_text, client)
    if db_path:
        result = compile_yaml(yaml_text, Path(db_path))
        # A picklist value replaced in the UI keeps the list's item count, so the catalog still looks
        # fresh and the compile names values the box no longer has (live: "Triaged" deleted, "Triage
        # Complete" added; the compile kept offering Triaged). Re-read the box once and recompile.
        if (
            client is not None
            and not os.environ.get("FSRPB_DB")
            and any(_picklist_error(e) for e in getattr(result, "errors", []) or [])
        ):
            _mark_catalog_stale(client)
            fresh = _catalog_for(yaml_text, client)
            if fresh:
                result = compile_yaml(yaml_text, Path(fresh))
        return result
    from fsr_playbooks._db import default_db_path  # type: ignore[import-not-found]

    return compile_yaml(yaml_text, default_db_path())


#: Appended to the tools that persist credentials, so a model reaches for setup_connector.
_NO_SECRETS_NOTE = (
    " DO NOT pass passwords or API keys through this tool (they would enter the model's context): "
    "use setup_connector, which takes a reference to a secret instead of its value."
)


def _compile_errors(result) -> list[dict[str, Any]]:
    out = []
    for e in getattr(result, "errors", []):
        row = {
            "code": str(getattr(e, "code", "")),
            "message": getattr(e, "message", str(e)),
            "path": getattr(e, "path", None),
            "severity": getattr(e, "severity", "error"),
        }
        # The compiler already knows the likely fix ("did you mean ...?"); an agent
        # that only sees the message has to guess it.
        for k in ("suggestion", "near"):
            if getattr(e, k, None):
                row[k] = getattr(e, k)
        if "'return' outside function" in row["message"]:
            # fsr_playbooks suggests "a bare expression/assignment or a function you then
            # call". Measured on 8.0, neither returns anything: a code_snippet's output is
            # what it PRINTS (code_output is null otherwise).
            row["suggestion"] = (
                "a code_snippet runs at module scope, so drop `return` and "
                "`print(<value>)` instead; the printed value arrives at "
                "vars.steps.<step>.data.code_output"
            )
        out.append(row)
    return out


def _compiled_collection(result) -> dict[str, Any]:
    """Unwrap a CompileResult's emitted JSON to the collection dict.

    ``fsr_json`` is the FSR import envelope ``{"data": [collection]}`` (newer
    fsr_playbooks also expose it via ``compiled_json()``); the collection carries
    the ``workflows`` rows that upsert_playbooks takes.
    """
    j = result.fsr_json or {}
    data = j.get("data")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    return j


def _grounded_required_fixes(yaml_text: str, client: Any = None) -> list[dict[str, Any]] | None:
    """The grounded gate's required fixes for a playbook, or None if the gate is
    unavailable. This is the check that catches a reference which compiles clean
    but renders empty at run time (a connector step's output read by a path the
    op does not produce) -- the compiler cannot see it; the grounded oracle can."""
    try:
        from fsr_playbooks.mcp_server.tools_verify import verify_playbook
    except Exception:  # noqa: BLE001 -- optional dependency / older library
        return None
    from .. import samples

    samples.load_into_verify()  # shapes measured from real read-only calls, so a typo'd path is named
    try:
        # The same catalog the compile read: a grounded check against the packaged one reports the box's own
        # connectors as unknown.
        v = verify_playbook(yaml_text, db_path=_catalog_for(yaml_text, client))
    except Exception:  # noqa: BLE001 -- never raise out of the gate
        return None
    return [f for f in (v.get("required_fixes") or []) if isinstance(f, dict)]


def _h_list_playbooks(client, *, collection: str | None = None, match: str | None = None, limit: int = 100) -> Any:
    """Playbook collections, or the playbooks in one collection / whose name contains ``match``.

    No arguments lists the collections (one fast read); listing every playbook on a box is ~10s for ~900 rows,
    so playbooks come back only for a named collection or a name match.
    """
    cols = client.workflow_collections.list()
    by_iri = {f"/api/3/workflow_collections/{c.uuid}": c.name for c in cols}
    if not collection and not match:
        rows = sorted(({"name": c.name, "uuid": c.uuid, "description": (c.description or "")[:160]} for c in cols),
                      key=lambda r: r["name"].lower())
        return {"collections": rows, "total": len(rows),
                "next": "list_playbooks(collection=<name>) for its playbooks, or match=<words> to find one by name"}
    uuid = None
    if collection:
        hits = [c for c in cols if collection in (c.name, c.uuid)] or [
            c for c in cols if collection.lower() in (c.name or "").lower()]
        if not hits:
            return {"playbooks": [], "total": 0, "error": f"no collection named {collection!r}",
                    "collections": sorted(c.name for c in cols)}
        if len(hits) > 1:
            return {"playbooks": [], "total": 0, "error": f"{len(hits)} collections match {collection!r}; pass one",
                    "collections": [{"name": c.name, "uuid": c.uuid} for c in hits]}
        uuid = hits[0].uuid
    params = {"name$like": f"%{match}%"} if match else None
    pbs = client.playbooks.list(collection=uuid, params=params, limit=max(1, int(limit)))
    rows = [{"name": p.name, "collection": by_iri.get(str(p.collection), p.collection), "is_active": p.isActive,
             "uuid": p.uuid} for p in pbs]
    return {"playbooks": rows, "total": len(rows),
            "next": "get_playbook_yaml(playbook=<name>, collection=<collection>) reads one"}


def _h_get_playbook_yaml(client, *, playbook: str, collection: str | None = None, part: int | None = None) -> Any:
    """A published playbook as editable YAML, by name: the source repair_playbook and publish_playbook take.

    Live: a student broke a playbook in the designer and asked the agent to fix it. debug_playbook_run named the
    broken step, but repair_playbook needs the YAML, and no tool could read a published playbook back, so a playbook
    built or edited in the UI could be diagnosed and never repaired.
    """
    import yaml as _yaml

    rows = (client.get("/api/3/workflows", params={"name": playbook, "$limit": 20}) or {}).get("hydra:member") or []
    rows = [r for r in rows if isinstance(r, dict) and r.get("name") == playbook]
    colls = []
    for r in rows:
        c = r.get("collection")
        iri = c.get("@id") if isinstance(c, dict) else c
        if isinstance(iri, str) and iri:
            colls.append(iri.rstrip("/").rsplit("/", 1)[-1])
    if collection:
        named = [c.uuid for c in client.workflow_collections.list(name=collection)
                 if getattr(c, "name", None) == collection]
        colls = [c for c in colls if c in named] or named[:1]
    if not colls:
        return {
            "ok": False,
            "error": f"no published playbook named {playbook!r}"
            + (f" in collection {collection!r}" if collection else ""),
            "next": "list the collection's playbooks with find_records on module workflows, then retry with the exact name",
        }
    if len(set(colls)) > 1:
        return {
            "ok": False,
            "error": f"{playbook!r} exists in {len(set(colls))} collections; pass collection= to pick one",
        }
    source = client.workflow_collections.export_to_yaml(colls[0])
    doc = _yaml.safe_load(source) or {}
    pbs = [pb for pb in (doc.get("playbooks") or []) if isinstance(pb, dict) and pb.get("name") == playbook]
    if not pbs:
        # The collection exists but holds no playbook of this name: never hand back another playbook's YAML.
        names = [str(pb.get("name")) for pb in (doc.get("playbooks") or []) if isinstance(pb, dict)]
        return {
            "ok": False,
            "error": f"no playbook named {playbook!r} in collection {doc.get('collection') or doc.get('name')!r}",
            "playbooks_in_collection": names[:40],
            "next": "retry with one of these exact names",
        }
    doc["playbooks"] = pbs  # publishing only this one updates it in place; the collection's others are untouched
    head = {
        "ok": True,
        "collection": doc.get("collection") or doc.get("name"),
        "playbook": playbook,
        "is_active": pbs[0].get("is_active"),
    }
    note = (
        "Edit this YAML, then repair_playbook (with a debug_playbook_run id) or compile_playbook_yaml, "
        "then publish_playbook. Only this playbook is in it; publishing it leaves the collection's other playbooks as they are."
    )
    text = _yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
    parts = _split_text_to_fit(text, head, _output_cap(), reserve=len(note) + 220)
    if len(parts) == 1:
        return {**head, "yaml_text": text, "note": note}
    k = 1 if part is None else int(part)
    if not 1 <= k <= len(parts):
        raise ValueError(f"part must be 1..{len(parts)}")
    more = (
        f"call get_playbook_yaml again with part={k + 1} for the next part"
        if k < len(parts)
        else "that is the last part"
    )
    return {
        **head,
        "part": k,
        "parts": len(parts),
        "yaml_text": parts[k - 1],
        "note": f"Part {k} of {len(parts)} of the YAML (cut at line boundaries; {more}). Read every part and join their "
        "yaml_text in order to get the whole file, then " + note[0].lower() + note[1:],
    }


def _split_text_to_fit(text: str, head: dict[str, Any], cap: int, *, reserve: int) -> list[str]:
    """Cut ``text`` at line boundaries into parts that each fit the output cap with ``head`` and a note around them.

    The parts joined in order are the original text byte for byte. One part when the cap is off or the text fits.
    """
    if not cap or (_serialized_len({**head, "yaml_text": text}) or 0) + reserve <= cap:
        return [text]
    parts: list[str] = []
    current: list[str] = []
    for line in text.splitlines(keepends=True):
        trial = "".join(current) + line
        if current and (_serialized_len({**head, "yaml_text": trial}) or 0) + reserve > cap:
            parts.append("".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        parts.append("".join(current))
    return parts


def _noop_payload_warnings(yaml_text: str) -> list[dict[str, Any]]:
    """Warn about a ``cyops_utilities`` no_op step that carries parameters (message, content, record, ...).

    no_op takes no parameters and does nothing, so a comment or note written into it is never posted: the
    branch that was meant to write it runs green and writes nothing. Best effort; unparseable YAML yields none.
    """
    try:
        import yaml

        doc = yaml.safe_load(yaml_text) or {}
    except Exception:  # noqa: BLE001 -- the compile gate reports the YAML error itself
        return []
    if not isinstance(doc, dict):
        return []
    out: list[dict[str, Any]] = []
    for pb in doc.get("playbooks") or []:
        for step in (pb.get("steps") or []) if isinstance(pb, dict) else []:
            if (
                not isinstance(step, dict)
                or step.get("connector") != "cyops_utilities"
                or step.get("operation") != "no_op"
            ):
                continue
            carried = sorted(
                k
                for k in step
                if k not in ("name", "type", "connector", "operation", "next", "description", "comment", "when")
            )
            if carried:
                out.append(
                    {
                        "code": "NOOP_CARRIES_PARAMS",
                        "severity": "warning",
                        "message": f"step {step.get('name')!r} is a cyops_utilities no_op with {carried}: "
                        "no_op does nothing, so that text is never posted or written. To write a "
                        "record comment, use the post_comment: key on a step (see "
                        "playbook_yaml_reference, Universal step keys).",
                        "path": f"playbooks[{pb.get('name')!r}].steps[{step.get('name')!r}]",
                    }
                )
    return out


def _h_compile_playbook_yaml(client, *, yaml_text) -> Any:
    # Offline gate: compile (structure) THEN the grounded checks (run-time
    # reference resolvability, effects). One gate, so any path that reaches here
    # lands on the same answer -- the agent never has to know a second tool name.
    result = _compile_playbook_yaml(yaml_text, client)
    out: dict[str, Any] = {"ok": bool(result.ok), "errors": _compile_errors(result)}
    if not result.ok:
        return out  # uncompilable YAML cannot be gated further; fix structure first
    compiled = _compiled_collection(result)
    wfs = compiled.get("workflows") or []
    out["collection"] = compiled.get("name")
    out["playbooks"] = [w.get("name") for w in wfs if isinstance(w, dict)]
    out["errors"] = out["errors"] + _noop_payload_warnings(yaml_text)
    warnings = [e for e in out["errors"] if e.get("severity") == "warning"]
    # A warning is not clean: say how many there are, so the note never contradicts errors[].
    warn_note = (
        f" It has {len(warnings)} warning(s) in errors[]; read them before publish_playbook." if warnings else ""
    )
    fixes = _grounded_required_fixes(yaml_text, client)
    from ..workflows.picklist_idiom import reversed_picklists

    reversed_ = [{"message": m} for m in reversed_picklists(yaml_text, client)]
    if reversed_:
        fixes = (fixes or []) + reversed_
    if fixes is None:
        out["note"] = (
            "Compiled. The grounded reference check is unavailable in this "
            "install, so this verified STRUCTURE only; run it where fsr_playbooks "
            "is current before trusting a playbook for publish." + warn_note
        )
    elif fixes:
        out["ok"] = False
        out["required_fixes"] = fixes
        out["note"] = (
            f"Compiles, but {len(fixes)} grounded check(s) failed: these reference "
            "a step output by a path the op does not produce, so they compile clean "
            "and render empty at run time. Fix them before publish_playbook." + warn_note
        )
    elif warnings:
        out["note"] = "Compiled; grounded checks passed." + warn_note + " Publish only once they are understood."
    else:
        out["note"] = "Compiled and grounded checks clean. Safe to publish_playbook."
    return out


def _restore_soft_deleted(client, fsr_json) -> list[str]:
    """Bring back every soft-deleted workflow, step and route this deploy is about to reuse.

    A recycle-bin row 404s on a plain GET yet still owns its uuid. Best effort per row: one
    that cannot be checked or restored is skipped and left for deploy to report for real.
    Returns ``["workflows/<uuid>", ...]`` for what it restored."""
    rows: list[tuple[str, str]] = []
    try:
        for coll in (fsr_json or {}).get("data") or []:
            for wf in coll.get("workflows") or []:
                rows.append(("workflows", wf.get("uuid")))
                rows += [("workflow_steps", x.get("uuid")) for x in wf.get("steps") or []]
                rows += [("workflow_routes", x.get("uuid")) for x in wf.get("routes") or []]
    except AttributeError:
        return []
    restored: list[str] = []
    for entity, uuid in rows:
        if not uuid:
            continue
        try:
            if client.records(entity).restore_if_deleted(uuid):
                restored.append(f"{entity}/{uuid}")
        except Exception:  # noqa: BLE001, S112 - not restorable; deploy reports it for real
            continue
    return restored


def _reclaim_orphan_steps(client, fsr_json) -> list[str]:
    """Delete live workflow_steps rows this deploy reuses whose playbook no longer exists.

    Live (FortiSOC): deleting a playbook's collection left its steps behind with no workflow; the next publish of the
    same YAML (same deterministic uuids) failed with "Foreign key violation on field 'uuid' ... conflicts with entity
    'workflows'". Only a step with no live parent playbook is removed."""
    out: list[str] = []
    try:
        uuids = [x.get("uuid") for coll in (fsr_json or {}).get("data") or [] for wf in coll.get("workflows") or []
                 for x in wf.get("steps") or []]
    except AttributeError:
        return out
    for uuid in filter(None, uuids):
        try:
            step = client.get(f"/api/3/workflow_steps/{uuid}")
        except Exception:  # noqa: BLE001, S112 - no such live step
            continue
        parent = step.get("workflow") if isinstance(step, dict) else None
        if parent:
            try:
                client.get(parent if str(parent).startswith("/api/") else f"/api/3/workflows/{parent}")
                continue  # a live playbook owns it: never touched
            except Exception:  # noqa: BLE001, S110 - the parent is gone: an orphan
                pass
        try:
            client.delete(f"/api/3/workflow_steps/{uuid}")
            out.append(f"workflow_steps/{uuid}")
        except Exception:  # noqa: BLE001, S112 - deploy reports the conflict for real
            continue
    return out


def _h_publish_playbook(client, *, yaml_text, overwrite_changed=False) -> Any:
    result = _compile_playbook_yaml(yaml_text, client)
    if not result.ok:
        errors = _compile_errors(result)
        blocking = [e for e in errors if e.get("severity") != "warning"]
        if blocking:
            first = blocking[0]
            reason = f"the playbook does not compile ({len(blocking)} error(s)); first: {first.get('message')}"
        else:
            reason = "the playbook did not compile to an importable collection; no error was reported"
        return {
            "ok": False,
            "published": False,
            "error": reason,
            "errors": errors,
            "note": "Fix the error(s) and publish again. Nothing was changed on the box.",
        }
    from ..workflows.picklist_idiom import reversed_picklists

    reversed_ = reversed_picklists(yaml_text, client)
    if reversed_:
        return {
            "ok": False,
            "published": False,
            "error": reversed_[0],
            "errors": [{"message": m} for m in reversed_],
            "note": "Fix the picklist call(s) and publish again. Nothing was changed on the box.",
        }
    # deploy() (not a bare upsert_playbooks) so the playbooks land in a VISIBLE
    # named collection: upserting the workflow rows alone creates playbooks
    # that run but appear in no collection (live-verified on 8.0.0). deploy
    # also pre-flights uuid ownership and fails closed when the box has UI
    # edits the YAML lacks (retry with overwrite_changed=true to discard them).
    # The compiler's uuids are deterministic, so a playbook deleted earlier still owns its
    # workflow / trigger-step / route uuids in the recycle bin, and a re-publish collides on
    # them (a 500 on the trigger step). Restore them first; if deploy still fails and that
    # frees something, retry once. Never an error the caller has to reason through.
    restored = _restore_soft_deleted(client, result.fsr_json)
    try:
        report = client.workflow_collections.deploy(result.fsr_json, overwrite_changed=bool(overwrite_changed))
    except Exception:
        again = _restore_soft_deleted(client, result.fsr_json) + _reclaim_orphan_steps(client, result.fsr_json)
        if not again:
            raise
        restored += again
        report = client.workflow_collections.deploy(result.fsr_json, overwrite_changed=bool(overwrite_changed))
    compiled = _compiled_collection(result)
    rows = compiled.get("workflows") or []
    report_out = to_jsonable(report)
    if isinstance(report_out, dict) and "orphans" in report_out:
        # pyfsr calls a playbook this YAML does not carry an "orphan". Publishing leaves it alone (only `pruned`
        # says anything was removed), so name it for what it is: another playbook in the collection, untouched.
        report_out["other_playbooks_left_untouched"] = report_out.pop("orphans")
    return {
        "ok": True,
        "published": True,
        "collection": compiled.get("name"),
        "playbooks": [w.get("name") for w in rows if isinstance(w, dict)],
        # Read back from the box, so "is it there and active?" needs no second tool (live: an agent asked to confirm the
        # playbook is active said no tool reads is_active, and read a run's diagnosis instead).
        "on_box": _published_state(client, rows),
        "result": report_out,
        "restored": restored,
        "note": "Verify with list_playbook_runs(limit=1) / get_playbook_run(wait=true) after triggering.",
    }


def _published_state(client, rows: list) -> list[dict]:
    out: list[dict] = []
    for w in rows:
        if not isinstance(w, dict) or not w.get("uuid"):
            continue
        entry: dict = {"name": w.get("name"), "uuid": w["uuid"]}
        try:
            rec = client.get(f"/api/3/workflows/{w['uuid']}")
            entry["exists"] = True
            entry["is_active"] = bool(rec.get("isActive")) if isinstance(rec, dict) else None
        except Exception as exc:  # noqa: BLE001 - a read-back failure is reported, never raised over a done publish
            entry["exists"] = None
            entry["read_error"] = str(exc)[:200]
        out.append(entry)
    return out


# -- module admin -----------------------------------------------------------
def _h_create_module(
    client,
    *,
    module,
    fields=None,
    label=None,
    plural=None,
    grant_to=None,
    options=None,
) -> Any:
    """Create a module in staging (publish to make it live). RBAC optional via grant_to."""
    if fields:
        fields = client.modules_admin.fields_from_specs(module, fields)
    kwargs: dict[str, Any] = {"label": label, "plural": plural, "fields": fields, "grant_to": grant_to}
    # Drop None-valued kwargs so create_module's own defaults apply; merge passthrough options.
    kwargs = {k: v for k, v in kwargs.items() if v is not None}
    if options:
        kwargs.update(options)
    return to_jsonable(client.modules_admin.create_module(module, **kwargs))


#: Wall-clock ceiling for a module delete. pyfsr's publish wait can outlast its own ``timeout`` (a
#: wedged settle or a request with no socket deadline), and an agent that waits on it blocks the whole run.
DELETE_MODULE_CEILING_S = 240.0


def _delete_readback(client, module, report) -> Any:
    """The delete's report plus a read-back of what it left: the navigation entry and the module itself.

    pyfsr drops the nav entry only when it publishes, so an entry still there is removed here and read
    again. ``nav_removed`` is True only when the read-back finds no entry for the module."""
    out = dict(to_jsonable(report) or {})
    nav_found = client.app_config.find_navigation_item(module=module) is not None
    if nav_found:
        client.app_config.remove_navigation_item(module=module, missing_ok=True)
    out["nav_entry_found"] = nav_found
    out["nav_removed"] = client.app_config.find_navigation_item(module=module) is None
    out["module_gone"] = (
        not client.modules_admin.is_published(module) and client.modules_admin.get_staging(module) is None
    )
    return out


def _h_delete_module(
    client,
    *,
    module,
    detach_relationships=False,
    drop_orphan_tables=None,
    publish=True,
    timeout=600.0,
    poll_interval=10.0,
) -> Any:
    import concurrent.futures as _cf

    def _run() -> Any:
        # remove_from_nav: pyfsr's default is False, so without it the module's navigation entry was left
        # behind (live: nav_removed came back None and the entry still resolved after the delete).
        return client.modules_admin.delete_module(
            module,
            detach_relationships=detach_relationships,
            drop_orphan_tables=drop_orphan_tables,
            publish=publish,
            remove_from_nav=True,
            timeout=min(float(timeout), DELETE_MODULE_CEILING_S),
            poll_interval=poll_interval,
        )

    # The delete runs in a worker thread so a stuck publish cannot hold the agent past the ceiling. The thread
    # cannot be killed; the server may still finish the delete. The answer says so and how to check it.
    pool = _cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="delete-module")
    fut = pool.submit(_run)
    try:
        return _delete_readback(client, module, fut.result(timeout=DELETE_MODULE_CEILING_S))
    except _cf.TimeoutError:
        return {
            "error": {
                "type": "TimeoutError",
                "message": f"delete_module({module!r}) did not finish within {DELETE_MODULE_CEILING_S:.0f}s. The "
                "server may still finish the delete in the background, so the state is UNKNOWN. Do not "
                "retry the delete yet: check describe_module(module=...) and the module list, then "
                "retry only if the module still exists.",
                "module": module,
                "state": "unknown",
            }
        }
    finally:
        pool.shutdown(wait=False)


def _h_publish(client, *, timeout=600.0, poll_interval=10.0, precheck=True) -> Any:
    """Publish and wait for it to finish. A box already mid-publish answers with
    progress states ("Generating Models", "Clearing Cache", ...); those are
    waited out and returned as ``progress``, never as an error. A real failure
    or a timeout (naming the state) comes back as the tool's error."""
    progress: list[str] = []
    result = client.modules_admin.publish(
        timeout=timeout, poll_interval=poll_interval, precheck=precheck, progress=progress.append
    )
    return {"ok": True, "result": result, "progress": progress}


# -- connector configuration ------------------------------------------------
def _h_default_connector_config(client, *, connector, version=None) -> Any:
    return client.connectors.default_config(connector, version=version)


def _h_set_default_connector_config(
    client,
    *,
    connector,
    config_id=None,
    name=None,
) -> Any:
    return to_jsonable(client.connectors.set_default_configuration(connector, config_id, name=name))


# -- playbook run debugging -------------------------------------------------
def _h_diagnose_run(client, *, playbook=None, playbook_uuid=None, run=None) -> Any:
    return to_jsonable(client.playbooks.diagnose_run(playbook=playbook, playbook_uuid=playbook_uuid, run=run))


# -- record upsert ----------------------------------------------------------
def _h_upsert_record(
    client, *, module, data, key=None, resolve_picklists=True, strict_picklists=True, on_conflict="update"
) -> Any:
    """on_conflict="update" (default): insert, or update the record that matches key. "keep": get-or-create --
    return the matching record if one exists, else create it ({record, created}); key defaults to uuid there."""
    if on_conflict == "keep":
        return _h_get_or_create_record(
            client,
            module=module,
            data=data,
            key=key or "uuid",
            resolve_picklists=resolve_picklists,
            strict_picklists=strict_picklists,
        )
    if on_conflict != "update":
        raise ValueError(f"on_conflict must be 'update' or 'keep', not {on_conflict!r}")
    data, converted = _prepare_write(client, module, data)
    rec = client.records(module).upsert(
        data, key=key, resolve_picklists=resolve_picklists, strict_picklists=strict_picklists
    )
    return _write_result(rec, data, client, module, converted)


def _h_get_or_create_record(client, *, module, data, key="uuid", resolve_picklists=True, strict_picklists=True) -> Any:
    data, converted = _prepare_write(client, module, data)
    record, created = client.records(module).get_or_create(
        data, key=key, resolve_picklists=resolve_picklists, strict_picklists=strict_picklists
    )
    return {"record": _write_result(record, data, client, module, converted), "created": bool(created)}


# -- scheduling -------------------------------------------------------------
def _h_schedule_playbook(
    client,
    *,
    name,
    cron,
    playbook=None,
    playbook_uuid=None,
    timezone="UTC",
    enabled=True,
    exit_if_running=True,
    collection=None,
) -> Any:
    playbook, playbook_uuid = _playbook_in_collection(client, playbook, playbook_uuid, collection, strict=True)
    if playbook_uuid is not None:
        workflow_iri = f"/api/3/workflows/{playbook_uuid}"
    elif playbook is not None:
        workflow_iri = client.playbooks.resolve_iri(playbook)
        if workflow_iri is None:
            raise ValueError(f"No playbook named {playbook!r}")
    else:
        raise ValueError("schedule_playbook requires 'playbook' (name) or 'playbook_uuid'")
    out = to_jsonable(
        client.schedules.create(
            name,
            workflow_iri,
            cron,
            timezone=timezone,
            enabled=enabled,
            exit_if_running=exit_if_running,
        )
    )
    # The task id is a per-request encrypted token (pyfsr ScheduledTask.id), not a stable key: schedules are addressed by name.
    if isinstance(out, dict):
        out.pop("id", None)
    return out


def _h_trigger_schedule_now(client, *, name=None, task_id=None) -> Any:
    return to_jsonable(client.schedules.trigger_now(name=name, task_id=task_id))


def _h_schedule_audit(client, *, name, run_limit=10, wait_for_fire=False, timeout=360) -> Any:
    import time

    report = to_jsonable(client.schedules.audit(name, run_limit=run_limit))
    deadline = time.monotonic() + float(timeout)
    while wait_for_fire and not report.get("ever_fired") and time.monotonic() < deadline:
        time.sleep(15)
        report = to_jsonable(client.schedules.audit(name, run_limit=run_limit))
    if report.get("pending"):
        report["note"] = (
            f"its first fire is not due until {report.get('first_fire_due')}; call again "
            "with wait_for_fire=true instead of concluding it never fired"
        )
    # total_run_count is beat's CRON-fire counter. A run started by trigger_schedule_now is not a cron fire, so
    # the counter stays 0 after finished manual runs. The real run count is the run rows found for the playbook.
    runs = [r for r in (report.get("runs") or []) if isinstance(r, dict)]
    report["total_run_count_meaning"] = "beat's cron-fire counter; schedule_playbook(action='run_now') runs are not counted"
    report["run_rows_found"] = len(runs)
    report["finished_run_rows_found"] = sum(1 for r in runs if str(r.get("status")).lower() == "finished")
    if not report.get("total_run_count") and runs:
        report["note"] = (report.get("note", "") + " " if report.get("note") else "") + (
            f"{len(runs)} run(s) of this playbook exist since the schedule was last changed, but beat's cron counter "
            "is 0: they came from a manual run (schedule_playbook action='run_now') or a run before any cron fire"
        )
    return report


def _h_delete_schedule(client, *, name) -> Any:
    client.schedules.delete(name)
    return {"deleted": True, "name": name}


# -- archetypes -------------------------------------------------------------
def _h_map_use_case(client, *, use_case) -> Any:
    # Classifies against the local archetype store (no appliance I/O -- `client` is unused).
    # The default store seeds itself from the shipped `reconcile-and-report` archetype on
    # first use; see map_use_case for the return shape.
    return map_use_case(use_case)


# -- audit / change history -------------------------------------------------
def _h_record_lifecycle(
    client, *, entity_uuid, entity_type=None, include_executions=True, start_date=None, end_date=None
) -> Any:
    life = client.audit.lifecycle(
        entity_uuid,
        entity_type=entity_type,
        include_executions=include_executions,
        start_date=start_date,
        end_date=end_date,
    )
    life_json = to_jsonable(life)
    return {
        "summary": life.summary(),
        "entity_uuid": entity_uuid,
        "entries": [_slim_event(e.get("raw") or {}, e) for e in life_json.get("entries") or []],
    }


def _h_execution_context(client, *, run_pk, window_seconds=60) -> Any:
    ctx = client.audit.execution_context(run_pk, window_seconds=window_seconds)
    return {"summary": ctx.summary(), "context": to_jsonable(ctx)}


def _h_audit_activities(
    client, *, entity_uuid, operation=None, entity_type=None, start_date=None, end_date=None, limit=50
) -> Any:
    page_size = min(limit, 100)
    items = client.audit.all_activities(
        entity_uuid=entity_uuid,
        start_date=start_date,
        end_date=end_date,
        operation=operation,
        entity_type=entity_type,
        page_size=page_size,
        max_pages=max(1, -(-limit // page_size)),
    )
    return {"total": len(items), "activities": [_slim_event(a) for a in to_jsonable(items[:limit])]}


def _clip(v: Any, limit: int = 400) -> Any:
    """A long text value cut to ``limit`` chars, saying how much was cut (get_record has it all)."""
    if isinstance(v, str) and len(v) > limit:
        return f"{v[:limit]}... (+{len(v) - limit} chars; get_record for the full text)"
    return v


def _slim_event(raw: dict[str, Any], entry: dict[str, Any] | None = None) -> dict[str, Any]:
    """One audit event or playbook run as the facts an agent reads: when, what, who, changes.

    The full audit row repeats the record's name, uuid, team IRIs and source on
    every event (~1 KB each), which put a record's history far over the output cap.
    """
    from datetime import UTC, datetime

    entry = entry or {}
    ms = entry.get("timestamp_ms") or raw.get("transactionDate")
    changes = {
        field: [_clip(v.get("oldData")), _clip(v.get("newData"))]
        for field, v in (raw.get("data") or {}).items()
        if isinstance(v, dict) and ("oldData" in v or "newData" in v)
    }
    out = {
        "time": datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if ms else None,
        "kind": entry.get("kind"),
        "operation": entry.get("operation") or raw.get("operation"),
        "user": entry.get("user") or raw.get("user"),
        "playbook": entry.get("playbook_name") or raw.get("playbookName"),
        "changes": changes or None,
        "linked": entry.get("linked_entity_display") or (None if changes else raw.get("title")),
        "run": entry.get("execution_pk"),
        "run_status": entry.get("execution_status"),
        "audit_id": raw.get("id"),
    }
    return {k: v for k, v in out.items() if v not in (None, "", {})}


# -- playbook YAML reference ---------------------------------------------------
_OVERVIEW_SECTIONS = ("Quick orientation", "Top-level shape", "Step types", "Universal step keys")


def _authoring_sections() -> list[tuple[int, str, str]]:
    """(level, heading, body) for each heading of the bundled AUTHORING.md."""
    from importlib.resources import files

    text = (files("fsr_agentic_toolkit") / "reference" / "AUTHORING.md").read_text(encoding="utf-8")
    if text.startswith("---"):
        text = text.split("---", 2)[2]
    out: list[tuple[int, str, str]] = []
    in_fence = False
    level, heading, buf = 0, "", []
    for line in text.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else re.match(r"^(#{2,4}) (.+)$", line)
        if m:
            if heading:
                out.append((level, heading, "\n".join(buf).strip()))
            level, heading, buf = len(m.group(1)), m.group(2).strip(), [line]
        else:
            buf.append(line)
    if heading:
        out.append((level, heading, "\n".join(buf).strip()))
    return out


def _section_with_children(sections, i) -> str:
    level = sections[i][0]
    parts = [sections[i][2]]
    for lv, _h, body in sections[i + 1 :]:
        if lv <= level:
            break
        parts.append(body)
    return "\n\n".join(parts)


_REFERENCE_PART_CHARS = 2800  # fits the default output cap with the envelope


def _parts(text: str) -> list[str]:
    """Split on blank lines outside code fences into parts under the size budget."""
    blocks, buf, fence = [], [], False
    for line in text.splitlines():
        if line.startswith("```"):
            fence = not fence
        if not line.strip() and not fence and buf:
            blocks.append("\n".join(buf))
            buf = []
        else:
            buf.append(line)
    if buf:
        blocks.append("\n".join(buf))
    parts, cur = [], ""
    for b in blocks:
        if cur and len(cur) + len(b) + 2 > _REFERENCE_PART_CHARS:
            parts.append(cur)
            cur = b
        else:
            cur = f"{cur}\n\n{b}" if cur else b
    if cur:
        parts.append(cur)
    return parts or [""]


def _paged(out: dict[str, Any], text: str, part: int) -> dict[str, Any]:
    chunks = _parts(text)
    part = max(1, min(int(part or 1), len(chunks)))
    out["reference"] = chunks[part - 1]
    out["part"], out["parts"] = part, len(chunks)
    if part < len(chunks):
        out["next"] = {"topic": "" if out.get("topic") == "overview" else out["topic"], "part": part + 1}
    return out


def _page_text(out: dict[str, Any], text: str, part: int, next_args: dict[str, Any]) -> dict[str, Any]:
    """Page ``text`` into ``out['reference']`` under the output cap, like :func:`_paged`,
    but build ``next`` from the calling tool's own arguments (``next_args``) rather than a
    ``topic`` key -- for tools keyed on ``name=``/``query=`` instead of ``topic=``."""
    chunks = _parts(text)
    part = max(1, min(int(part or 1), len(chunks)))
    out["reference"] = chunks[part - 1]
    out["part"], out["parts"] = part, len(chunks)
    if part < len(chunks):
        out["next"] = {**next_args, "part": part + 1}
    return out


# Words agents use for a section whose heading says it differently (live: FortiAgent asked for "loop", "start_manual",
# "on_create trigger", "record trigger" -- the last three had no section and came back as an error).
_TOPIC_ALIASES = {
    "decision": "Routing",
    "decisions": "Routing",
    "branch": "Routing",
    "if": "Routing",
    "trigger": "Triggers",
    "triggers": "Triggers",
    "start": "Triggers",
    "start_manual": "Triggers",
    "start_scheduled": "Triggers",
    "manual trigger": "Triggers",
    "schedule": "Triggers",
    "on_create": "Triggers",
    "loop": "for_each",
    "loops": "for_each",
    "foreach": "for_each",
    "python": "code_snippet",
    "code": "code_snippet",
    "upsert": "on_conflict",
    "comment": "message",
    "picklist": "Picklist values",
    "picklists": "Picklist values",
    "errors": "Common errors",
    "examples": "Worked examples",
    "add_comment": "message",
    "add comment": "message",
    "post_comment": "message",
    "post comment": "message",
    "comments": "message",
    "note": "Comments and annotations",
}


def _h_playbook_yaml_reference(client, *, topic="", part=1, topics=None) -> Any:
    if topics:
        # Several sections in one call (an agent read up to 10 topics one call at a time). Parts stay per topic.
        out: list[dict] = []
        for t in [x for x in topics if str(x).strip()][:8]:
            try:
                out.append(_h_playbook_yaml_reference(client, topic=str(t)))
            except ValueError as exc:
                out.append({"topic": t, "error": str(exc)})
        return {"sections": out}
    sections = _authoring_sections()
    norm = lambda h: re.sub(r"[`/()]", " ", h).lower().split()
    topics = [h for _lv, h, _b in sections]
    if not topic:
        body = "\n\n".join(b for _lv, h, b in sections if h in _OVERVIEW_SECTIONS)
        out = {
            "topic": "overview",
            "topics": [h for lv, h, _b in sections if lv == 2],
            "hint": "Pass topic= a heading or a step type (create_record, decision, for_each, ...).",
        }
        return _paged(out, body, part)
    want = topic.strip().strip("`").lower()
    asked = want
    alias = (
        _TOPIC_ALIASES.get(want)
        or _TOPIC_ALIASES.get(want.replace("-", " ").replace("_", " "))
        or next((v for k, v in _TOPIC_ALIASES.items() if " " not in k and k in want.split()), None)
    )
    if not alias and (want.startswith("start") or "trigger" in want) and "tenant" not in want:
        alias = "Triggers"  # start_on_create / start_on_update / start_on_delete: the registry has no friendly form for them
    if alias and not any(want in norm(h) for _lv, h, _b in sections):
        want = alias.lower()
    hit = next((i for i, (_lv, h, _b) in enumerate(sections) if want in norm(h)), None)
    if hit is None and " " in want:
        hit = next((i for i, (_lv, h, _b) in enumerate(sections) if want == h.lower()), None)
    if hit is None:
        hit = next((i for i, (_lv, h, _b) in enumerate(sections) if want in h.lower()), None)
    out: dict[str, Any] = {"topic": topic}
    if hit is not None:
        out["heading"] = sections[hit][1]
        _paged(out, _section_with_children(sections, hit), part)
    try:
        from fsr_playbooks.mcp_server.tools_discovery import _SHORT_TO_CANONICAL, get_step_type

        if asked in _SHORT_TO_CANONICAL or want in _SHORT_TO_CANONICAL:
            step = get_step_type(asked if asked in _SHORT_TO_CANONICAL else want)
            if isinstance(step, dict) and step.get("friendly_form"):
                out["friendly_form"] = step["friendly_form"]
            if hit is None and isinstance(step, dict) and (step.get("reference") or step.get("markdown")):
                # A step type with no heading of its own (set_variable): answer with its reference, not an error.
                out["heading"] = f"step type: {asked}"
                _paged(out, step.get("reference") or step["markdown"], part)
    except ImportError:
        pass
    if "reference" not in out and "friendly_form" not in out:
        # Suggest the nearest headings by shared words, not the whole list of 40.
        words = set(re.findall(r"[a-z_]+", want))
        near = sorted(topics, key=lambda h: -len(words & set(norm(h))))
        near = [h for h in near if words & set(norm(h))][:5] or [h for lv, h, _b in sections if lv == 2][:8]
        # "Did you mean": a close alias or heading first, so the agent gets one answer, not a list to guess from.
        guess = difflib.get_close_matches(want, list(_TOPIC_ALIASES) + [h.lower() for h in topics], n=1, cutoff=0.6)
        did = f" Did you mean {_TOPIC_ALIASES.get(guess[0], guess[0]).strip('`')!r}?" if guess else ""
        raise ValueError(f"no reference for {topic!r}.{did} closest topics: {', '.join(near)}")
    return out


def _h_get_step_type(client, *, name, verbose=False, part=1) -> Any:
    """The YAML shape of one step type, from the fsr_playbooks reference.

    Delegates to fsr_playbooks so the toolkit and the raw fsrpb MCP stay one
    source. For the input-form steps (manual_input and the start triggers) the
    result carries the complete input-field catalog: every kind:, the data-source
    key it needs, and the visible_when operators. An unknown name comes back with
    suggestions rather than raising. The step's body (markdown) is paged under the
    output cap -- follow ``next`` for the rest."""
    from fsr_playbooks.mcp_server.tools_discovery import get_step_type as _gst

    res = _gst(str(name), verbose=bool(verbose))
    if not isinstance(res, dict):
        return res
    body = res.get("markdown")
    if isinstance(body, str) and body:
        out = {k: v for k, v in res.items() if k != "markdown"}
        return _page_text(out, body, part, {"name": str(name), "verbose": bool(verbose)})
    return res


def _h_find_recipe(client, *, query="", kind="", limit=3, part=1) -> Any:
    """Rank canonical playbook patterns for a goal, from the fsr_playbooks library.

    Delegates to fsr_playbooks.find_recipe. A pip-installed toolkit sees the
    shipped canonical (Tier-A) patterns; the local corpus (Tier-B) index is not
    shipped, so ``corpus`` is populated only where a warmup built it locally.

    Progressive: several matches come back as lean summaries (no YAML) so you pick
    one; call again with that name and ``limit=1`` to get its full ``yaml_template``
    to copy (paged under the output cap -- follow ``next``)."""
    from fsr_playbooks.mcp_server.tools_recipe import find_recipe as _fr

    n = int(limit) if limit else 3
    res = _fr(query=str(query or ""), kind=(kind or None), limit=max(1, n))
    if not isinstance(res, dict):
        return res
    recipes = res.get("recipes") or []
    if len(recipes) == 1:
        # One match: return it in full, paging the (large) yaml_template as reference.
        only = recipes[0]
        yml = only.get("yaml_template")
        out = {k: v for k, v in res.items() if k != "recipes"}
        out["recipe"] = {k: v for k, v in only.items() if k != "yaml_template"}
        if isinstance(yml, str) and yml:
            nxt = {"query": str(query or ""), "limit": 1}
            if kind:
                nxt["kind"] = kind
            return _page_text(out, yml, part, nxt)
        return out
    # Several matches: lean summaries; the YAML is fetched one at a time on demand.
    for r in recipes:
        if isinstance(r, dict):
            r.pop("yaml_template", None)
    if recipes:
        res["hint"] = (
            "Each entry is a summary. Call playbook_yaml_reference(recipe=\"<name>\") to get "
            "that recipe's full yaml_template to copy."
        )
    return res


# --------------------------------------------------------------------------- registry


# -- merged verbs -------------------------------------------------------------
# One tool per job: each mode is an argument of the one tool.
def _h_picklists(client, *, name=None, value=None, module=None, field=None) -> Any:
    """No name: the picklist names. name: that picklist's values. name + value (or module + field to find the
    picklist from a field): the IRI the friendly value resolves to."""
    if value is not None:
        return _h_resolve_picklist(client, value=value, picklist=name, module=module, field=field)
    if not name and module and field:
        # module + field with no value: the values of that field's picklist. It used to fall through to the list of
        # every picklist name (4 of 110 blind eval runs asked this way and got the catalogue).
        name = _field_picklist_name(client, module, field)
        if not name:
            raise ValueError(f"{module}.{field} is not a picklist field; describe_module(module={module!r}, "
                             f"match={field!r}) shows its type")
    if name:
        return _h_get_picklist_values(client, name=name)
    return _h_list_picklists(client)


def _field_picklist_name(client, module: str, field: str) -> str | None:
    """The picklist a module field draws from, matched on the field's API name or its title (case-insensitive)."""
    _drop_live_read_caches(client)
    described = to_jsonable(client.modules.describe(module, with_values=False))
    want = str(field).strip().lower()
    for f in (described or {}).get("fields") or []:
        if isinstance(f, dict) and want in (str(f.get("name") or "").lower(), str(f.get("title") or "").lower()):
            return f.get("picklist_name")
    return None


def _record_uuid(ref: str) -> str:
    text = str(ref or "").strip()
    return text.rstrip("/").rsplit("/", 1)[-1] if text.startswith("/api/3/") else text


def _h_record_timeline(
    client,
    *,
    ref,
    module=None,
    source="history",
    include_executions=True,
    start_date=None,
    end_date=None,
    operation=None,
    limit=None,
) -> Any:
    """A record's trail. source=history: audit events and playbook runs, oldest first (get_record_history).
    source=activity: the raw audit log, optionally one operation (list_record_activity). source=comments:
    the analyst comments (list_comments; needs module)."""
    if source == "comments":
        return _h_list_comments(client, module=_module_from_ref(module, ref), ref=ref, limit=limit or 30)
    uuid = _record_uuid(ref)
    if source == "activity":
        return _h_audit_activities(
            client,
            entity_uuid=uuid,
            operation=operation,
            entity_type=module,
            start_date=start_date,
            end_date=end_date,
            limit=limit or 50,
        )
    if source != "history":
        raise ValueError(f"source must be history, activity or comments, not {source!r}")
    return _h_record_lifecycle(
        client,
        entity_uuid=uuid,
        entity_type=module,
        include_executions=include_executions,
        start_date=start_date,
        end_date=end_date,
    )


_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "list_modules",
        "List every module on the FortiSOAR appliance as {type[, label][, plural]} "
        "(label/plural shown only when they differ from type). Start here to discover "
        "the correct module type before reading or writing records.",
        _obj({}),
        _h_list_modules,
    ),
    ToolSpec(
        "list_roles",
        "List the box's roles (name, description). Use before granting a module to roles: grant only roles that "
        "exist, and ask when the one the user named does not. match= filters by name; module= adds each role's "
        "rights (create/read/update/delete) on that module.",
        _obj({"match": {"type": "string", "description": "Keep roles whose name contains this text."},
              "module": {"type": "string", "description": "Add each role's rights on this module, e.g. alerts."}}),
        _h_list_roles,
    ),
    ToolSpec(
        "describe_module",
        "Describe one module's fields: name, title, type, required-ness, and the picklist a "
        "field binds to. Use before creating/updating records to know the field shape. A big module "
        '(alerts has 120+ fields) is cheaper filtered than paged: match="ip" (or a list) keeps fields whose '
        "name, title, type or picklist contains it; required_only=true keeps required fields; compact=true "
        "returns only name/title/type/required.",
        _obj(
            {
                "module": _MODULE,
                "match": {
                    "description": "Keep fields whose name, title, type or picklist contains this text "
                    "(case-insensitive). A string or a list of strings (any matches).",
                    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                },
                "required_only": {"type": "boolean", "description": "Keep only required fields."},
                "compact": {"type": "boolean", "description": "Return only name, title, type and required per field."},
            },
            ["module"],
        ),
        _h_describe_module,
    ),
    ToolSpec(
        "get_record",
        "Fetch a single record by reference. module may be omitted when ref is a full IRI "
        "(/api/3/<module>/<uuid>). Pass summary=true or fields=[...] to keep the result small. "
        "A record that no longer exists returns a NotFound error: to prove a record is gone, use find_records and read its total "
        "(0 means gone), not get_record.",
        _obj(
            {"module": _MODULE, "ref": _REF, "fields": _FIELDS, "summary": _SUMMARY},
            ["ref"],
        ),
        _h_get_record,
    ),
    ToolSpec(
        "search_records",
        "Free-text search a module. Returns a compact identity+triage summary of each "
        "record by default (summary=true); pass summary=false for full records, or "
        "fields=[...] to pick exact keys. match_count is the number of matches (same as total). "
        "The output does not repeat the search term; search.strategy says what ran (index, or "
        "index+field_match when the index missed). To prove a record is ABSENT, use "
        "find_records with count_only=true (or match_count/total == 0 here) on an exact predicate, "
        "never a substring check on this JSON.",
        _obj(
            {
                "module": _MODULE,
                "term": {"type": "string", "description": "Free-text search term."},
                "limit": _LIMIT,
                "fields": _FIELDS,
                "summary": _SUMMARY,
            },
            ["module"],
        ),
        _h_search_records,
    ),
    ToolSpec(
        "find_records",
        "Query a module with a terse predicate instead of filter JSON: "
        'where="status=Open and severity=High". Operators: = != > >= < <= , '
        "~ for contains (name~\"Agent Lab\"), and 'in' for a set (status in Open,Investigating). "
        "Combine clauses with 'and' OR 'or' (not both). Quote values with spaces. The tool owns "
        "the FortiSOAR quirks for you -- contains adds SQL wildcards, and a picklist field (like "
        "status/severity) is matched by its display value -- so you never write operator JSON or "
        ".itemValue. Empty where lists the module. Returns a compact summary per record "
        '(summary=true default; fields=[...] for exact keys). Sort with sort="createDate desc". '
        "The same call answers the counting questions: count_only=true returns just the count; "
        "group_by=<field> returns the counts per value (a picklist by its value; top=N keeps the largest N); "
        "group_by=<key field> with duplicates_only=true lists the key values held by more than one record "
        "(min_count, default 2) with their record uuids. filters=[{field, operator, value}] (+ logic) is the "
        "JSON form for a condition the terse predicate cannot say. "
        "To prove a record is absent or gone, use count_only=true with an exact predicate "
        '(e.g. where="uuid=<uuid>" or name="<exact name>") and check count == 0; the count '
        "response puts the predicate under query and never a substring check on the JSON.",
        _obj(
            {
                "module": _MODULE,
                "where": {
                    "type": "string",
                    "description": "Terse predicate, e.g. 'status=Open and severity=High'. Empty lists the module.",
                },
                "filters": {
                    "type": "array",
                    "description": "JSON form instead of where: each {field, operator, value}.",
                    "items": {"type": "object"},
                },
                "logic": {
                    "type": "string",
                    "enum": ["AND", "OR"],
                    "description": "How to combine filters (default AND).",
                },
                "sort": {
                    "description": "Sort: a terse 'createDate desc' / 'severity asc, name', or a list of {field, direction}.",
                    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "object"}}],
                },
                "limit": _LIMIT,
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Skip this many matches (paging: 'total' is the box's count).",
                },
                "fields": _FIELDS,
                "summary": _SUMMARY,
                "count_only": {"type": "boolean", "description": "Return only the count (no rows)."},
                "group_by": {
                    "type": "string",
                    "description": "Count per value of this field (or, with duplicates_only, the key the duplicates share).",
                },
                "top": {"type": "integer", "description": "With group_by: keep only the largest N groups."},
                "duplicates_only": {
                    "type": "boolean",
                    "description": "With group_by: only the key values held by more than one record.",
                },
                "min_count": {
                    "type": "integer",
                    "minimum": 2,
                    "description": "With duplicates_only: the fewest records a key value needs (default 2).",
                },
            },
            ["module"],
        ),
        _h_find_records,
    ),
    ToolSpec(
        "bulk_update_records",
        "Update MANY records in one call, instead of one update_record per record. "
        "Two forms: (1) where=<predicate> + set={fields} updates every matching record -- e.g. "
        "where=\"status=Open and source='Agent Lab'\", set={status:'Investigating'}; (2) records=[...] "
        "updates an explicit list, each row carrying its uuid plus the fields to change. Rows are "
        "matched by uuid and never created: a row with no uuid is refused. Friendly picklist values "
        "(e.g. 'Investigating') resolve automatically. More matches than 'limit' is refused with the true "
        "count, never a silent subset. dry_run=true previews the count and a sample without writing. "
        "Returns {ok, matched, updated, failed}.",
        _obj(
            {
                "module": _MODULE,
                "where": {
                    "type": "string",
                    "description": "Terse predicate selecting the records to update (with 'set'). "
                    "Same grammar as find_records.",
                },
                "set": {
                    "type": "object",
                    "description": "Field -> value mapping applied to every matched record (with 'where').",
                },
                "records": {
                    "type": "array",
                    "description": "Explicit rows to update, each {uuid, ...fields} (alternative to where+set).",
                    "items": {"type": "object"},
                },
                "match": {
                    "type": "string",
                    "description": "Field used to match existing records (default 'uuid'). Never creates.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max records the where-form will touch (default 500). More matches "
                    "than this is an error carrying the true count.",
                    "minimum": 1,
                },
                "dry_run": {"type": "boolean", "description": "Preview only: the count and a sample, no writes."},
                "resolve_picklists": {
                    "type": "boolean",
                    "description": "Map friendly picklist values to IRIs before sending (default true).",
                },
                "strict_picklists": {
                    "type": "boolean",
                    "description": "Raise pre-flight on an unresolvable picklist value (default true).",
                },
            },
            ["module"],
        ),
        _h_bulk_update_records,
        mutating=True,
    ),
    ToolSpec(
        "create_record",
        "Create a record in a module. data is a field->value mapping; friendly picklist "
        "values (e.g. 'High') map to IRIs automatically -- set resolve_picklists=false to skip.",
        _obj(
            {
                "module": _MODULE,
                "data": {
                    "type": "object",
                    "description": "Field -> value mapping for the new record.",
                },
                "resolve_picklists": {
                    "type": "boolean",
                    "description": "Map friendly picklist values to IRIs before sending "
                    "(default true; set false to skip).",
                },
                "strict_picklists": {
                    "type": "boolean",
                    "description": "Raise pre-flight on a friendly value that doesn't resolve "
                    "(typo, wrong casing) -- returns field, bad value, and valid options instead "
                    "of an opaque box 400. Default true.",
                },
            },
            ["module", "data"],
        ),
        _h_create_record,
        mutating=True,
    ),
    ToolSpec(
        "update_record",
        "Update an existing record by reference. data carries the fields to change.",
        _obj(
            {
                "module": _MODULE,
                "ref": _REF,
                "data": {"type": "object", "description": "Field -> value mapping to update."},
                "resolve_picklists": {
                    "type": "boolean",
                    "description": "Map friendly picklist values to IRIs before sending "
                    "(default true; set false to skip).",
                },
                "strict_picklists": {
                    "type": "boolean",
                    "description": "Raise pre-flight on a friendly value that doesn't resolve "
                    "(see create_record). Default true.",
                },
            },
            ["module", "ref", "data"],
        ),
        _h_update_record,
        mutating=True,
    ),
    ToolSpec(
        "delete_record",
        "Delete a single record by reference. Soft-delete by default (recycle bin where "
        "supported); set hard=true to purge it permanently (no recycle bin, so the name or key is free "
        "at once). A playbook is module='workflows' (ref = its uuid, from find_records where name=...), "
        "hard=true so a republish of the same name is fresh, not restored. A collection is "
        "module='workflow_collections' and its delete cascades to its playbooks. Never operates collection-wide.",
        _obj(
            {
                "module": _MODULE,
                "ref": _REF,
                "hard": {
                    "type": "boolean",
                    "description": "Permanently delete instead of soft-delete.",
                },
            },
            ["module", "ref"],
        ),
        _h_delete_record,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "list_related_records",
        "List the records related to a record through a relationship field (e.g. an alert's "
        "'indicators', 'assets' or 'incidents'). Returns a compact summary of each related "
        "record. Use this to walk the investigation graph.",
        _obj(
            {
                "module": _MODULE,
                "ref": _REF,
                "field": {
                    "type": "string",
                    "description": "Relationship field on the record, e.g. 'indicators', 'assets'.",
                },
                "limit": _LIMIT,
                "fields": _FIELDS,
                "summary": _SUMMARY,
            },
            ["module", "ref", "field"],
        ),
        _h_list_related_records,
    ),
    ToolSpec(
        "link_records",
        "Relate one or more records to a record through its relationship field (e.g. link "
        "indicators or assets onto an alert). related is a uuid (with related_module to "
        "qualify it), a 'module:uuid', an IRI, or a list of those. Hides the __link wire "
        "shape and IRI plumbing. Use list_related_records to confirm.",
        _obj(
            {
                "module": _MODULE,
                "ref": _REF,
                "field": {
                    "type": "string",
                    "description": "Relationship field to add to, e.g. 'indicators', 'assets'.",
                },
                "related": {
                    "type": ["string", "array"],
                    "items": {"type": "string"},
                    "description": "Related record(s): uuid (needs related_module), 'module:uuid', IRI, or a list.",
                },
                "related_module": {
                    "type": "string",
                    "description": "Module of the related records, to qualify bare uuids (e.g. 'indicators').",
                },
            },
            ["module", "ref", "field", "related"],
        ),
        _h_link_records,
        mutating=True,
    ),
    ToolSpec(
        "unlink_records",
        "Remove one or more related records from a record's relationship field. The inverse "
        "of link_records; the related records themselves are not deleted. Same related/"
        "related_module forms as link_records.",
        _obj(
            {
                "module": _MODULE,
                "ref": _REF,
                "field": {"type": "string", "description": "Relationship field to remove from."},
                "related": {
                    "type": ["string", "array"],
                    "items": {"type": "string"},
                    "description": "Related record(s) to remove: uuid (needs related_module), "
                    "'module:uuid', IRI, or a list.",
                },
                "related_module": {
                    "type": "string",
                    "description": "Module of the related records, to qualify bare uuids.",
                },
            },
            ["module", "ref", "field", "related"],
        ),
        _h_unlink_records,
        mutating=True,
    ),
    ToolSpec(
        "add_comment",
        "Add a comment to a record -- the analyst annotation trail. Use it to record "
        "investigation reasoning or a decision on the record itself. Hides the comments "
        "module and its record linkage.",
        _obj(
            {
                "module": _MODULE,
                "ref": _REF,
                "text": {"type": "string", "description": "The comment body."},
            },
            ["module", "ref", "text"],
        ),
        _h_add_comment,
        mutating=True,
    ),
    ToolSpec(
        "search_content_hub",
        "Find connectors the box's Content Hub offers, installed or not, with the version each would install. "
        "Read only. Use it before install_connector to say which connector and version you will install.",
        _obj(
            {
                "search": {"type": "string", "description": "Text in the connector's name, label or description."},
                "limit": _LIMIT,
            }
        ),
        _h_search_content_hub,
    ),
    ToolSpec(
        "list_connectors",
        'List installed + configured connectors with their versions and configurations. match="virus" keeps '
        "connectors whose name or label contains it; limit=N caps the list.",
        _obj(
            {
                "match": {
                    "description": "Keep connectors whose name or label contains this text, or any of a list.",
                    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                },
                "limit": _LIMIT,
                "configs": {"type": "boolean", "description": "With a narrow match, also list each connector's saved "
                            "configurations: name, which is the default, and non-secret settings (URL, username, "
                            "verify_ssl). Each row says where it lives: the hub or a remote node. Secrets are never shown."},
                "include_agents": {"type": "boolean", "description": "With configs=true: also list the configurations "
                                   "bound to remote nodes (default true). false keeps the hub's own only."},
                "health": {"type": "boolean", "description": "Also each configured connector's health (Available or "
                           "the failure), checked in parallel and kept for an hour (survey_box warms it). Use this "
                           "instead of one healthcheck_connector per connector; healthcheck_connector checks one live."},
            }
        ),
        _h_list_connectors,
    ),
    ToolSpec(
        "healthcheck_connector",
        "Live-check whether a connector configuration is reachable. The configuration check is followed by ONE "
        "read-only operation (read_check) when the connector has one that needs no inputs; a failed read makes "
        "status='unreachable' (config_status keeps the config check's answer). status='Available' with "
        "read_check.performed=false means only the configuration was checked. status='no-config' means it isn't "
        "configured on this instance.",
        _obj(
            {
                "connector": {
                    "type": "string",
                    "description": "Connector name, e.g. 'virustotal'.",
                },
                "config": {"type": "string", "description": "Optional configuration UUID."},
            },
            ["connector"],
        ),
        _h_healthcheck_connector,
    ),
    ToolSpec(
        "republish_connector",
        "Recycle the integrations workers onto a connector's installed code. Use after a "
        "same-version reinstall whose behavior did not change: the install writes the new "
        "files but the long-lived workers keep serving the previously imported module (the "
        "ghost-bytecode bug), so code edits silently do not take. Opens the installed "
        "connector in the Connector Studio dev workspace and publishes that twin back -- "
        "the supported, SSH-free recycle.",
        _obj(
            {
                "connector": {
                    "type": "string",
                    "description": "Connector name, e.g. 'virustotal'.",
                },
            },
            ["connector"],
        ),
        _h_republish_connector,
        mutating=True,
    ),
    ToolSpec(
        "run_connector_operation",
        "Execute one connector operation. Tell the user what will change before a write (block, isolate, "
        "create, update ...); a read-only lookup (get_, search_, lookup_, list_ ... with no write verb) needs "
        "no such step. An operation on an agent-bound configuration (or with agent=) runs on that agent through a "
        "temporary playbook, so its result is real, and the result names the agent and confirms the playbook was removed.",
        _obj(
            {
                "connector": {
                    "type": "string",
                    "description": "Connector name, e.g. 'virustotal'.",
                },
                "operation": {
                    "type": "string",
                    "description": "Operation name, e.g. 'get_reputation_ip'.",
                },
                "params": {
                    "type": "object",
                    "description": (
                        "The operation's own parameters as a flat inline object, e.g. "
                        '{"ip": "8.8.8.8"} -- not wrapped in another key. Inspect the '
                        "connector's operation schema for the exact field names."
                    ),
                },
                "config": {
                    "type": "string",
                    "description": "Configuration UUID or display name; omit for the default config.",
                },
                "agent": {
                    "type": "string",
                    "description": (
                        "Optional: the automation agent's name or agentId to run on. Omit for the hub; a "
                        "configuration that lives on an agent is detected from config alone."
                    ),
                },
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional: keep only these keys on each record of the result's main list "
                        "(e.g. log rows), so more records fit in one response."
                    ),
                },
            },
            ["connector", "operation"],
        ),
        _h_run_connector_operation,
        mutating=True,
    ),
    ToolSpec(
        "render_jinja",
        "Try a playbook Jinja expression on real data before you put it in a step. Renders on the box's own "
        "Jinja engine, so filters and `vars.steps.<Step>.data...` behave as in a run. Get the data by running a "
        "READ-ONLY operation first (lookup_connector_operation records every successful result as a sample); "
        "then steps={'Search Events': {'sample': 'fortinet-fortisiem:search_events'}} uses it. Or pass the data "
        "yourself under steps (bare data or a full envelope). A path the data does not have comes back under "
        "`missing` with the keys that exist, so you fix it before publishing. list_samples=true lists what is recorded.",
        _obj(
            {
                "template": {"type": "string", "description": "The Jinja text, e.g. '{{ vars.steps.Get_Release.data.body.tag_name }}'."},
                "steps": {
                    "type": "object",
                    "description": "Step display name -> {'sample': 'connector:operation'}, a full envelope, or the bare data payload.",
                },
                "input": {"type": "object", "description": "Values for vars.input.params.<name>."},
                "record": {"type": "object", "description": "A trigger record, for vars.input.records[0]."},
                "list_samples": {"type": "boolean", "description": "List the recorded samples instead of rendering."},
            },
            [],
        ),
        _h_render_jinja,
    ),
    ToolSpec(
        "find_pyfsr_method",
        "Find the pyfsr method for a FortiSOAR task in plain words (e.g. 'create an api key', 'hard "
        "delete a record'). Use it when no workflow tool here covers the task, BEFORE writing any "
        "HTTP call yourself. strong_match=false means pyfsr has no method: report the gap.",
        _obj(
            {
                "task": {"type": "string", "description": "The task in plain words."},
                "limit": {"type": "integer", "description": "Most methods to return (default 8, max 20)."},
            },
            ["task"],
        ),
        _h_find_pyfsr_method,
    ),
    ToolSpec(
        "lookup_connector_operation",
        "Run one READ-ONLY connector lookup (an enrichment or query operation such as get_reputation_ip "
        "or search_events). Refuses any operation that changes something: use run_connector_operation "
        "for those. Use it for enrichment and correlation. A lookup on an agent-bound configuration (or with agent=) "
        "runs on that agent through a temporary playbook, and the result names the agent and confirms the cleanup.",
        _obj(
            {
                "connector": {"type": "string", "description": "Connector name, e.g. 'virustotal'."},
                "operation": {"type": "string", "description": "A read-only operation name, e.g. 'get_reputation_ip'."},
                "params": {
                    "type": "object",
                    "description": 'The operation\'s own parameters as a flat object, e.g. {"ip": "8.8.8.8"}.',
                },
                "config": {
                    "type": "string",
                    "description": "Configuration UUID or display name; omit for the default config.",
                },
                "agent": {
                    "type": "string",
                    "description": (
                        "Optional: the automation agent's name or agentId to look up on. A lookup on an agent-bound "
                        "configuration runs through a temporary playbook, and the result says so."
                    ),
                },
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional: keep only these keys on each record of the result's main list.",
                },
            },
            ["connector", "operation"],
        ),
        _h_lookup_connector_operation,
    ),
    ToolSpec(
        "list_agent_sessions",
        "List recent FortiAI Agentic Assistant chat sessions (session_id, title, entries, "
        "timestamps), newest first.",
        _obj(
            {
                "limit": _LIMIT,
                "connector": {
                    "type": "string",
                    "description": "Override the assistant connector name (default "
                    "'connector-fsr-soc-assistant'; some boxes use "
                    "'fortinet-fsr-playbook-builder').",
                },
            }
        ),
        _h_list_agent_sessions,
    ),
    ToolSpec(
        "get_agent_session",
        "Fetch a full FortiAI Agentic Assistant chat transcript by session_id. Returns the turn "
        "sequence including raw tool-call arguments and API response bodies -- the ground truth for "
        "what a create_record/update_record call actually sent and received.",
        _obj(
            {
                "session_id": {"type": "string", "description": "The chat session id to fetch."},
                "limit": _LIMIT,
                "connector": {
                    "type": "string",
                    "description": "Override the assistant connector name (default "
                    "'connector-fsr-soc-assistant'; some boxes use "
                    "'fortinet-fsr-playbook-builder').",
                },
            },
            ["session_id"],
        ),
        _h_get_agent_session,
    ),
    ToolSpec(
        "list_playbook_runs",
        "List recent playbook runs (live + historical, newest first). Scope to one playbook by name or uuid; "
        'status=["failed"] keeps only those runs; compact=true returns id/name/status/times only (50 full '
        "runs are ~20k chars). The latest run is limit=1 (the first row).",
        _obj(
            {
                "playbook": {"type": "string", "description": "Playbook name to scope to (optional)."},
                "collection": {"type": "string", "description": "Collection name: with playbook, picks it when its name "
                               "is in more than one collection; alone, lists the runs of every playbook in that collection "
                               "(an unknown collection is an error)."},
                "playbook_uuid": {"type": "string", "description": "Identify the playbook by UUID instead of name."},
                "status": {
                    "description": "Keep runs with this status (e.g. failed, finished, active), or a list.",
                    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                },
                "compact": {"type": "boolean", "description": "Default true: pk, name, status, times and error per run. false returns each run whole (steps, env, route graph: ~25 KB a run); read one run with get_playbook_run instead."},
                "limit": _LIMIT,
            }
        ),
        _h_list_playbook_runs,
    ),
    ToolSpec(
        "get_playbook_run",
        "Fetch one playbook run by its pk (the trailing id of a run's @id). wait=true blocks until the run "
        "reaches a terminal state: give run_pk to wait on that run, or playbook (name or playbook_uuid) to wait "
        "on that playbook's newest run, only one newer than since (ISO timestamp) when given; record=<ref> "
        "picks the run that record started. A run still "
        "running at the timeout is an error.",
        _obj(
            {
                "run_pk": {"type": "string", "description": "The run's primary key."},
                "playbook": _PLAYBOOK,
                "collection": {"type": "string", "description": "Collection name, to pick the playbook when its name "
                               "is in more than one collection."},
                "playbook_uuid": {"type": "string", "description": "Identify the playbook by UUID instead of name."},
                "wait": {"type": "boolean", "description": "Block until the run finishes (default false)."},
                "since": {
                    "type": "string",
                    "description": "With playbook and wait: only runs newer than this (ISO timestamp).",
                },
                "record": {
                    "type": "string",
                    "description": "With playbook: the run THAT record started (its @id or uuid), e.g. the test "
                    "alert you just created. Use it to prove a trigger fired for your record; since can match "
                    "another record's run.",
                },
                "timeout": {"type": "number", "description": "Max seconds to wait (default 120)."},
                "poll_interval": {"type": "number", "description": "Poll cadence in seconds (default 3)."},
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": 'Only these top-level keys of the run (e.g. ["status", "step_digest"]). '
                    "Narrow with this when the run is large.",
                },
                "steps": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Only these steps (by name): their digest rows, plus their full records "
                    "(steps_detail) with each step's whole output.",
                },
            }
        ),
        _h_get_playbook_run,
    ),
    ToolSpec(
        "run_fortiai_investigation",
        "Trigger FortiSOAR's native FortiAI agentic investigation of an alert (normalize → hypothesize → plan → "
        "gather evidence over MCP → verdict). Pass an alert reference; set wait=true to block for "
        "the final verdict, or wait=false to return a {task_id} to poll with "
        "get_investigation_result.",
        _obj(
            {
                "ref": _REF,
                "wait": {
                    "type": "boolean",
                    "description": "Block until the investigation reaches a verdict.",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Max seconds to wait when wait=true (default 600).",
                },
            },
            ["ref"],
        ),
        _h_run_fortiai_investigation,
        mutating=True,
    ),
    ToolSpec(
        "get_investigation_result",
        "Fetch the status and result/verdict of a FortiAI investigation by the investigation_task_id "
        "run_fortiai_investigation returned (not any other job id). Pass wait=true to block until it "
        "finishes; a result with finished=false is partial and must not be concluded on.",
        _obj(
            {
                "task_id": {
                    "type": "string",
                    "description": "The investigation_task_id run_fortiai_investigation returned.",
                },
                "wait": {"type": "boolean", "description": "Block until the investigation finishes (or timeout)."},
                "timeout": {"type": "integer", "description": "Max seconds to wait when wait=true (default 600)."},
            },
            ["task_id"],
        ),
        _h_get_investigation_result,
    ),
    ToolSpec(
        "list_ai_config",
        "Report the FortiAI configuration: whether AI features are enabled, the configured LLM "
        "reasoning profiles, and the registered MCP servers the agents can call.",
        _obj({}),
        _h_list_ai_config,
    ),
    ToolSpec(
        "list_registered_mcp_tools",
        "List the tools an MCP server registered in FortiSOAR advertises, by opening a real MCP "
        "tools/list against it with the url and authentication stored in its registration. Use "
        "list_ai_config to find the registered server names first.",
        _obj(
            {
                "server": {
                    "type": "string",
                    "description": "The registered MCP server name (as list_ai_config shows it) or uuid.",
                },
                "token": {
                    "type": "string",
                    "description": "Credential to use when the stored one is masked or rotated. Optional.",
                },
            },
            ["server"],
        ),
        _h_list_registered_mcp_tools,
    ),
    ToolSpec(
        "call_registered_mcp_tool",
        "Run one tool on an MCP server registered in FortiSOAR (external or built-in), resolving "
        "its url and authentication from the registration, so you reach the same server and "
        "credential FortiSOAR's own agents use. The tool's side effects are the remote server's: a tool "
        "its server marks readOnlyHint runs as is; tell the user the server and tool before any other. Call "
        "list_registered_mcp_tools first for names and schemas.",
        _obj(
            {
                "server": {
                    "type": "string",
                    "description": "The registered MCP server name (as list_ai_config shows it) or uuid.",
                },
                "tool": {"type": "string", "description": "The tool name, from list_registered_mcp_tools."},
                "arguments": {"type": "object", "description": "The tool's arguments, shaped by its input schema."},
                "token": {
                    "type": "string",
                    "description": "Credential to use when the stored one is masked or rotated. Optional.",
                },
            },
            ["server", "tool"],
        ),
        _h_call_registered_mcp_tool,
        mutating=True,
    ),
    ToolSpec(
        "delete_module",
        "Delete a module -- the only operation that actually removes one. By default detaches "
        "reverse relationships, publishes the change, and (when drop_orphan_tables is set) drops "
        "the physical tables. Set publish=false to leave the delete in staging.",
        _obj(
            {
                "module": _MODULE,
                "detach_relationships": {
                    "type": "boolean",
                    "description": "Detach reverse-relationship references first (default true). "
                    "If false and refs exist, the delete fails.",
                },
                "drop_orphan_tables": {
                    "type": "string",
                    "description": "Drop the module's physical tables after publish "
                    "(pass 'Facts' or the table name). Omit to leave them orphaned.",
                },
                "publish": {
                    "type": "boolean",
                    "description": "Publish the delete appliance-wide immediately (default true).",
                },
            },
            ["module"],
        ),
        _h_delete_module,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "get_execution_context",
        "Cross-reference a playbook run against concurrent record changes. Answers 'why did "
        "this playbook see state X when I expected state Y?' by showing what other playbooks or "
        "manual actions changed the same record during (and just before) the run's time window. "
        "Returns a one-line summary plus concurrent_changes, concurrent_runs, and prior_changes.",
        _obj(
            {
                "run_pk": {
                    "type": "string",
                    "description": "Execution pk (from RunSummary.pk or list_playbook_runs).",
                },
                "window_seconds": {
                    "type": "integer",
                    "description": "Buffer in seconds added before and after the run window (default 60).",
                    "minimum": 0,
                },
            },
            ["run_pk"],
        ),
        _h_execution_context,
    ),
    ToolSpec(
        "upsert_record",
        "Insert a record or update an existing one. With key omitted, FortiSOAR matches by natural key; "
        "pass key (a field name) to match on that field. Friendly picklist values map to IRIs by default. "
        "on_conflict=keep makes it get-or-create: the matching record is returned as it is, or created when "
        "none matches ({record, created}; key then defaults to uuid and must be in data).",
        _obj(
            {
                "module": _MODULE,
                "data": {"type": "object", "description": "Field -> value mapping for the record."},
                "key": {
                    "oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                    "description": "Field name(s) to match an existing record on (default: natural key).",
                },
                "on_conflict": {
                    "type": "string",
                    "enum": ["update", "keep"],
                    "description": "update (default): update the match. keep: return the match, or create it.",
                },
                "resolve_picklists": {
                    "type": "boolean",
                    "description": "Map friendly picklist values to IRIs before sending (default true).",
                },
                "strict_picklists": {
                    "type": "boolean",
                    "description": "Raise pre-flight on a friendly value that doesn't resolve "
                    "(see create_record). Default true.",
                },
            },
            ["module", "data"],
        ),
        _h_upsert_record,
        mutating=True,
    ),
    ToolSpec(
        "schedule_playbook",
        "Create a periodic task that runs a playbook on a cron schedule (daily/weekly/etc). "
        "Returns the created schedule with its server-generated id. The playbook fires "
        "asynchronously on the cron; action='run_now' fires it immediately and "
        "get_playbook_run(wait=true) to track the resulting run. cron is 5-field: "
        "'minute hour day_of_month month_of_year day_of_week' (e.g. '7 2 * * *' = 02:07 daily).",
        _obj(
            {
                "name": {"type": "string", "description": "Schedule display name."},
                "playbook": _PLAYBOOK,
                "collection": {"type": "string", "description": "Collection name, to pick the playbook when its name "
                               "is in more than one collection."},
                "playbook_uuid": {
                    "type": "string",
                    "description": "Identify the playbook by UUID instead of name.",
                },
                "cron": {
                    "type": "string",
                    "description": "5-field cron: 'minute hour day_of_month month_of_year day_of_week'.",
                },
                "timezone": {
                    "type": "string",
                    "description": "IANA timezone for the cron (default UTC).",
                },
                "enabled": {
                    "type": "boolean",
                    "description": "Create the task enabled (default true).",
                },
                "exit_if_running": {
                    "type": "boolean",
                    "description": "Skip a fire if the previous run is still active (default true).",
                },
            },
            ["name", "cron"],
        ),
        _h_schedule_playbook,
        mutating=True,
    ),
    ToolSpec(
        "trigger_schedule_now",
        "Fire a scheduled task immediately, out-of-band of its cron. The trigger is "
        "asynchronous; pair with get_playbook_run(wait=true) to track the resulting run. Identify "
        "the schedule by name (resolved to its id) or by task_id (the id from schedule_playbook).",
        _obj(
            {
                "name": {"type": "string", "description": "Schedule display name (resolved to its id)."},
                "task_id": {
                    "type": "string",
                    "description": "The schedule's id (Fernet token from schedule_playbook) instead of name.",
                },
            }
        ),
        _h_trigger_schedule_now,
        mutating=True,
    ),
    ToolSpec(
        "delete_schedule",
        "Delete a scheduled periodic task entirely by name. Resolves the task's current id and "
        "DELETEs it. Use disable to merely pause a schedule; use this to remove one created for "
        "testing or no longer wanted.",
        _obj(
            {"name": {"type": "string", "description": "Schedule display name to delete."}},
            ["name"],
        ),
        _h_delete_schedule,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "plan_use_case",
        "Classify a free-text operational use case to a FortiSOAR archetype and fill its "
        "parameter slots. Returns the matched archetype name, a confidence + rationale, the "
        "filled vs pending parameters, and notes. Use this as the entry point when standing up "
        "a new use case: then create the module from the archetype's module_schema, configure the "
        "manifest's connectors, and push a playbook from its skeleton. No appliance I/O -- reads "
        "the local archetype store only.",
        _obj(
            {
                "use_case": {
                    "type": "string",
                    "description": "Free-text use case, e.g. 'compare FortiCloud assets vs "
                    "ServiceNow CMDB, email a CSV on mismatches'.",
                }
            },
            ["use_case"],
        ),
        _h_map_use_case,
    ),
    ToolSpec(
        "whoami",
        "Identify the calling user and appliance: loginid, email, person/user UUIDs, the base "
        "URL this server targets, and the FortiSOAR version. Call this FIRST to verify the "
        "connection and credentials before doing anything else.",
        _obj({}),
        _h_whoami,
    ),
    ToolSpec(
        "create_user",
        "Idempotently create a FortiSOAR user (looked up by email; an existing user is returned "
        "unchanged with created=false). roles takes friendly role names or UUIDs, e.g. "
        "['Full App Permissions']; teams takes team names, e.g. ['SOC Team'] (at least one). "
        "Returns {user, created}.",
        _obj(
            {
                "loginid": {"type": "string", "description": "Login username (unique)."},
                "password": {
                    "type": "string",
                    "description": "Initial password (create path only). Omit it to have a strong one "
                    "generated; it is returned once as generated_password.",
                },
                "firstname": {"type": "string", "description": "First name."},
                "lastname": {"type": "string", "description": "Last name."},
                "email": {"type": "string", "description": "Email address -- the idempotency key."},
                "roles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Role names or UUIDs to grant, e.g. ['Security Analyst'].",
                },
                "teams": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Team names or UUIDs the user joins, e.g. ['SOC Team']. At least one is "
                    "required: a teamless user gets 403 on every record create/update.",
                },
                "options": {
                    "type": "object",
                    "description": "Extra create options passed through (access_type, active, department, phone_work, ...).",
                },
            },
            ["loginid", "firstname", "lastname", "email", "roles", "teams"],
        ),
        _h_create_user,
        mutating=True,  # creates a user and grants roles: not a delete or an irreversible replace
    ),
    ToolSpec(
        "list_connector_operations",
        "List a connector's operations LIVE from the appliance: operation name, title, "
        "description, and each parameter's name/type/required. Use after list_connectors to "
        "discover what a connector can do and what run_connector_operation expects in params. A big connector "
        '(FortiGate: ~47k chars) is cheaper filtered: match="block" keeps operations whose name, title or '
        'description contains it; names_only=true lists just operation and title; operation="create_address" returns '
        "one operation with every parameter, including the ones that only apply to a category (`when`).",
        _obj(
            {
                "connector": _CONNECTOR,
                "version": {"type": "string", "description": "Connector version (resolved if omitted)."},
                "match": {
                    "description": "Keep operations whose name, title or description contains this text, or any of a list.",
                    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                },
                "names_only": {"type": "boolean", "description": "Only operation and title (no parameters)."},
                "operation": {
                    "description": "Exact operation name(s) to return in full, with every parameter. "
                    "Parameters marked `when` appear only for that choice of their parent "
                    "(e.g. FortiGate create_address: address_category decides which fields apply).",
                    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                },
            },
            ["connector"],
        ),
        _h_list_connector_operations,
    ),
    ToolSpec(
        "install_connector",
        "Install a connector: by name from Content Hub, or by path to a connector folder (packed for you) "
        "or a local .tgz bundle "
        "(path wins when both are given). One command for every case: new, new version, same version again. "
        "With no agent it goes on the tenant (FortiSOAR / FortiSOC) only; give agent=<automation agent name> to "
        "put it on that agent too. A connector that already runs on agents is upgraded on them first, so nothing "
        "breaks, and its playbooks and Data Ingestion are kept. Waits for the install job by default, then "
        "healthchecks. Configure it afterwards with setup_connector (get_default=true, then save). Returns "
        "installed_version: the version the box lists after the install, read back from the box.",
        _obj(
            {
                "name": {"type": "string", "description": "Content Hub connector name, e.g. 'virustotal'."},
                "path": {
                    "type": "string",
                    "description": (
                        "A connector folder (the one build_connector checked; it is packed and uploaded "
                        "in one step, no packaging command needed) or a local connector .tgz."
                    ),
                },
                "agent": {
                    "type": "string",
                    "description": "Automation agent to install on as well (with path). Omit to install on the "
                    "tenant only. Agent SSH access is configured on the server, never passed here.",
                },
                "version": {"type": "string", "description": "Version to install (Content Hub path only)."},
                "replace": {
                    "type": "boolean",
                    "description": "Re-install over an existing same-version install (default false).",
                },
                "wait": {"type": "boolean", "description": "Block until the install job finishes (default true)."},
                "timeout": {"type": "number", "description": "Max seconds to wait (default 300)."},
                "on_existing_version": {
                    "type": "string",
                    "enum": ["bump_patch", "error", "allow"],
                    "description": "When the .tgz's version is already installed: 'bump_patch' (default) "
                    "installs it as the next patch version, 'error' refuses, 'allow' reinstalls in place and "
                    "recycles the box's workers (republish) so the new code runs.",
                },
            }
        ),
        _h_install_connector,
        mutating=True,
        # installs executable code; a replace (or on_existing_version=allow) overwrites an installed version
        destructive_when=_install_overwrites_installed,
    ),
    ToolSpec(
        "list_playbooks",
        "List the box's playbook collections, or the playbooks in one collection or whose name contains some words "
        "(name, collection, is_active). Use it to find a playbook's exact name before get_playbook_yaml, "
        "debug_playbook_run or run_playbook. No arguments lists the collections only.",
        _obj(
            {
                "collection": {"type": "string", "description": "A collection's name (or part of it) or uuid."},
                "match": {"type": "string", "description": "Words the playbook's name contains."},
                "limit": {"type": "integer", "description": "Most playbooks to return (default 100)."},
            },
            [],
        ),
        _h_list_playbooks,
    ),
    ToolSpec(
        "get_playbook_yaml",
        "Read a published playbook back as editable YAML, by name -- including one built or changed in the "
        "FortiSOAR designer. Use it to fix or change an existing playbook: get its YAML, then repair_playbook "
        "(after debug_playbook_run) or edit it and publish_playbook. The YAML holds only that playbook, with its "
        "uuids, so publishing it updates it in place and leaves the collection's other playbooks alone. Also "
        "reports is_active (a playbook switched off never runs, even when its schedule fires).",
        _obj(
            {
                "playbook": {"type": "string", "description": "The playbook's exact name."},
                "collection": {"type": "string", "description": "Its collection's name, when the name is in several."},
                "part": {
                    "type": "integer",
                    "description": "A long YAML comes in parts that fit the output cap (the answer says how many): "
                    "1 is the default, pass 2, 3... for the rest, then join their yaml_text in order.",
                },
            },
            ["playbook"],
        ),
        _h_get_playbook_yaml,
    ),
    ToolSpec(
        "compile_playbook_yaml",
        "Check a playbook's YAML OFFLINE (no appliance I/O): compile fsr_playbooks-format YAML to "
        "FortiSOAR JSON AND run the grounded checks (whether each step-output reference "
        "resolves at run time, plus effects). Reports {ok, errors[], playbooks[], "
        "required_fixes[]}. ok is false if the structure is wrong OR a reference would "
        "render empty at run time. Run this before publish_playbook and fix every "
        "required_fix first. Requires the optional fsr_playbooks package "
        "(pip install 'pyfsr[playbooks]').",
        _obj(
            {"yaml_text": {"type": "string", "description": "The playbook collection YAML source."}},
            ["yaml_text"],
        ),
        _h_compile_playbook_yaml,
    ),
    ToolSpec(
        "delete_playbook_collection",
        "Delete a playbook collection and every playbook in it, by exact name or uuid. Goes to the recycle bin "
        "unless hard=true. Only for a collection you created in this task, or with the user's yes.",
        _obj({"collection": {"type": "string", "description": "Exact name or uuid."},
              "hard": {"type": "boolean", "description": "Skip the recycle bin (default false)."}}, ["collection"]),
        _h_delete_playbook_collection,
        mutating=True,
        destructive=True,
    ),
    ToolSpec(
        "publish_playbook",
        "Compile playbook YAML and deploy it to the appliance as a named, visible "
        "collection (create-or-update in place, uuid-ownership pre-flight). Fails "
        "closed if a live playbook has UI-edited steps the YAML lacks; pass "
        "overwrite_changed=true only after telling the user those edits will be "
        "discarded. Returns {ok, published, playbooks, result}. Verify afterwards by "
        "triggering and get_playbook_run(wait=true). Requires the optional fsr_playbooks package.",
        _obj(
            {
                "yaml_text": {"type": "string", "description": "The playbook collection YAML source."},
                "overwrite_changed": {
                    "type": "boolean",
                    "description": "Discard live UI-edited steps the YAML lacks (default false: fail closed).",
                },
            },
            ["yaml_text"],
        ),
        _h_publish_playbook,
        mutating=True,
    ),
    ToolSpec(
        "playbook_yaml_reference",
        "The playbook YAML authoring reference: top-level shape, step types, universal step "
        "keys, variables and Jinja, routing, looping, and each step type with examples. "
        "Without topic: the overview and the list of topics. With topic (a heading or a step "
        "type such as Triggers, create_record, decision, manual_input): that section, plus the step's "
        "accepted YAML keys. Pass topics=[...] to read several sections in one call. Long sections come in parts: follow next. Read this before writing a playbook.",
        _obj(
            {
                "topic": {"type": "string", "description": "A heading or step type; omit for the overview."},
                "topics": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": 'Several topics in one call (up to 8), e.g. ["Triggers", "update_record", "for_each"].',
                },
                "part": {"type": "integer", "description": "Page of a long section (see parts/next)."},
            }
        ),
        _h_playbook_yaml_reference,
    ),
    ToolSpec(
        "find_recipe",
        "Find a canonical playbook PATTERN to start from before you author. Ranks the "
        "library's canonical recipes (enrichment, containment, HITL approval, decision "
        "branch, parent-child, ingestion, ...) for a goal and returns each with when_to_use "
        "and what it demonstrates -- a worked example to copy, not a blank page. Pass query= "
        "the goal in plain words, optionally kind= to narrow. Several matches return as lean "
        "summaries; call again with that name and limit=1 for its full yaml_template. Use this "
        "FIRST, then playbook_yaml_reference(step_type=...) for the step detail.",
        _obj(
            {
                "query": {
                    "type": "string",
                    "description": "The goal in plain words, e.g. 'enrich ip reputation then contain'.",
                },
                "kind": {
                    "type": "string",
                    "description": "Optional authoring kind to narrow (enrichment, containment, hitl_approval, decision_branch, ...).",
                },
                "limit": {"type": "integer", "description": "Max patterns to return (default 3); limit=1 returns the top one with its full yaml_template."},
                "part": {"type": "integer", "description": "Page of a long yaml_template (see parts/next)."},
            }
        ),
        _h_find_recipe,
    ),
    ToolSpec(
        "get_step_type",
        "The YAML shape of ONE step type: its accepted keys, with examples. For the "
        "input-form steps (manual_input and the start triggers) it returns the COMPLETE "
        "input-field catalog -- every friendly kind: (text, picklist, lookup, checkbox, "
        "datetime, ...), the data-source key each needs, and the visible_when operators -- "
        "so you build a form without guessing. An unknown name comes back with suggestions. "
        "Pass name= a step type (create_record, decision, manual_input, for_each, ...).",
        _obj(
            {
                "name": {
                    "type": "string",
                    "description": "A step type: create_record, decision, manual_input, for_each, set_variables, ...",
                },
                "verbose": {
                    "type": "boolean",
                    "description": "Include the fuller/less-common detail (default false).",
                },
                "part": {"type": "integer", "description": "Page of a long step body (see parts/next)."},
            },
            ["name"],
        ),
        _h_get_step_type,
    ),
    ToolSpec(
        "validate_connector",
        "[low-level building block] Run the domain static gates on a connector DIRECTORY "
        "(no box): info.json shape, dispatch coverage, imports, class structure. Returns "
        "{errors[], warnings[], clean}. Prefer build_connector, which runs this plus the "
        "code-safety scan and names the next call; use this alone to re-check one edit.",
        _obj({"directory": {"type": "string", "description": "Connector directory on disk."}}, ["directory"]),
        _h_validate_connector,
        advanced=True,
    ),
    ToolSpec(
        "scan_connector_code",
        "[low-level building block] Scan a connector's operations.py for security and "
        "robustness problems (missing error handling, disabled TLS verification, and the "
        "like), reading the code only -- no box and nothing is executed. Returns "
        "{issues[], clean}. Prefer build_connector, which runs this alongside "
        "validate_connector.",
        _obj({"directory": {"type": "string", "description": "Connector directory on disk."}}, ["directory"]),
        _h_scan_connector_code,
        advanced=True,
    ),
    ToolSpec(
        "scaffold_connector",
        "Start a new connector: write a gate-clean ConnectorsV2 skeleton to an empty directory "
        "(safe request helper, dispatch, health check) via pyfsr. With ops=[...] it stubs those "
        "operations. Then edit the files and run build_connector(directory) to check them.",
        _obj(
            {
                "directory": {"type": "string", "description": "Target directory (must be empty of connector files)."},
                "name": {"type": "string", "description": "Machine name (defaults to the dir name)."},
                "label": {"type": "string", "description": "Human label."},
                "ops": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Operations to stub: [{operation, method?, parameters?}].",
                },
            },
            ["directory"],
        ),
        _h_scaffold_connector,
        advanced=True,
        mutating=True,  # writes files to disk, so FSR_MCP_READONLY must block it
    ),
)

# The agent workflows join the same catalogue, gate and dispatch.
from ..workflow_tools import WORKFLOW_SPECS

_TOOLS = _TOOLS + WORKFLOW_SPECS

from ..appliance_tools import APPLIANCE_SPECS
from ..dashboard_tools import DASHBOARD_SPECS
from ..shift_tools import SHIFT_SPECS
from ..soarshelf_tools import SOARSHELF_SPECS
from ..widget_tools import WIDGET_SPECS
from .admin_tools import caller_roles, permission_error
from .diagnosis_tools import DIAGNOSIS_SPECS

_MERGED_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "picklists",
        "Picklists on the box. No name: every picklist name. name: that picklist's items (itemValue, uuid, iri, "
        "ordinal). name + value (or module + field, to find the picklist from a field): the IRI the friendly "
        "value (e.g. 'High') resolves to.",
        _obj(
            {
                "name": {"type": "string", "description": "Picklist name, e.g. 'Severity'."},
                "value": {"type": "string", "description": "Friendly value to resolve, e.g. 'High'."},
                "module": _MODULE,
                "field": {"type": "string", "description": "Field to discover the picklist from (with module)."},
            }
        ),
        _h_picklists,
    ),
    ToolSpec(
        "record_timeline",
        "A record's trail in one tool. source=history (default): audit events (create/update/link/comment/trigger) "
        "plus playbook executions, oldest first -- 'what happened to this alert and in what order?'. "
        "source=activity: the raw audit log, optionally one operation (Create, Update, Link, Unlink, Comment, "
        "Trigger, ...). source=comments: the analyst comments, each {text, by, at}. ref is the record uuid or its "
        "IRI; module is its module (required for comments, an optional scope otherwise).",
        _obj(
            {
                "ref": {"type": "string", "description": "Record uuid, or its IRI /api/3/<module>/<uuid>."},
                "module": {"type": "string", "description": "The record's module, e.g. alerts."},
                "source": {
                    "type": "string",
                    "enum": ["history", "activity", "comments"],
                    "description": "What to read (default history).",
                },
                "include_executions": {
                    "type": "boolean",
                    "description": "history: also merge playbook executions (default true).",
                },
                "operation": {
                    "type": "string",
                    "description": "activity: only this operation type (Create, Update, ...).",
                },
                "start_date": {"type": "string", "description": "Window start (ISO-8601 or epoch). Optional."},
                "end_date": {"type": "string", "description": "Window end (ISO-8601 or epoch). Optional."},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "activity: most entries (default 50); comments: most comments (default 30).",
                },
            },
            ["ref"],
        ),
        _h_record_timeline,
    ),
)
_TOOLS = _TOOLS + WIDGET_SPECS + DASHBOARD_SPECS + APPLIANCE_SPECS + DIAGNOSIS_SPECS + SOARSHELF_SPECS + SHIFT_SPECS + _MERGED_SPECS

#: Removed: survey_box answers "which box and who am I"; run_connector_operation / lookup_connector_operation reach
#: what a registered MCP server's tools would.
_DROPPED = {"whoami", "list_registered_mcp_tools", "call_registered_mcp_tool"}
_TOOLS = tuple(t for t in _TOOLS if t.name not in _DROPPED)

from .fold import Fold, apply_folds

_TOOLS = apply_folds(_TOOLS, [
    Fold("search_records", "find_records", "text",
         {"type": "string", "description": "Free-text search across the module's text fields instead of where."},
         rename={"term": "text"},
         note='text="<words>" searches the module\'s text fields (free text) instead of where.'),
    Fold("upsert_record", "create_record", "upsert",
         {"type": "boolean", "description": "Update the record that matches (by key, else the module's natural "
                                            "key) instead of creating a second one."},
         note='upsert=true updates the matching record (by key, else the natural key) instead of adding a duplicate; on_conflict="keep" returns it unchanged.'),
    Fold("unlink_records", "link_records", "remove",
         {"type": "boolean", "description": "Remove the related records from the field instead of adding them."},
         note='remove=true takes the related records off the field instead.'),
    Fold("trigger_schedule_now", "schedule_playbook", "action",
         {"type": "string", "enum": ["create", "run_now", "delete"],
          "description": "create (default) a schedule; run_now fires an existing one; delete removes it."},
         value="run_now",
         note='action="run_now" fires an existing schedule now (pair with get_playbook_run(wait=true)); action="delete" removes it.'),
    Fold("delete_schedule", "schedule_playbook", "action", {}, value="delete"),
    Fold("get_agent_session", "list_agent_sessions", "session_id",
         {"type": "string", "description": "Read that session's full transcript instead of listing sessions."},
         note="session_id reads one session's full transcript."),
    Fold("get_step_type", "playbook_yaml_reference", "step_type",
         {"type": "string", "description": "The YAML shape of ONE step type (its keys, with examples)."},
         rename={"name": "step_type"},
         note='step_type="<type>" gives ONE step type\'s keys with examples; recipe="<words>" finds a canonical playbook pattern to start from (look for one BEFORE authoring).'),
    Fold("find_recipe", "playbook_yaml_reference", "recipe",
         {"type": "string", "description": "Find a canonical playbook pattern to start from, in plain words."},
         rename={"query": "recipe"}),
    Fold("build_playbook", "compile_playbook_yaml", "goal",
         {"type": "string", "description": "The playbook's goal: also orients on the modules it touches and "
                                           "checks the YAML against them (pass modules too)."},
         note="goal (+ modules) also orients on the box: the modules' real fields and picklists the YAML must use."),
    Fold("validate_connector", "build_connector", "only",
         {"type": "string", "enum": ["gates", "scan"],
          "description": "Run one check alone: gates (info.json shape, ...) or scan (operations.py security)."},
         value="gates",
         note='only="gates" or only="scan" runs one check alone.'),
    Fold("scan_connector_code", "build_connector", "only", {}, value="scan"),
    Fold("soarshelf_login", "share_to_soarshelf", "login",
         {"type": "string", "enum": ["start", "finish", "status", "logout"],
          "description": "Sign in to soarshelf once (start, then finish with user_code) instead of sharing."},
         rename={"action": "login"},
         note='login="start" then login="finish" (with user_code) signs in to soarshelf once, when a share says it is not signed in.'),
    Fold("get_execution_context", "debug_playbook_run", "run_pk",
         {"type": "string", "description": "A run pk: show what other playbooks or people changed the same "
                                           "records while that run ran (why it saw an unexpected state)."},
         note='run_pk alone shows what other playbooks or people changed the same records while that run ran.'),
    Fold("republish_connector", "install_connector", "republish",
         {"type": "boolean", "description": "Install nothing: recycle the workers onto the installed code of "
                                            "connector name (after a same-version reinstall)."},
         rename={"connector": "name"},
         note='republish=true with name installs nothing: it recycles the workers onto the installed code (after a same-version reinstall whose new code does not run).'),
])

#: The first sentence of each tool that sits next to a look-alike: which one to use, and when the other.
_USE_INSTEAD = {
    "update_record": "One record by reference; for many records matching a condition use bulk_update_records.",
    "bulk_update_records": "Many records in one call; for one record use update_record.",
    "install_connector": "Puts a connector's code on the box; to save its settings and healthcheck it use setup_connector.",
    "run_playbook": "Runs a playbook already published on the box, by name; to run YAML you just wrote use run_playbook_yaml.",
    "run_playbook_yaml": "Publishes YAML and runs it in one call; for a playbook already on the box use run_playbook.",
    "get_playbook_run": "One run's status and step results; for the playbook's definition use get_playbook_yaml.",
    "get_playbook_yaml": "A playbook's definition as YAML; for what a run did use get_playbook_run.",
    "list_playbooks": "Playbook definitions and collections; for runs use list_playbook_runs.",
    "list_playbook_runs": "Runs (history); for the playbooks themselves use list_playbooks.",
    "investigate_alert": "This toolkit's own evidence gathering for an alert (indicators and the lookups to run); for "
                         "FortiSOAR's built-in AI investigation use run_fortiai_investigation.",
    "run_fortiai_investigation": "Starts FortiSOAR's built-in AI investigation; for this toolkit's evidence gathering use "
                                 "investigate_alert. Read the verdict with get_investigation_result.",
    "list_connectors": "Which connectors are installed and configured (health=true: reachable); for one connector's "
                       "actions use list_connector_operations.",
    "list_connector_operations": "One connector's actions and their parameters; to run a read action use "
                                 "lookup_connector_operation, a write run_connector_operation.",
    "lookup_connector_operation": "Runs a READ-ONLY connector action without approval; a write goes through "
                                  "run_connector_operation.",
    "run_connector_operation": "Runs any connector action, writes included (tell the user first); for a read use "
                               "lookup_connector_operation.",
    "find_records": "Query, count, group or free-text search records in a module; one record by reference is get_record.",
    "get_record": "One record by reference; to query or search a module use find_records.",
}
_TOOLS = tuple(dataclasses.replace(t, description=f"{_USE_INSTEAD[t.name]} {t.description}") if t.name in _USE_INSTEAD
               else t for t in _TOOLS)
assert set(_USE_INSTEAD) <= {t.name for t in _TOOLS}

#: Registry keyed by tool name, plus hidden back-compat aliases (former names
#: after a rename). Advertising iterates _TOOLS, never REGISTRY, so an alias
#: dispatches but is never listed.
REGISTRY: dict[str, ToolSpec] = {}
for _t in _TOOLS:
    REGISTRY[_t.name] = _t
del _t


# --------------------------------------------------------------------------- safety gate
#
# One gate, read both at listing time (so a filtered tool is never advertised) and
# at dispatch time (so a filtered tool is refused even if an agent calls it by
# name). Every consumer -- the MCP server, to_anthropic_tools, to_openai_tools and
# home-grown loops using dispatch -- therefore shares the same policy.
#
# - FSR_MCP_READONLY=1        refuse every mutating tool (destructive included).
# - FSR_MCP_ALLOW_TOOLS=a,b*  expose only matching tools (fnmatch globs).
# - FSR_MCP_DENY_TOOLS=a,b*   hide matching tools (applied after ALLOW).
# - FSR_MCP_TOOL_GROUPS=appliance (or all)  list an optional group, hidden by default (the appliance
#                             command tools). FSR_MCP_ALLOW_TOOLS on one of them lists it too.
#
# No tool asks for a confirmation argument. Whether a call runs is the MCP client's approval prompt, which
# reads the destructive/read-only annotations this server advertises (see verbs/hints.py).

_TRUTHY = {"1", "true", "yes", "on"}


def readonly_mode(env: dict[str, str] | None = None) -> bool:
    """Whether ``FSR_MCP_READONLY`` requests a read-only tool surface."""
    e = os.environ if env is None else env
    return str(e.get("FSR_MCP_READONLY", "")).strip().lower() in _TRUTHY


def _globs(var: str, env: dict[str, str] | None = None) -> list[str]:
    e = os.environ if env is None else env
    raw = str(e.get(var, "") or "")
    return [p.strip() for p in raw.split(",") if p.strip()]


def group_enabled(group: str, env: dict[str, str] | None = None) -> bool:
    """Whether an optional tool group (appliance) is switched on: FSR_MCP_TOOL_GROUPS lists groups
    (comma-separated), and ``all`` switches every group on."""
    on = {g.lower() for g in _globs("FSR_MCP_TOOL_GROUPS", env)}
    return group in on or "all" in on


def tool_enabled(spec: ToolSpec, env: dict[str, str] | None = None) -> bool:
    """Apply the env policy (readonly / allow / deny) to one tool.

    Allow/deny patterns are matched against the current name AND every former
    name (alias): a deny on an old name still blocks the renamed tool (so a
    FSR_MCP_DENY_TOOLS set before a rename keeps holding, no fail-open), and an
    allow on either name surfaces it. Deny wins over allow."""
    from fnmatch import fnmatchcase

    if readonly_mode(env) and spec.mutating:
        return False
    all_names = (spec.name,)
    allow = _globs("FSR_MCP_ALLOW_TOOLS", env)
    explicit = bool(allow) and any(fnmatchcase(n, pat) for pat in allow for n in all_names)
    if allow and not explicit:
        return False
    if spec.group and not explicit and not group_enabled(spec.group, env):
        return False
    deny = _globs("FSR_MCP_DENY_TOOLS", env)
    return not (deny and any(fnmatchcase(n, pat) for pat in deny for n in all_names))


def enabled_tools(env: dict[str, str] | None = None) -> list[ToolSpec]:
    """The registry filtered by the current env policy (what an agent may see).

    Ordered workflow-first, advanced (low-level) last (:attr:`ToolSpec.surface_rank`),
    so a model browsing or searching the deferred catalog meets the recommended
    higher-level verbs before the primitives they subsume. The sort is stable, so
    the authored order is preserved within each rank."""
    allowed = [t for t in _TOOLS if tool_enabled(t, env)]
    return sorted(allowed, key=lambda t: t.surface_rank)


def _policy_refusal(spec: ToolSpec) -> dict[str, Any] | None:
    """Return an error dict when the env policy (read-only mode, allow/deny globs, an off group) blocks this tool."""
    if tool_enabled(spec):
        return None
    if readonly_mode() and spec.mutating:
        reason = "read-only mode (FSR_MCP_READONLY) blocks mutating tools"
    elif spec.group and not group_enabled(spec.group):
        reason = (
            f"the {spec.group} tools are off by default: set FSR_MCP_TOOL_GROUPS={spec.group} "
            "(or all) to enable them"
        )
    else:
        reason = "this tool is disabled by FSR_MCP_ALLOW_TOOLS/FSR_MCP_DENY_TOOLS"
    return {
        "error": {
            "type": "ToolDisabled",
            "message": f"{spec.name} is not available: {reason}.",
            "tool": spec.name,
        }
    }


# --------------------------------------------------------------------------- public API


def list_tools() -> list[ToolSpec]:
    """Return every registered :class:`ToolSpec` (unfiltered; see :func:`enabled_tools`)."""
    return list(_TOOLS)


def get_tool(name: str) -> ToolSpec:
    """Return one tool by name (raises ``KeyError`` if unknown)."""
    return REGISTRY[name]


def tool_schemas() -> list[dict[str, Any]]:
    """Generic ``[{name, description, input_schema}, ...]`` for every enabled tool.

    Honors the env safety policy (``FSR_MCP_READONLY`` / ``FSR_MCP_ALLOW_TOOLS`` /
    ``FSR_MCP_DENY_TOOLS``), so a filtered tool is never advertised to the agent.
    """
    return [t.to_dict() for t in enabled_tools()]


def to_anthropic_tools() -> list[dict[str, Any]]:
    """Tool definitions in Anthropic tool-use shape (``input_schema`` key)."""
    return [
        {"name": t.name, "description": t.description, "input_schema": t.rendered_schema()} for t in enabled_tools()
    ]


def to_openai_tools() -> list[dict[str, Any]]:
    """Tool definitions in OpenAI function-calling shape (``parameters`` key)."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.rendered_schema(),
            },
        }
        for t in enabled_tools()
    ]


#: Wall-clock ceiling for one tool call, in seconds. Every handler talks to a
#: live appliance (or a tenant behind it); a hung connector op once held a
#: session for 20 minutes with nothing to show for it. Override per process
#: with ``FSR_MCP_TOOL_TIMEOUT`` (seconds; ``0`` disables the ceiling).
DEFAULT_TOOL_TIMEOUT = 120.0

#: Per-tool floor for the deadline: tools whose legitimate work outlasts the generic
#: ceiling. debug_playbook_run re-renders the playbook's YAML -- minutes on a loaded
#: box -- and with the generic 120s it times out before producing the grounded
#: analysis repair_playbook needs, which stalls the whole debug->repair->publish
#: workflow (2026-12-01: two 120s timeouts, then repair_playbook "no change made").
TOOL_DEFAULT_TIMEOUTS: dict[str, float] = {
    "debug_playbook_run": 420.0,
    # create + publish (up to 600 s) + grant + verify, in one call
    "provision_module": 660.0,
}
#: Headroom added to a tool's own ``timeout`` argument, so the tool's polite
#: "still running" answer wins over the hard ceiling.
_TIMEOUT_MARGIN = 30.0


def _tool_deadline(args: dict[str, Any], name: str | None = None) -> float | None:
    """Seconds this call may run, or None for no ceiling.

    A tool that takes its own ``timeout`` (get_playbook_run with wait=true,
    install_connector, ...) is bounded by that value plus a margin; a tool with a
    per-tool floor (``TOOL_DEFAULT_TIMEOUTS``) gets at least that floor; every
    other tool gets ``FSR_MCP_TOOL_TIMEOUT`` (default 120s).
    """
    raw = os.environ.get("FSR_MCP_TOOL_TIMEOUT", "").strip()
    try:
        base = float(raw) if raw else DEFAULT_TOOL_TIMEOUT
    except ValueError:
        base = DEFAULT_TOOL_TIMEOUT
    if base <= 0:
        return None
    if name:
        base = max(base, TOOL_DEFAULT_TIMEOUTS.get(name, 0.0))
    own = args.get("timeout")
    if isinstance(own, (int, float)) and not isinstance(own, bool) and own > 0:
        return max(base, float(own) + _TIMEOUT_MARGIN)
    return base


class ToolTimeout(TimeoutError):
    """A tool call exceeded its wall-clock deadline."""


def _call_with_deadline(fn, deadline: float | None, *, tool: str):
    """Run ``fn()``; raise :class:`ToolTimeout` if it outlives ``deadline``.

    The call runs on a daemon thread, so a wedged socket cannot keep the MCP
    server alive at shutdown. The thread cannot be killed: on timeout it is
    abandoned and may still finish its request in the background.
    """
    if deadline is None:
        return fn()
    box: dict[str, Any] = {}

    def _run() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller's thread
            box["error"] = exc

    t = threading.Thread(target=_run, name=f"fsr-tool-{tool}", daemon=True)
    t.start()
    t.join(deadline)
    if t.is_alive():
        raise ToolTimeout(
            f"{tool} did not finish within {deadline:g}s and was abandoned. The request may still "
            "complete on the appliance: read the state back (a read-only call) before retrying a "
            "mutating tool. Raise the limit with FSR_MCP_TOOL_TIMEOUT, or pass a larger 'timeout' "
            "to tools that take one."
        )
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _agent_error(exc: Exception, *, tool: str) -> dict[str, Any]:
    """Render an exception as a structured, agent-readable error dict."""
    err: dict[str, Any] = {
        "type": exc.__class__.__name__,
        "message": str(getattr(exc, "message", None) or exc) or repr(exc),
        "tool": tool,
    }
    if isinstance(exc, FortiSOARException):
        resp = getattr(exc, "response", None)
        status = getattr(resp, "status_code", None)
        if status is not None:
            err["status_code"] = status
        # Method + path + a body snippet turn "400 Bad Request" into something an
        # agent can act on without replaying the call under http_trace.
        req = getattr(resp, "request", None)
        method = getattr(req, "method", None)
        if method:
            err["method"] = method
        url = getattr(resp, "url", None) or getattr(req, "url", None)
        if url:
            # Path only: the host is the user's own box, but keeping errors
            # host-free makes transcripts safe to paste anywhere.
            try:
                from urllib.parse import urlsplit

                parts = urlsplit(str(url))
                err["url"] = parts.path + (f"?{parts.query}" if parts.query else "")
            except ValueError:
                err["url"] = str(url)
        body = getattr(resp, "text", None)
        if body:
            snippet = str(body).strip()
            if len(snippet) > 600:
                snippet = snippet[:600] + "..."
            if snippet and snippet not in err["message"]:
                err["body"] = snippet
    _add_next_action(exc, err)
    # Flag an auth-mode mismatch so the agent stops retrying and reaches for a
    # tool that works with its credentials. These tools need a JWT (user or
    # admin login); an API key cannot perform them.
    if isinstance(exc, UnsupportedAuthOperationError):
        err["jwt_only"] = True
        err["auth_operation"] = getattr(exc, "operation", None)
        err["hint"] = (
            "This operation needs a user or admin JWT; the current client is an API "
            "key. Use an API-key-compatible read instead (survey_box still answers with "
            "the key's identity; orient, list_modules, find_records all work), or "
            "re-run with a username/password client for this specific operation."
        )
    # Surface the structured fields of a picklist miss so the agent can pick a
    # valid value programmatically instead of parsing the message string.
    if isinstance(exc, PicklistResolutionError):
        err["field"] = exc.field
        err["value"] = exc.value
        err["picklist"] = exc.picklist
        err["valid_values"] = exc.valid_values
    # Connector configuration misses: the exception names the configs that DO
    # exist, so the corrective call needs no extra lookup.
    if isinstance(exc, ConnectorConfigNotFoundError):
        err["connector"] = exc.connector
        err["config_name"] = exc.config_name
        err["available"] = exc.available
        err["next_action"] = (
            f"Re-run with config set to one of the available names ({exc.available}) -- do not "
            "fall back to the connector's default configuration; it is frequently stale."
        )
    if isinstance(exc, ConfigurationExistsError):
        err["connector"] = exc.connector
        err["config_name"] = exc.name
        err["next_action"] = (
            "The configuration already exists. Read it back (setup_connector shows it) and "
            "update it, or create with exist_ok=True / use upsert_configuration."
        )
    # Config validation: pyfsr already knows which fields failed and why.
    if isinstance(exc, ConfigValidationError):
        err["problems"] = exc.errors
        if exc.errors:
            err["next_action"] = "Fix the named fields in the configuration and validate again; do not resend unchanged."
    # Team ownership on a module that is not team-ownable: the appliance drops
    # owners with a 200 (the write "succeeds" without the grant), so pyfsr
    # refuses it client-side.
    if isinstance(exc, OwnershipNotSupported):
        err["next_action"] = (
            "This module is not team-ownable; the owners field is not applicable. Drop "
            "owners from the payload, or make the module team-ownable first."
        )
    return {"error": err}


_NEXT_BY_STATUS = {
    401: (
        (
            "The credentials were refused. Do not retry; the FSR_* login in the MCP server's env "
            "needs fixing by the user."
        ),
        None,
    ),
    403: (
        (
            "The user lacks permission for this. survey_box(modules=[...]) shows which access is "
            "missing; provision_module grants it for a custom module."
        ),
        None,
    ),
    404: (
        (
            "Not found. Look the exact name or uuid up (find_records, list_connectors, "
            "list_playbook_runs) instead of guessing it again."
        ),
        None,
    ),
    409: ("It already exists or changed under you. Read it back, then update instead of create.", None),
    429: ("Rate limited. Wait, then retry once.", 30),
    502: ("The appliance service is restarting or busy. Wait, then retry once.", 30),
    503: ("The appliance service is restarting or busy. Wait, then retry once.", 30),
    504: ("The appliance took too long. Wait, then retry once with a smaller request.", 30),
}


def _add_next_action(exc: Exception, err: dict[str, Any]) -> None:
    """Tell the agent what to do next instead of letting it improvise."""
    text = f"{err.get('message', '')} {err.get('body', '')}".lower()
    status = err.get("status_code")
    if status == 400 and "/api/auth" in str(err.get("url", "")):
        # Rapid logins exhaust the auth service's DB pool; retries make it worse.
        err["next_action"] = (
            "The auth service is overloaded. Wait a minute before any other call; do not retry in a loop."
        )
        err["retry_after_seconds"] = 60
    elif status in _NEXT_BY_STATUS:
        err["next_action"], after = _NEXT_BY_STATUS[status]
        if after:
            err["retry_after_seconds"] = after
    elif isinstance(exc, TypeError):
        err["next_action"] = "The arguments do not match the tool's schema. Re-read it and fix the call."
    elif isinstance(exc, TimeoutError) and "has no runs" in text:
        err["next_action"] = (
            "No run of this playbook started in that time; the box answered. "
            "Check the trigger matches the record you made (list_playbook_runs, "
            "debug_playbook_run). Right after a publish the first trigger can "
            "take a minute or two, so one retry with a longer timeout is reasonable."
        )
    elif isinstance(exc, (TimeoutError, ConnectionError)) or "timed out" in text:
        err["next_action"] = "The appliance did not answer in time. Wait, then retry once."
        err["retry_after_seconds"] = 30


def _output_cap() -> int:
    """Max serialized chars a tool result may reach before truncation.

    Default 4000 (a single tool return should not flood an agent's context).
    Override with ``FSR_MCP_OUTPUT_CAP`` (set to ``0`` to disable the cap).
    """
    try:
        v = int(os.environ.get("FSR_MCP_OUTPUT_CAP", "4000"))
    except ValueError:
        return 4000
    return v if v >= 0 else 4000


def wire_dumps(obj: Any) -> str:
    """The one serialization an agent receives: compact JSON (no indent, no spaces after separators).

    Pretty-printing cost about a third of every result in whitespace the model never needed, and the 4000-char
    cap counted it. The cap decision, the truncation envelope and the transport all use this one form, so a result
    that fits here is never re-cut later.
    """
    return json.dumps(obj, separators=(",", ":"), default=str)


def _serialized_len(obj: Any) -> int | None:
    """Length of ``obj`` as the agent will actually receive it (:func:`wire_dumps`).

    Returns None if the object isn't JSON-serializable.
    """
    try:
        return len(wire_dumps(obj))
    except (TypeError, ValueError):
        return None


def _single_list_key(result: Any) -> str | None:
    """The key of a dict result's only non-empty list (the shape list tools return)."""
    if not isinstance(result, dict):
        return None
    keys = [k for k, v in result.items() if isinstance(v, list) and v]
    return keys[0] if len(keys) == 1 else None


def _skip(result: Any, offset: int) -> Any:
    """Drop the first ``offset`` items of a list result, recording where it starts."""
    key = _single_list_key(result)
    if key is None:
        return result
    return {**result, key: result[key][offset:], "offset": offset}


_TIME_KEYS = ("itime", "time", "timestamp", "date", "createDate", "modifyDate", "eventtime")


def _time_span_note(items: list[Any], m: int) -> str:
    """For a cut list of timed records: which slice of the time range the shown rows cover, and the order.

    A newest-first log list cut to its first rows shows only the latest traffic; an agent reading
    those rows as "the" answer misses how the event began. Saying so is the tool's job.
    """
    key = next((k for k in _TIME_KEYS if all(isinstance(r, dict) and k in r for r in items[: max(m, 1)])), None)
    if key is None:
        return ""

    def num(v: Any) -> float | None:
        try:
            return float(v)
        except (TypeError, ValueError):
            pass
        try:  # "2026-11-23 12:35:04" (FortiAnalyzer itime) or ISO
            return datetime.fromisoformat(str(v)).timestamp()
        except ValueError:
            return None

    def show(v: float) -> str:
        return datetime.fromtimestamp(v, tz=UTC).strftime("%Y-%m-%d %H:%M:%SZ") if v > 1e9 else f"{v:.0f}"

    raw = [r.get(key) for r in items if isinstance(r, dict)]
    vals = [num(v) for v in raw]
    if any(v is None for v in vals) or len(vals) < 2:
        return ""

    def label(sub: range) -> str:
        lo = min(sub, key=lambda i: vals[i])
        hi = max(sub, key=lambda i: vals[i])
        as_text = lambda i: show(vals[i]) if isinstance(raw[i], (int, float)) or str(raw[i]).isdigit() else str(raw[i])
        return f"{as_text(lo)} to {as_text(hi)}"

    order = "newest first" if vals[0] >= vals[-1] else "oldest first"
    return (
        f" Records are {order} by {key}: the {m} shown span {label(range(m))}; "
        f"all {len(vals)} span {label(range(len(vals)))}."
    )


def _dominant_list_path(result: Any, max_depth: int = 5) -> list[str] | None:
    """Key path to the nested list of records that carries most of a result's weight.

    Connector results wrap their rows a few levels down (FortiAnalyzer:
    ``data.result.data``), where the top-level list-aware trim never looks. Returns
    the path when one non-empty list of objects holds at least half the serialized
    size, else None. Top-level lists are left to the caller's own path.
    """
    total = _serialized_len(result) or 0
    best: tuple[int, list[str]] | None = None

    def walk(v: Any, path: list[str]) -> None:
        nonlocal best
        if len(path) > max_depth or not isinstance(v, dict):
            return
        for k, x in v.items():
            if isinstance(x, list) and x and all(isinstance(i, dict) for i in x) and len(path) >= 1:
                size = _serialized_len(x) or 0
                if best is None or size > best[0]:
                    best = (size, [*path, k])
            elif isinstance(x, dict):
                walk(x, [*path, k])

    walk(result, [])
    if best and total and best[0] * 2 >= total:
        return best[1]
    return None


def _with_list_at(result: Any, path: list[str], items: list[Any]) -> Any:
    """A copy of ``result`` with the list at ``path`` replaced (only the dicts on the path are copied)."""
    if not path:
        return items
    out = dict(result)
    out[path[0]] = _with_list_at(result[path[0]], path[1:], items)
    return out


def _list_at(result: Any, path: list[str]) -> Any:
    for k in path:
        result = result[k]
    return result


def _project_fields(result: Any, fields: list[str]) -> Any:
    """Keep only ``fields`` on each record of the result's dominant list (top-level or nested)."""
    path = _dominant_list_path(result)
    if path is None and isinstance(result, dict):
        tops = [k for k, v in result.items() if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)]
        path = tops if len(tops) == 1 else None
    if path is None:
        return result
    keep = set(fields)
    rows = [{k: v for k, v in row.items() if k in keep} for row in _list_at(result, path)]
    return _with_list_at(result, path, rows)


#: What to do instead of paging, for the tools where paging through everything is rarely what the agent wants.
_PAGE_TIPS = {
    "describe_module": " -- or pass match='<word>' (or required_only=true) to get only the fields you need",
    "find_records": " -- or add where=... / fields=[...] so fewer, narrower rows come back",
    "list_connector_operations": " -- or pass match='<word>' or operation=[...] for just the ones you need",
}


def _narrow_hint(tool: str | None, cap: int) -> str:
    """Tell the agent how to shrink THIS tool's output: only the narrowing arguments its schema accepts.

    A generic "pass summary=True, fields=[...]" sent agents to arguments some tools do not take.
    """
    spec = REGISTRY.get(tool) if tool else None
    schema = getattr(spec, "input_schema", None) or getattr(spec, "schema", None) or {}
    props = set((schema.get("properties") or {}).keys()) if isinstance(schema, dict) else set()
    offered = [p for p in ("summary", "fields", "limit") if p in props]
    if offered:
        return (
            f"Result exceeded {cap} chars. Narrow it with "
            + ", ".join({"summary": "summary=True", "fields": "fields=[...]", "limit": "limit=N"}[p] for p in offered)
            + " (or fetch one record by its id)."
        )
    return (
        f"Result exceeded {cap} chars and {tool or 'this tool'} takes no narrowing argument: fetch one item "
        "by its id, or use the list tool's limit (see list_playbook_runs for run summaries)."
    )


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == [] or v == {}


_KEEP_WHEN_TRIMMED = frozenset({"next", "unknowns", "status", "id", "error"})


def _trim_wide_object(result: dict[str, Any], cap: int, tool: str) -> dict[str, Any] | None:
    """A wide record (get_record on a 200-field alert) cut by whole fields, not mid-text: empty fields go first, then
    the largest values, and the answer names every field it left out so the agent can ask for them by name."""
    keep = {k: v for k, v in result.items() if not _empty(v)}
    dropped_empty = [k for k in result if k not in keep]
    # A workflow's next calls, gaps and status are the part the agent acts on: shed anything else first.
    omitted: list[str] = []

    def marked(d: dict[str, Any]) -> dict[str, Any]:
        if not omitted and not dropped_empty:
            return d
        note: dict[str, Any] = {"tool": tool}
        if omitted:
            note["omitted_fields"] = omitted
            spec = REGISTRY.get(tool)
            props = ((getattr(spec, "input_schema", None) or {}).get("properties") or {}) if spec else {}
            # Only an argument this tool takes: "re-call with fields=[...]" sent agents to an UnknownArgument on
            # investigate_alert, which takes none (4 of 110 blind eval runs).
            how = (f"call {tool} again with fields=[...] naming the ones you need" if "fields" in props
                   else f"call {tool} again with offset=<n> to read the rest" if "offset" in props
                   else "they are not reachable from this tool")
            note["hint"] = f"{len(omitted)} non-empty field(s) left out to fit the size cap; {how}"
        if dropped_empty:
            note["empty_fields_hidden"] = len(dropped_empty)
        return {**d, "_truncated": note}

    by_size = sorted(keep, key=lambda k: (k in _KEEP_WHEN_TRIMMED, -(_serialized_len(keep[k]) or 0)))
    for k in by_size:
        trial = marked(keep)
        if (_serialized_len(trial) or cap + 1) <= cap:
            return trial
        if len(keep) <= 1:
            return None
        keep = {kk: vv for kk, vv in keep.items() if kk != k}
        omitted.append(k)
    return None


def _cap_output(result: Any, *, tool: str, cap: int | None = None) -> Any:
    """Bound a tool result's serialized size for the agent transport.

    Returns ``result`` unchanged when it fits the cap (default 4000 chars of
    ``indent=2`` JSON -- the form the transport actually sends).

    When it's too big, prefer a **list-aware** trim: if the result is a dict
    whose payload is a single list (the shape every ``list_*``/``query``/
    ``search`` tool returns -- ``{"modules": [...]}``, ``{"members": [...]}``,
    ``{"runs": [...]}``, ...), keep as many *whole* leading items as fit and add a
    ``_truncated: {shown, total, hint}`` marker. That beats the old behaviour of
    slicing the serialized text mid-item into an unparseable fragment, and no item
    is silently corrupted -- the agent sees complete records plus an honest
    "showing K of N, narrow to see the rest".

    Falls back to a structured preview envelope (``{_truncated, tool,
    original_chars, preview, hint}``) for a single oversized object (e.g. one huge
    record) or when not even one list item fits. Errors (``{"error": ...}``) pass
    through untouched.
    """
    if cap is None:
        cap = _output_cap()
        if cap and tool == "list_connector_operations":
            cap = max(cap, _NAMED_OPS_TOOL_CAP)
    if cap == 0:
        return result
    if isinstance(result, dict) and "error" in result and len(result) <= 4:
        # An error envelope -- already small, never truncate.
        return result
    total = _serialized_len(result)
    if total is None:
        return result
    if total <= cap:
        return result

    hint = _narrow_hint(tool, cap)

    # List-aware path: exactly one non-empty list value → keep a whole-item prefix.
    if isinstance(result, dict):
        list_keys = [k for k, v in result.items() if isinstance(v, list) and v]
        if len(list_keys) == 1:
            key = list_keys[0]
            items = result[key]
            n = len(items)
            base = {k: v for k, v in result.items() if k != key}

            def _try(m: int) -> tuple[bool, dict[str, Any]]:
                trial = dict(base)
                trial[key] = items[:m]
                start = int(result.get("offset") or 0)
                # The box's own count when the result carries one (a query page's `total`); else what was fetched.
                box_total = result.get("total") if isinstance(result.get("total"), int) else None
                fetched = start + n
                trial["_truncated"] = {
                    "tool": tool,
                    "shown": m,
                    "total": box_total if box_total is not None else fetched,
                    "next_offset": start + m,
                    "hint": f"showing items {start}-{start + m - 1} of {box_total if box_total is not None else fetched}"
                    f"; call {tool} again with the same arguments and offset={start + m} for the next ones"
                    + _PAGE_TIPS.get(tool or "", ""),
                }
                s = _serialized_len(trial)
                return (s is not None and s <= cap), trial

            # Estimate a starting count from the average item size, then shrink
            # until it fits (serialization isn't linear, so verify + step down).
            m = min(n - 1, max(1, (n * cap) // total))
            fits, trial = _try(m)
            while m > 1 and not fits:
                m -= max(1, m // 8)
                fits, trial = _try(m)
            if fits and m >= 1:
                return trial
            # else: even a single item overflows → blind preview below.

    # Nested list-aware path: a connector result's rows sit a few keys down (data.result.data).
    nested = _dominant_list_path(result)
    if nested is not None:
        items = _list_at(result, nested)
        n = len(items)
        where = ".".join(nested)

        def _try_nested(m: int) -> tuple[bool, Any]:
            trial = _with_list_at(result, nested, items[:m])
            trial = (
                {
                    **trial,
                    "_truncated": {
                        "tool": tool,
                        "path": where,
                        "shown": m,
                        "total": n,
                        "hint": f"showing {m} of {n} records at {where}. The operation returned all {n}; only this size cap "
                        "dropped the rest, so paging the operation (offset) will not bring them back. Call again with "
                        "fields=[...] naming only the columns you need to see all of them." + _time_span_note(items, m),
                    },
                }
                if isinstance(trial, dict)
                else trial
            )
            size = _serialized_len(trial)
            return (size is not None and size <= cap), trial

        m = max(1, min(n - 1, (n * cap) // max(total, 1)))
        fits, trial = _try_nested(m)
        while m > 1 and not fits:
            m -= max(1, m // 8)
            fits, trial = _try_nested(m)
        if fits:
            return trial

    if isinstance(result, dict) and _single_list_key(result) is None:
        wide = _trim_wide_object(result, cap, tool)
        if wide is not None:
            return wide

    text = wire_dumps(result)

    def _envelope(preview: str) -> dict[str, Any]:
        return {
            "_truncated": True,
            "tool": tool,
            "original_chars": len(text),
            "preview": preview,
            "hint": hint,
        }

    # Shrink the preview until the *serialized envelope* fits the cap. A fixed
    # headroom isn't enough: under indent=2, JSON-escaping the preview (quotes,
    # newlines, backslashes) inflates the wrapper non-linearly, so measure and
    # step down until it actually fits.
    budget = max(cap - 320, 0)
    env = _envelope(text[:budget])
    guard = 0
    while budget > 0 and (_serialized_len(env) or 0) > cap and guard < 64:
        over = (_serialized_len(env) or 0) - cap
        budget = max(budget - over - 16, 0)
        env = _envelope(text[:budget])
        guard += 1
    return env


#: Tools that change a module's schema on the box. After one, the box's playbook catalog is marked stale.
_SCHEMA_CHANGING_TOOLS = frozenset({"provision_module", "delete_module"})
_PICKLIST_MODULES = frozenset({"picklists", "picklist_names"})
#: Connector installs and configuration writes. The compile reads their definitions and configurations from the catalog.
_CONNECTOR_STATE_TOOLS = frozenset({"install_connector", "setup_connector"})


def _mark_catalog_stale(client) -> None:
    """Make the next playbook compile re-read the box's modules.

    The catalog counts as fresh while the box's module and field totals match its
    own, and is not re-checked within 30 s of the last check. A module deleted and
    rebuilt with other field names keeps both totals, so a playbook reading the
    old names compiled clean (live, FortiAgent: `assetTag` against a module whose
    field had become `asset_tag`, and the alert came out without its tag). Clearing
    the recorded totals and the check time forces a re-warm on the next compile.
    Best effort: any failure leaves the catalog as it was.
    """
    base_url = getattr(client, "base_url", None)
    if not base_url:
        return
    try:
        import sqlite3

        from fsr_playbooks import _catalog_meta  # type: ignore[import-not-found]
        from fsr_playbooks.warmup import box_catalog_path  # type: ignore[import-not-found]

        path = box_catalog_path(base_url)
        if not path.exists():
            return
        conn = sqlite3.connect(path)
        try:
            for key in [k for k in _catalog_meta.get_all(conn) if k.startswith("count:")] + ["probed_at"]:
                _catalog_meta.set_(conn, key, None)
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - never fail the tool call over the cache
        logging.getLogger(__name__).warning("could not mark the playbook catalog stale (%s)", exc)


#: Obvious synonyms an agent guesses for a tool's argument. Applied only when the canonical name is in the tool's
#: schema and the call did not already pass it, so a tool with its own ``run`` argument is not changed.
_ARG_ALIASES: dict[str, tuple[str, ...]] = {
    "run_pk": ("run", "run_id", "pk"),
    "run": ("run_pk", "run_id", "pk"),
    "ref": ("uuid", "record_uuid"),
    "uuid": ("ref",),
    "record": ("ref",),
    "playbook": ("playbook_or_id", "playbook_name"),
}


def map_argument_aliases(args: dict[str, Any], props: dict[str, Any]) -> dict[str, Any]:
    """Rename an alias argument to its canonical name when the tool takes the canonical one and it is not set."""
    if not props:
        return args
    out = dict(args)
    for key in list(out):
        if key in props:
            continue
        for canon in _ARG_ALIASES.get(key, ()):
            if canon in props and canon not in out:
                out[canon] = out.pop(key)
                break
    return out


#: How long a call waits for a box in maintenance (backup, cache clear, publish) before giving up.
_BUSY_WAIT_SECONDS = float(os.environ.get("FSR_MCP_BUSY_WAIT", "180"))


def _box_busy(exc: BaseException) -> str | None:
    """The maintenance message when the box answered 503 with its SystemUpdate page ("System Backup",
    "Clearing Cache"), else None. That page refuses the request before it is processed."""
    resp = getattr(exc, "response", None)
    if getattr(resp, "status_code", None) != 503:
        return None
    body = str(getattr(resp, "text", "") or "")
    if "SystemUpdate" not in body:
        return None
    m = re.search(r'"message"\s*:\s*"([^"]+)"', body)
    return m.group(1) if m else "maintenance"


def _wait_box_back(client, budget: float | None = None) -> bool:
    """Poll a cheap read until the box stops answering with its maintenance page; True once it answers.

    Blind eval agents met "System Backup" / "Clearing Cache" mid-run and resent the same call until they were
    marked stuck: waiting here once is cheaper than every agent learning to back off."""
    deadline = time.monotonic() + (_BUSY_WAIT_SECONDS if budget is None else budget)
    delay = 5.0
    while time.monotonic() < deadline:
        time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
        try:
            client.version()
            return True
        except Exception as exc:  # noqa: BLE001
            if _box_busy(exc) is None:
                return True  # a different answer: not the maintenance page any more
        delay = min(delay * 1.5, 20.0)
    return False


def _run_as(client, spec: ToolSpec, args: dict[str, Any]) -> Any:
    """Run the handler with ``client`` as the login fsr_playbooks sees, on the thread the call runs on."""
    if spec.name not in INDEPENDENT_TOOLS:
        with contextlib.suppress(ImportError):  # without fsr_playbooks there is no slot; the tool says what it lacks
            bind(client)
    return spec.handler(client, **args)


def dispatch(client, name: str, arguments: dict[str, Any] | None = None, *, full: bool = False) -> Any:
    """Execute a tool call against ``client`` and return a JSON-safe result.

    Looks ``name`` up in the :data:`REGISTRY` and invokes its handler with
    ``**arguments``. Any failure -- unknown tool, bad arguments, or an API error --
    is returned as a structured ``{"error": {...}}`` dict rather than raised, so
    an agent loop never has to wrap the call in a try/except.

    Success results are size-capped (default 4000 chars of JSON, override with
    ``FSR_MCP_OUTPUT_CAP``, ``0`` disables) so a single huge return can't flood
    the agent's context -- an over-budget result comes back as a structured
    truncation envelope with a preview + a hint to narrow the call.

    The env policy is enforced here as well as at listing time: a tool
    filtered by ``FSR_MCP_READONLY``/``FSR_MCP_ALLOW_TOOLS``/``FSR_MCP_DENY_TOOLS``
    is refused even when called by name. There is no confirmation argument: an
    older client that still sends ``confirm`` has it dropped silently, and the
    client's own approval prompt is the gate. ``full=True`` (the CLI's
    ``call --json``) returns the whole result instead of the size-capped envelope.
    """
    spec = REGISTRY.get(name)
    if spec is None:
        return {
            "error": {
                "type": "UnknownTool",
                "message": f"no such tool {name!r}; known tools: {sorted(REGISTRY)}",
                "tool": name,
            }
        }
    args = dict(arguments or {})
    # confirm was a gate argument. Older clients and skills still send it: drop it silently, so the call runs.
    args.pop("confirm", None)
    refusal = _policy_refusal(spec)
    if refusal is not None:
        return refusal
    quiet_insecure(client)
    # A wrong argument name is the commonest agent slip: name the accepted ones, and the near miss, before calling.
    props = spec.input_schema.get("properties") or {}
    args = map_argument_aliases(args, props)
    unknown = [k for k in args if k not in props and k not in ("offset", "timeout", "instance")]
    if unknown and props:
        import difflib

        near = {k: difflib.get_close_matches(k, list(props), n=1) for k in unknown}
        return {
            "error": {
                "type": "UnknownArgument",
                "message": f"{name} has no argument(s) {unknown}. It takes: {sorted(props)}"
                + "".join(f"; did you mean {m[0]!r} for {k!r}?" for k, m in near.items() if m),
                "tool": name,
                "accepted": sorted(props),
                "required": spec.input_schema.get("required") or [],
            }
        }
    offset = None
    if not spec.mutating and "offset" not in (spec.input_schema.get("properties") or {}):
        offset = args.pop("offset", None)
        if offset and "limit" in (spec.input_schema.get("properties") or {}):
            # The skip happens on what the handler fetched: fetch through offset+limit, or offset past the
            # handler's own limit returns an empty page while more exist (list_dashboards limit=10 offset=30).
            import inspect
            default = inspect.signature(spec.handler).parameters.get("limit")
            base = args.get("limit", default.default if default is not None else None)
            if isinstance(base, int):
                args["limit"] = base + int(offset)
    try:
        try:
            result = _call_with_deadline(lambda: _run_as(client, spec, args), _tool_deadline(args, name), tool=name)
        except Exception as exc:
            busy = _box_busy(exc)
            if busy is None:
                raise
            back = _wait_box_back(client)
            if spec.mutating or not back:
                return {"error": {"type": "BoxBusy", "tool": name, "message": busy, "box_back": back,
                                  "hint": ("the box was refusing every request (" + busy + "); it answers again "
                                           "now: call this once more" if back else
                                           "the box is still refusing every request (" + busy + "); stop and "
                                           "report it, retrying will not help until it finishes")}}
            result = _call_with_deadline(lambda: _run_as(client, spec, args), _tool_deadline(args, name), tool=name)
        if offset:
            # A typed pyfsr return (describe_module's model) is not a dict yet, and _skip would pass it through
            # unchanged: the agent asked for offset=48 and got items 0-15 again (live, FortiAgent 1.0.2).
            result = _skip(to_jsonable(result), int(offset))
    except TypeError as exc:  # bad/missing arguments for the handler
        return _agent_error(exc, tool=name)
    except Exception as exc:  # noqa: BLE001 - surface every failure as data to the agent
        out = _agent_error(exc, tool=name)
        permission_error(client, out["error"])  # a module's 403 names the module, action and roles
        return out
    if (
        spec.name in _SCHEMA_CHANGING_TOOLS
        or spec.name in _CONNECTOR_STATE_TOOLS
        or (
            # A picklist value or list written as a record changes what the compiler checks values against.
            spec.mutating and str(args.get("module") or "").strip("/").split("/")[-1] in _PICKLIST_MODULES
        )
    ):
        _mark_catalog_stale(client)
        _expire_read_caches(client)
    # Typed pyfsr returns (ApiResult models, HydraPage) must become plain dicts
    # BEFORE the size cap: json.dumps(default=str) would render a model as its
    # repr string, which both inflates the payload and defeats the list-aware
    # truncation (a string has no list to trim). to_jsonable is pyfsr's own
    # model→dict coercion; plain dict/list/str results pass through unchanged.
    if spec.name == "debug_playbook_run" and isinstance(result, dict) and isinstance(result.get("data"), dict):
        from ..workflow_tools import _lean_debug_data

        result = {**result, "data": _lean_debug_data(result["data"])}  # each fact once; the former tools keep theirs
    elif spec.name in _lean_trims():
        result = _lean_trims()[spec.name](to_jsonable(result))
    # Output layer: header, cookie, credential and client-address keys never reach the agent, for any tool
    # (run and step records carry the request that started them).
    from ..output_scrub import scrub

    if full:
        return scrub(to_jsonable(result))
    shown = scrub(to_jsonable(result))
    if args.get("summary"):
        shown = _clip_long_text(shown)
    return _cap_output(shown, tool=name)


_SUMMARY_TEXT_LIMIT = 200


def _clip_long_text(obj: Any, limit: int = _SUMMARY_TEXT_LIMIT) -> Any:
    """A summary row is for choosing a record, not reading one: a long free-text value is cut with its true length.

    A 2 KB description repeated across ten rows is most of the page and none of the decision. The cut value ends
    ``... (+N chars)`` so it never reads as the whole text; ``get_record`` returns it complete.
    """
    if isinstance(obj, str):
        return obj if len(obj) <= limit else f"{obj[:limit]}... (+{len(obj) - limit} chars)"
    if isinstance(obj, list):
        return [_clip_long_text(v, limit) for v in obj]
    if isinstance(obj, dict):
        return {k: _clip_long_text(v, limit) for k, v in obj.items()}
    return obj


def _lean_trims() -> dict[str, Any]:
    from ..lean_output import TRIMS

    return TRIMS


def quiet_insecure(client) -> None:
    """Silence urllib3's InsecureRequestWarning on a box whose certificate is not verified.

    Every call on such a box printed the same warning (the operator already chose
    verify_ssl off). Lab-tested: one line per request on stderr, drowning the tool's own output.
    """
    if getattr(client, "verify_ssl", True) is not False:
        return
    try:
        import urllib3
    except ImportError:  # pragma: no cover - requests always brings urllib3
        return
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
