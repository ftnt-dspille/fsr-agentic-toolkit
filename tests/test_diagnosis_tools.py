"""run_playbook, list_pending_inputs / answer_input, find_duplicates: the handlers against a fake box."""
from __future__ import annotations

from types import SimpleNamespace

from fsr_agentic_toolkit.verbs.tools import dispatch

_TPL = "/api/3/workflows/11111111-2222-3333-4444-555555555555"


def _mi_row(id_, title="Approve?", approval=True):
    return SimpleNamespace(id=id_, title=title, is_approval=approval, assignment_type="user", owner_details=None,
                           created="2024-01-01T00:00:00Z", step_id=3, workflow="ENCRYPTED-TOKEN")


class _ManualInput:
    def __init__(self, rows, details, by_run=None):
        self._rows = rows
        self._details = details  # id -> detail (numeric run pk, options)
        self._by_run = by_run or {}
        self.answers = []

    def list(self, *, assigned_to="all", limit=None, **kw):
        return list(self._rows)

    def retrieve(self, input_id, **kw):
        return self._details[int(input_id)]

    def pending_for_pk(self, pk):
        return list(self._by_run.get(str(pk), []))

    def answer(self, *, input_id, option, inputs=None, **kw):
        self.answers.append((input_id, option, inputs))
        return SimpleNamespace(model_dump=lambda: {"resumed": True})


def _detail(run_pk, options=("Approve", "Reject")):
    return SimpleNamespace(workflow=run_pk, step_id=3, owner_details=None,
                           response_mapping={"options": [{"option": o} for o in options]})


class _Playbooks:
    def __init__(self, template_of_run):
        self._t = template_of_run

    def resolve_iri(self, name):
        return _TPL if name == "Block" else None

    def get_execution(self, pk, step_detail=False):
        return {"pk": pk, "template_iri": self._t.get(str(pk))}


def _client(mi, playbooks=None):
    return SimpleNamespace(manual_input=mi, playbooks=playbooks or _Playbooks({}))


# -- list_pending_inputs / answer_input -----------------------------------------
def test_pending_inputs_are_matched_to_a_run_through_their_detail():
    mi = _ManualInput(rows=[_mi_row(1), _mi_row(2)],
                      details={1: _detail(900), 2: _detail(901)})
    out = dispatch(_client(mi), "list_pending_inputs", {"run": "900"})
    assert out["count"] == 1 and out["inputs"][0]["input_id"] == 1
    assert out["inputs"][0]["options"] == ["Approve", "Reject"]


def test_pending_inputs_for_a_playbook_match_the_run_template():
    mi = _ManualInput(rows=[_mi_row(1), _mi_row(2)], details={1: _detail(900), 2: _detail(901)})
    pb = _Playbooks({"900": _TPL, "901": "/api/3/workflows/other"})
    out = dispatch(_client(mi, pb), "list_pending_inputs", {"playbook": "Block"})
    assert [r["input_id"] for r in out["inputs"]] == [1]


class _InboxByFlag:
    """The box's inbox: a plain row is listed only with unauthenticated_input off, a record-linked
    unassigned prompt only with it on (the listing a run-scoped read already uses)."""

    def __init__(self, plain, linked, details):
        self._plain, self._linked, self._details = plain, linked, details

    def list(self, *, assigned_to="all", limit=None, unauthenticated_input=False, **kw):
        return list(self._linked if unauthenticated_input else self._plain)

    def retrieve(self, input_id, *, unauthenticated_input=False, **kw):
        if int(input_id) in {r.id for r in self._linked} and not unauthenticated_input:
            raise LookupError("record-linked prompt is not readable without the flag")
        return self._details[int(input_id)]

    def pending_for_pk(self, pk):
        return []


def test_unfiltered_pending_list_includes_record_linked_unassigned_prompts():
    # The box lists a record-linked prompt (e.g. an external email recipient's approval) only with
    # unauthenticated_input on; the unfiltered list must read both inbox listings.
    plain = [_mi_row(13, title="Review Pending Items")]
    linked = [_mi_row(26, title="Keep the block?")]
    mi = _InboxByFlag(plain, linked, details={13: _detail(4471), 26: _detail(5166)})
    out = dispatch(_client(mi), "list_pending_inputs", {})
    assert sorted(r["input_id"] for r in out["inputs"]) == [13, 26]
    assert out["count"] == 2


def test_run_filter_finds_record_linked_prompt_of_that_run():
    plain = [_mi_row(13, title="Review Pending Items")]
    linked = [_mi_row(26, title="Keep the block?")]
    mi = _InboxByFlag(plain, linked, details={13: _detail(4471), 26: _detail(5166)})
    out = dispatch(_client(mi), "list_pending_inputs", {"run": "5166"})
    assert [r["input_id"] for r in out["inputs"]] == [26]


def test_a_run_scoped_listing_also_reads_the_run_listing():
    mi = _ManualInput(rows=[], details={}, by_run={"900": [_mi_row(7)]})
    out = dispatch(_client(mi), "list_pending_inputs", {"run": "900"})
    assert [r["input_id"] for r in out["inputs"]] == [7]


def test_no_pending_input_says_where_to_look():
    out = dispatch(_client(_ManualInput(rows=[], details={})), "list_pending_inputs", {})
    assert out["count"] == 0 and "inbox" in out["note"]


def test_answer_input_checks_the_option_before_resuming():
    mi = _ManualInput(rows=[], details={5: _detail(900)})
    out = dispatch(_client(mi), "answer_input", {"input_id": 5, "option": "Maybe", "confirm": True})
    assert out["error"]["type"] == "ValueError" and "Approve, Reject" in out["error"]["message"]
    assert mi.answers == []


def test_answer_input_resumes_with_the_option_label():
    mi = _ManualInput(rows=[], details={5: _detail(900)})
    out = dispatch(_client(mi), "answer_input", {"input_id": 5, "option": "approve", "confirm": True})
    assert mi.answers == [(5, "approve", None)]
    assert out["input_id"] == 5


def test_answer_input_is_a_plain_write_the_caller_makes_after_the_user_chooses():
    from fsr_agentic_toolkit.verbs.tools import REGISTRY
    spec = REGISTRY["answer_input"]
    assert spec.mutating and not spec.destructive and spec.destructive_when is None
    mi = _ManualInput(rows=[], details={5: _detail(900)})
    out = dispatch(_client(mi), "answer_input", {"input_id": 5, "option": "Approve"})
    assert "error" not in out


# -- run_playbook ----------------------------------------------------------------
class _RunPb:
    def __init__(self, definition):
        self._def = definition
        self.calls = []

    def get_definition(self, playbook, relationships=True):
        return self._def

    def trigger(self, playbook, *, inputs=None, **kw):
        self.calls.append(("trigger", playbook, inputs))
        return SimpleNamespace(task_id="task-1")

    def trigger_action(self, route, *, module, record_uuid, playbook_uuid=None, **kw):
        self.calls.append(("action", route, module, record_uuid))
        return SimpleNamespace(task_id=["task-2"])

    def wait(self, task_id, timeout=300, **kw):
        self.calls.append(("wait", task_id))
        return SimpleNamespace(pk="812", status="finished", error_message=None)

    def log_list(self, *, task_id, limit=1, **kw):
        return SimpleNamespace(members=[{"pk": "812"}])

    def wait_for_task(self, task_id, *, timeout=120, on_poll=None, **kw):
        self.calls.append(("wait_for_task", task_id))
        if on_poll is not None:
            on_poll(None)
        return "tree"


def _definition(kind, active=True, route="route-1", declares=()):
    args = {"resource": "alerts", "route": route} if route else {"resource": "alerts"}
    if declares:
        args["inputVariables"] = [{"name": n} for n in declares]
    return {"uuid": "pb-9", "name": "Sample Run Playbook", "isActive": active,
            "triggerStep": "/api/3/workflow_steps/t",
            "steps": [{"@id": "/api/3/workflow_steps/t", "stepType": {"name": kind}, "arguments": args}]}


def test_run_playbook_manual_record_action_waits_for_the_run():
    pb = _RunPb(_definition("cybersponse.action"))
    out = dispatch(SimpleNamespace(playbooks=pb), "run_playbook",
                   {"playbook": "Sample Run Playbook", "record": "/api/3/alerts/abc", "confirm": True})
    assert ("action", "route-1", "alerts", "abc") in pb.calls
    assert out["run_pk"] == "812" and out["status"] == "finished" and out["task_id"] == "task-2"


def test_run_playbook_referenced_takes_inputs_and_does_not_wait_when_asked():
    pb = _RunPb(_definition("cybersponse.abstract_trigger", route=None, declares=("ip",)))
    out = dispatch(SimpleNamespace(playbooks=pb), "run_playbook",
                   {"playbook": "Sample Run Playbook", "inputs": {"ip": "1.2.3.4"}, "wait": False})
    assert ("trigger", "pb-9", {"ip": "1.2.3.4"}) in pb.calls
    assert out["status"] == "started" and out["run_pk"] == "812"  # the pk is resolved; nothing was waited on
    assert out["trigger"] == "manual" and out["trigger_step"] == "cybersponse.abstract_trigger"
    assert not any(c[0] in ("wait", "wait_for_task") for c in pb.calls)


def test_run_playbook_refuses_a_schedule_or_record_save_trigger():
    pb = _RunPb(_definition("cybersponse.post_create", route=None))
    out = dispatch(SimpleNamespace(playbooks=pb), "run_playbook", {"playbook": "P"})
    assert "cannot be started directly" in out["error"]["message"]
    assert not any(c[0] == "trigger" for c in pb.calls)


def test_run_playbook_refuses_an_inactive_playbook():
    pb = _RunPb(_definition("cybersponse.abstract_trigger", active=False, route=None))
    out = dispatch(SimpleNamespace(playbooks=pb), "run_playbook", {"playbook": "P"})
    assert "inactive" in out["error"]["message"]


def test_run_playbook_manual_without_a_record_uses_the_execute_route():
    pb = _RunPb(_definition("cybersponse.action", route=None))
    out = dispatch(SimpleNamespace(playbooks=pb), "run_playbook", {"playbook": "P", "wait": False})
    assert ("trigger", "pb-9", None) in pb.calls
    assert out["trigger"] == "manual" and out["status"] == "started"


def test_run_playbook_api_route_is_called_by_name():
    class _Api(_RunPb):
        def trigger_by_name(self, name, *, body=None, **kw):
            self.calls.append(("by_name", name, body))
            return SimpleNamespace(task_id="task-api")

    pb = _Api(_definition("cybersponse.api_call", route="probe-f1"))
    out = dispatch(SimpleNamespace(playbooks=pb), "run_playbook",
                   {"playbook": "P", "inputs": {"x": 1}, "wait": False})
    assert ("by_name", "probe-f1", {"x": 1}) in pb.calls
    assert out["task_id"] == "task-api"


def test_run_playbook_is_a_write_tier():
    from fsr_agentic_toolkit.verbs.tools import REGISTRY
    assert REGISTRY["run_playbook"].mutating and not REGISTRY["run_playbook"].destructive


# -- find_duplicates -----------------------------------------------------------
class _DupClient:
    """Answers the two queries find_duplicates makes: the grouped count, then the member records."""

    def __init__(self, groups, members):
        self._groups = groups
        self._members = members
        self.bodies = []

    def describe_module(self, module):
        return {"fields": [{"name": "name", "form_type": "text", "type": "text"}]}

    def records(self, module):
        return SimpleNamespace(where_body=lambda where: {"logic": "AND", "filters": []})

    def post(self, path, body):
        self.bodies.append((path, body))
        if "aggregates" in body:
            return {"hydra:member": [{"grp": g, "n": n} for g, n in self._groups]}
        flt = body["filters"][-1]["value"]
        return {"hydra:member": [m for m in self._members if m["name"] == flt]}


def test_find_duplicates_keeps_only_keys_that_repeat():
    c = _DupClient(groups=[("evil.exe", 3), ("ok", 1), (None, 4)],
                   members=[{"uuid": f"u{i}", "name": "evil.exe", "@id": f"/api/3/alerts/u{i}"} for i in range(3)])
    out = dispatch(c, "find_records", {"duplicates_only": True, "module": "alerts", "group_by": "name", "limit": 50})
    assert out["duplicate_keys"] == 1 and out["duplicate_records"] == 3
    assert out["groups"][0]["value"] == "evil.exe" and len(out["groups"][0]["records"]) == 3


def test_find_duplicates_says_so_when_nothing_repeats():
    c = _DupClient(groups=[("a", 1), ("b", 1)], members=[])
    out = dispatch(c, "find_records", {"duplicates_only": True, "module": "alerts", "group_by": "name", "limit": 50})
    assert out["duplicate_keys"] == 0 and "no key value occurs more than once" in out["note"]


def test_find_duplicates_is_a_read():
    from fsr_agentic_toolkit.verbs.tools import REGISTRY
    assert not REGISTRY["find_records"].mutating
