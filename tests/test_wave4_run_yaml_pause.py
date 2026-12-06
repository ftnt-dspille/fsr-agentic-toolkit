"""run_playbook_yaml stops at an open manual_input gate when no answers are given (it does not wait out the
timeout), returns the gate inline, and leaves the playbooks object as it found it."""
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools as T
from fsr_agentic_toolkit.workflows import MemoryResultStore, set_result_store
from fsr_agentic_toolkit.workflows import run as R

YAML = "collection: c\nplaybooks: []\n"
# A pending row as pyfsr's pending_for_run returns it: the title and fields live under input.schema.
GATE = {"id": 31, "workflow": 1001, "step_id": 77001, "is_approval": True, "assignment_type": "none",
        "input": {"schema": {"title": "Approve?", "inputVariables": [
            {"name": "comment", "label": "Comment", "formType": "textarea", "required": False}]}},
        "response_mapping": {"options": [{"option": "Approve", "step_iri": "/a", "primary": True},
                                         {"option": "Reject", "step_iri": "/r"}]}}


@pytest.fixture(autouse=True)
def _store():
    set_result_store(MemoryResultStore())


class PausingPlaybooks:
    """Mirrors pyfsr's run_and_wait: it waits through self.wait_for_task, so an instance hook is seen."""

    def __init__(self, gates_after=0, finish_after=3, gates=()):
        self.gates_after, self.finish_after = gates_after, finish_after
        self.gates = list(gates)
        self.polls = 0
        self.waits = 0
        self.hook_seen = []

    def run_and_wait(self, name=None, **kw):
        self.hook_seen.append(kw.get("answers"))
        tree = self.wait_for_task("task-1", timeout=kw.get("timeout", 5), poll_interval=0, steps=True)
        status = tree.status
        return SimpleNamespace(pk="1001", task_id="task-1", status=status, steps=[], failure=None,
                               succeeded=status == "finished", children=[], answered=[])

    def wait_for_task(self, task_id, *, timeout=120, poll_interval=3, steps=True, detailed=False, on_poll=None):
        self.waits += 1
        for _ in range(50):
            self.polls += 1
            verdict = on_poll(SimpleNamespace()) if on_poll else None
            if verdict is False:
                return SimpleNamespace(status="awaiting", pk="1001")
            if self.polls >= self.finish_after:
                return SimpleNamespace(status="finished", pk="1001")
        raise TimeoutError("never finished")

    def _pending_in_run_tree(self, task_id):
        return self.gates if self.polls >= self.gates_after else []

    def wait(self, task_id, timeout=120):
        return SimpleNamespace(pk="1001", status="finished", error_message=None)

    def run_env(self, task_id):
        raise RuntimeError("no env in the fake")


def _wire(monkeypatch, playbooks):
    client = SimpleNamespace(playbooks=playbooks, manual_input=SimpleNamespace(
        pending_for_run=lambda task_id: []), workflow_collections=SimpleNamespace(
        get=lambda c: {"workflows": []}, delete=lambda c: None))
    monkeypatch.setattr(T, "_h_compile_playbook_yaml", lambda _c, **kw: {
        "ok": True, "errors": [], "collection": "c", "playbooks": ["pb"]})
    monkeypatch.setattr(R, "_uuid_of", lambda _y, name, *_a: f"uuid-{name}")
    monkeypatch.setattr(R, "_silent_empties", lambda *_a: [])
    monkeypatch.setattr(T, "_h_publish_playbook", lambda _c, **kw: {
        "ok": True, "collection": "c", "playbooks": ["pb"], "result": {"new": ["pb"], "changed": [],
                                                                       "unchanged": [], "created": []}})
    monkeypatch.setattr(R._shared, "_live_client", lambda: client)
    return client


def test_open_gate_stops_the_wait_at_once_and_returns_it_inline(monkeypatch):
    pb = PausingPlaybooks(gates_after=1, finish_after=500, gates=[GATE])
    _wire(monkeypatch, pb)
    r = R.run_playbook_yaml(YAML, playbook="pb")
    assert r.status == "partial"
    assert pb.waits == 1 and pb.polls == 1  # stopped on the first poll that saw the gate, not at the timeout
    assert r.data["paused"] is True
    row = r.data["pending_inputs"][0]
    assert row["input_id"] == 31 and row["title"] == "Approve?" and row["options"] == ["Approve", "Reject"]
    assert row["fields"] == ["comment"]
    assert r.data["run"]["pk"] == "1001"
    assert any("answer_input(input_id=31" in n.action for n in r.next)
    assert not any("timed out" in u for u in r.unknowns)


def test_the_hook_is_removed_after_the_call(monkeypatch):
    pb = PausingPlaybooks(gates_after=1, finish_after=500, gates=[GATE])
    _wire(monkeypatch, pb)
    R.run_playbook_yaml(YAML, playbook="pb")
    assert "wait_for_task" not in vars(pb)


def test_a_run_with_no_gate_is_waited_to_its_end(monkeypatch):
    pb = PausingPlaybooks(gates_after=999, finish_after=3)
    _wire(monkeypatch, pb)
    r = R.run_playbook_yaml(YAML, playbook="pb")
    assert r.data.get("paused") is None
    assert r.data["run"]["status"] == "finished"
    assert pb.polls == 3


def test_with_answers_pyfsr_answers_the_gate_and_no_early_stop_is_installed(monkeypatch):
    pb = PausingPlaybooks(gates_after=999, finish_after=2)
    _wire(monkeypatch, pb)
    R.run_playbook_yaml(YAML, playbook="pb", answers={"Approve?": "Approve"})
    assert pb.hook_seen == [{"Approve?": "Approve"}]
    assert "wait_for_task" not in vars(pb)
