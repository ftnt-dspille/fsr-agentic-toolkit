"""Shifts, handing work over, and SLAs: ``shift_status``, ``hand_over_work``, ``sla_report``, ``set_sla``.

FortiSOAR's Shift Management page has no server endpoint for a handover: the page queries the outgoing people's
records, updates each assignee and saves one comment. ``hand_over_work`` does the same, for people as well as shifts,
moves the pending approvals too (the page leaves them behind), and skips closed records.
"""
from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from pyfsr.projection import to_jsonable

from .filters import typed_body
from .spec import ToolSpec, _obj

#: What can be handed over, and the field that names who has it: the first of these the box's module has.
KINDS = ("alerts", "incidents", "tasks")
ASSIGNEE_FIELDS = ("assignedTo", "assignedToPerson", "incidentLead")
#: Statuses that mean the work is over, across the three modules.
FINISHED = ["Closed", "Resolved", "Completed", "Cancelled", "Skipped"]
MAX_MOVED = 500


def _iri(value: Any) -> str | None:
    if isinstance(value, dict):
        return value.get("@id")
    return value if isinstance(value, str) and value else None


def _label(value: Any) -> Any:
    return value.get("itemValue") if isinstance(value, dict) else value


def _when(epoch: Any) -> str | None:
    if not isinstance(epoch, (int, float)):
        return epoch or None
    return datetime.fromtimestamp(epoch / 1000 if epoch > 10**11 else epoch, UTC).isoformat(timespec="seconds")


class _People:
    """Names for people IRIs, each read once."""

    def __init__(self, client: Any) -> None:
        self.client, self.known = client, {}

    def name(self, iri: str | None) -> str | None:
        if not iri:
            return None
        if iri not in self.known:
            try:
                p = self.client.records("people").get(iri.rsplit("/", 1)[-1], raw=True)
                full = " ".join(str(p.get(k) or "") for k in ("firstname", "lastname")).strip()
                self.known[iri] = full or p.get("email") or iri
            except Exception:  # noqa: BLE001 - a person the caller may not read is still named by the IRI
                self.known[iri] = iri
        return self.known[iri]


def _assignee(client: Any, module: str) -> str:
    fields = {f.get("name") for f in to_jsonable(client.describe_module(module)).get("fields") or []}
    found = next((f for f in ASSIGNEE_FIELDS if f in fields), None)
    if not found:
        raise ValueError(f"{module} has no field for who has the record (looked for {', '.join(ASSIGNEE_FIELDS)})")
    return found


def _on_leave(client: Any, now: float) -> set[str | None]:
    return {_iri(r.get("analyst")) for r in client.workload.list_leave() if r["fromDate"] <= now <= r["toDate"]}


def _query(client: Any, module: str, body: dict[str, Any], limit: int) -> tuple[list[dict[str, Any]], int]:
    page = client.records(module).query({**typed_body(body), "limit": limit}, raw=True)
    get = page.get if isinstance(page, dict) else lambda k: getattr(page, {"hydra:member": "members",
                                                                           "hydra:totalItems": "total"}[k], None)
    rows = [r if isinstance(r, dict) else r.model_dump(by_alias=True) for r in get("hydra:member") or []]
    total = get("hydra:totalItems")
    return rows, total if isinstance(total, int) else len(rows)


# --------------------------------------------------------------------------- shifts
def _h_shift_status(client: Any, *, upcoming: int = 3) -> dict[str, Any]:
    now = time.time()
    people, w = _People(client), client.workload
    shifts, leave, approvals = w.list_shifts(), _on_leave(client, now), w.list_approvals()

    def row(s: Any) -> dict[str, Any]:
        full = w.get_shift(s["uuid"])
        users = [_iri(u) for u in full.get("users") or []]
        return {"name": full["name"], "uuid": full["uuid"], "start": _when(full["startDate"]), "end": _when(full["endDate"]),
                "leader": people.name(_iri(full.get("leader"))), "people": [people.name(u) for u in users],
                "on_leave": [people.name(u) for u in users if u in leave],
                "pending_approvals": sum(_iri(a.get("assignedTo")) in users for a in approvals)}

    current = [row(s) for s in shifts if s["startDate"] <= now <= s["endDate"]]
    later = sorted((s for s in shifts if s["startDate"] > now), key=lambda s: s["startDate"])
    ended = sorted((s for s in shifts if s["endDate"] < now), key=lambda s: -s["endDate"])
    out: dict[str, Any] = {
        "now": _when(now), "current": current, "last_ended": [row(s) for s in ended[:1]],
        "upcoming": [row(s) for s in later[:max(0, upcoming)]], "shift_count": len(shifts),
        "pending_approvals": {"total": len(approvals),
                              "team_or_nobody": sum(not _iri(a.get("assignedTo")) for a in approvals)}}
    if not shifts:
        out["note"] = ("No shifts are set up here. hand_over_work still moves work from one person to another "
                       "(from_person, to_person).")
    return out


def _sides(client: Any, a: dict[str, Any], assign: str) -> tuple[list[str], list[str | None], dict[str, Any]]:
    """Whose work moves, who can take it, and how the result names the two sides."""
    w = client.workload
    shifts, persons = (a["from_shift"], a["to_shift"]), (a["from_person"], a["to_person"])
    if all(persons) and not any(shifts):
        if assign != "lead":
            raise ValueError("assign is for shifts; between two people the work goes to to_person")
        src, dst = w.person_iri(persons[0]), w.person_iri(persons[1])
        if src == dst:
            raise ValueError("from_person and to_person are the same person")
        return [src], [dst], {"from": persons[0], "to": persons[1]}
    if not all(shifts) or any(persons):
        raise ValueError("give from_shift and to_shift, or from_person and to_person")
    out, into = w.get_shift(shifts[0]), w.get_shift(shifts[1])
    if out["uuid"] == into["uuid"]:
        raise ValueError("from_shift and to_shift are the same shift")
    src = [i for u in out.get("users") or [] if (i := _iri(u))]
    names = {"from": out["name"], "to": into["name"]}
    if assign == "nobody":
        return src, [None], names
    leave = _on_leave(client, time.time())
    if assign == "lead":
        lead = _iri(into.get("leader"))
        if not lead:
            raise ValueError(f"shift {into['name']!r} has no leader; use assign=round_robin")
        if lead in leave:
            raise ValueError(f"the leader of shift {into['name']!r} is on leave; use assign=round_robin")
        return src, [lead], names
    pool = [i for u in into.get("users") or [] if (i := _iri(u)) and i not in leave]
    if not pool:
        raise ValueError(f"nobody on shift {into['name']!r} can take work: it has no people, or all are on leave")
    return src, pool, names


def _h_hand_over_work(client: Any, *, what: list[str], from_shift: str = "", to_shift: str = "", from_person: str = "",
                      to_person: str = "", assign: str = "lead", where: str = "", comment: str = "",
                      dry_run: bool = False) -> dict[str, Any]:
    unknown = set(what) - {*KINDS, "approvals"}
    if unknown or not what:
        raise ValueError(f"what must list some of {[*KINDS, 'approvals']}, got {what}")
    if assign not in ("lead", "round_robin", "nobody"):
        raise ValueError("assign must be lead, round_robin or nobody")
    if assign == "nobody" and "approvals" in what:
        raise ValueError("an approval needs someone to answer it: use assign=lead or round_robin for approvals")
    src, pool, names = _sides(client, {"from_shift": from_shift, "to_shift": to_shift, "from_person": from_person,
                                       "to_person": to_person}, assign)
    people = _People(client)

    # Plan everything before the first write, so a refusal leaves nothing half moved.
    plan: list[tuple[str, dict[str, Any], str | None]] = []
    held_by = {k: "assignedTo" if k == "approvals" else _assignee(client, k) for k in what}
    counts: dict[str, int] = {}
    turn = 0
    for kind in dict.fromkeys(what):
        # someone on both shifts keeps their own work
        givers = [p for p in src if p not in pool]
        if not givers:
            rows, total = [], 0
        elif kind == "approvals":
            rows = [a for a in client.workload.list_approvals() if _iri(a.get("assignedTo")) in givers]
            total = len(rows)
        else:
            filters: list[dict[str, Any]] = [
                {"field": held_by[kind], "operator": "in", "value": givers},
                {"field": "status.itemValue", "operator": "nin", "value": FINISHED}]
            if where:
                extra = client.records(kind).where_body(where)
                filters.append({"logic": extra.get("logic") or "AND", "filters": extra.get("filters") or []})
            rows, total = _query(client, kind, {"logic": "AND", "filters": filters}, MAX_MOVED)
        if total > MAX_MOVED or total > len(rows):
            raise ValueError(f"{total} {kind} would move, and one call moves at most {MAX_MOVED}: narrow it with where")
        counts[kind] = len(rows)
        for r in rows:
            plan.append((kind, r, pool[turn % len(pool)]))
            turn += 1

    out: dict[str, Any] = {**names, "assign": assign if from_shift else "person", "counts": counts}
    sample = [{"kind": k, "uuid": r.get("uuid"), "name": r.get("name") or r.get("title"),
               "to": people.name(t) or "nobody"} for k, r, t in plan[:25]]
    if dry_run:
        out |= {"dry_run": True, "would_move": sample}
        if len(plan) > len(sample):
            out["not_shown"] = len(plan) - len(sample)
        return out

    moved: dict[str, list[str]] = {}
    failed = []
    for kind, r, target in plan:
        try:
            client.records(kind).update(r["uuid"], {held_by[kind]: target}, raw=True)
            moved.setdefault(kind, []).append(r["uuid"])
        except Exception as exc:  # noqa: BLE001 - one refused record must not hide what did move
            failed.append({"kind": kind, "uuid": r.get("uuid"), "error": str(exc)[:200]})
    out |= {"moved": {k: len(v) for k, v in moved.items()}, "records": sample, "failed": failed}
    noted = [k for k in moved if k != "approvals"]
    if comment and noted:
        out["comments"] = {}
        for kind in noted:  # one comment can link records of one module only
            try:
                links = [f"/api/3/{kind}/{u}" for u in moved[kind]]
                out["comments"][kind] = client.comments.create(comment, record=links)["uuid"]
            except Exception as exc:  # noqa: BLE001
                out["comment_error"] = f"the {kind} moved, their comment was not saved: {str(exc)[:200]}"
    elif comment:
        out["comment_error"] = "no alert, incident or task moved, so the comment was not saved"
    if len(plan) > len(sample):
        out["not_shown"] = len(plan) - len(sample)
    out["ok"] = not failed and "comment_error" not in out
    return out


# --------------------------------------------------------------------------- SLAs
_NO_PACK = {"installed": False, "next_action": "SLAs come from the SLA Management solution pack, which is not installed "
                                               "here. Find it with search_content_hub; install it only if the user asks."}


def _h_sla_report(client: Any, *, module: str = "alerts", limit: int = 20) -> dict[str, Any]:
    from pyfsr.api.sla import BREACH_FIELDS, _template_fields

    if not client.sla.installed():
        return dict(_NO_PACK)
    names = _template_fields(module)
    targets = [{"severity": _label(t.get("incSeverity")), "acknowledge_minutes": t.get(names["ack_minutes"]),
                "respond_minutes": t.get(names["resp_minutes"]), "acknowledged_when": _label(t.get(names["ack_tracked_on"])),
                "responded_when": _label(t.get(names["resp_tracked_on"]))} for t in client.sla.list_templates()]
    out: dict[str, Any] = {"installed": True, "module": module, "targets": targets, "overdue": {}}
    people, holder = _People(client), _assignee(client, module)
    now = datetime.now(UTC).isoformat()
    for label, kind in (("acknowledge", "ack"), ("respond", "resp")):
        due, status = BREACH_FIELDS.get(module, BREACH_FIELDS["_extended"])[kind]
        body = {"logic": "AND", "sort": [{"field": due, "direction": "ASC"}], "filters": [
            {"field": f"{status}.itemValue", "operator": "eq", "value": "Awaiting Action"},
            {"field": due, "operator": "lt", "value": now}]}
        rows, total = _query(client, module, body, max(1, limit))
        out["overdue"][label] = {"total": total, "records": [
            {"uuid": r.get("uuid"), "name": r.get("name"), "severity": _label(r.get("severity")), "due": _when(r.get(due)),
             "assigned_to": people.name(_iri(r.get(holder)))} for r in rows]}
    out["note"] = "Overdue means the due time has passed and the record still waits. Paused and already missed ones are not counted."
    return out


def _h_set_sla(client: Any, *, severity: str, module: str = "alerts", acknowledge_minutes: int | None = None,
               respond_minutes: int | None = None) -> dict[str, Any]:
    from pyfsr.api.sla import _template_fields

    if acknowledge_minutes is None and respond_minutes is None:
        raise ValueError("give acknowledge_minutes, respond_minutes, or both")
    if any(m is not None and m < 1 for m in (acknowledge_minutes, respond_minutes)):
        raise ValueError("minutes must be 1 or more")
    if not client.sla.installed():
        return dict(_NO_PACK)
    names = _template_fields(module)
    before = client.sla.get_template(severity)
    if names["ack_minutes"] not in before:
        raise ValueError(f"the SLA templates have no targets for {module!r}")
    after = client.sla.set_template(severity, module=module, ack_minutes=acknowledge_minutes, resp_minutes=respond_minutes)

    def pair(row: Any) -> dict[str, Any]:
        return {"acknowledge_minutes": row.get(names["ack_minutes"]), "respond_minutes": row.get(names["resp_minutes"])}

    return {"ok": True, "severity": severity, "module": module, "before": pair(before), "after": pair(after),
            "note": "Read back from the box. Records that already have a due time keep it."}


_S = {"type": "string"}
_SLA_MODULE = {**_S, "description": "alerts (default), incidents, or a custom module that has SLA fields."}

SHIFT_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "shift_status",
        "Who is on shift now, who is next and who just left: people, leader, who is on leave, and how many approvals wait "
        "on each shift. Read it before hand_over_work for the shift names.",
        _obj({"upcoming": {"type": "integer", "description": "How many coming shifts to list (default 3)."}}),
        _h_shift_status,
    ),
    ToolSpec(
        "hand_over_work",
        "Hand open work over at a shift change, or from one person to another (leave, a leaver): reassigns alerts, "
        "incidents, tasks and pending approvals, and can leave one note on everything that moved. Closed records stay. "
        "Run it with dry_run=true first and show the user the counts. To move only approvals, pass what=[\"approvals\"].",
        _obj({
            "what": {"type": "array", "items": {**_S, "enum": [*KINDS, "approvals"]},
                     "description": "What moves: any of alerts, incidents, tasks, approvals (pending ones assigned to a person)."},
            "from_shift": {**_S, "description": "The outgoing shift: name or uuid. Use with to_shift."},
            "to_shift": {**_S, "description": "The incoming shift: name or uuid."},
            "from_person": {**_S, "description": "Instead of shifts: whose work moves (email, login or uuid)."},
            "to_person": {**_S, "description": "Instead of shifts: who takes it (email, login or uuid)."},
            "assign": {**_S, "enum": ["lead", "round_robin", "nobody"],
                       "description": "Shifts only. lead (default): the incoming leader takes all. round_robin: shared over the "
                                      "incoming people who are not on leave. nobody: left unassigned."},
            "where": {**_S, "description": "Move only the alerts, incidents or tasks that match, as in find_records, e.g. "
                                           "\"severity=Critical\". It does not apply to approvals."},
            "comment": {**_S, "description": "A handover note, linked to every record that moved (one note per kind of record)."},
            "dry_run": {"type": "boolean", "description": "Change nothing: return the counts and who would get what."},
        }, ["what"]),
        _h_hand_over_work,
        mutating=True,
    ),
    ToolSpec(
        "sla_report",
        "SLA targets per severity and the records that are past due: not acknowledged or not responded to in time, oldest "
        "first, with who has them. Needs the SLA Management pack and says so when it is missing.",
        _obj({"module": _SLA_MODULE,
              "limit": {"type": "integer", "description": "Records to list per kind (default 20); the totals count all."}}),
        _h_sla_report,
    ),
    ToolSpec(
        "set_sla",
        "Change the SLA target of one severity: minutes to acknowledge and to respond. Returns the values before and "
        "after, read back from the box. Read sla_report first.",
        _obj({"severity": {**_S, "enum": ["Minimal", "Low", "Medium", "High", "Critical"],
                           "description": "The severity whose target changes."},
              "module": _SLA_MODULE,
              "acknowledge_minutes": {"type": "integer", "description": "Minutes until someone must have picked it up."},
              "respond_minutes": {"type": "integer", "description": "Minutes until it must be resolved."}},
             ["severity"]),
        _h_set_sla,
        mutating=True,
    ),
)
