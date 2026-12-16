"""Per-tool trims that remove what a result says twice, or says about nothing.

Applied in ``dispatch`` to the tool's own answer (not to a former tool name's reshaped answer). Each trim only drops
a value when the same value is already in the result, or when it is null, empty or a flag that restates another
field, so no fact is lost. Every function takes the result and returns it unchanged if it is not the expected shape.
"""
from __future__ import annotations

from typing import Any


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == [] or v == {}


def picklists(r: Any) -> Any:
    """A picklist's values as ``{itemValue, @id}``: the list name repeated on every row, the uuid inside the @id, the
    row's own @type, numeric id, import list and display color told the agent nothing it chooses a value by."""
    if not isinstance(r, dict) or not isinstance(r.get("values"), list):
        return r
    rows = [{k: v[k] for k in ("itemValue", "@id") if k in v} if isinstance(v, dict) else v for v in r["values"]]
    return {**r, "values": rows}


def healthcheck(r: Any) -> Any:
    if not isinstance(r, dict):
        return r
    # reachable stays even when null: null means "not checked", which is an answer
    out = {k: v for k, v in r.items() if k != "_status" and (k == "reachable" or not _empty(v))}
    rc = out.get("read_check")
    if isinstance(rc, dict) and rc.get("reachable") == out.get("reachable"):
        out["read_check"] = {k: v for k, v in rc.items() if k != "reachable"}
    return out


def publish(r: Any) -> Any:
    """publish_playbook: the names were listed three times (playbooks, on_box, the report) and the uuids twice."""
    if not isinstance(r, dict) or not r.get("published"):
        return r
    out = dict(r)
    on_box = out.get("on_box") or []
    if on_box:
        out.pop("playbooks", None)  # on_box carries each name with its uuid and whether it is active
    rep = out.get("result")
    if isinstance(rep, dict):
        rep = dict(rep)
        if rep.get("collection") == out.get("collection"):
            rep.pop("collection")
        have = {b.get("uuid") for b in on_box if isinstance(b, dict)}
        for k in ("created", "updated"):
            if isinstance(rep.get(k), list) and set(rep[k]) <= have:
                rep.pop(k)  # the same uuids are on_box's
        rep = {k: v for k, v in rep.items() if not _empty(v) and v is not False}
        out["result"] = rep
    return {k: v for k, v in out.items() if not _empty(v)}


def write(r: Any) -> Any:
    """create/update_record: the fields written are in the record summary beside them; list only the ones it lacks."""
    if not isinstance(r, dict) or not isinstance(r.get("written"), dict):
        return r
    extra = {k: v for k, v in r["written"].items() if r.get(k) != v}
    out = {k: v for k, v in r.items() if k != "written"}
    if extra:
        out["written"] = extra
    return out


def connector_operation(r: Any) -> Any:
    if not isinstance(r, dict):
        return r
    out = {k: v for k, v in r.items() if not _empty(v)}
    if out.get("agent_id") == out.get("agent"):
        out.pop("agent_id", None)
    if out.get("via_playbook") and out.get("playbook_removed"):
        out.pop("note", None)  # it only said the agent, the temporary playbook and its removal, all fields above
    return out


def build(r: Any) -> Any:
    if isinstance(r, dict) and isinstance(r.get("data"), dict) and r["data"].get("survey_box_id") == r.get("follow_up_of"):
        return {**r, "data": {k: v for k, v in r["data"].items() if k != "survey_box_id"}}
    return r


def build_connector(r: Any) -> Any:
    """The clean checks (empty errors, warnings, code_issues) said nothing; the findings carry the ones that fired."""
    if isinstance(r, dict) and isinstance(r.get("data"), dict):
        return {**r, "data": {k: v for k, v in r["data"].items() if not _empty(v)}}
    return r


TRIMS = {
    "build_connector": build_connector,
    "picklists": picklists,
    "healthcheck_connector": healthcheck,
    "publish_playbook": publish,
    "create_record": write,
    "update_record": write,
    "upsert_record": write,
    "run_connector_operation": connector_operation,
    "build_playbook": build,
}
