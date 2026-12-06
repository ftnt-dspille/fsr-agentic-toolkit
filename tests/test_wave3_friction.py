"""Friction found by the headless manual-input proof (Wave 3), offline.

- run_playbook with wait=false used to return only a task id; the run pk is now resolved from it.
- The truncation hint named arguments (summary=, fields=) that some tools do not take.
"""
from types import SimpleNamespace

from fsr_agentic_toolkit.verbs import diagnosis_tools as D
from fsr_agentic_toolkit.verbs import tools as T


class _Playbooks:
    def __init__(self, pages):
        self._pages = list(pages)
        self.calls = []

    def log_list(self, *, task_id, limit):
        self.calls.append((task_id, limit))
        return self._pages.pop(0) if self._pages else SimpleNamespace(members=[])


def _client(pages):
    return SimpleNamespace(playbooks=_Playbooks(pages))


def test_run_pk_is_resolved_from_the_task_id(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    page = SimpleNamespace(members=[{"pk": 24893}])
    assert D._run_pk_for_task(_client([page]), "task-1") == "24893"


def test_run_pk_retries_a_lagging_run_row(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    client = _client([SimpleNamespace(members=[]), SimpleNamespace(members=[{"pk": "7"}])])
    assert D._run_pk_for_task(client, "task-2") == "7"
    assert len(client.playbooks.calls) == 2


def test_run_pk_is_none_when_the_run_never_appears(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    client = _client([])
    assert D._run_pk_for_task(client, "task-3", attempts=3) is None
    assert len(client.playbooks.calls) == 3


def test_run_pk_survives_a_read_error(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)

    class Boom:
        def log_list(self, **_):
            raise RuntimeError("box busy")

    assert D._run_pk_for_task(SimpleNamespace(playbooks=Boom()), "task-4", attempts=2) is None


def test_narrow_hint_names_only_arguments_the_tool_takes():
    hint = T._narrow_hint("list_playbook_runs", 4000)
    assert "limit=N" in hint and "summary=True" not in hint
    hint = T._narrow_hint("get_playbook_run", 4000)
    assert "summary=True" not in hint and "fields=[" in hint and "takes no narrowing argument" not in hint
