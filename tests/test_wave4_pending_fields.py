"""A manual_input gate's form fields (its comment textarea) show in pending_inputs, and answer_input takes them."""

from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import diagnosis_tools as D
from fsr_agentic_toolkit.verbs.tools import dispatch

PROMPT = {
    "id": 31,
    "workflow": 1001,
    "step_id": 77001,
    "is_approval": True,
    "input": {
        "schema": {
            "title": "Approve?",
            "description": "d",
            "inputVariables": [
                {"name": "comment", "label": "Comment", "formType": "textarea", "required": False},
                {"name": "ticket", "label": "Ticket", "formType": "text", "required": True},
            ],
        }
    },
    "response_mapping": {
        "options": [
            {"option": "Approve", "step_iri": "/api/3/workflow_steps/a", "primary": True},
            {"option": "Reject", "step_iri": "/api/3/workflow_steps/r"},
        ]
    },
}


class _Mi:
    def __init__(self, prompt=PROMPT):
        self.prompt = prompt
        self.answers = []

    def list(self, **kw):
        return [] if 31 in getattr(self, "deleted", []) else [SimpleNamespace(id=31)]

    def retrieve(self, input_id, **kw):
        return self.prompt

    def pending_for_pk(self, pk):
        return []

    def answer(self, **kw):
        self.answers.append(kw)
        return {"task_id": "t"}

    def delete(self, input_id):
        self.deleted = getattr(self, "deleted", []) + [int(input_id)]


def _client(mi=None):
    mi = mi or _Mi()
    return SimpleNamespace(manual_input=mi, playbooks=SimpleNamespace(resolve_iri=lambda p: None)), mi


def test_field_names_read_the_declared_form_fields_not_a_missing_inputs_key():
    assert D._field_names(PROMPT) == ["comment", "ticket"]
    info = D._field_info(PROMPT)
    assert info[0] == {"name": "comment", "label": "Comment", "kind": "textarea", "required": False}
    assert info[1]["required"] is True


def test_an_options_only_gate_has_no_fields():
    bare = {"input": {"schema": {"title": "t", "inputVariables": []}}, "response_mapping": {"options": []}}
    assert D._field_names(bare) == []


def test_pending_inputs_lists_the_comment_field():
    client, _ = _client()
    rows = D.pending_inputs(client, run_pk="1001")
    assert rows[0]["fields"] == ["comment", "ticket"]
    assert rows[0]["field_info"][0]["name"] == "comment"


def test_answer_input_passes_declared_fields_through():
    client, mi = _client()
    out = dispatch(
        client,
        "answer_input",
        {"input_id": 31, "option": "Approve", "confirm": True, "inputs": {"comment": "ok", "ticket": "INC-1"}},
    )
    assert mi.answers and mi.answers[0]["inputs"] == {"comment": "ok", "ticket": "INC-1"}
    assert out["fields"] == ["comment", "ticket"]


def test_answer_input_refuses_an_unknown_field_and_names_the_real_ones():
    client, mi = _client()
    out = dispatch(
        client,
        "answer_input",
        {"input_id": 31, "option": "Approve", "confirm": True, "inputs": {"notes": "x", "ticket": "1"}},
    )
    assert "has no field(s) ['notes']" in out["error"]["message"] and "comment" in out["error"]["message"]
    assert mi.answers == []


def test_answer_input_requires_a_required_field():
    client, mi = _client()
    out = dispatch(
        client, "answer_input", {"input_id": 31, "option": "Approve", "confirm": True, "inputs": {"comment": "only"}}
    )
    assert "required field(s) ['ticket']" in out["error"]["message"]
    assert mi.answers == []


def test_answer_input_on_a_buttons_only_gate_refuses_inputs():
    bare = dict(PROMPT, input={"schema": {"title": "t", "inputVariables": []}})
    client, _ = _client(_Mi(bare))
    out = dispatch(
        client, "answer_input", {"input_id": 31, "option": "Approve", "confirm": True, "inputs": {"comment": "x"}}
    )
    assert "this prompt has no form fields" in out["error"]["message"]


@pytest.mark.parametrize("option", ["Approve", 0])
def test_answer_input_option_only_still_works_without_fields(option):
    bare = dict(PROMPT, input={"schema": {"title": "t", "inputVariables": []}})
    client, mi = _client(_Mi(bare))
    out = dispatch(client, "answer_input", {"input_id": 31, "option": option, "confirm": True})
    assert mi.answers and mi.answers[0]["inputs"] is None and "error" not in out


def test_run_playbook_reports_a_bare_start_as_manual_with_its_designer_type():
    from test_diagnosis_tools import _definition, _RunPb

    pb = _RunPb(_definition("cybersponse.abstract_trigger", route=None))
    out = dispatch(SimpleNamespace(playbooks=pb), "run_playbook", {"playbook": "P", "wait": False})
    assert out["trigger"] == "manual" and out["trigger_step"] == "cybersponse.abstract_trigger"
    assert "referenced" not in str(out.get("trigger"))


class _Run:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.terminated = []

    def get_execution(self, pk, **kw):
        return {"status": self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]}

    def terminate(self, pk):
        self.terminated.append(pk)
        return {"message": "Success."}


def test_terminate_cancels_an_awaiting_run_and_clears_its_input():
    mi = _Mi()
    run = _Run(["awaiting", "terminated"])
    client = SimpleNamespace(manual_input=mi, playbooks=run)
    out = dispatch(client, "terminate_playbook_run", {"run_pk": "1001", "confirm": True})
    assert run.terminated == ["1001"]
    assert out["status_before"] == "awaiting" and out["status_after"] == "terminated"
    assert out["inputs_deleted"] == [31] and mi.deleted == [31] and out["verified"] is True


def test_terminate_refuses_a_finished_run():
    client = SimpleNamespace(manual_input=_Mi(), playbooks=_Run(["finished"]))
    out = dispatch(client, "terminate_playbook_run", {"run_pk": "1", "confirm": True})
    assert "only a run that is awaiting or running" in out["error"]["message"]
    assert client.playbooks.terminated == []


def test_terminate_is_destructive_hinted_and_takes_no_confirm():
    from fsr_agentic_toolkit.verbs.tools import REGISTRY
    assert REGISTRY["terminate_playbook_run"].destructive
    assert "confirm" not in REGISTRY["terminate_playbook_run"].input_schema["properties"]
    client = SimpleNamespace(manual_input=_Mi(), playbooks=_Run(["awaiting"]))
    dispatch(client, "terminate_playbook_run", {"run_pk": "1001"})
    assert client.playbooks.terminated == ["1001"]
