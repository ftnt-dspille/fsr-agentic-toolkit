"""Shift status, handing work over, and SLAs, against a small in-memory box."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs.tools import dispatch

P = "/api/3/people/"
NOW = time.time()


class _Records:
    def __init__(self, box, module):
        self.box, self.module = box, module

    def get(self, ref, raw=False):
        return {"firstname": ref.title(), "lastname": ""}

    def where_body(self, where):
        f, v = where.split("=")
        return {"logic": "AND", "filters": [{"field": f, "operator": "eq", "value": v}]}

    def query(self, body, raw=False):
        self.box.queries.append((self.module, body))

        def ok(r, f):
            if "filters" in f:
                return all(ok(r, x) for x in f["filters"])
            v = r.get(f["field"].split(".")[0])
            return {"in": lambda: v in f["value"], "nin": lambda: v not in f["value"], "eq": lambda: v == f["value"],
                    "lt": lambda: v < NOW}[f["operator"]]()

        rows = [r for r in self.box.rows.get(self.module, []) if all(ok(r, f) for f in body["filters"])]
        return {"hydra:member": rows[:body["limit"]], "hydra:totalItems": len(rows)}

    def update(self, uuid, data, raw=False):
        if uuid in self.box.refuse:
            raise RuntimeError("denied")
        next(r for r in self.box.rows[self.module] if r["uuid"] == uuid).update(data)


class _Box:
    base_url = "https://fortisoar.example.com"
    FIELDS = {"alerts": "assignedTo", "incidents": "incidentLead", "tasks": "assignedToPerson"}

    def __init__(self):
        self.queries, self.refuse, self.notes = [], set(), []
        self.rows = {
            "alerts": [{"uuid": f"a{i}", "name": f"alert {i}", "assignedTo": P + "ann", "status": "Open",
                        "severity": "High" if i else "Low"} for i in range(3)]
            + [{"uuid": "done", "name": "old", "assignedTo": P + "ann", "status": "Closed", "severity": "High"}],
            "incidents": [{"uuid": "i1", "name": "case", "incidentLead": P + "ann", "status": "Open"}],
            "tasks": [],
            "approvals": [{"uuid": "p1", "title": "Block IP", "assignedTo": P + "ann"}]}
        self.shifts = [
            {"name": "Day", "uuid": "s1", "startDate": NOW - 9000, "endDate": NOW - 100, "leader": P + "ann", "users": [P + "ann"]},
            {"name": "Night", "uuid": "s2", "startDate": NOW - 100, "endDate": NOW + 9000, "leader": P + "bob",
             "users": [{"@id": P + "bob"}, P + "cat", P + "dan"]}]
        self.leave = [{"analyst": P + "dan", "fromDate": NOW - 9000, "toDate": NOW + 9000}]
        self.workload = SimpleNamespace(
            list_shifts=lambda: self.shifts, get_shift=lambda n: next(s for s in self.shifts if n in (s["name"], s["uuid"])),
            list_leave=lambda: self.leave, list_approvals=lambda: self.rows["approvals"], person_iri=lambda p: P + p)
        self.comments = SimpleNamespace(create=self._note)
        self.template = {"incSeverity": {"itemValue": "High"}, "alertAckTime": "30", "alertResTime": "120"}
        self.sla = SimpleNamespace(installed=lambda: True, list_templates=lambda: [self.template],
                                   get_template=lambda s: dict(self.template), set_template=self._set)

    def _note(self, text, record):
        if len({r.split("/")[3] for r in record}) != 1:  # as pyfsr does
            raise ValueError("All linked records must share one module")
        self.notes.append((text, record))
        return {"uuid": f"c{len(self.notes)}"}

    def _set(self, severity, *, module, ack_minutes, resp_minutes):
        self.template |= {k: str(v) for k, v in (("alertAckTime", ack_minutes), ("alertResTime", resp_minutes)) if v}
        return dict(self.template)

    def records(self, module):
        return _Records(self, module)

    def describe_module(self, module):
        return {"fields": [{"name": self.FIELDS[module]}, {"name": "status"}]}


ALL = ["alerts", "incidents", "tasks", "approvals"]


def test_status_names_the_shift_that_runs_and_who_is_away():
    out = dispatch(_Box(), "shift_status", {})
    assert [s["name"] for s in out["current"]] == ["Night"] and out["last_ended"][0]["name"] == "Day"
    assert out["current"][0]["people"] == ["Bob", "Cat", "Dan"] and out["current"][0]["on_leave"] == ["Dan"]
    assert out["last_ended"][0]["pending_approvals"] == 1


def test_a_dry_run_changes_nothing_and_says_who_gets_what():
    box = _Box()
    out = dispatch(box, "hand_over_work", {"what": ALL, "from_shift": "Day", "to_shift": "Night", "dry_run": True})
    assert out["counts"] == {"alerts": 3, "incidents": 1, "tasks": 0, "approvals": 1}
    assert {r["to"] for r in out["would_move"]} == {"Bob"}
    assert all(r["assignedTo"] == P + "ann" for r in box.rows["alerts"])


def test_a_handover_moves_open_work_and_approvals_and_leaves_a_note():
    box = _Box()
    out = dispatch(box, "hand_over_work", {"what": ALL, "from_shift": "Day", "to_shift": "Night", "comment": "3 open"})
    assert out["ok"] and out["moved"] == {"alerts": 3, "incidents": 1, "approvals": 1}
    assert box.rows["incidents"][0]["incidentLead"] == P + "bob" and box.rows["approvals"][0]["assignedTo"] == P + "bob"
    assert box.rows["alerts"][3]["assignedTo"] == P + "ann", "a closed alert stays"
    assert out["comments"] == {"alerts": "c1", "incidents": "c2"}
    assert [len(links) for _, links in box.notes] == [3, 1], "a note per kind, and none on the approval"


def test_round_robin_skips_people_on_leave():
    box = _Box()
    dispatch(box, "hand_over_work", {"what": ["alerts"], "from_shift": "Day", "to_shift": "Night", "assign": "round_robin"})
    assert [r["assignedTo"] for r in box.rows["alerts"][:3]] == [P + "bob", P + "cat", P + "bob"]


def test_somebody_on_both_shifts_keeps_their_work():
    box = _Box()
    box.shifts[1]["users"].append(P + "ann")
    out = dispatch(box, "hand_over_work", {"what": ["alerts"], "from_shift": "Day", "to_shift": "Night", "assign": "round_robin"})
    assert out["counts"] == {"alerts": 0}


def test_one_person_to_another_with_a_filter():
    box = _Box()
    out = dispatch(box, "hand_over_work", {"what": ["alerts"], "from_person": "ann", "to_person": "cat", "where": "severity=High"})
    assert out["moved"] == {"alerts": 2} and box.rows["alerts"][0]["assignedTo"] == P + "ann"


def test_a_refused_record_is_reported_and_the_rest_moves():
    box = _Box()
    box.refuse = {"a1"}
    out = dispatch(box, "hand_over_work", {"what": ["alerts"], "from_person": "ann", "to_person": "cat"})
    assert out["ok"] is False and out["moved"] == {"alerts": 2} and out["failed"][0]["uuid"] == "a1"


@pytest.mark.parametrize("args,says", [
    ({"what": ["alerts"]}, "from_shift and to_shift"),
    ({"what": ["alerts"], "from_shift": "Day", "to_person": "cat"}, "from_shift and to_shift"),
    ({"what": ["alerts"], "from_shift": "Day", "to_shift": "Day"}, "same shift"),
    ({"what": ["approvals"], "from_shift": "Day", "to_shift": "Night", "assign": "nobody"}, "approval needs someone"),
    ({"what": ["alerts"], "from_person": "ann", "to_person": "ann"}, "same person"),
])
def test_an_unclear_handover_is_refused_before_any_write(args, says):
    box = _Box()
    out = dispatch(box, "hand_over_work", args)
    assert says in str(out) and all(r["assignedTo"] == P + "ann" for r in box.rows["alerts"])


def test_too_many_records_move_none(monkeypatch):
    from fsr_agentic_toolkit import shift_tools

    monkeypatch.setattr(shift_tools, "MAX_MOVED", 2)
    box = _Box()
    out = dispatch(box, "hand_over_work", {"what": ["approvals", "alerts"], "from_person": "ann", "to_person": "cat"})
    assert "narrow it with where" in str(out) and box.rows["approvals"][0]["assignedTo"] == P + "ann"


def test_the_sla_report_lists_what_is_overdue():
    box = _Box()
    box.rows["alerts"][0] |= {"ackSlaStatus": "Awaiting Action", "dueBy": NOW - 60}
    out = dispatch(box, "sla_report", {})
    assert out["targets"][0]["severity"] == "High" and out["targets"][0]["acknowledge_minutes"] == "30"
    assert out["overdue"]["acknowledge"]["total"] == 1 and out["overdue"]["respond"]["total"] == 0
    assert out["overdue"]["acknowledge"]["records"][0]["assigned_to"] == "Ann"


def test_sla_tools_say_when_the_pack_is_missing():
    box = _Box()
    box.sla.installed = lambda: False
    assert dispatch(box, "sla_report", {})["installed"] is False
    assert dispatch(box, "set_sla", {"severity": "High", "respond_minutes": 5})["installed"] is False


def test_set_sla_returns_before_and_after():
    out = dispatch(_Box(), "set_sla", {"severity": "High", "respond_minutes": 60})
    assert out["before"]["respond_minutes"] == "120" and out["after"] == {"acknowledge_minutes": "30", "respond_minutes": "60"}
    assert "give acknowledge_minutes" in str(dispatch(_Box(), "set_sla", {"severity": "High"}))
