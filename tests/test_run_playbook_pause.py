"""run_playbook reports a pause at a manual_input/approval gate inline, and answers= decides it in one call.

Offline: a stub client plays the box's run tree. The gate is open until ``answer`` is called.
"""
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import diagnosis_tools as D


class _Box:
    """One run (pk 11) with one gate that stays open until answered."""

    def __init__(self, gate_title="Agent gate?", options=("Approve", "Reject"), fields=()):
        self.gate = {"id": 5, "title": gate_title, "is_approval": False}
        self.detail = {"workflow": "11",
                       "response_mapping": {"options": [{"option": o} for o in options]},
                       "inputs": [{"name": f} for f in fields]}
        self.answered = None
        self.waits = 0
        self.answer_calls = []

    # playbooks
    def log_list(self, *, task_id, limit):
        return SimpleNamespace(members=[{"pk": "11"}])

    def wait_for_task(self, task_id, *, timeout, on_poll):
        # pyfsr: on_poll returning False stops the wait early; None or True keeps polling
        for _ in range(5):
            if on_poll(None) is False:
                return "tree-stopped"
        return "tree-done"

    def wait(self, task_id, *, timeout):
        self.waits += 1
        return SimpleNamespace(pk="11", status="finished", error_message="")

    # manual inputs
    def list(self, *, assigned_to, limit, **kw):
        return [] if self.answered else [self.gate]

    def retrieve(self, input_id, **kw):
        return self.detail

    def pending_for_pk(self, pk):
        return []

    def answer(self, *, input_id, option):
        self.answer_calls.append((input_id, option))
        self.answered = option
        return {"ok": True}


def _client(box):
    return SimpleNamespace(playbooks=box, manual_input=box)


def _out():
    return {"playbook": "Agent Lab Wave3 Approval", "trigger": "manual", "task_id": "t1", "started": True}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)


def test_pause_is_reported_inline_and_not_answered():
    box = _Box(fields=("comment",))
    out = D._wait_or_pause(_client(box), _out(), "t1", timeout=30, answers=None)
    assert out["status"] == "awaiting input"
    assert out["run_pk"] == "11"
    (gate,) = out["pending_inputs"]
    assert gate["input_id"] == 5 and gate["title"] == "Agent gate?"
    assert gate["options"] == ["Approve", "Reject"]
    assert gate["fields"] == ["comment"]
    assert "answer_input" in out["hint"] and "user" in out["hint"]
    assert box.answer_calls == []  # never answers without the user's choice
    assert box.waits == 0


def test_answers_decide_the_gate_and_the_run_finishes_in_one_call():
    box = _Box()
    out = D._wait_or_pause(_client(box), _out(), "t1", timeout=30, answers={"Agent gate?": "Approve"})
    assert box.answer_calls == [(5, "Approve")]
    assert out["answered"][0]["chose"] == "Approve"
    assert out["status"] == "finished" and out["run_pk"] == "11"
    assert "pending_inputs" not in out


def test_an_answer_that_matches_no_gate_leaves_the_run_paused():
    box = _Box()
    out = D._wait_or_pause(_client(box), _out(), "t1", timeout=30, answers={"Some other prompt": "Approve"})
    assert box.answer_calls == []
    assert out["status"] == "awaiting input"
    assert out["pending_inputs"][0]["title"] == "Agent gate?"


def test_no_gate_means_a_plain_wait_to_finish():
    box = _Box()
    box.list = lambda **_: []  # nothing pending
    out = D._wait_or_pause(_client(box), _out(), "t1", timeout=30, answers=None)
    assert out["status"] == "finished" and box.waits == 1


def test_answers_need_wait_true():
    with pytest.raises(ValueError, match="answers= needs wait=true"):
        D._h_run_playbook(SimpleNamespace(), playbook="Agent Lab Wave3 Approval", wait=False,
                          answers={"x": "y"})


def test_answers_is_in_the_run_playbook_schema():
    from fsr_agentic_toolkit.verbs import tools

    assert "answers" in tools.REGISTRY["run_playbook"].input_schema["properties"]
