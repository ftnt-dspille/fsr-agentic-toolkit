"""get_playbook_run: record= picks the run that record started; wait-by-name keeps the step digest."""

from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.verbs import tools


def _run(pk, status, alert):
    return {
        "pk": pk,
        "status": status,
        "env": {"input": {"records": [{"@id": f"/api/3/alerts/{alert}"}]}},
        "steps": [{"name": "Tag Alert", "status": "finished"}],
    }


class _Playbooks:
    def __init__(self, runs):
        self.runs = runs  # pk -> run dict, newest first by insertion order

    def execution_history(self, **_):
        return [SimpleNamespace(pk=pk) for pk in self.runs]

    def get_execution(self, pk, step_detail=True):
        return self.runs[pk]

    def wait_for_run(self, **_):
        pk = next(iter(self.runs))
        return {"pk": pk, "status": self.runs[pk]["status"], "name": "P"}


def _client(runs):
    return SimpleNamespace(playbooks=_Playbooks(runs))


def test_record_skips_a_newer_run_of_another_record():
    c = _client({"2": _run("2", "finished", "other"), "1": _run("1", "failed", "mine")})
    out = tools._h_get_playbook_run(c, playbook="P", record="/api/3/alerts/mine", wait=True, timeout=1)
    assert out["pk"] == "1" and out["status"] == "failed"
    assert "step_digest" in out


def test_record_with_no_run_times_out_with_a_trigger_hint():
    c = _client({"2": _run("2", "finished", "other")})
    with pytest.raises(TimeoutError, match="trigger"):
        tools._h_get_playbook_run(c, playbook="P", record="mine", wait=True, timeout=0, poll_interval=0)


def test_wait_by_name_returns_the_step_digest_field():
    c = _client({"7": _run("7", "finished", "x")})
    out = tools._h_get_playbook_run(c, playbook="P", wait=True, fields=["status", "step_digest"])
    assert set(out) - {"log_config"} == {"status", "step_digest"}
