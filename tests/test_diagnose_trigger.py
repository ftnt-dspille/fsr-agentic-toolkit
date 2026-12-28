"""diagnose_trigger: the trigger step's kind, module and conditions checked against a record, with the
failing condition named. An operator the record alone cannot decide is 'cannot evaluate', not a guess."""
from __future__ import annotations

from fsr_agentic_toolkit import trigger_check as T
from fsr_agentic_toolkit.verbs.tools import dispatch

_CREATED = 1_796_000_000.0  # epoch seconds, as record createDate is stored


def _debug(client, args, key):
    """debug_playbook_run's handler, one check of its data (the raw diagnosis, before dispatch's lean trim)."""
    from fsr_agentic_toolkit.verbs.tools import REGISTRY, to_jsonable

    out = to_jsonable(REGISTRY["debug_playbook_run"].handler(client, **args))
    return out.get("data", {}).get(key, out) if "error" not in out else out


def _pb(kind="cybersponse.post_create", module="alerts", filters=None, nested=None, active=True,
        logic="AND", changed=None):
    fbt = {"logic": logic, "filters": filters or []}
    if nested:
        fbt["nested"] = nested
    step = {"@id": "/api/3/workflow_steps/t1", "name": "Start",
            "stepType": {"name": kind}, "arguments": {"resource": module, "fieldbasedtrigger": fbt}}
    return {"uuid": "pb-1", "name": "Probe", "isActive": active, "triggerStep": "/api/3/workflow_steps/t1",
            "steps": [step, {"@id": "/api/3/workflow_steps/s2", "name": "Work", "stepType": {"name": "x"}}],
            "modifyDate": changed}


def _eq(field, value, *, op="eq", picklist=None):
    f = {"field": field, "operator": op, "value": value, "type": "object"}
    if picklist:
        f["_value"] = picklist
    return f


def _rec(**kw):
    base = {"uuid": "r1", "createDate": _CREATED, "modifyDate": _CREATED}
    base.update(kw)
    return base


def _run(created_offset):
    return {"pk": "77", "status": "finished", "created": _iso(_CREATED + created_offset)}


def _iso(epoch):
    import datetime as dt
    return dt.datetime.fromtimestamp(epoch, dt.UTC).isoformat()


def test_all_conditions_true_and_a_run_after_the_record_means_it_fired():
    pb = _pb(filters=[_eq("severity", "High")])
    out = T.diagnose(playbook=pb, record=_rec(severity="High"), record_module="alerts",
                     runs=[_run(5)])
    assert out["verdict"].startswith("a run of this playbook started after the record")
    assert out["runs_after_record"][0]["pk"] == "77"


def test_a_false_condition_beats_a_run_of_another_record():
    """A run after the record does not prove THIS record fired the trigger: a false condition wins."""
    pb = _pb(filters=[_eq("severity", "High")])
    out = T.diagnose(playbook=pb, record=_rec(severity="Low"), record_module="alerts", runs=[_run(5)])
    assert out["verdict"].startswith("did not fire: a trigger condition is false")
    assert out["runs_after_record"]


def test_a_false_condition_is_named_with_record_and_expected_values():
    pb = _pb(filters=[_eq("severity", "High")])
    out = T.diagnose(playbook=pb, record=_rec(severity="Low"), record_module="alerts", runs=[])
    assert out["verdict"].startswith("did not fire: a trigger condition is false")
    assert "severity eq" in out["likely_cause"] and "'Low'" in out["likely_cause"]
    failing = next(c for c in out["checks"] if c["check"] == "conditions")
    assert failing["ok"] is False and "severity" in failing["detail"]


def test_picklist_compares_by_iri_or_item_value():
    picklist = {"itemValue": "High", "@id": "/api/3/picklists/p-high"}
    pb = _pb(filters=[_eq("severity", "High", picklist=picklist)])
    assert T.diagnose(playbook=pb, record=_rec(severity="/api/3/picklists/p-high"), record_module="alerts",
                      runs=[])["conditions_match"] is True
    assert T.diagnose(playbook=pb, record=_rec(severity={"itemValue": "High"}), record_module="alerts",
                      runs=[])["conditions_match"] is True
    assert T.diagnose(playbook=pb, record=_rec(severity="/api/3/picklists/p-low"), record_module="alerts",
                      runs=[])["conditions_match"] is False


def test_unknown_operator_is_cannot_evaluate_not_a_guess():
    pb = _pb(kind="cybersponse.post_update", filters=[_eq("assignedTo", None, op="changed")])
    out = T.diagnose(playbook=pb, record=_rec(modifyDate=_CREATED + 60, assignedTo="u1"),
                     record_module="alerts", runs=[])
    row = out["filters"][0]
    assert row["result"] is None and "cannot evaluate operator 'changed'" in row["detail"]
    assert out["conditions_match"] is None


def test_nested_or_group_with_a_false_inner_filter():
    nested = {"logic": "OR", "filters": [_eq("status", "Open"), _eq("status", "New")]}
    pb = _pb(filters=[_eq("severity", "High")], nested=nested)
    out = T.diagnose(playbook=pb, record=_rec(severity="High", status="Closed"), record_module="alerts", runs=[])
    assert out["conditions_match"] is False
    pb2 = _pb(filters=[_eq("severity", "High")], nested={"logic": "OR", "filters": [_eq("status", "Closed")]})
    assert T.diagnose(playbook=pb2, record=_rec(severity="High", status="Closed"), record_module="alerts",
                      runs=[])["conditions_match"] is True


def test_isnull_and_like_and_in_operators():
    pb = _pb(filters=[{"field": "assignedTo", "operator": "isnull", "value": "false"}])
    assert T.diagnose(playbook=pb, record=_rec(assignedTo=None), record_module="alerts",
                      runs=[])["conditions_match"] is False
    assert T.diagnose(playbook=pb, record=_rec(assignedTo="u1"), record_module="alerts",
                      runs=[])["conditions_match"] is True
    like = _pb(filters=[{"field": "name", "operator": "like", "value": "%phish%"}])
    assert T.diagnose(playbook=like, record=_rec(name="Phishing mail"), record_module="alerts",
                      runs=[])["conditions_match"] is True
    inn = _pb(filters=[{"field": "severity", "operator": "in", "value": ["High", "Critical"]}])
    assert T.diagnose(playbook=inn, record=_rec(severity="Critical"), record_module="alerts",
                      runs=[])["conditions_match"] is True


def test_module_mismatch_is_the_verdict():
    out = T.diagnose(playbook=_pb(module="incidents"), record=_rec(), record_module="alerts", runs=[])
    assert out["verdict"].startswith("did not fire: the trigger is for another module")


def test_inactive_playbook_is_the_verdict():
    out = T.diagnose(playbook=_pb(active=False), record=_rec(), record_module="alerts", runs=[])
    assert out["verdict"] == "did not fire: the playbook is inactive"


def test_on_update_trigger_on_a_record_never_updated():
    out = T.diagnose(playbook=_pb(kind="cybersponse.post_update"), record=_rec(), record_module="alerts", runs=[])
    upd = next(c for c in out["checks"] if c["check"] == "record_updated")
    assert upd["ok"] is False and "never updated" in upd["detail"]


def test_a_manual_trigger_does_not_fire_on_save():
    out = T.diagnose(playbook=_pb(kind="cybersponse.action"), record=_rec(), record_module="alerts", runs=[])
    assert out["trigger"] == "manual"
    assert "not a record trigger" in out["verdict"]


def test_runs_before_the_record_do_not_count():
    out = T.diagnose(playbook=_pb(), record=_rec(), record_module="alerts", runs=[_run(-100)])
    assert out["runs_after_record"] == []


def test_dispatch_wires_diagnose_trigger_to_the_box(monkeypatch):
    pb = _pb(filters=[_eq("severity", "High")])

    class _Pb:
        def get_definition(self, name, relationships=True):
            return pb

        def execution_history(self, playbook_uuid=None, limit=20, **kw):
            return []

    class _Recs:
        def get(self, uuid):
            return _rec(severity="Low", uuid=uuid)

    class _Client:
        playbooks = _Pb()

        def records(self, module):
            return _Recs()

    out = _debug(_Client(), {"playbook_or_id": "Probe", "record": "/api/3/alerts/r1"}, "trigger")
    assert out["record"] == {"module": "alerts", "uuid": "r1"}
    assert out["verdict"].startswith("did not fire")


def test_dispatch_refuses_a_bare_uuid_without_module():
    class _Client:
        playbooks = None

    out = dispatch(_Client(), "debug_playbook_run", {"playbook_or_id": "P", "record": "9d0f1b7e-0000-4000-8000-000000000001"})
    assert "needs module" in out["error"]["message"]
